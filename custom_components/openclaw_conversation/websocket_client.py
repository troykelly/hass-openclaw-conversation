"""WebSocket client for the OpenClaw conversation backend.

Maintains a persistent connection with auto-reconnect and exponential backoff.
Handles the full message protocol defined in the OpenClaw voice types.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Callable, Coroutine
from urllib.parse import urlencode, urlparse, urlunparse

import websockets
from websockets.exceptions import ConnectionClosed

# InvalidStatusCode was renamed to InvalidStatus in websockets 14+.
# Import whichever is available for broad compatibility.
try:
    from websockets.exceptions import InvalidStatus as _InvalidStatus
except ImportError:
    from websockets.exceptions import InvalidStatusCode as _InvalidStatus  # type: ignore[no-redef]

try:
    from websockets.exceptions import InvalidURI as _InvalidURI
except ImportError:
    _InvalidURI = Exception  # type: ignore[assignment,misc]

from .const import (
    WS_RECONNECT_BACKOFF_FACTOR,
    WS_RECONNECT_MAX_DELAY,
    WS_RECONNECT_MIN_DELAY,
)

_LOGGER = logging.getLogger(__name__)


class OpenClawWebSocketClient:
    """Persistent WebSocket client for OpenClaw conversation backend.

    Handles connection lifecycle, heartbeat monitoring, auto-reconnect with
    exponential backoff, and message routing to registered handlers.
    """

    def __init__(
        self,
        ws_url: str,
        token: str,
        on_response: Callable[[dict[str, Any]], Coroutine[Any, Any, None]] | None = None,
        on_connected: Callable[[], Coroutine[Any, Any, None]] | None = None,
        on_disconnected: Callable[[], Coroutine[Any, Any, None]] | None = None,
    ) -> None:
        """Initialise the WebSocket client.

        Args:
            ws_url: Base WebSocket URL (e.g., ws://host:3000/ws/conversation).
            token: JWT or API key appended as ?token= query parameter.
            on_response: Async callback invoked for each server message.
            on_connected: Async callback invoked when the connection is established.
            on_disconnected: Async callback invoked when the connection is lost.
        """
        self._base_url = ws_url
        self._token = token
        self._on_response = on_response
        self._on_connected = on_connected
        self._on_disconnected = on_disconnected

        self._connection: Any = None  # websockets ClientConnection
        self._listen_task: asyncio.Task[None] | None = None
        self._reconnect_task: asyncio.Task[None] | None = None
        self._reconnect_delay = WS_RECONNECT_MIN_DELAY
        self._last_ping_time: float = 0.0
        self._client_id: str | None = None
        self._running = False
        self._is_connected = False
        self._pending_responses: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._connected_event = asyncio.Event()

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    @property
    def connected(self) -> bool:
        """Return True if the WebSocket connection is open."""
        return self._is_connected and self._connection is not None

    @property
    def client_id(self) -> str | None:
        """Return the client_id assigned by the server, or None."""
        return self._client_id

    async def connect(self) -> None:
        """Start the WebSocket connection and background listener."""
        if self._running:
            return
        self._running = True
        self._reconnect_delay = WS_RECONNECT_MIN_DELAY
        await self._do_connect()

    async def disconnect(self) -> None:
        """Gracefully close the WebSocket connection and stop reconnecting."""
        self._running = False

        # Cancel reconnection task
        if self._reconnect_task and not self._reconnect_task.done():
            self._reconnect_task.cancel()
            try:
                await self._reconnect_task
            except asyncio.CancelledError:
                pass
            self._reconnect_task = None

        # Cancel listener task
        if self._listen_task and not self._listen_task.done():
            self._listen_task.cancel()
            try:
                await self._listen_task
            except asyncio.CancelledError:
                pass
            self._listen_task = None

        # Close the socket
        if self._connection:
            try:
                await self._connection.close()
            except Exception:  # noqa: BLE001
                pass
            self._connection = None

        self._is_connected = False
        self._connected_event.clear()
        self._cancel_all_pending("Client disconnected")

    async def send_message(self, message: dict[str, Any]) -> None:
        """Send a JSON message over the WebSocket.

        Args:
            message: Dictionary to serialise and send.

        Raises:
            ConnectionError: If the connection is not open.
        """
        if not self.connected or self._connection is None:
            raise ConnectionError("WebSocket is not connected")
        await self._connection.send(json.dumps(message))

    async def send_and_wait(
        self,
        message: dict[str, Any],
        conversation_id: str,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Send a message and wait for the matching response.

        Args:
            message: The message to send.
            conversation_id: ID to match the response against.
            timeout: Seconds to wait before raising TimeoutError.

        Returns:
            The server response dict.

        Raises:
            TimeoutError: If no response is received within the timeout.
            ConnectionError: If the connection is not open.
        """
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_responses[conversation_id] = future

        try:
            await self.send_message(message)
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            raise TimeoutError(
                f"No response for conversation {conversation_id} within {timeout}s"
            ) from None
        finally:
            self._pending_responses.pop(conversation_id, None)

    async def validate_connection(self, timeout: float = 10.0) -> bool:
        """Attempt to connect, wait for connection.established, then disconnect.

        Used during config flow validation.

        Returns:
            True if the server accepted the connection.
        """
        try:
            await self.connect()
            # Wait for the connected event (set when connection.established is received)
            await asyncio.wait_for(self._connected_event.wait(), timeout=timeout)
            return True
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Connection validation failed", exc_info=True)
            return False
        finally:
            await self.disconnect()

    # ------------------------------------------------------------------
    # Connection internals
    # ------------------------------------------------------------------

    def _build_url(self) -> str:
        """Build the WebSocket URL with token query parameter."""
        parsed = urlparse(self._base_url)
        params = urlencode({"token": self._token})
        if parsed.query:
            new_query = f"{parsed.query}&{params}"
        else:
            new_query = params
        return urlunparse(parsed._replace(query=new_query))

    async def _do_connect(self) -> None:
        """Establish the WebSocket connection and start the listener."""
        url = self._build_url()
        try:
            self._connection = await websockets.connect(
                url,
                max_size=1_048_576,  # 1 MB, matching server limit
                open_timeout=10,
                close_timeout=5,
            )
            self._last_ping_time = time.monotonic()
            self._is_connected = True
            self._reconnect_delay = WS_RECONNECT_MIN_DELAY
            _LOGGER.info("Connected to OpenClaw at %s", self._base_url)

            # Start the listener
            self._listen_task = asyncio.create_task(
                self._listen_loop(), name="openclaw_ws_listener"
            )
        except (
            OSError,
            _InvalidURI,
            _InvalidStatus,
            ConnectionRefusedError,
            asyncio.TimeoutError,
        ) as err:
            _LOGGER.warning(
                "Failed to connect to OpenClaw at %s: %s", self._base_url, err
            )
            self._connection = None
            self._is_connected = False
            if self._running:
                self._schedule_reconnect()

    async def _listen_loop(self) -> None:
        """Read messages from the WebSocket until closed."""
        if self._connection is None:
            return

        try:
            async for raw_message in self._connection:
                if isinstance(raw_message, bytes):
                    raw_message = raw_message.decode("utf-8")

                try:
                    data = json.loads(raw_message)
                except json.JSONDecodeError:
                    _LOGGER.warning("Received invalid JSON from OpenClaw")
                    continue

                await self._handle_message(data)

        except ConnectionClosed as err:
            _LOGGER.info("OpenClaw WebSocket closed: %s", err)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error in WebSocket listener")
        finally:
            self._connection = None
            self._is_connected = False
            self._connected_event.clear()
            self._cancel_all_pending("Connection lost")

            if self._on_disconnected:
                try:
                    await self._on_disconnected()
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Error in on_disconnected callback")

            if self._running:
                self._schedule_reconnect()

    async def _handle_message(self, data: dict[str, Any]) -> None:
        """Route an incoming server message to the appropriate handler."""
        msg_type = data.get("type", "")

        if msg_type == "ping":
            # Respond to server heartbeat
            self._last_ping_time = time.monotonic()
            try:
                await self.send_message({"type": "pong"})
            except ConnectionError:
                pass
            return

        if msg_type == "connection.established":
            self._client_id = data.get("client_id")
            self._connected_event.set()
            _LOGGER.debug("OpenClaw assigned client_id: %s", self._client_id)
            if self._on_connected:
                try:
                    await self._on_connected()
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Error in on_connected callback")
            return

        if msg_type in ("conversation.response", "conversation.error"):
            conv_id = data.get("conversation_id", "")
            future = self._pending_responses.get(conv_id)
            if future and not future.done():
                future.set_result(data)

        # Forward all messages to the generic handler
        if self._on_response:
            try:
                await self._on_response(data)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Error in on_response callback")

    # ------------------------------------------------------------------
    # Reconnection
    # ------------------------------------------------------------------

    def _schedule_reconnect(self) -> None:
        """Schedule a reconnection attempt with exponential backoff."""
        if not self._running:
            return

        if self._reconnect_task and not self._reconnect_task.done():
            return

        _LOGGER.info(
            "Scheduling OpenClaw reconnect in %.1f seconds",
            self._reconnect_delay,
        )
        self._reconnect_task = asyncio.create_task(
            self._reconnect_after_delay(), name="openclaw_ws_reconnect"
        )

    async def _reconnect_after_delay(self) -> None:
        """Wait for the backoff delay and then reconnect."""
        try:
            await asyncio.sleep(self._reconnect_delay)
        except asyncio.CancelledError:
            return

        # Increase delay for next attempt (exponential backoff with cap)
        self._reconnect_delay = min(
            self._reconnect_delay * WS_RECONNECT_BACKOFF_FACTOR,
            WS_RECONNECT_MAX_DELAY,
        )

        if self._running:
            await self._do_connect()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _cancel_all_pending(self, reason: str) -> None:
        """Cancel all pending response futures."""
        for conv_id, future in list(self._pending_responses.items()):
            if not future.done():
                future.set_exception(ConnectionError(reason))
        self._pending_responses.clear()
