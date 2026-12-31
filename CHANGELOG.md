# Changelog

All notable changes to this project are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.6.0] - 2026-12-31

### Changed

- **Reconfigure** accepts a new server address: the followed slots, their
  items and what is read are kept as long as it is the same game.

## [0.5.1] - 2026-12-31

### Added

- `last_seen` attribute on the Follow switches and the Player online sensors:
  the last time the game of the player was seen connected.

## [0.5.0] - 2026-12-31

### Added

- `archipelago.say` action: sends a chat message or a `!command` to the room,
  under the name of the slot given at setup.

## [0.4.0] - 2026-12-30

### Added

- Who is online: a Player online binary sensor per followed slot, a Players
  online sensor for the room, and an `online` attribute on the Follow switches.
  Read from `!status` when connecting, then from the joins and parts.
- Message log, as in the text client: a Message event entity for the room and
  the `archipelago/log` WebSocket command.

## [0.3.0] - 2026-12-30

### Added

- Notification rules, added from the integration page: devices to notify, slots
  and item classes.

## [0.2.1] - 2026-12-30

### Fixed

- The long-term statistics of a slot's sensors are deleted when the slot is no
  longer followed or the room is removed, instead of staying behind without an
  entity.

## [0.2.0] - 2026-12-30

### Added

- Items that arrive are unread until marked: `unread` attribute, `read` and
  `index` on each item, and the `archipelago.mark_read` action (one item name,
  some indexes, or everything).
- WebSocket command `archipelago/inventory`: every item received by a slot,
  for cards that group or filter them.

### Changed

- Arrival times are kept for the latest 5000 items of a slot instead of 200.

## [0.1.0] - 2026-12-30

First version.

### Added

- Add a multiworld room from the interface: server address, room password and
  the name of one slot.
- One switch per slot of the game, to choose the ones to follow.
- For each followed slot: received items (the latest ones with their class,
  sender and location), checked locations, goal completed, and an event entity
  that fires for each item received.

[Unreleased]: https://github.com/Zehir/archipelago-ha/compare/v0.6.0...HEAD
[0.6.0]: https://github.com/Zehir/archipelago-ha/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/Zehir/archipelago-ha/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/Zehir/archipelago-ha/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/Zehir/archipelago-ha/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/Zehir/archipelago-ha/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/Zehir/archipelago-ha/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/Zehir/archipelago-ha/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Zehir/archipelago-ha/releases/tag/v0.1.0
