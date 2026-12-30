"""Binary sensors: server reachable, slot connected, goal completed."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import STATE_CONNECTED
from .entity import RoomEntity, SlotEntity
from .room import ArchipelagoConfigEntry, Room


async def async_setup_entry(
    hass: HomeAssistant, entry: ArchipelagoConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    room = entry.runtime_data

    @callback
    def add(name: str) -> None:
        async_add_entities(
            [
                GoalBinarySensor(room, name, "goal"),
                OnlineBinarySensor(room, name, "online"),
                ConnectedBinarySensor(room, name, "connected"),
            ]
        )

    async_add_entities([ServerBinarySensor(room)])
    for name in room.followed:
        add(name)
    entry.async_on_unload(async_dispatcher_connect(hass, room.signal_follow, add))


class ServerBinarySensor(RoomEntity, BinarySensorEntity):
    """On while the room answers (through the slot given at setup)."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, room: Room) -> None:
        super().__init__(room, "server")

    @property
    def is_on(self) -> bool:
        client = self._room.clients.get(self._room.access_slot)
        return client is not None and client.state == STATE_CONNECTED

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        client = self._room.clients.get(self._room.access_slot)
        return {
            "slot": self._room.access_slot,
            "status": client.state if client else None,
            "error": client.error if client else None,
        }

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self._room.signal_slot(self._room.access_slot), self.async_write_ha_state
            )
        )


class GoalBinarySensor(SlotEntity, BinarySensorEntity):
    """On once the slot has completed its goal."""

    @property
    def is_on(self) -> bool | None:
        return self._client.goal if self._client else None


class OnlineBinarySensor(SlotEntity, BinarySensorEntity):
    """On while someone plays the slot (its game is connected to the room)."""

    @property
    def available(self) -> bool:
        return self._room.online(self._name) is not None

    @property
    def is_on(self) -> bool | None:
        return self._room.online(self._name)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"last_seen": self._room.last_seen(self._name)}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._room.signal_online, self.async_write_ha_state)
        )


class ConnectedBinarySensor(SlotEntity, BinarySensorEntity):
    """On while the tracker connection of the slot is up."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return self._client is not None

    @property
    def is_on(self) -> bool | None:
        return self._client.state == STATE_CONNECTED if self._client else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return {"status": self._client.state, "error": self._client.error} if self._client else None
