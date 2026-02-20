"""OpenClaw Conversation entity.

Implements ConversationEntity to register as a conversation agent in
Home Assistant's Assist pipeline. Sends user text to the OpenClaw backend
via WebSocket and executes any service calls included in the response.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Literal

from homeassistant.components.conversation import (
    ChatLog,
    ConversationEntity,
    ConversationInput,
    ConversationResult,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.intent import IntentResponse, IntentResponseErrorCode

from .const import (
    BLOCKED_SERVICES,
    CONF_AGENT_ID,
    CONF_ALLOWED_DOMAINS,
    CONF_DEVICE_NAME,
    DEFAULT_ALLOWED_DOMAINS,
    DOMAIN,
    WS_RESPONSE_TIMEOUT,
)
from .websocket_client import OpenClawWebSocketClient

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the OpenClaw conversation entity from a config entry."""
    client: OpenClawWebSocketClient = hass.data[DOMAIN][entry.entry_id]["client"]
    async_add_entities([OpenClawConversationEntity(hass, entry, client)])


class OpenClawConversationEntity(ConversationEntity):
    """Conversation agent entity backed by an OpenClaw WebSocket connection.

    Each config entry creates one instance, allowing multiple agents/servers
    to coexist in the same Home Assistant installation.
    """

    _attr_has_entity_name = True

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: OpenClawWebSocketClient,
    ) -> None:
        """Initialise the conversation entity.

        Args:
            hass: The Home Assistant instance.
            entry: The config entry that created this entity.
            client: The WebSocket client to the OpenClaw backend.
        """
        self.hass = hass
        self._entry = entry
        self._client = client
        self._attr_unique_id = entry.entry_id
        self._attr_name = entry.title or "OpenClaw Conversation"
        # Persistent mapping of HA conversation_id to OpenClaw conversation_id
        self._conversation_map: dict[str, str] = {}

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        """Return supported languages.

        The OpenClaw agent handles language detection and multilingual responses
        on the server side, so we advertise support for all languages.
        """
        return "*"

    async def _async_handle_message(
        self,
        user_input: ConversationInput,
        chat_log: ChatLog,
    ) -> ConversationResult:
        """Process a conversation turn from the Assist pipeline.

        Sends the user text to the OpenClaw backend over WebSocket, waits for
        the agent response, optionally executes service calls, and returns the
        speech text as a ConversationResult.

        Args:
            user_input: The input from the Assist pipeline containing text,
                conversation_id, language, and context.
            chat_log: The conversation chat log managed by the Assist pipeline.

        Returns:
            A ConversationResult with the agent's speech response.
        """
        if not self._client.connected:
            return self._error_result(
                user_input, "OpenClaw is not connected. Please try again later."
            )

        # Map HA conversation IDs to OpenClaw conversation IDs
        ha_conversation_id = user_input.conversation_id or str(uuid.uuid4())
        openclaw_conversation_id = self._conversation_map.get(ha_conversation_id)

        # Build the conversation.text message per the protocol
        message: dict[str, Any] = {
            "type": "conversation.text",
            "text": user_input.text,
        }
        if openclaw_conversation_id:
            message["conversation_id"] = openclaw_conversation_id
        if user_input.language:
            message["language"] = user_input.language

        # Include optional agent_id from config
        agent_id = self._entry.options.get(
            CONF_AGENT_ID, self._entry.data.get(CONF_AGENT_ID)
        )
        if agent_id:
            message["agent_id"] = agent_id

        # Build context with user and device info
        context: dict[str, Any] = {}
        if user_input.context and user_input.context.user_id:
            context["user_id"] = user_input.context.user_id
        device_name = self._entry.options.get(
            CONF_DEVICE_NAME, self._entry.data.get(CONF_DEVICE_NAME)
        )
        if device_name:
            context["device_name"] = device_name
        if user_input.device_id:
            context["device_id"] = user_input.device_id
        if context:
            message["context"] = context

        try:
            # Send and await the response
            if openclaw_conversation_id:
                response = await self._client.send_and_wait(
                    message, openclaw_conversation_id, timeout=WS_RESPONSE_TIMEOUT
                )
            else:
                # For new conversations, the server assigns a conversation_id
                response = await self._send_new_conversation(message)

        except TimeoutError:
            _LOGGER.warning("Timeout waiting for OpenClaw response")
            return self._error_result(
                user_input, "The agent did not respond in time. Please try again."
            )
        except ConnectionError:
            _LOGGER.warning("Connection lost while waiting for OpenClaw response")
            return self._error_result(
                user_input, "Lost connection to OpenClaw. Please try again."
            )
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error processing conversation")
            return self._error_result(
                user_input, "An unexpected error occurred. Please try again."
            )

        # Handle error responses
        if response.get("type") == "conversation.error":
            error_msg = response.get("message", "Unknown error from agent")
            _LOGGER.warning("OpenClaw agent error: %s", error_msg)
            return self._error_result(user_input, error_msg)

        # Store the conversation_id mapping
        server_conv_id = response.get("conversation_id", "")
        if server_conv_id:
            self._conversation_map[ha_conversation_id] = server_conv_id

        # Execute any service calls from the response
        service_calls = response.get("service_calls", [])
        if service_calls:
            await self._execute_service_calls(server_conv_id, service_calls)

        # Build the result
        speech_text = response.get("text", "")
        continue_conversation = response.get("continue_conversation", False)

        intent_response = IntentResponse(language=user_input.language or "en")
        intent_response.async_set_speech(speech_text)

        return ConversationResult(
            response=intent_response,
            conversation_id=ha_conversation_id,
            continue_conversation=continue_conversation,
        )

    async def _send_new_conversation(
        self, message: dict[str, Any]
    ) -> dict[str, Any]:
        """Send a message for a new conversation and wait for the response.

        For new conversations, the server assigns a conversation_id in the
        response. We intercept the next conversation.response/error message
        since there is no known conversation_id to match against.

        Args:
            message: The conversation.text message to send.

        Returns:
            The server's response message.

        Raises:
            TimeoutError: If no response arrives within the timeout.
            ConnectionError: If the connection is lost.
        """
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()

        # We need to intercept the next conversation.response/error that
        # does NOT match any existing pending key. Patch the handler temporarily.
        original_handler = self._client._on_response

        async def intercept_response(data: dict[str, Any]) -> None:
            msg_type = data.get("type", "")
            if msg_type in ("conversation.response", "conversation.error"):
                conv_id = data.get("conversation_id", "")
                # If this conv_id is not already tracked as a pending response,
                # it must be the response to our new conversation request.
                if conv_id not in self._client._pending_responses:
                    if not future.done():
                        future.set_result(data)

            # Still call the original handler
            if original_handler:
                await original_handler(data)

        self._client._on_response = intercept_response

        try:
            await self._client.send_message(message)
            return await asyncio.wait_for(future, timeout=WS_RESPONSE_TIMEOUT)
        finally:
            self._client._on_response = original_handler

    async def _execute_service_calls(
        self,
        conversation_id: str,
        service_calls: list[dict[str, Any]],
    ) -> None:
        """Execute service calls from an agent response.

        Validates each call against the configured domain allowlist and the
        global blocked-services list before execution.

        Args:
            conversation_id: The OpenClaw conversation ID (for result reporting).
            service_calls: List of service call dicts from the server response.
        """
        allowed_domains = self._get_allowed_domains()
        results: list[dict[str, Any]] = []

        for idx, call in enumerate(service_calls):
            domain = call.get("domain", "")
            service = call.get("service", "")
            full_service = f"{domain}.{service}"
            target = call.get("target", {})
            data = call.get("data", {})

            # Security: check blocked list
            if full_service in BLOCKED_SERVICES:
                _LOGGER.warning(
                    "Blocked service call %s (destructive operation)", full_service
                )
                results.append(
                    {
                        "domain": domain,
                        "service": service,
                        "success": False,
                        "error": f"Service {full_service} is blocked",
                    }
                )
                continue

            # Security: check domain allowlist
            if domain not in allowed_domains:
                _LOGGER.warning(
                    "Service call domain %s not in allowlist", domain
                )
                results.append(
                    {
                        "domain": domain,
                        "service": service,
                        "success": False,
                        "error": f"Domain {domain} is not allowed",
                    }
                )
                continue

            # Execute the service call
            try:
                service_data = dict(data) if data else {}

                # Merge target into service_data for hass.services.async_call
                if target:
                    if "entity_id" in target:
                        service_data["entity_id"] = target["entity_id"]
                    if "area_id" in target:
                        service_data["area_id"] = target["area_id"]
                    if "device_id" in target:
                        service_data["device_id"] = target["device_id"]

                await self.hass.services.async_call(
                    domain, service, service_data, blocking=True
                )

                _LOGGER.debug("Executed service call: %s.%s", domain, service)
                results.append(
                    {
                        "domain": domain,
                        "service": service,
                        "success": True,
                    }
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning(
                    "Failed to execute %s.%s: %s", domain, service, err
                )
                results.append(
                    {
                        "domain": domain,
                        "service": service,
                        "success": False,
                        "error": str(err),
                    }
                )

        # Report results back to the server
        if results and self._client.connected:
            try:
                for idx, result_item in enumerate(results):
                    await self._client.send_message(
                        {
                            "type": "service_call.result",
                            "conversation_id": conversation_id,
                            "call_index": idx,
                            "success": result_item["success"],
                            "error": result_item.get("error"),
                        }
                    )
            except ConnectionError:
                _LOGGER.debug("Could not report service call results (disconnected)")

    def _get_allowed_domains(self) -> list[str]:
        """Return the configured list of allowed service call domains."""
        domains = self._entry.options.get(
            CONF_ALLOWED_DOMAINS,
            self._entry.data.get(CONF_ALLOWED_DOMAINS, DEFAULT_ALLOWED_DOMAINS),
        )
        if isinstance(domains, list):
            return domains
        return DEFAULT_ALLOWED_DOMAINS

    @staticmethod
    def _error_result(
        user_input: ConversationInput, message: str
    ) -> ConversationResult:
        """Build a ConversationResult representing an error.

        Args:
            user_input: The original conversation input.
            message: The error message to surface as speech.

        Returns:
            A ConversationResult with the error message.
        """
        intent_response = IntentResponse(
            language=user_input.language or "en"
        )
        intent_response.async_set_error(
            IntentResponseErrorCode.UNKNOWN,
            message,
        )
        return ConversationResult(
            response=intent_response,
            conversation_id=user_input.conversation_id or "",
        )
