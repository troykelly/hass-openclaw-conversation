"""OpenClaw Conversation integration for Home Assistant.

Connects Home Assistant voice assistants to OpenClaw agents via a persistent
WebSocket connection. Registers as a conversation agent selectable in the
Assist pipeline configuration.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_interval

from .const import (
    CONF_TOKEN,
    CONF_WS_URL,
    DOMAIN,
    ENTITY_SYNC_INTERVAL,
)
from .websocket_client import OpenClawWebSocketClient

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.CONVERSATION]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up OpenClaw Conversation from a config entry.

    Creates the WebSocket client, establishes the connection, registers the
    conversation platform, and schedules periodic entity context syncs.
    """
    hass.data.setdefault(DOMAIN, {})

    ws_url: str = entry.data[CONF_WS_URL]
    token: str = entry.data[CONF_TOKEN]

    async def on_connected() -> None:
        """Handle successful WebSocket connection."""
        _LOGGER.info("OpenClaw WebSocket connected")
        # Sync entity context immediately on connect
        await _sync_entity_context(hass, client)

    async def on_disconnected() -> None:
        """Handle WebSocket disconnection."""
        _LOGGER.warning("OpenClaw WebSocket disconnected")

    client = OpenClawWebSocketClient(
        ws_url=ws_url,
        token=token,
        on_connected=on_connected,
        on_disconnected=on_disconnected,
    )

    # Store the client so the conversation entity can access it
    hass.data[DOMAIN][entry.entry_id] = {
        "client": client,
        "unsub_listeners": [],
    }

    # Connect after HA is fully started to avoid blocking startup
    async def _start_connection(_event: Event | None = None) -> None:
        await client.connect()

    if hass.is_running:
        await client.connect()
    else:
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _start_connection)

    # Schedule periodic entity context sync
    unsub = async_track_time_interval(
        hass,
        lambda _now: hass.async_create_task(_sync_entity_context(hass, client)),
        datetime.timedelta(seconds=ENTITY_SYNC_INTERVAL),
    )
    hass.data[DOMAIN][entry.entry_id]["unsub_listeners"].append(unsub)

    # Forward setup to the conversation platform
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Reload on options update
    entry.async_on_unload(entry.add_update_listener(_async_update_options))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload an OpenClaw Conversation config entry.

    Disconnects the WebSocket client and cleans up resources.
    """
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        entry_data = hass.data[DOMAIN].pop(entry.entry_id, {})
        client: OpenClawWebSocketClient | None = entry_data.get("client")
        if client:
            await client.disconnect()

        # Clean up listeners
        for unsub in entry_data.get("unsub_listeners", []):
            unsub()

    return unload_ok


async def _async_update_options(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Reload the integration when options are updated."""
    await hass.config_entries.async_reload(entry.entry_id)


async def _sync_entity_context(
    hass: HomeAssistant, client: OpenClawWebSocketClient
) -> None:
    """Sync exposed Home Assistant entities to the OpenClaw backend.

    Sends a context.entities message with all entities and areas so the
    agent has awareness of the smart home state.
    """
    if not client.connected:
        return

    try:
        states = hass.states.async_all()
        entities: list[dict[str, Any]] = []

        for state in states:
            entity_info: dict[str, Any] = {
                "entity_id": state.entity_id,
                "domain": state.domain,
                "state": state.state,
            }
            friendly_name = state.attributes.get("friendly_name")
            if friendly_name:
                entity_info["friendly_name"] = friendly_name

            # Include area if available from the entity registry
            entities.append(entity_info)

        # Collect area information
        areas: list[dict[str, str]] = []
        try:
            area_registry = ar.async_get(hass)
            for area in area_registry.async_list_areas():
                areas.append(
                    {
                        "area_id": area.id,
                        "name": area.name,
                    }
                )
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Could not retrieve area registry")

        # Enrich entities with area_id from entity registry
        ent_reg = er.async_get(hass)
        for entity_info in entities:
            ent_entry = ent_reg.async_get(entity_info["entity_id"])
            if ent_entry and ent_entry.area_id:
                entity_info["area_id"] = ent_entry.area_id

        message: dict[str, Any] = {
            "type": "context.entities",
            "entities": entities,
        }
        if areas:
            message["areas"] = areas

        await client.send_message(message)
        _LOGGER.debug(
            "Synced %d entities and %d areas to OpenClaw",
            len(entities),
            len(areas),
        )
    except ConnectionError:
        _LOGGER.debug("Could not sync entities (not connected)")
    except Exception:  # noqa: BLE001
        _LOGGER.exception("Error syncing entity context to OpenClaw")
