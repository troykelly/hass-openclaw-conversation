"""Config flow for OpenClaw Conversation integration.

Handles initial setup and reconfiguration via the options flow. Validates
the WebSocket connection during setup by performing a connect/auth/disconnect
cycle.
"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult

from .const import (
    CONF_AGENT_ID,
    CONF_ALLOWED_DOMAINS,
    CONF_DEVICE_NAME,
    CONF_TOKEN,
    CONF_WS_URL,
    DEFAULT_ALLOWED_DOMAINS,
    DOMAIN,
)
from .websocket_client import OpenClawWebSocketClient

_LOGGER = logging.getLogger(__name__)


def _ws_url_schema(default_url: str = "") -> vol.Schema:
    """Build the base config schema for URL and token."""
    return vol.Schema(
        {
            vol.Required(CONF_WS_URL, default=default_url): str,
            vol.Required(CONF_TOKEN): str,
            vol.Optional(CONF_AGENT_ID, default=""): str,
            vol.Optional(CONF_DEVICE_NAME, default=""): str,
        }
    )


class OpenClawConversationConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for OpenClaw Conversation.

    Asks for the WebSocket URL, token, and optional agent/device settings.
    Validates the connection before creating the entry.
    """

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial setup step.

        Prompts the user for connection details and validates by performing
        a test connection to the OpenClaw backend.
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            ws_url = user_input[CONF_WS_URL].rstrip("/")
            token = user_input[CONF_TOKEN]

            # Validate URL scheme
            if not ws_url.startswith(("ws://", "wss://")):
                errors["base"] = "invalid_url"
            else:
                # Validate connection
                client = OpenClawWebSocketClient(ws_url, token)
                try:
                    valid = await client.validate_connection(timeout=10.0)
                except Exception:  # noqa: BLE001
                    valid = False

                if valid:
                    # Remove empty optional fields
                    data = {
                        CONF_WS_URL: ws_url,
                        CONF_TOKEN: token,
                    }
                    if user_input.get(CONF_AGENT_ID):
                        data[CONF_AGENT_ID] = user_input[CONF_AGENT_ID]
                    if user_input.get(CONF_DEVICE_NAME):
                        data[CONF_DEVICE_NAME] = user_input[CONF_DEVICE_NAME]

                    # Use a human-readable title
                    title = "OpenClaw"
                    if user_input.get(CONF_DEVICE_NAME):
                        title = f"OpenClaw ({user_input[CONF_DEVICE_NAME]})"

                    return self.async_create_entry(title=title, data=data)

                errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="user",
            data_schema=_ws_url_schema(),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow handler."""
        return OpenClawOptionsFlow(config_entry)


class OpenClawOptionsFlow(OptionsFlow):
    """Handle options flow for reconfiguration.

    Allows changing the agent ID, device name, and allowed service call
    domains without removing and re-adding the integration.
    """

    def __init__(self, config_entry: ConfigEntry) -> None:
        """Initialise the options flow."""
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the options form."""
        if user_input is not None:
            # Parse the comma-separated domain allowlist
            raw_domains = user_input.get(CONF_ALLOWED_DOMAINS, "")
            if isinstance(raw_domains, str) and raw_domains.strip():
                domains = [
                    d.strip() for d in raw_domains.split(",") if d.strip()
                ]
            else:
                domains = DEFAULT_ALLOWED_DOMAINS

            options = {
                CONF_AGENT_ID: user_input.get(CONF_AGENT_ID, ""),
                CONF_DEVICE_NAME: user_input.get(CONF_DEVICE_NAME, ""),
                CONF_ALLOWED_DOMAINS: domains,
            }
            return self.async_create_entry(title="", data=options)

        current = self._config_entry.options
        current_domains = current.get(
            CONF_ALLOWED_DOMAINS, DEFAULT_ALLOWED_DOMAINS
        )
        if isinstance(current_domains, list):
            domains_str = ", ".join(current_domains)
        else:
            domains_str = ", ".join(DEFAULT_ALLOWED_DOMAINS)

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_AGENT_ID,
                        default=current.get(
                            CONF_AGENT_ID,
                            self._config_entry.data.get(CONF_AGENT_ID, ""),
                        ),
                    ): str,
                    vol.Optional(
                        CONF_DEVICE_NAME,
                        default=current.get(
                            CONF_DEVICE_NAME,
                            self._config_entry.data.get(CONF_DEVICE_NAME, ""),
                        ),
                    ): str,
                    vol.Optional(
                        CONF_ALLOWED_DOMAINS,
                        default=domains_str,
                    ): str,
                }
            ),
        )
