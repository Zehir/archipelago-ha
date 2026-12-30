"""Constants for the Archipelago integration."""

DOMAIN = "archipelago"

CONF_ADDRESS = "address"
CONF_PASSWORD = "password"
CONF_SLOT = "slot"  # slot used to enter the room: the server lists the others only once connected
CONF_SLOTS = "slots"  # followed slots (entry options)

DEFAULT_PORT = 38281
RETRY_DELAY = 60  # seconds before trying to connect again
MAX_ITEMS = 30  # latest items exposed per slot
MAX_TIMES = 5000  # arrival times kept per slot
MAX_EVENTS = 25  # events fired at most when items arrive in bulk

STATE_CONNECTING = "connecting"
STATE_CONNECTED = "connected"
STATE_REFUSED = "refused"
STATE_UNREACHABLE = "unreachable"

CLASS_PROGRESSION = "progression"
CLASS_USEFUL = "useful"
CLASS_TRAP = "trap"
CLASS_FILLER = "filler"
ITEM_CLASSES = [CLASS_PROGRESSION, CLASS_USEFUL, CLASS_TRAP, CLASS_FILLER]

SUBENTRY_NOTIFICATION = "notification"  # a rule: which items of which slots are sent to which devices
CONF_DEVICES = "devices"
CONF_CLASSES = "classes"
CONF_NAME = "name"
MAX_NOTIFICATIONS = 3  # more items at once for one rule are sent as a single notification
MAX_LOG = 300  # messages of the room kept in memory
# PrintJSON type -> event type of the Message entity
MESSAGE_TYPES = {
    "ItemSend": "item",
    "ItemCheat": "cheat",
    "Hint": "hint",
    "Join": "join",
    "Part": "part",
    "Chat": "chat",
    "ServerChat": "server_chat",
    "Tutorial": "tutorial",
    "TagsChanged": "tags",
    "CommandResult": "command",
    "AdminCommandResult": "command",
    "Goal": "goal",
    "Release": "release",
    "Collect": "collect",
    "Countdown": "countdown",
}
MESSAGE_OTHER = "text"
