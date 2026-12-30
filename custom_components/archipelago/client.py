"""Archipelago network protocol: one tracker connection per slot.

A tracker connection does not play: it receives the slot's item list, its
checked locations and its goal status. See
https://github.com/ArchipelagoMW/Archipelago/blob/main/docs/network%20protocol.md
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import re
from typing import Any

import aiohttp

from .const import (
    CLASS_FILLER,
    CLASS_PROGRESSION,
    CLASS_TRAP,
    CLASS_USEFUL,
    DEFAULT_PORT,
    MESSAGE_OTHER,
    MESSAGE_TYPES,
    RETRY_DELAY,
    STATE_CONNECTED,
    STATE_CONNECTING,
    STATE_REFUSED,
    STATE_UNREACHABLE,
)

_LOGGER = logging.getLogger(__name__)

GOAL = 30  # ClientStatus.CLIENT_GOAL
CONNECTED = 5  # ClientStatus.CLIENT_CONNECTED: set by the server when a slot gets its first connection
NON_GAME_TAGS = {"Tracker", "TextOnly", "HintGame"}  # connections that do not play
# Asked at each connection: the answer counts the connections of every slot, and how many
# of them carry the tag. What is left is the game itself.
STATUS_COMMANDS = ("!status Tracker", "!status TextOnly")
_STATUS_LINE = re.compile(r"^(.+) has (\d+) connections?(?: (\d+) of which are tagged (Tracker|TextOnly))?")
LOCATION_CHEAT = -1
LOCATION_START = -2
_SCHEMES: dict[str, str] = {}  # address -> scheme that worked last time


class CannotConnect(Exception):
    """The server cannot be reached, or is not an Archipelago server."""


class ConnectionRefused(Exception):
    """The server refused the slot (InvalidSlot, InvalidPassword...)."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__(", ".join(errors) or "refused")
        self.errors = errors


def normalize_address(address: str) -> str:
    """Return `host:port`, keeping an explicit ws:// or wss:// scheme."""
    scheme, sep, rest = address.strip().rpartition("://")
    rest = rest.strip("/")
    if ":" not in rest.rpartition("]")[2]:
        rest = f"{rest}:{DEFAULT_PORT}"
    return f"{scheme.lower()}{sep}{rest}"


async def async_open(
    session: aiohttp.ClientSession, address: str, heartbeat: float | None = 30
) -> aiohttp.ClientWebSocketResponse:
    """Open the WebSocket: wss first, then ws, unless the address says which."""
    scheme, sep, rest = address.rpartition("://")
    schemes = [scheme] if sep else sorted(["wss", "ws"], key=lambda s: s != _SCHEMES.get(rest))
    errors = []
    for candidate in schemes:
        try:
            async with asyncio.timeout(10):
                ws = await session.ws_connect(
                    f"{candidate}://{rest}", heartbeat=heartbeat, compress=15, max_msg_size=0
                )
        except (aiohttp.ClientError, OSError, TimeoutError, ValueError) as err:
            errors.append(f"{candidate}: {err or type(err).__name__}")
        else:
            _SCHEMES[rest] = candidate
            return ws
    raise CannotConnect("; ".join(errors))


def _connect_packet(
    room_info: dict[str, Any], slot: str, password: str, uid: str, text: bool = False
) -> dict[str, Any]:
    return {
        "cmd": "Connect",
        "password": password or None,
        "game": "",
        "name": slot,
        "uuid": uid,
        # The server's own version: never too old for it.
        "version": {**room_info["version"], "class": "Version"},
        "items_handling": 0b111,
        # Without NoText the server also sends the chat, with who joins and who leaves.
        "tags": ["Tracker"] if text else ["Tracker", "NoText"],
        "slot_data": False,
    }


async def async_probe(
    session: aiohttp.ClientSession, address: str, password: str, slot: str
) -> dict[str, Any]:
    """Connect once to check the settings; return the server's `Connected` packet."""
    ws = await async_open(session, address, heartbeat=None)
    try:
        async with asyncio.timeout(15):
            async for msg in ws:
                if msg.type is not aiohttp.WSMsgType.TEXT:
                    break
                for packet in msg.json():
                    cmd = packet.get("cmd")
                    if cmd == "RoomInfo":
                        await ws.send_json([_connect_packet(packet, slot, password, "probe")])
                    elif cmd == "ConnectionRefused":
                        raise ConnectionRefused(packet.get("errors") or [])
                    elif cmd == "Connected":
                        return packet
    except (TimeoutError, ValueError, KeyError, TypeError, AttributeError) as err:
        raise CannotConnect(str(err) or type(err).__name__) from err
    finally:
        await ws.close()
    raise CannotConnect("connection closed by the server")


