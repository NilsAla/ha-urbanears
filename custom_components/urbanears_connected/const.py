"""Constants for the Urbanears Connected integration."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "urbanears_connected"
DEFAULT_PIN: Final = "1234"
CONF_SSID: Final = "ssid"

SCAN_INTERVAL = timedelta(seconds=5)
PRESET_REFRESH_INTERVAL: Final = 300.0

# The SOURCE knob and the original app both offer seven preset slots.
PRESET_SLOTS: Final = 7

MODE_AUX: Final = "AUXIN"
MODE_BLUETOOTH: Final = "Bluetooth"
MODE_RADIO: Final = "IR"
MODE_STANDBY: Final = "Standby"

# What multiroom.group.state reports.
GROUP_SOLO: Final = 0
GROUP_MEMBER: Final = 1
GROUP_LEADER: Final = 2
SIGNAL_GROUP_CHANGED: Final = f"{DOMAIN}_group_changed"

# The speaker reports technical ids as labels; show what the app shows.
SOURCE_NAMES: Final = {
    MODE_AUX: "AUX",
    MODE_RADIO: "Internet Radio",
    "Airplay": "AirPlay",
    "Audsync": "Multiroom",
}
