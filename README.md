# Archipelago for Home Assistant

[![Home Assistant minimum version](https://img.shields.io/badge/Home%20Assistant-2026.10%2B-%232C3E50?logo=homeassistant&logoColor=41BDF5&style=for-the-badge)](https://www.home-assistant.io/)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-%232C3E50?logo=homeassistantcommunitystore&logoColor=41BDF5&style=for-the-badge)](https://hacs.xyz/docs/faq/custom_repositories/)
[![Validate](https://img.shields.io/github/actions/workflow/status/Zehir/archipelago-ha/validate.yml?branch=main&label=Validate&style=for-the-badge&color=2980B9)](https://github.com/Zehir/archipelago-ha/actions/workflows/validate.yml)
[![GitHub Sponsors](https://img.shields.io/github/sponsors/Zehir?style=for-the-badge&color=16A085)](https://github.com/sponsors/Zehir)

Home Assistant integration that follows **the items your slots receive** in an [Archipelago](https://archipelago.gg) multiworld game: what arrived, from whom, from which location, and an event for each new item to drive notifications or lights.

It connects to the multiworld server as a tracker: it does not play and changes nothing in the game. Unofficial project, not affiliated with Archipelago.

<p align="center">
  <img src="https://raw.githubusercontent.com/Zehir/archipelago-ha/main/custom_components/archipelago/brand/icon@2x.png" width="160" />
</p>

> 🇫🇷 **En français :** intégration Home Assistant qui suit **les objets reçus par vos slots** dans une partie multiworld [Archipelago](https://archipelago.gg) : ce qui est arrivé, de qui, depuis quel lieu, et un événement à chaque nouvel objet pour vos notifications ou vos lumières. L'interface est en français.

## Installation

### HACS

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Zehir&repository=archipelago-ha&category=integration)

Or by hand:

1. HACS → ⋮ → **Custom repositories** → add `https://github.com/Zehir/archipelago-ha`, category **Integration**.
2. Install **Archipelago**, then restart Home Assistant.

### Manual

Copy `custom_components/archipelago` into your `config/custom_components/` folder, then restart Home Assistant.

## Setup

Under **Settings → Devices & services → Add integration**, choose **Archipelago** and fill in:

- **Server address**: host and port, for example `archipelago.gg:38281`. `wss://` is tried first, then `ws://`; put one in front of the address to force it.
- **Room password**: leave empty if the room has none.
- **One of the slots**: the name of any player of the game.

A slot name is needed because an Archipelago server only lists the players of a game once connected to one of them. This slot is followed from the start; the others then appear as switches.

Use **Reconfigure** on the entry when a new game starts on the same server, or when the server moves to another address: the followed slots, their items and what is read are kept as long as it is the same game. Home Assistant must be able to reach the server; it may be off when Home Assistant starts, the integration retries every minute.

## Choosing the slots to follow

The device named after the server has one **Follow *slot*** switch per player of the game. Turning one on creates a device for that slot; turning it off removes it.

## Entities

Server device:

| Entity | Description |
|---|---|
| Server (binary sensor) | On while the server answers. Attributes: `status`, `error`. |
| Follow *slot* (switch) | One per player of the game. Attributes: `slot`, `game`, `online`, `last_seen` (last time the game of the player was seen connected: when it joined, then when it left). |
| Players online (sensor) | Number of players who are playing right now. Attribute: `players`, their names. |
| Message (event) | Fires for each message of the room, as in the text client. The event type is the kind of message (`chat`, `item`, `hint`, `join`, `part`, `goal`...); attribute `text`. |

One device per followed slot:

| Entity | Description |
|---|---|
| Received items (sensor) | Number of items received. Attributes: `game`, `status`, `checked`, `total`, `goal`, `unread` (items not marked as read) and `items`, the latest 30 items, newest first. |
| Checked locations (sensor) | Number of locations checked by the slot. Attribute: `total`. |
| Goal completed (binary sensor) | On once the slot has completed its goal. |
| Player online (binary sensor) | On while someone plays the slot. |
| Connection (binary sensor) | On while the connection to the slot is up. Attributes: `status`, `error`. |
| Item received (event) | Fires for each item received. The event type is the class of the item. Attributes: `item`, `from`, `location`, `origin`. |

Each entry of `items` has:

| Key | Value |
|---|---|
| `item` | Name of the item. |
| `class` | `progression`, `useful`, `trap` or `filler`. |
| `from` | Player who found it; empty for the slot's own world and its starting inventory. |
| `location` | Where it was found. |
| `origin` | `other` (another player), `self` (the slot's own world), `start` (starting inventory) or `cheat` (server console). |
| `time` | When it arrived, see below. |
| `index` | Position of the item in the list received by the slot (0 is the first one). |
| `read` | `false` until the item is marked as read. |

## Read and unread items

Items that arrive while a slot is followed are **unread** until you mark them. Those already received when the slot is first followed count as read.

The `archipelago.mark_read` action marks them, for the slot of the given **Received items** sensor:

```yaml
action: archipelago.mark_read
data:
  entity_id: sensor.zorim_received_items
  item: Master Sword   # optional: every copy of this item
  # index: [12, 13]    # optional: these items only
```

Without `item` or `index`, every item of the slot is marked as read.

## Full inventory

The sensor only carries the latest 30 items. A card can ask for all of them with the WebSocket command `archipelago/inventory`:

```js
const { items } = await hass.callWS({ type: "archipelago/inventory", entity_id: "sensor.zorim_received_items" });
```

It returns every item received by the slot, newest first, with the same keys as above.

## Message log

The connection of the slot given at setup also listens to the room, like the
text client: chat, items sent, hints, players joining and leaving. The last 300
messages are kept in memory (they are gone after a restart of Home Assistant)
and the Message event entity fires for each one. The joins and parts of
trackers are left out.

The `archipelago/log` WebSocket command returns them, oldest first, for any
entity of the room:

```js
const { lines } = await hass.callWS({ type: "archipelago/log", entity_id: "event.my_room_message" });
// { time, type, text, parts: [{ text, kind?: "player" | "item" | "location" | "entrance", class? }] }
```

To write in the room, the `archipelago.say` action sends a chat message, or a
command such as `!hint Hookshot`, under the name of the slot given at setup.
The answer of the server comes back in the log.

```yaml
action: archipelago.say
data:
  entity_id: event.my_room_message
  message: "!hint Hookshot"
```

## Notifications

No automation needed for the usual case: on the integration page, **Add notification** creates a rule with

- **Devices to notify**: devices that have a notify entity, such as a phone with the Home Assistant app;
- **Slots**: one or more followed slots;
- **Item classes**: progression, useful, trap, filler.

Each matching item is sent as a notification (item, sender and location). More than three at once, for example after Home Assistant was off, are sent as a single one. Add as many rules as you like.

## Automations

Use the **Item received** event entity as a trigger. For example, a notification for each progression item:

```yaml
triggers:
  - trigger: state
    entity_id: event.zorim_item_received
conditions:
  - condition: state
    entity_id: event.zorim_item_received
    attribute: event_type
    state: progression
actions:
  - action: notify.mobile_app_phone
    data:
      title: Archipelago
      message: >-
        {{ state_attr('event.zorim_item_received', 'item') }}
        from {{ state_attr('event.zorim_item_received', 'from') }}
```

## Good to know

- **Item times.** The server does not say when an item was received. The integration records when it sees each item arrive: items already received when a slot is first followed have no time and fire no event, and items that arrived while Home Assistant was off get the time it came back (at most 25 events at once).
- **Who is online.** When it connects, the integration asks the server who is there with `!status Tracker` and `!status TextOnly`, then follows who joins and who leaves. Trackers and text clients do not count as players. The two commands show in the chat of the room, under the name of the slot given at setup, each time Home Assistant connects; they are left out of the message log.
- **Chat.** Each followed slot announces itself in the game chat ("… tracking … has joined"), like any tracker.
- **One connection per followed slot**, plus the one of the slot given at setup, which stays open even if you stop following it.

## Development

```sh
pytest                                       # needs pytest-homeassistant-custom-component
python tools/fake_server.py --pace 5         # a fake server with three slots and a new item every 5 s
```

## License

[MIT](LICENSE.md)
