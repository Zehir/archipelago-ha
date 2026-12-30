#!/usr/bin/env python3
"""Fake Archipelago server, to try the integration without a running game.

Three slots (Zorim, Zorim2, Miyu) with items already received, then a new item
every `--pace` seconds. Needs aiohttp (present in any Home Assistant venv).
  python3 fake_server.py [--port 38281] [--pace 10] [--password secret]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import random
import time

from aiohttp import WSMsgType, web

GAMES = {
    "A Link to the Past": (
        ["Hookshot", "Bow", "Lamp", "Moon Pearl", "Master Sword", "Piece of Heart", "Bombs (10)", "Rupees (20)",
         "Magic Mirror", "Titans Mitts", "Fire Rod", "Bee Trap"],
        ["Link's House", "Sahasrahla's Hut", "Blind's Hideout - Top", "Eastern Palace - Big Chest"]),
    "Hollow Knight": (
        ["Mothwing Cloak", "Mantis Claw", "Crystal Heart", "Geo Rock", "Mask Shard", "Lumafly Lantern", "Grub"],
        ["False Knight Chest", "Sly 1", "Hunter's Journal", "Grub-Crossroads Acid"]),
    "Stardew Valley": (
        ["Progressive Pickaxe", "Rusty Key", "Skull Key", "Greenhouse", "Movie Theater", "Resource Pack"],
        ["Level 1 Farming", "Catch a Carp", "Floor 5 Elevator", "Egg Hunt Victory"]),
}
PACKAGES = {
    game: {
        "item_name_to_id": {name: 1000 + i for i, name in enumerate(items)},
        "location_name_to_id": {name: 5000 + i for i, name in enumerate(locations)},
        "checksum": hashlib.sha1(game.encode()).hexdigest(),
    }
    for game, (items, locations) in GAMES.items()
}


class FakeServer:
    """A room with three slots; `give()` sends an item to a slot."""

    def __init__(self, password: str = "", seed: str = "FAKE-12345", slots: dict[int, tuple[str, str]] | None = None) -> None:
        self.password = password
        self.seed = seed
        self.slots = slots or {1: ("Zorim", "A Link to the Past"), 2: ("Zorim2", "Hollow Knight"), 3: ("Miyu", "Stardew Valley")}
        self.received: dict[int, list[dict]] = {n: [] for n in self.slots}
        self.clients: dict[web.WebSocketResponse, int] = {}
        self.goal: set[int] = set()
        self.status: dict[int, int] = dict.fromkeys(self.slots, 0)  # client status of each slot
        self.present: dict[int, int] = dict.fromkeys(self.slots, 0)  # game connections of each slot
        self.tags: dict[web.WebSocketResponse, list[str]] = {}
        self.virtual: dict[int, list[tuple[str, ...]]] = {n: [] for n in self.slots}  # tags of the clients of join()
        self.said: list[str] = []  # what our real clients said
        self.random = random.Random(1)
        for number in self.slots:
            self.received[number] = [{**self.item(number), "location": -2, "player": 0}] + [
                self.item(number) for _ in range(3 * number)]

    def item(self, slot: int) -> dict:
        """A random item for this slot, found in a random player's world."""
        game = self.slots[slot][1]
        sender = self.random.choice(list(self.slots))
        name = self.random.choice(list(PACKAGES[game]["item_name_to_id"]))
        location = self.random.choice(list(PACKAGES[self.slots[sender][1]]["location_name_to_id"].values()))
        return {"item": PACKAGES[game]["item_name_to_id"][name], "location": location, "player": sender,
                "flags": 4 if "Trap" in name else self.random.choice([0, 0, 1, 1, 2]), "class": "NetworkItem"}

    async def give(self, slot: int, item: dict | None = None) -> None:
        self.received[slot].append(item or self.item(slot))
        item = self.received[slot][-1]
        await self._print("ItemSend", slot, [
            {"text": str(item["player"]), "type": "player_id"}, {"text": " sent "},
            {"text": str(item["item"]), "type": "item_id", "player": slot, "flags": item["flags"]}, {"text": " to "},
            {"text": str(slot), "type": "player_id"}, {"text": " ("},
            {"text": str(item["location"]), "type": "location_id", "player": item["player"]}, {"text": ")"}],
            receiving=slot, item=item)
        for ws, number in list(self.clients.items()):
            if number == slot:
                await ws.send_json([
                    {"cmd": "ReceivedItems", "index": len(self.received[slot]) - 1, "items": self.received[slot][-1:]},
                    {"cmd": "RoomUpdate", "checked_locations": [5000 + len(self.received[slot])]}])

    async def complete(self, slot: int) -> None:
        self.goal.add(slot)
        for ws, number in list(self.clients.items()):
            if number == slot:
                await ws.send_json([{"cmd": "SetReply", "key": f"_read_client_status_0_{slot}", "value": 30}])

    async def _status(self, slot: int, value: int) -> None:
        self.status[slot] = value
        for ws in list(self.clients):
            await ws.send_json([{"cmd": "SetReply", "key": f"_read_client_status_0_{slot}", "value": value}])

    async def _print(self, kind: str, slot: int, data: list[dict], **more) -> None:
        for ws in list(self.clients):
            if "NoText" not in self.tags.get(ws, []):
                await ws.send_json([{"cmd": "PrintJSON", "type": kind, "team": 0, "slot": slot, "data": data, **more}])

    async def _say(self, kind: str, slot: int, text: str, **more) -> None:
        await self._print(kind, slot, [{"text": text}], **more)

    async def chat(self, slot: int, text: str) -> None:
        """A player says something."""
        await self._say("Chat", slot, f"{self.slots[slot][0]}: {text}", message=text)

    def status_text(self, tag: str) -> str:
        """Answer to `!status [tag]`, as the real server words it."""
        lines = ["Player Status on team 0:"]
        for number, (name, _) in self.slots.items():
            clients = [self.tags[ws] for ws, slot in self.clients.items() if slot == number] + self.virtual[number]
            count, tagged = len(clients), len([tags for tags in clients if tag in tags])
            lines.append(
                f"{name} has {count} connection{'' if count == 1 else 's'}"
                + (f" {tagged} of which are tagged {tag}" if count and tag else "")
                + (" and has finished." if number in self.goal else ".") + f" ({len(self.received[number])}/50)")
        return "\n".join(lines)

    async def join(self, slot: int, tags: tuple[str, ...] = ("AP",), status: int | None = None) -> None:
        """A client connects to a slot: a game by default, a tracker with the Tracker tag."""
        name, game = self.slots[slot]
        self.virtual[slot].append(tuple(tags))
        if "Tracker" not in tags:
            self.present[slot] += 1
        if self.status[slot] == 0:
            await self._status(slot, 5)
        verb = "tracking" if "Tracker" in tags else "playing"
        await self._say("Join", slot, f"{name} (Team #1) {verb} {game} has joined. Client(0.6.5), {list(tags)}.", tags=list(tags))
        if status:
            await self._status(slot, status)

    async def leave(self, slot: int, tags: tuple[str, ...] = ("AP",)) -> None:
        name = self.slots[slot][0]
        self.virtual[slot].remove(tuple(tags))
        if "Tracker" not in tags:
            self.present[slot] -= 1
        if not self.present[slot] and slot not in self.clients.values():
            await self._status(slot, 0)
        verb = "stopped tracking" if "Tracker" in tags else "left"
        await self._say("Part", slot, f"{name} (Team #1) has {verb} the game. Client(0.6.5), {list(tags)}.")

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(compress=True)
        await ws.prepare(request)
        await ws.send_json([{
            "cmd": "RoomInfo", "version": {"major": 0, "minor": 6, "build": 5, "class": "Version"},
            "password": bool(self.password), "games": list(GAMES), "seed_name": self.seed, "time": time.time(),
            "datapackage_checksums": {game: data["checksum"] for game, data in PACKAGES.items()}}])
        try:
            async for msg in ws:
                if msg.type is not WSMsgType.TEXT:
                    break
                for packet in msg.json():
                    await self.packet(ws, packet)
        finally:
            self.clients.pop(ws, None)
        return ws

    async def packet(self, ws: web.WebSocketResponse, packet: dict) -> None:
        cmd = packet["cmd"]
        if cmd == "GetDataPackage":
            await ws.send_json([{"cmd": "DataPackage", "data": {"games": {g: PACKAGES[g] for g in packet["games"]}}}])
        elif cmd == "Connect":
            slot = next((n for n, (name, _) in self.slots.items() if name == packet["name"]), None)
            errors = ([] if slot else ["InvalidSlot"]) + (
                ["InvalidPassword"] if self.password and packet.get("password") != self.password else [])
            if errors:
                await ws.send_json([{"cmd": "ConnectionRefused", "errors": errors}])
                return
            self.clients[ws] = slot
            self.tags[ws] = list(packet.get("tags") or [])
            if self.status[slot] == 0:
                self.status[slot] = 5
            await ws.send_json([{
                "cmd": "Connected", "team": 0, "slot": slot,
                "players": [{"team": 0, "slot": n, "alias": name, "name": name} for n, (name, _) in self.slots.items()],
                "missing_locations": list(range(5000 + slot, 5040)), "checked_locations": list(range(4990, 5000 + slot)),
                "slot_info": {str(n): {"name": name, "game": game, "type": 1, "group_members": []}
                              for n, (name, game) in self.slots.items()},
                "hint_points": 0,
            }, {"cmd": "ReceivedItems", "index": 0, "items": list(self.received[slot])}])
        elif cmd == "Sync":
            await ws.send_json([{"cmd": "ReceivedItems", "index": 0, "items": list(self.received[self.clients[ws]])}])
        elif cmd == "Say":
            self.said.append(packet["text"])
            await self.chat(self.clients[ws], packet["text"])
            if packet["text"].startswith("!status"):
                await ws.send_json([{"cmd": "PrintJSON", "type": "CommandResult",
                                     "data": [{"text": self.status_text(packet["text"].partition(" ")[2])}]}])
        elif cmd == "Get":
            numbers = {key: int(key.rsplit("_", 1)[1]) for key in packet["keys"]}
            await ws.send_json([{"cmd": "Retrieved", "keys": {
                key: 30 if number in self.goal else self.status.get(number, 0) for key, number in numbers.items()}}])

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/", self.handle)
        return app


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=38281)
    parser.add_argument("--pace", type=float, default=10)
    parser.add_argument("--password", default="")
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    server = FakeServer(args.password)
    runner = web.AppRunner(server.app())
    await runner.setup()
    await web.TCPSite(runner, args.host, args.port).start()
    print(f"Fake Archipelago server on {args.host}:{args.port}, slots {[n for n, _ in server.slots.values()]}", flush=True)
    while True:
        await asyncio.sleep(args.pace)
        slot = server.random.choice(list(server.slots))
        await server.give(slot)
        print(f"item for {server.slots[slot][0]}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