def item_class(flags: int) -> str:
    """Class of an item from its network flags."""
    return CLASS_TRAP if flags & 4 else CLASS_PROGRESSION if flags & 1 else CLASS_USEFUL if flags & 2 else CLASS_FILLER


class DataPackages:
    """Item and location names of each game, fetched once per checksum."""

    def __init__(self) -> None:
        self._games: dict[str, tuple[str, dict[int, str], dict[int, str]]] = {}

    def missing(self, checksums: dict[str, str]) -> list[str]:
        return [game for game, checksum in checksums.items() if self._games.get(game, ("",))[0] != checksum]

    def add(self, games: dict[str, Any]) -> None:
        for game, data in games.items():
            self._games[game] = (
                str(data.get("checksum", "")),
                {ident: name for name, ident in data.get("item_name_to_id", {}).items()},
                {ident: name for name, ident in data.get("location_name_to_id", {}).items()},
            )

    def item(self, game: str, ident: int) -> str:
        return self._games.get(game, ("", {}, {}))[1].get(ident) or f"Item {ident}"

    def location(self, game: str, ident: int) -> str:
        return self._games.get(game, ("", {}, {}))[2].get(ident) or f"Location {ident}"


class SlotClient:
    """Keeps a tracker connection to one slot, reconnecting when it drops."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        names: DataPackages,
        address: str,
        password: str,
        name: str,
        uid: str,
        on_change: Callable[[SlotClient], None],
        on_room: Callable[[SlotClient], None],
        on_items: Callable[[SlotClient], None],
        listen: bool = False,
        tracked: Callable[[], set[str]] | None = None,
        on_message: Callable[[SlotClient, dict[str, Any]], None] | None = None,
    ) -> None:
        # listen: also watch who is online in the room and what is said (one connection per room does it).
        # tracked: names of the slots that have one of our own connections.
        self._listen = listen
        self._tracked = tracked or set
        self._on_message = on_message
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._counts: dict[str, dict[int, tuple[int, int]]] = {}  # tag -> slot number -> (connections, tagged)
        self.numbers: dict[str, int] = {}  # player slots of the room: name -> number
        self.online: dict[int, bool] = {}  # slot number -> someone is playing it
        self._games: dict[int, int] = {}  # slot number -> game connections counted
        self._session = session
        self._names = names
        self._address = address
        self._password = password
        self._uid = uid
        self._on_change = on_change
        self._on_room = on_room
        self._on_items = on_items
        self.name = name
        self.state = STATE_CONNECTING
        self.error = ""
        self.synced = False  # connected at least once: the data below is meaningful
        self.seed = ""
        self.game = ""
        self.team = 0
        self.slot = 0
        self.items: list[dict[str, Any]] = []  # every item received, in the server's order
        self.checked: set[int] = set()
        self.total = 0
        self.goal = False
        self.players: dict[int, tuple[str, str, bool]] = {}  # slot -> (alias, game, real player?)
        self.room_slots: dict[str, str] = {}  # every player slot of the room: name -> game

    async def async_run(self) -> None:
        """Run until cancelled."""
        logged = None
        while True:
            try:
                await self._async_session()
                state, error = STATE_UNREACHABLE, "connection closed by the server"
            except ConnectionRefused as err:
                state, error = STATE_REFUSED, str(err)
            except CannotConnect as err:
                state, error = STATE_UNREACHABLE, str(err)
            except (aiohttp.ClientError, OSError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as err:
                state, error = STATE_UNREACHABLE, str(err) or type(err).__name__
            self.state, self.error = state, error[:200]
            if logged != error:  # a server can stay off for long: one line is enough
                logged = error
                _LOGGER.info("Slot %s on %s: %s (%s)", self.name, self._address, state, error)
            self._on_change(self)
            await asyncio.sleep(RETRY_DELAY)

    async def _async_session(self) -> None:
        ws = self._ws = await async_open(self._session, self._address)
        try:
            async for msg in ws:
                if msg.type is not aiohttp.WSMsgType.TEXT:
                    break
                for packet in msg.json():
                    await self._async_packet(ws, packet)
        finally:
            self._ws = None
            await ws.close()

    async def async_say(self, text: str) -> None:
        """Say something in the room, as this slot: chat, or a `!command`."""
        if self._ws is None or self.state != STATE_CONNECTED:
            raise CannotConnect("not connected")
        try:
            await self._ws.send_json([{"cmd": "Say", "text": text}])
        except (aiohttp.ClientError, OSError, RuntimeError) as err:
            raise CannotConnect(str(err) or type(err).__name__) from err

    async def _async_packet(self, ws: aiohttp.ClientWebSocketResponse, packet: dict[str, Any]) -> None:
        cmd = packet.get("cmd")
        if cmd == "RoomInfo":
            self.seed = str(packet.get("seed_name", ""))
            if missing := self._names.missing(packet.get("datapackage_checksums") or {}):
                await ws.send_json([{"cmd": "GetDataPackage", "games": missing}])
            await ws.send_json([_connect_packet(packet, self.name, self._password, self._uid, self._listen)])
            return
        if cmd == "DataPackage":
            self._names.add(packet["data"]["games"])
        elif cmd == "ConnectionRefused":
            raise ConnectionRefused(packet.get("errors") or [])
        elif cmd == "Connected":
            self.team, self.slot = packet["team"], packet["slot"]
            self.players = {
                int(number): (info["name"], info["game"], info.get("type") == 1)
                for number, info in (packet.get("slot_info") or {}).items()
            }
            self.room_slots = {name: game for name, game, real in self.players.values() if real}
            self.numbers = {name: number for number, (name, _, real) in self.players.items() if real}
            self.online, self._games, self._counts = {}, {}, {}
            self._aliases(packet.get("players"))
            self.game = self.players.get(self.slot, ("", "", False))[1]
            self.checked = set(packet.get("checked_locations") or [])
            self.total = len(self.checked) + len(packet.get("missing_locations") or [])
            self.state, self.error, self.synced = STATE_CONNECTED, "", True
            numbers = list(self.numbers.values()) if self._listen else [self.slot]
            keys = [f"_read_client_status_{self.team}_{number}" for number in numbers]
            await ws.send_json([{"cmd": "Get", "keys": keys}, {"cmd": "SetNotify", "keys": keys}])
            if self._listen:
                await ws.send_json([{"cmd": "Say", "text": text} for text in STATUS_COMMANDS])
            _LOGGER.info("Slot %s on %s: connected (%s)", self.name, self._address, self.game)
            self._on_room(self)
        elif cmd == "ReceivedItems":
            if packet["index"] == 0:
                self.items = list(packet["items"])
            elif packet["index"] == len(self.items):
                self.items += packet["items"]
            else:  # out of step: the server then sends the whole list again
                await ws.send_json([{"cmd": "Sync"}])
                return
            self._on_items(self)
        elif cmd == "RoomUpdate":
            self.checked |= set(packet.get("checked_locations") or [])
            self._aliases(packet.get("players"))
        elif cmd == "Retrieved":
            for key, value in (packet.get("keys") or {}).items():
                self._status(str(key), value, first=True)
        elif cmd == "SetReply":
            self._status(str(packet.get("key", "")), packet.get("value"), first=False)
        elif cmd == "PrintJSON" and self._listen:
            if packet.get("type") in ("Join", "Part"):
                self._presence(packet)
            if not self._snapshot(packet) and self._on_message and (line := self._line(packet)):
                self._on_message(self, line)
        else:
            return
        self._on_change(self)

    def _status(self, key: str, value: Any, first: bool) -> None:
        """Client status of a slot: tells the goal, and whether the slot has a connection."""
        prefix = f"_read_client_status_{self.team}_"
        if not key.startswith(prefix) or not key.removeprefix(prefix).isdigit():
            return
        number, value = int(key.removeprefix(prefix)), value or 0
        if number == self.slot:
            self.goal = value == GOAL
        if not self._listen or number not in self.players:
            return
        # The server sets CONNECTED at the first connection of a slot and 0 when the last one
        # leaves: with one of our connections on the slot, that tells nothing about the player.
        ours = number == self.slot or number in {self.numbers.get(name) for name in self._tracked()}
        if value == 0:
            self.online[number], self._games[number] = False, 0
        elif value == GOAL:
            self.online.setdefault(number, False)
        elif value != CONNECTED or not ours:
            self.online[number] = True
            self._games[number] = max(1, self._games.get(number, 0))
        elif first:
            self.online[number] = False

    def _snapshot(self, packet: dict[str, Any]) -> bool:
        """Our own `!status` commands and their answers: who is connected. True: not for the log."""
        kind = packet.get("type")
        if kind == "Chat":
            return (
                packet.get("team") == self.team
                and packet.get("slot") == self.slot
                and packet.get("message") in STATUS_COMMANDS
            )
        text = "".join(str(part.get("text", "")) for part in packet.get("data") or [])
        if kind != "CommandResult" or not text.startswith("Player Status on team"):
            return False
        names = {alias: number for number, (alias, _, real) in self.players.items() if real} | self.numbers
        found: dict[int, tuple[int, int]] = {}
        tag = None
        for line in text.splitlines()[1:]:
            if not (match := _STATUS_LINE.match(line)):
                continue
            number = names.get(match[1]) or next(
                (number for name, number in self.numbers.items() if match[1].endswith(f"({name})")), None
            )
            if number is not None:
                found[number] = (int(match[2]), int(match[3] or 0))
                tag = tag or match[4]
        if tag is None:  # a server too old to count tags: the joins and parts will tell
            return True
        self._counts[tag] = found
        if len(self._counts) < len(STATUS_COMMANDS):  # with one answer only, a text client would pass for a game
            return True
        for number, (connected, _) in found.items():
            games = connected - sum(counts.get(number, (0, 0))[1] for counts in self._counts.values())
            self._games[number], self.online[number] = max(0, games), games > 0
        return True

    def _line(self, packet: dict[str, Any]) -> dict[str, Any] | None:
        """Readable form of a message of the room, as the text client prints it."""
        kind = packet.get("type") or ""
        parts: list[dict[str, Any]] = []
        for part in packet.get("data") or []:
            text, what = str(part.get("text", "")), part.get("type")
            game = self.players.get(part.get("player"), ("", "", False))[1]
            out: dict[str, Any] = {"text": text}
            try:
                if what == "player_id":
                    out = {"text": self.players.get(int(text), (f"Player {text}",))[0], "kind": "player"}
                elif what == "player_name":
                    out["kind"] = "player"
                elif what in ("item_id", "item_name"):
                    name = self._names.item(game, int(text)) if what == "item_id" else text
                    out = {"text": name, "kind": "item", "class": item_class(int(part.get("flags") or 0))}
                elif what in ("location_id", "location_name"):
                    name = self._names.location(game, int(text)) if what == "location_id" else text
                    out = {"text": name, "kind": "location"}
                elif what == "entrance_name":
                    out["kind"] = "entrance"
            except (TypeError, ValueError):
                pass
            if parts and len(out) == 1 and len(parts[-1]) == 1:
                parts[-1]["text"] += out["text"]
            else:
                parts.append(out)
        text = "".join(part["text"] for part in parts)
        # Trackers come and go with Home Assistant itself: not worth a line.
        tracker = "Tracker" in (packet.get("tags") or []) if kind == "Join" else kind == "Part" and "stopped tracking" in text
        if tracker or not text.strip():
            return None
        return {"type": MESSAGE_TYPES.get(kind, MESSAGE_OTHER), "text": text, "parts": parts}

    def _presence(self, packet: dict[str, Any]) -> None:
        """Someone joined or left: game connections count, trackers and text clients do not."""
        number = packet.get("slot")
        if packet.get("team") != self.team or number not in self.players:
            return
        if packet["type"] == "Join":
            if NON_GAME_TAGS & set(packet.get("tags") or []):
                return
            self._games[number] = self._games.get(number, 0) + 1
            self.online[number] = True
        else:  # Part carries no tags: only its text tells a game ("left") from a tracker ("stopped tracking")
            text = "".join(str(part.get("text", "")) for part in packet.get("data") or [])
            if "has left the game" not in text:
                return
            self._games[number] = max(0, self._games.get(number, 1) - 1)
            if not self._games[number]:
                self.online[number] = False

    def _aliases(self, players: list[dict[str, Any]] | None) -> None:
        """Names chosen during the game (`!alias`) replace the generated ones."""
        for player in players or []:
            if player.get("team") == self.team and player.get("slot") in self.players:
                _, game, real = self.players[player["slot"]]
                self.players[player["slot"]] = (player.get("alias") or player["name"], game, real)

    def describe(self, index: int, time: str | None = None) -> dict[str, Any]:
        """Readable form of the item at `index`."""
        item = self.items[index]
        flags = item.get("flags", 0)
        location, sender = item["location"], item["player"]
        own = sender == self.slot
        start = location == LOCATION_START
        alias, sender_game, _ = self.players.get(sender, ("", "", False))
        return {
            "item": self._names.item(self.game, item["item"]),
            "class": item_class(flags),
            "from": "" if own or start else alias,
            "location": "" if location < 0 else self._names.location(sender_game, location),
            "origin": "start" if start else "cheat" if location == LOCATION_CHEAT else "self" if own else "other",
            "time": time,
        }
