"""Constants for the DSC Neo (via NeoHubPro) integration."""

DOMAIN = "neohub"
WIRELESS_KEY_ACTIONS = (
    "arm", "disarm", "fire", "medical", "panic",
    "fire_restore", "medical_restore", "panic_restore",
)

CONF_SSL = "ssl"
CONF_ACCESS_TOKEN = "access_token"

DEFAULT_PORT = 8080
DEFAULT_SSL = False

SIGNAL_STATE_UPDATED = f"{DOMAIN}_state_updated"
SIGNAL_CONNECTION_STATE = f"{DOMAIN}_connection_state"
