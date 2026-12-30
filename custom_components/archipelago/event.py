"""Event entities: an item received by a followed slot, a message of the room."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import ITEM_CLASSES, MESSAGE_OTHER, MESSAGE_TYPES
from .entity import RoomEntity, SlotEntity
from .room import ArchipelagoConfigEntry, Room


async def async_setup_entry(
    hass: HomeAssistant, entry: ArchipelagoConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    room = entry.runtime_data

    @callback
    def add(name: str) -> None:
        async_add_entities([ItemEvent(room, name, "item_received")])

    async_add_entities([MessageEvent(room)])
    for name in room.followed:
        add(name)
    entry.async_on_unload(async_dispatcher_connect(hass, room.signal_follow, add))


class ItemEvent(SlotEntity, EventEntity):
    """The event type is the class of the item; its details are in the attributes."""

    _attr_event_types = ITEM_CLASSES

    @property
    def available(self) -> bool:
        return True

    @callback
    def _received(self, item: dict[str, Any]) -> None:
        self._trigger_event(item["class"], {key: item[key] for key in ("item", "from", "location", "origin")})
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._room.signal_item(self._name), self._received)
        )


class MessageEvent(RoomEntity, EventEntity):
    """A message of the room, as in the text client: chat, items sent, who joins and leaves.

    The event type tells what kind of message; its text is in the attributes. The
    `archipelago/log` WebSocket command gives the last messages.
    """

    _attr_event_types = sorted({*MESSAGE_TYPES.values(), MESSAGE_OTHER})

    def __init__(self, room: Room) -> None:
        super().__init__(room, "message")

    @callback
    def _received(self, line: dict[str, Any]) -> None:
        self._trigger_event(line["type"], {"text": line["text"]})
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, self._room.signal_log, self._received))
