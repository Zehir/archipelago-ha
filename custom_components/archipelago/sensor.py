"""Sensors: items received and locations checked by each followed slot."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import RoomEntity, SlotEntity
from .room import ArchipelagoConfigEntry, Room


async def async_setup_entry(
    hass: HomeAssistant, entry: ArchipelagoConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    room = entry.runtime_data

    @callback
    def add(name: str) -> None:
        async_add_entities([ItemsSensor(room, name, "items"), LocationsSensor(room, name, "locations")])

    async_add_entities([PlayersOnlineSensor(room)])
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


class PlayersOnlineSensor(RoomEntity, SensorEntity):
    """Number of players of the room who are playing right now; their names are in the attributes."""

    def __init__(self, room: Room) -> None:
        super().__init__(room, "players_online")

    def _players(self) -> list[str] | None:
        states = {name: self._room.online(name) for name in self._room.slots}
        return None if None in states.values() else sorted(name for name, online in states.items() if online)

    @property
    def available(self) -> bool:
        return self._players() is not None

    @property
    def native_value(self) -> int | None:
        return None if (players := self._players()) is None else len(players)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return None if (players := self._players()) is None else {"players": players}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._room.signal_online, self.async_write_ha_state)
        )
