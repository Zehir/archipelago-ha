"""Archipelago multiworld: follow the items received by slots of a room."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .client import CannotConnect
from .const import DOMAIN
from .room import ArchipelagoConfigEntry, Room, async_forget_statistics

PLATFORMS = [Platform.BINARY_SENSOR, Platform.EVENT, Platform.SENSOR, Platform.SWITCH]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_MARK_READ = "mark_read"
ATTR_ITEM = "item"
ATTR_INDEX = "index"
MARK_READ_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
        vol.Optional(ATTR_ITEM): cv.string,
        vol.Optional(ATTR_INDEX): vol.All(cv.ensure_list, [vol.Coerce(int)]),
    }
)


def _printable(text: str) -> str:
    if not text.isprintable():
        raise vol.Invalid("the message must be on one line, without control characters")
    return text


SERVICE_SAY = "say"
ATTR_MESSAGE = "message"
SAY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
        # The server refuses what is not printable (line breaks) and what is longer than 2000 characters.
        vol.Required(ATTR_MESSAGE): vol.All(cv.string, vol.Strip, vol.Length(min=1, max=2000), _printable),
    }
)


@callback
def _room(hass: HomeAssistant, entity_id: str) -> tuple[Room, str] | None:
    """Room an entity of this integration belongs to, and the unique id of the entity."""
    if not (entity := er.async_get(hass).async_get(entity_id)) or entity.platform != DOMAIN:
        return None
    entry = hass.config_entries.async_get_entry(entity.config_entry_id or "")
    if not entry or entry.state is not ConfigEntryState.LOADED:
        return None
    return entry.runtime_data, entity.unique_id


@callback
def _slot(hass: HomeAssistant, entity_id: str) -> tuple[Room, str] | None:
    """Room and followed slot an entity of this integration belongs to."""
    if not (found := _room(hass, entity_id)):
        return None
    room, unique_id = found
    return (room, name) if (name := room.slot_of(unique_id)) else None


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/inventory", vol.Required(ATTR_ENTITY_ID): cv.entity_id}
)
@callback
def _ws_inventory(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Every item received by the slot of an entity, newest first."""
    if not (found := _slot(hass, msg[ATTR_ENTITY_ID])):
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "Not an entity of a followed slot")
        return
    room, name = found
    connection.send_result(msg["id"], {"slot": name, "items": room.inventory(name)})


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/log", vol.Required(ATTR_ENTITY_ID): cv.entity_id}
)
@callback
def _ws_log(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Last messages of the room of an entity, oldest first."""
    if not (found := _room(hass, msg[ATTR_ENTITY_ID])):
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "Not an entity of a loaded room")
        return
    connection.send_result(msg["id"], {"lines": list(found[0].log)})


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register what does not depend on a room: the action and the inventory command."""

    @callback
    def mark_read(call: ServiceCall) -> None:
        for entity_id in call.data[ATTR_ENTITY_ID]:
            if not (found := _slot(hass, entity_id)):
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="not_a_slot",
                    translation_placeholders={"entity_id": entity_id},
                )
            room, name = found
            room.async_mark_read(name, call.data.get(ATTR_ITEM), call.data.get(ATTR_INDEX))

    async def say(call: ServiceCall) -> None:
        rooms: dict[str, Room] = {}
        for entity_id in call.data[ATTR_ENTITY_ID]:
            if not (found := _room(hass, entity_id)):
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="not_a_room",
                    translation_placeholders={"entity_id": entity_id},
                )
            rooms[found[0].entry.entry_id] = found[0]
        for room in rooms.values():
            try:
                await room.async_say(call.data[ATTR_MESSAGE])
            except CannotConnect as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="not_connected",
                    translation_placeholders={"room": room.entry.title},
                ) from err

    hass.services.async_register(DOMAIN, SERVICE_MARK_READ, mark_read, schema=MARK_READ_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SAY, say, schema=SAY_SCHEMA)
    websocket_api.async_register_command(hass, _ws_inventory)
    websocket_api.async_register_command(hass, _ws_log)
    return True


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
    # The registry forgets the entities right after this.
    async_forget_statistics(
        hass,
        [
            entity.entity_id
            for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            if entity.domain == "sensor"
        ],
    )
