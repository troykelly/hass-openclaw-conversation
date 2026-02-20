# OpenClaw Conversation for Home Assistant

[![HACS Validation](https://github.com/troykelly/hass-openclaw-conversation/actions/workflows/validate.yml/badge.svg)](https://github.com/troykelly/hass-openclaw-conversation/actions/workflows/validate.yml)

A Home Assistant custom integration that connects voice assistants to [OpenClaw](https://openclaw.ai) AI agents via WebSocket.

## Features

- **Conversation agent**: Registers as a selectable conversation agent in the Home Assistant Assist pipeline
- **Persistent WebSocket**: Maintains a reliable connection to the OpenClaw backend with automatic reconnection and exponential backoff
- **Service call execution**: The agent can control your smart home devices; a configurable domain allowlist and hard-coded blocklist for destructive operations keep things safe
- **Entity context sync**: Periodically sends exposed entities and areas to the agent so it has full awareness of your smart home
- **Multi-instance**: Add multiple integration entries pointing to different OpenClaw servers or agents

## Installation

### HACS (Recommended)

1. Open HACS in your Home Assistant instance
2. Click the three-dot menu and select **Custom repositories**
3. Add `https://github.com/troykelly/hass-openclaw-conversation` with category **Integration**
4. Search for "OpenClaw Conversation" and install it
5. Restart Home Assistant

### Manual

1. Copy the `custom_components/openclaw_conversation` directory into your Home Assistant `custom_components` directory
2. Restart Home Assistant

## Configuration

1. Go to **Settings** > **Devices & Services** > **Add Integration**
2. Search for **OpenClaw Conversation**
3. Enter the required details:

| Field | Description | Example |
|-------|-------------|---------|
| **WebSocket URL** | The OpenClaw WebSocket endpoint | `ws://192.168.1.100:3000/ws/conversation` |
| **API Token / JWT** | Authentication token for the OpenClaw API | `eyJhbGci...` |
| **Default Agent ID** | (Optional) Route all conversations to a specific agent | `agent-kitchen` |
| **Device Name** | (Optional) Friendly name sent as context to the agent | `Kitchen Speaker` |

The integration validates the connection during setup by performing a connect/authenticate/disconnect cycle.

### Options

After setup, click **Configure** on the integration to change:

- **Default Agent ID** -- override the agent used for conversations
- **Device Name** -- change the device context sent to the agent
- **Allowed Service Call Domains** -- comma-separated list of HA domains the agent is permitted to control (defaults to: `light, switch, cover, climate, media_player, scene, script, input_boolean, input_number, input_select`)

### Using as a Conversation Agent

1. Go to **Settings** > **Voice Assistants**
2. Select or create an Assist pipeline
3. Under **Conversation agent**, choose **OpenClaw** (or your configured device name)

## Security

### Service Call Allowlist

The agent can only execute service calls in domains you explicitly allow. The default safe list is:

- `light`, `switch`, `cover`, `climate`, `media_player`
- `scene`, `script`
- `input_boolean`, `input_number`, `input_select`

### Blocked Services

The following destructive operations are always blocked, regardless of the allowlist:

- `automation.delete`
- `homeassistant.restart`, `homeassistant.stop`, `homeassistant.check_config`
- `recorder.purge`, `recorder.disable`
- `system_log.clear`

## WebSocket Protocol

The integration communicates with the OpenClaw backend using a JSON-based WebSocket protocol:

### Client to Server

| Message Type | Purpose |
|-------------|---------|
| `conversation.text` | Send user speech text for processing |
| `context.entities` | Sync HA entities and areas to the agent |
| `service_call.result` | Report the result of an executed service call |
| `pong` | Respond to server heartbeat |

### Server to Client

| Message Type | Purpose |
|-------------|---------|
| `conversation.response` | Agent's text response with optional service calls |
| `conversation.error` | Error response |
| `ping` | Heartbeat to detect dead connections |
| `connection.established` | Confirmation with assigned client ID |

## Requirements

- Home Assistant 2024.1.0 or newer
- A running OpenClaw instance with the voice conversation WebSocket endpoint (`/ws/conversation`)
- A valid JWT token or API key

## License

MIT -- see [LICENSE](LICENSE).
