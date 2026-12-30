"""Switches: one per slot of the room, to choose which ones are followed."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import RoomEntity
from .room import ArchipelagoConfigEntry, Room


async def async_setup_entry(
    hass: HomeAssistant, entry: ArchipelagoConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    room = entry.runtime_data
    known: set[str] = set()

    @callback
    def refresh() -> None:
        """Add the slots just learnt from the server (the room removes the gone ones)."""
        known.intersection_update(room.slots)
        new = [name for name in room.slots if name not in known]
        known.update(new)
        async_add_entities([FollowSwitch(room, name) for name in new])

    refresh()
    entry.async_on_unload(async_dispatcher_connect(hass, room.signal_room, refresh))


class FollowSwitch(RoomEntity, SwitchEntity):
    """Follow a slot: on creates its device and sensors."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, room: Room, name: str) -> None:
        super().__init__(room, "follow")
        self._name = name
        self._attr_unique_id = f"{room.entry.entry_id}_follow_{name}"
        self._attr_translation_placeholders = {"slot": name}

    @property
    def is_on(self) -> bool:
        return self._name in self._room.followed

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "slot": self._name,
            "game": self._room.slots.get(self._name),
            "online": self._room.online(self._name),
            "last_seen": self._room.last_seen(self._name),
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._room.async_set_followed(self._name, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._room.async_set_followed(self._name, False)

    async def async_added_to_hass(self) -> None:
        for signal in (self._room.signal_room, self._room.signal_online):
            self.async_on_remove(async_dispatcher_connect(self.hass, signal, self.async_write_ha_state))
