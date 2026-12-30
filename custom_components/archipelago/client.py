"""Archipelago network protocol: one tracker connection per slot.

A tracker connection does not play: it receives the slot's item list, its
checked locations and its goal status. See
https://github.com/ArchipelagoMW/Archipelago/blob/main/docs/network%20protocol.md
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
from typing import Any

import aiohttp

from .const import (
    CLASS_FILLER,
    CLASS_PROGRESSION,
    CLASS_TRAP,
    CLASS_USEFUL,
    DEFAULT_PORT,
    RETRY_DELAY,
    STATE_CONNECTED,
    STATE_CONNECTING,
    STATE_REFUSED,
    STATE_UNREACHABLE,
)

_LOGGER = logging.getLogger(__name__)

GOAL = 30  # ClientStatus.CLIENT_GOAL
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


def _connect_packet(room_info: dict[str, Any], slot: str, password: str, uid: str) -> dict[str, Any]:
    return {
        "cmd": "Connect",
        "password": password or None,
        "game": "",
        "name": slot,
        "uuid": uid,
        # The server's own version: never too old for it.
        "version": {**room_info["version"], "class": "Version"},
        "items_handling": 0b111,
        "tags": ["Tracker", "NoText"],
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
    ) -> None:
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
        ws = await async_open(self._session, self._address)
        try:
            async for msg in ws:
                if msg.type is not aiohttp.WSMsgType.TEXT:
                    break
                for packet in msg.json():
                    await self._async_packet(ws, packet)
        finally:
            await ws.close()

    async def _async_packet(self, ws: aiohttp.ClientWebSocketResponse, packet: dict[str, Any]) -> None:
        cmd = packet.get("cmd")
        if cmd == "RoomInfo":
            self.seed = str(packet.get("seed_name", ""))
            if missing := self._names.missing(packet.get("datapackage_checksums") or {}):
                await ws.send_json([{"cmd": "GetDataPackage", "games": missing}])
            await ws.send_json([_connect_packet(packet, self.name, self._password, self._uid)])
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
            self._aliases(packet.get("players"))
            self.game = self.players.get(self.slot, ("", "", False))[1]
            self.checked = set(packet.get("checked_locations") or [])
            self.total = len(self.checked) + len(packet.get("missing_locations") or [])
            self.state, self.error, self.synced = STATE_CONNECTED, "", True
            key = f"_read_client_status_{self.team}_{self.slot}"
            await ws.send_json([{"cmd": "Get", "keys": [key]}, {"cmd": "SetNotify", "keys": [key]}])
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
            for value in (packet.get("keys") or {}).values():
                self.goal = value == GOAL
        elif cmd == "SetReply":
            if str(packet.get("key", "")).startswith("_read_client_status_"):
                self.goal = packet.get("value") == GOAL
        else:
            return
        self._on_change(self)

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
            "class": CLASS_TRAP if flags & 4 else CLASS_PROGRESSION if flags & 1 else CLASS_USEFUL if flags & 2 else CLASS_FILLER,
            "from": "" if own or start else alias,
            "location": "" if location < 0 else self._names.location(sender_game, location),
            "origin": "start" if start else "cheat" if location == LOCATION_CHEAT else "self" if own else "other",
            "time": time,
        }
