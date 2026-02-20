## OpenClaw Conversation for Home Assistant

Connect your Home Assistant voice assistants to [OpenClaw](https://openclaw.ai) AI agents.

### Features

- **Voice assistant integration**: Register as a conversation agent in the HA Assist pipeline
- **Persistent WebSocket connection**: Auto-reconnect with exponential backoff
- **Service call execution**: Agent can control your smart home devices with configurable domain allowlist
- **Multi-pipeline support**: Add multiple instances for different agents or servers
- **Entity context sync**: Automatically sends your HA entities and areas to the agent for context

### Setup

1. Install via HACS
2. Add the integration in Settings > Devices & Services
3. Enter your OpenClaw WebSocket URL and authentication token
4. Select "OpenClaw" as your conversation agent in the Assist pipeline settings

### Requirements

- A running OpenClaw instance with the voice conversation WebSocket endpoint enabled
- A valid JWT token or API key for authentication
