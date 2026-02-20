"""Constants for the OpenClaw Conversation integration."""

from typing import Final

DOMAIN: Final = "openclaw_conversation"

# Configuration keys
CONF_WS_URL: Final = "ws_url"
CONF_TOKEN: Final = "token"
CONF_AGENT_ID: Final = "agent_id"
CONF_DEVICE_NAME: Final = "device_name"
CONF_ALLOWED_DOMAINS: Final = "allowed_domains"

# Default safe domains for service call execution.
# Mirrors the server-side DEFAULT_SAFE_DOMAINS in the OpenClaw backend.
DEFAULT_ALLOWED_DOMAINS: Final[list[str]] = [
    "light",
    "switch",
    "cover",
    "climate",
    "media_player",
    "scene",
    "script",
    "input_boolean",
    "input_number",
    "input_select",
]

# Always-blocked service calls (destructive operations).
# These are never executed regardless of allowlist configuration.
BLOCKED_SERVICES: Final[list[str]] = [
    "automation.delete",
    "homeassistant.restart",
    "homeassistant.stop",
    "homeassistant.check_config",
    "recorder.purge",
    "recorder.disable",
    "system_log.clear",
]

# WebSocket connection settings
WS_RECONNECT_MIN_DELAY: Final = 1.0
WS_RECONNECT_MAX_DELAY: Final = 300.0
WS_RECONNECT_BACKOFF_FACTOR: Final = 2.0
WS_HEARTBEAT_TIMEOUT: Final = 90  # Seconds without ping before reconnect
WS_RESPONSE_TIMEOUT: Final = 60  # Seconds to wait for agent response

# Entity sync interval in seconds
ENTITY_SYNC_INTERVAL: Final = 300  # 5 minutes
