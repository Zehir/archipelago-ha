"""One Archipelago room (a config entry): its connections, slots and item times."""

from __future__ import annotations

import asyncio
from collections import deque
import logging
from typing import Any
import uuid

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .client import CannotConnect, DataPackages, SlotClient
from .const import (
    STATE_CONNECTED,
    CONF_ADDRESS,
    CONF_CLASSES,
    CONF_DEVICES,
    CONF_PASSWORD,
    CONF_SLOT,
    CONF_SLOTS,
    DOMAIN,
    MAX_EVENTS,
    MAX_ITEMS,
    MAX_LOG,
    MAX_NOTIFICATIONS,
    MAX_TIMES,
    SUBENTRY_NOTIFICATION,
)

_LOGGER = logging.getLogger(__name__)

type ArchipelagoConfigEntry = ConfigEntry[Room]


@callback
def async_forget_statistics(hass: HomeAssistant, entity_ids: list[str]) -> None:
    """Drop the long-term statistics of removed sensors: nothing would ever clean them."""
    if entity_ids and "recorder" in hass.config.components:
        from homeassistant.components.recorder import get_instance  # noqa: PLC0415

        get_instance(hass).async_clear_statistics(entity_ids)


class Room:
    """Follows the slots chosen by the user in one multiworld room."""

    def __init__(self, hass: HomeAssistant, entry: ArchipelagoConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.clients: dict[str, SlotClient] = {}
        self.slots: dict[str, str] = {}  # every player slot of the room: name -> game
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._names: DataPackages = hass.data.setdefault(DOMAIN, DataPackages())
        self._seed = ""
        # The server gives no time for items: slot -> {"seen": count, "times": {index: when it arrived},
        # "unread": [indexes of the items not marked as read yet]}
        self._memory: dict[str, dict[str, Any]] = {}
        self._uid = ""
        self._seen: dict[str, str] = {}  # player -> last time their game was seen connected
        self._was: dict[str, bool] = {}  # player -> online at the last look
        self.signal_room = f"{DOMAIN}_{entry.entry_id}_room"  # slot list or followed slots changed
        self.signal_follow = f"{DOMAIN}_{entry.entry_id}_follow"  # a slot is now followed (argument: its name)
        self.signal_online = f"{DOMAIN}_{entry.entry_id}_online"  # who is online may have changed
        self.signal_log = f"{DOMAIN}_{entry.entry_id}_log"  # a message of the room (argument: the message)
        self.log: deque[dict[str, Any]] = deque(maxlen=MAX_LOG)  # what the text client would show, oldest first

    def signal_slot(self, name: str) -> str:
        """Signal sent when the data of a slot changes."""
        return f"{DOMAIN}_{self.entry.entry_id}_slot_{name}"

    def signal_item(self, name: str) -> str:
        """Signal sent for each item a slot receives (argument: the item)."""
        return f"{DOMAIN}_{self.entry.entry_id}_item_{name}"

    def slot_device(self, name: str) -> tuple[str, str]:
        return (DOMAIN, f"{self.entry.entry_id}_slot_{name}")

    @property
    def access_slot(self) -> str:
        """Slot whose connection lists the room; kept open even when not followed."""
        return self.entry.data[CONF_SLOT]

    @property
    def followed(self) -> list[str]:
        return list(self.entry.options.get(CONF_SLOTS, []))

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.slots = data.get("slots", {})
        self._seed = data.get("seed", "")
        self._memory = data.get("memory", {})
        self._seen = data.get("seen", {})
        self._uid = data.get("uid") or str(uuid.uuid4())

    @callback
    def async_start(self) -> None:
        devices = dr.async_get(self.hass)
        kept = {self.slot_device(name) for name in self.followed} | {(DOMAIN, self.entry.entry_id)}
        for device in dr.async_entries_for_config_entry(devices, self.entry.entry_id):
            if not device.identifiers & kept:
                devices.async_remove_device(device.id)
        for name in {self.access_slot, *self.followed}:
            self._start(name)

    async def async_stop(self) -> None:
        tasks = list(self._tasks.values())
        self._tasks.clear()
        self.clients.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        now = dt_util.utcnow().isoformat(timespec="seconds")
        self._seen.update(dict.fromkeys((name for name, online in self._was.items() if online), now))
        await self._store.async_save(self._data())

    def _start(self, name: str) -> None:
        if name in self.clients:
            return
        client = self.clients[name] = SlotClient(
            async_get_clientsession(self.hass),
            self._names,
            self.entry.data[CONF_ADDRESS],
            self.entry.data.get(CONF_PASSWORD, ""),
            name,
            self._uid,
            self._on_change,
            self._on_room,
            self._on_items,
            listen=name == self.access_slot,
            tracked=lambda: set(self.clients),
            on_message=self._on_message,
        )
        self._tasks[name] = self.entry.async_create_background_task(
            self.hass, client.async_run(), f"{DOMAIN} {name}"
        )

    @callback
    def async_set_followed(self, name: str, follow: bool) -> None:
        """Start or stop following a slot; its device comes and goes with it."""
        slots = [slot for slot in self.followed if slot != name] + ([name] if follow else [])
        self.hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, CONF_SLOTS: slots}
        )
        if follow:
            self._start(name)
            async_dispatcher_send(self.hass, self.signal_follow, name)
        else:
            if name != self.access_slot and (task := self._tasks.pop(name, None)):
                task.cancel()
                self.clients.pop(name, None)
            devices = dr.async_get(self.hass)
            if device := devices.async_get_device(identifiers={self.slot_device(name)}):
                sensors = [
                    entity.entity_id
                    for entity in er.async_entries_for_device(er.async_get(self.hass), device.id, True)
                    if entity.domain == "sensor"
                ]
                devices.async_remove_device(device.id)
                async_forget_statistics(self.hass, sensors)
        async_dispatcher_send(self.hass, self.signal_room)

    async def async_say(self, text: str) -> None:
        """Say something in the room, under the name of the access slot. Raises CannotConnect."""
        if not (client := self.clients.get(self.access_slot)):
            raise CannotConnect("not connected")
        await client.async_say(text)

    def last_seen(self, name: str) -> str | None:
        """Last time the game of this player was seen connected: when it joined, then when it left."""
        return self._seen.get(name)

    @callback
    def _watch(self) -> None:
        """Note the time when a player comes or goes (or when the server goes, with players on it)."""
        now = dt_util.utcnow().isoformat(timespec="seconds")
        changed = False
        for name in self.slots:
            online = bool(self.online(name))
            if online != self._was.get(name, False):
                self._seen[name], changed = now, True
            self._was[name] = online
        if changed:
            self._store.async_delay_save(self._data, 5)

    def online(self, name: str) -> bool | None:
        """Whether someone plays this slot right now; None while the server is away."""
        client = self.clients.get(self.access_slot)
        if not client or client.state != STATE_CONNECTED or name not in client.numbers:
            return None
        return client.online.get(client.numbers[name], False)

    def inventory(self, name: str, limit: int | None = None) -> list[dict[str, Any]]:
        """Items of a slot, newest first: all of them, or the latest `limit`."""
        if not (client := self.clients.get(name)):
            return []
        memory = self._memory.get(name, {})
        times, unread = memory.get("times", {}), set(memory.get("unread", []))
        last = len(client.items) - 1
        first = -1 if limit is None else max(-1, last - limit)
        return [
            {"index": i, **client.describe(i, times.get(str(i))), "read": i not in unread}
            for i in range(last, first, -1)
        ]

    def latest(self, name: str) -> list[dict[str, Any]]:
        """Latest items of a slot, newest first."""
        return self.inventory(name, MAX_ITEMS)

    def unread(self, name: str) -> int:
        """Number of items of a slot not marked as read."""
        return len(self._memory.get(name, {}).get("unread", []))

    @callback
    def async_mark_read(self, name: str, item: str | None = None, indexes: list[int] | None = None) -> None:
        """Mark items of a slot as read: those named `item`, those at `indexes`, or all."""
        unread: list[int] = self._memory.get(name, {}).get("unread", [])
        if item is None and indexes is None:
            keep: list[int] = []
        else:
            gone = set(indexes or [])
            if item is not None and (client := self.clients.get(name)):
                gone |= {i for i in unread if i < len(client.items) and client.describe(i)["item"] == item}
            keep = [i for i in unread if i not in gone]
        if len(keep) == len(unread):
            return
        self._memory[name]["unread"] = keep
        self._store.async_delay_save(self._data, 5)
        async_dispatcher_send(self.hass, self.signal_slot(name))

    def slot_of(self, unique_id: str) -> str | None:
        """Followed slot an entity belongs to, from its unique id."""
        prefix = f"{self.entry.entry_id}_slot_"
        return next((name for name in self.followed if unique_id.startswith(f"{prefix}{name}_")), None)

    def _data(self) -> dict[str, Any]:
        return {"slots": self.slots, "seed": self._seed, "memory": self._memory, "uid": self._uid, "seen": self._seen}

    @callback
    def _on_change(self, client: SlotClient) -> None:
        async_dispatcher_send(self.hass, self.signal_slot(client.name))
        if client.name == self.access_slot:
            self._watch()
            async_dispatcher_send(self.hass, self.signal_online)

    @callback
    def _on_message(self, client: SlotClient, line: dict[str, Any]) -> None:
        line = {"time": dt_util.utcnow().isoformat(timespec="seconds"), **line}
        self.log.append(line)
        async_dispatcher_send(self.hass, self.signal_log, line)

    @callback
    def _on_room(self, client: SlotClient) -> None:
        """A slot is connected: it tells which game is running and who plays."""
        new_seed = client.seed != self._seed
        if new_seed:
            self._seed, self._memory, self._seen, self._was = client.seed, {}, {}, {}
            self.log.clear()
        if not new_seed and client.room_slots == self.slots:
            return
        self.slots = dict(client.room_slots)
        for name in [slot for slot in self.followed if slot not in self.slots]:
            self.async_set_followed(name, False)
        entities = er.async_get(self.hass)
        prefix = f"{self.entry.entry_id}_follow_"
        for entity in er.async_entries_for_config_entry(entities, self.entry.entry_id):
            if entity.unique_id.startswith(prefix) and entity.unique_id.removeprefix(prefix) not in self.slots:
                entities.async_remove(entity.entity_id)
        self._store.async_delay_save(self._data, 5)
        async_dispatcher_send(self.hass, self.signal_room)

    @callback
    def _on_items(self, client: SlotClient) -> None:
        """Note when the new items arrived and announce them."""
        memory = self._memory.setdefault(client.name, {"seen": None, "times": {}})
        memory.setdefault("unread", [])
        count, seen = len(client.items), memory["seen"]
        now = dt_util.utcnow().isoformat(timespec="seconds")
        new: list[int] = []
        if seen is None or count < seen:  # first look at this game: nothing to date
            memory["times"], memory["unread"] = {}, []
        else:
            new = list(range(seen, count))
            memory["unread"] += new
            for index in new:
                memory["times"][str(index)] = now
            for index in sorted(memory["times"], key=int)[:-MAX_TIMES]:
                del memory["times"][index]
        if seen != count:
            memory["seen"] = count
            self._store.async_delay_save(self._data, 5)
        for index in new[-MAX_EVENTS:]:
            async_dispatcher_send(self.hass, self.signal_item(client.name), client.describe(index, now))
        if new and client.name in self.followed:
            self._notify(client.name, [client.describe(index) for index in new])

    @callback
    def _notify(self, name: str, items: list[dict[str, Any]]) -> None:
        """Send the new items of a slot to the devices of the notification rules that want them."""
        entities = er.async_get(self.hass)
        for rule in self.entry.subentries.values():
            if rule.subentry_type != SUBENTRY_NOTIFICATION or name not in rule.data.get(CONF_SLOTS, []):
                continue
            wanted = [item for item in items if item["class"] in rule.data.get(CONF_CLASSES, [])]
            targets = [
                entity.entity_id
                for device in rule.data.get(CONF_DEVICES, [])
                for entity in er.async_entries_for_device(entities, device)
                if entity.domain == "notify"
            ]
            if not wanted or not targets:
                continue
            if len(wanted) > MAX_NOTIFICATIONS:  # a burst, or what arrived while Home Assistant was off
                messages = [(f"{name} · {len(wanted)}", ", ".join(item["item"] for item in wanted)[:400])]
            else:
                messages = [
                    (name, "\n".join(filter(None, [item["item"], " · ".join(filter(None, [item["from"], item["location"]]))])))
                    for item in wanted
                ]
            self.entry.async_create_background_task(
                self.hass, self._async_send(targets, messages), f"{DOMAIN} notify {name}"
            )

    async def _async_send(self, targets: list[str], messages: list[tuple[str, str]]) -> None:
        for title, message in messages:
            try:
                await self.hass.services.async_call(
                    "notify", "send_message", {"entity_id": targets, "title": title, "message": message}, blocking=True
                )
            except HomeAssistantError as err:
                _LOGGER.warning("Notification to %s failed: %s", ", ".join(targets), err)
