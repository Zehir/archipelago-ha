"""End-to-end tests against the fake server."""

import asyncio
from unittest.mock import patch

from aiohttp import web
import pytest
import voluptuous as vol

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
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


async def test_follow_slots(hass: HomeAssistant, server, hass_ws_client) -> None:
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
    assert state.attributes["unread"] == 0  # what was there before following is not news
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

    # New items are unread until marked; the whole inventory comes by WebSocket.
    assert hass.states.get(items).attributes["unread"] == 1 and newest["read"] is False and newest["index"] == 4
    await server.give(1, {"item": 1004, "location": 5002, "player": 3, "flags": 1})
    await server.give(1, {"item": 1001, "location": 5003, "player": 3, "flags": 0})
    await _wait(hass, lambda: hass.states.get(items).attributes["unread"] == 3)
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id({"type": "archipelago/inventory", "entity_id": items})
    reply = await ws.receive_json()
    assert reply["success"] and reply["result"]["slot"] == "Zorim"
    assert [i["index"] for i in reply["result"]["items"]] == [6, 5, 4, 3, 2, 1, 0]
    assert [i["read"] for i in reply["result"]["items"]] == [False, False, False, True, True, True, True]
    await ws.send_json_auto_id({"type": "archipelago/inventory", "entity_id": _entity(hass, "_server")})
    assert not (await ws.receive_json())["success"]
    await hass.services.async_call(DOMAIN, "mark_read", {"entity_id": items, "item": "Master Sword"}, blocking=True)
    assert hass.states.get(items).attributes["unread"] == 1
    assert [i["read"] for i in hass.states.get(items).attributes["items"][:3]] == [False, True, True]
    await hass.services.async_call(DOMAIN, "mark_read", {"entity_id": items, "index": [6]}, blocking=True)
    assert hass.states.get(items).attributes["unread"] == 0
    await server.give(1, {"item": 1001, "location": 5004, "player": 3, "flags": 0})
    await _wait(hass, lambda: hass.states.get(items).attributes["unread"] == 1)
    await hass.services.async_call(DOMAIN, "mark_read", {"entity_id": items}, blocking=True)
    assert hass.states.get(items).attributes["unread"] == 0
    await server.give(1, {"item": 1001, "location": 5005, "player": 3, "flags": 0})
    await _wait(hass, lambda: hass.states.get(items).attributes["unread"] == 1)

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
    await _wait(hass, lambda: hass.states.get(items) and hass.states.get(items).state == "9")
    assert hass.states.get(items).attributes["items"][4]["time"] == newest["time"]
    assert hass.states.get(items).attributes["unread"] == 1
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


async def test_new_address(hass: HomeAssistant, server, unused_tcp_port_factory) -> None:
    """Reconfigure with another address of the same game: entities and what is read are kept."""
    entry = (await _add(hass, server))["result"]
    items = _entity(hass, "_slot_Zorim_items")
    await _wait(hass, lambda: hass.states.get(items).state == "4")
    await server.give(1, {"item": 1004, "location": 5001, "player": 2, "flags": 1})
    await _wait(hass, lambda: hass.states.get(items).attributes["unread"] == 1)

    port = unused_tcp_port_factory()
    runner = web.AppRunner(server.app())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    try:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"address": f"127.0.0.1:{port}", "password": "secret", "slot": "Zorim"})
        assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        assert entry.data["address"] == entry.unique_id == entry.title == f"127.0.0.1:{port}"
        assert _entity(hass, "_slot_Zorim_items") == items
        await _wait(hass, lambda: hass.states.get(items).state == "5")
        assert hass.states.get(items).attributes["unread"] == 1
        assert await hass.config_entries.async_unload(entry.entry_id)
    finally:
        for ws in list(server.clients):
            await ws.close()
        await runner.cleanup()


