"""End-to-end tests against the fake server."""

import asyncio

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.archipelago.const import DOMAIN


async def _wait(hass: HomeAssistant, check, timeout: float = 10) -> None:
    """Wait for something that depends on the network."""
    async with asyncio.timeout(timeout):
        while not check():
            await asyncio.sleep(0.05)
            await hass.async_block_till_done()


async def _add(hass: HomeAssistant, server, slot="Zorim", password="secret"):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"address": server.address, "password": password, "slot": slot})


def _entity(hass: HomeAssistant, unique_id: str) -> str | None:
    registry = er.async_get(hass)
    return next((e.entity_id for e in registry.entities.values() if e.unique_id.endswith(unique_id)), None)


async def test_flow_errors(hass: HomeAssistant, server) -> None:
    result = await _add(hass, server, slot="Nobody")
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"slot": "invalid_slot"}
    result = await _add(hass, server, password="wrong")
    assert result["errors"] == {"password": "invalid_password"}
    server.address = "127.0.0.1:1"
    result = await _add(hass, server)
    assert result["errors"] == {"base": "cannot_connect"}


async def test_follow_slots(hass: HomeAssistant, server) -> None:
    result = await _add(hass, server)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.options == {"slots": ["Zorim"]}

    # The slot given at setup is followed; the others come as switches.
    await _wait(hass, lambda: _entity(hass, "_follow_Miyu"))
    assert hass.states.get(_entity(hass, "_follow_Zorim")).state == "on"
    assert hass.states.get(_entity(hass, "_follow_Miyu")).state == "off"
    assert hass.states.get(_entity(hass, "_server")).state == "on"

    items = _entity(hass, "_slot_Zorim_items")
    await _wait(hass, lambda: hass.states.get(items).state == "4")
    state = hass.states.get(items)
    assert state.attributes["game"] == "A Link to the Past"
    assert state.attributes["checked"] == 11 and state.attributes["total"] == 50
    first = state.attributes["items"][-1]
    assert first["origin"] == "start" and first["time"] is None and not first["item"].startswith("Item ")

    # A new item is dated and fires the event entity.
    event = _entity(hass, "_slot_Zorim_item_received")
    assert hass.states.get(event).state == "unknown"
    await server.give(1, {"item": 1004, "location": 5001, "player": 2, "flags": 1})
    await _wait(hass, lambda: hass.states.get(items).state == "5")
    newest = hass.states.get(items).attributes["items"][0]
    assert newest["item"] == "Master Sword" and newest["from"] == "Zorim2" and newest["location"] == "Sly 1"
    assert newest["class"] == "progression" and newest["time"]
    fired = hass.states.get(event)
    assert fired.state != "unknown" and fired.attributes["event_type"] == "progression"
    assert fired.attributes["item"] == "Master Sword"
    assert hass.states.get(_entity(hass, "_slot_Zorim_locations")).state == "12"

    goal = _entity(hass, "_slot_Zorim_goal")
    assert hass.states.get(goal).state == "off"
    await server.complete(1)
    await _wait(hass, lambda: hass.states.get(goal).state == "on")

    # Following another slot creates its device; unfollowing removes it.
    await hass.services.async_call("switch", "turn_on", {"entity_id": _entity(hass, "_follow_Miyu")}, blocking=True)
    await _wait(hass, lambda: (e := _entity(hass, "_slot_Miyu_items")) and hass.states.get(e) and hass.states.get(e).state == "10")
    assert entry.options == {"slots": ["Zorim", "Miyu"]}
    devices = dr.async_get(hass)
    assert len(dr.async_entries_for_config_entry(devices, entry.entry_id)) == 3
    await hass.services.async_call("switch", "turn_off", {"entity_id": _entity(hass, "_follow_Miyu")}, blocking=True)
    await hass.async_block_till_done()
    assert _entity(hass, "_slot_Miyu_items") is None
    assert len(dr.async_entries_for_config_entry(devices, entry.entry_id)) == 2

    # The slot used to enter the room can be unfollowed too: the server stays reachable.
    await hass.services.async_call("switch", "turn_off", {"entity_id": _entity(hass, "_follow_Zorim")}, blocking=True)
    await hass.async_block_till_done()
    assert _entity(hass, "_slot_Zorim_items") is None
    assert hass.states.get(_entity(hass, "_server")).state == "on"

    # Reload: settings, slot list and item times come back.
    await hass.services.async_call("switch", "turn_on", {"entity_id": _entity(hass, "_follow_Zorim")}, blocking=True)
    await hass.config_entries.async_reload(entry.entry_id)
    await _wait(hass, lambda: hass.states.get(items) and hass.states.get(items).state == "5")
    assert hass.states.get(items).attributes["items"][0]["time"] == newest["time"]
    assert hass.states.get(_entity(hass, "_follow_Miyu")).state == "off"

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_server_off(hass: HomeAssistant, server) -> None:
    """Setup succeeds without the server; the known slots stay listed."""
    result = await _add(hass, server)
    entry = result["result"]
    await _wait(hass, lambda: _entity(hass, "_follow_Miyu"))
    await hass.config_entries.async_unload(entry.entry_id)
    entry.runtime_data = None
    hass.config_entries.async_update_entry(entry, data={**entry.data, "address": "127.0.0.1:1"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(_entity(hass, "_follow_Miyu")).state == "off"
    await _wait(hass, lambda: hass.states.get(_entity(hass, "_server")).attributes["status"] == "unreachable")
    assert hass.states.get(_entity(hass, "_server")).state == "off"
    assert hass.states.get(_entity(hass, "_slot_Zorim_items")).state == "unavailable"
    assert await hass.config_entries.async_unload(entry.entry_id)
