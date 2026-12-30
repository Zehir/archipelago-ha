"""Sensors: items received and locations checked by each followed slot."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import SlotEntity
from .room import ArchipelagoConfigEntry


async def async_setup_entry(
    hass: HomeAssistant, entry: ArchipelagoConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    room = entry.runtime_data

    @callback
    def add(name: str) -> None:
        async_add_entities([ItemsSensor(room, name, "items"), LocationsSensor(room, name, "locations")])

    for name in room.followed:
        add(name)
    entry.async_on_unload(async_dispatcher_connect(hass, room.signal_follow, add))


class ItemsSensor(SlotEntity, SensorEntity):
    """Number of items received; the latest ones are in the attributes."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _unrecorded_attributes = frozenset({"items"})

    @property
    def native_value(self) -> int | None:
        return len(self._client.items) if self._client else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if not (client := self._client):
            return None
        return {
            "slot": self._name,
            "game": client.game,
            "status": client.state,
            "error": client.error,
            "checked": len(client.checked),
            "total": client.total,
            "goal": client.goal,
            "unread": self._room.unread(self._name),
            "items": self._room.latest(self._name),
        }


class LocationsSensor(SlotEntity, SensorEntity):
    """Number of locations checked by the slot."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int | None:
        return len(self._client.checked) if self._client else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return {"total": self._client.total} if self._client else None