async def test_statistics_forgotten(hass: HomeAssistant, server) -> None:
    """Sensors that go away take their long-term statistics with them."""
    entry = (await _add(hass, server))["result"]
    await _wait(hass, lambda: _entity(hass, "_slot_Zorim_items") and _entity(hass, "_follow_Zorim"))
    sensors = {_entity(hass, "_slot_Zorim_items"), _entity(hass, "_slot_Zorim_locations")}
    room_sensors = {_entity(hass, "_players_online")}

    with patch("custom_components.archipelago.room.async_forget_statistics") as forget:
        await hass.services.async_call("switch", "turn_off", {"entity_id": _entity(hass, "_follow_Zorim")}, blocking=True)
        await hass.async_block_till_done()
    assert set(forget.call_args.args[1]) == sensors

    await hass.services.async_call("switch", "turn_on", {"entity_id": _entity(hass, "_follow_Zorim")}, blocking=True)
    await _wait(hass, lambda: _entity(hass, "_slot_Zorim_items"))
    with patch("custom_components.archipelago.async_forget_statistics") as forget:
        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
    assert set(forget.call_args.args[1]) == sensors | room_sensors


async def test_notifications(hass: HomeAssistant, server) -> None:
    """A notification rule sends the wanted items of its slots to its devices."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

    phone_entry = MockConfigEntry(domain="phone")
    phone_entry.add_to_hass(hass)
    phone = dr.async_get(hass).async_get_or_create(config_entry_id=phone_entry.entry_id, identifiers={("phone", "1")})
    target = er.async_get(hass).async_get_or_create(
        "notify", "phone", "1", config_entry=phone_entry, device_id=phone.id).entity_id
    sent = async_mock_service(hass, "notify", "send_message")

    entry = (await _add(hass, server))["result"]
    items = None
    await _wait(hass, lambda: _entity(hass, "_slot_Zorim_items") and _entity(hass, "_follow_Miyu"))
    items = _entity(hass, "_slot_Zorim_items")
    await _wait(hass, lambda: hass.states.get(items).state == "4")

    result = await hass.config_entries.subentries.async_init((entry.entry_id, "notification"), context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"devices": [phone.id], "slots": ["Zorim"], "classes": []})
    assert result["errors"] == {"classes": "required"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"devices": [phone.id], "slots": ["Zorim"], "classes": ["progression"]})
    assert result["type"] is FlowResultType.CREATE_ENTRY and result["title"] == "Zorim"

    await server.give(1, {"item": 1001, "location": 5003, "player": 3, "flags": 0})  # filler: not wanted
    await server.give(1, {"item": 1004, "location": 5001, "player": 2, "flags": 1})
    await _wait(hass, lambda: hass.states.get(items).state == "6" and sent)
    assert len(sent) == 1
    assert sent[0].data == {"entity_id": [target], "title": "Zorim", "message": "Master Sword\nZorim2 · Sly 1"}

    # Many at once: a single notification.
    item = {"item": "Bow", "class": "progression", "from": "Miyu", "location": "Sly 1"}
    entry.runtime_data._notify("Zorim", [item] * 5 + [{**item, "class": "filler"}])
    await _wait(hass, lambda: len(sent) > 1)
    assert sent[1].data == {"entity_id": [target], "title": "Zorim · 5", "message": "Bow, Bow, Bow, Bow, Bow"}
    entry.runtime_data._notify("Miyu", [item])  # not a slot of the rule
    await hass.async_block_till_done()
    assert len(sent) == 2
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_online(hass: HomeAssistant, server) -> None:
    """Who plays right now: from the answer to `!status` at connection, then from the joins and parts."""
    server.virtual[3], server.present[3], server.status[3] = [("AP",)], 1, 5  # Miyu was already playing
    server.virtual[2] = [("TextOnly",)]  # a text client alone is nobody playing
    await _add(hass, server)
    await _wait(hass, lambda: _entity(hass, "_follow_Miyu") and _entity(hass, "_slot_Zorim_online"))
    miyu, zorim2 = _entity(hass, "_follow_Miyu"), _entity(hass, "_follow_Zorim2")
    online, players = _entity(hass, "_slot_Zorim_online"), _entity(hass, "_players_online")
    await _wait(hass, lambda: hass.states.get(players).state == "1")
    assert hass.states.get(players).attributes["players"] == ["Miyu"]
    assert hass.states.get(miyu).attributes["online"] is True
    assert hass.states.get(zorim2).attributes["online"] is False
    assert hass.states.get(online).state == "off"  # only our own tracker is on the slot
    assert hass.states.get(miyu).attributes["last_seen"]  # seen now
    assert hass.states.get(zorim2).attributes["last_seen"] is None  # never seen

    await server.join(2)
    await _wait(hass, lambda: hass.states.get(zorim2).attributes["online"] is True)
    await server.join(1, tags=("Tracker",))  # another tracker is not a player
    await server.join(1)
    await _wait(hass, lambda: hass.states.get(online).state == "on")
    assert hass.states.get(players).attributes["players"] == ["Miyu", "Zorim", "Zorim2"]

    await server.leave(1, tags=("Tracker",))
    await server.leave(2)
    await _wait(hass, lambda: hass.states.get(zorim2).attributes["online"] is False)
    assert hass.states.get(zorim2).attributes["last_seen"]  # when it left
    assert hass.states.get(online).state == "on"
    await server.leave(1)
    await _wait(hass, lambda: hass.states.get(online).state == "off")
    assert hass.states.get(players).attributes["players"] == ["Miyu"]


async def test_log(hass: HomeAssistant, server, hass_ws_client) -> None:
    """The messages of the room, as the text client shows them."""
    await _add(hass, server)
    await _wait(hass, lambda: _entity(hass, "_message") and _entity(hass, "_slot_Zorim_items"))
    message, items = _entity(hass, "_message"), _entity(hass, "_slot_Zorim_items")
    await _wait(hass, lambda: len(server.said) == 2 and hass.states.get(items).state == "4")

    await server.chat(2, "hello")
    await _wait(hass, lambda: hass.states.get(message).attributes.get("text") == "Zorim2: hello")
    assert hass.states.get(message).attributes["event_type"] == "chat"
    await server.join(1, tags=("Tracker",))  # trackers are not worth a line
    await server.join(3)
    await server.give(1, {"item": 1004, "location": 5001, "player": 2, "flags": 1})
    await _wait(hass, lambda: hass.states.get(message).attributes["event_type"] == "item")

    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id({"type": "archipelago/log", "entity_id": message})
    lines = (await ws.receive_json())["result"]["lines"]
    assert [(line["type"], line["text"]) for line in lines] == [
        ("chat", "Zorim2: hello"),
        ("join", "Miyu (Team #1) playing Stardew Valley has joined. Client(0.6.5), ['AP']."),
        ("item", "Zorim2 sent Master Sword to Zorim (Sly 1)"),
    ]
    assert lines[2]["parts"] == [
        {"text": "Zorim2", "kind": "player"}, {"text": " sent "},
        {"text": "Master Sword", "kind": "item", "class": "progression"}, {"text": " to "},
        {"text": "Zorim", "kind": "player"}, {"text": " ("}, {"text": "Sly 1", "kind": "location"}, {"text": ")"}]
    assert lines[0]["time"]

    # Saying something goes out under the name of the access slot, and comes back in the log.
    await hass.services.async_call(DOMAIN, "say", {"entity_id": message, "message": " hi all "}, blocking=True)
    await _wait(hass, lambda: hass.states.get(message).attributes["text"] == "Zorim: hi all")
    assert server.said[-1] == "hi all"
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "say", {"entity_id": message, "message": "two\nlines"}, blocking=True)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "say", {"entity_id": "sun.sun", "message": "x"}, blocking=True)
