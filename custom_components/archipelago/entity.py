"""Base entities for the Archipelago integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .client import SlotClient
from .const import DOMAIN
from .room import Room


class RoomEntity(Entity):
    """Entity of the room (server) device."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, room: Room, key: str) -> None:
        self._room = room
        self._attr_translation_key = key
        self._attr_unique_id = f"{room.entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, room.entry.entry_id)},
            name=room.entry.title,
            manufacturer="Archipelago",
            model="Multiworld room",
            entry_type=DeviceEntryType.SERVICE,
        )


class SlotEntity(Entity):
    """Entity of a followed slot; keeps its last values while the server is away."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, room: Room, name: str, key: str) -> None:
        self._room = room
        self._name = name
        self._attr_translation_key = key
        self._attr_unique_id = f"{room.entry.entry_id}_slot_{name}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={room.slot_device(name)},
            name=name,
            manufacturer="Archipelago",
            model=room.slots.get(name),
            via_device=(DOMAIN, room.entry.entry_id),
        )

    @property
    def _client(self) -> SlotClient | None:
        return self._room.clients.get(self._name)

    @property
    def available(self) -> bool:
        return self._client is not None and self._client.synced

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._room.signal_slot(self._name), self.async_write_ha_state)
        )
