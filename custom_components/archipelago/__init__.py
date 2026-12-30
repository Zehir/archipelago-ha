"""Archipelago multiworld: follow the items received by slots of a room."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .room import ArchipelagoConfigEntry, Room

PLATFORMS = [Platform.BINARY_SENSOR, Platform.EVENT, Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: ArchipelagoConfigEntry) -> bool:
    """Set up a room. The server may be off: the connections retry on their own."""
    room = Room(hass, entry)
    await room.async_load()
    entry.runtime_data = room
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    room.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ArchipelagoConfigEntry) -> bool:
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ArchipelagoConfigEntry) -> None:
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()
