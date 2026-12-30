## Install

Download `chrome-history-mcp.mcpb` below and double-click it. Claude Desktop will walk you through:

1. **Chrome Profile**: defaults to `Default`. Enter the name shown in Chrome's profile menu (e.g. `Work`), the email signed in to it, or its folder name. If you have several profiles and don't name one in your question, Claude lists them and asks which to search.
2. **Install**: confirms and registers the `query-chrome-history` and `list-chrome-profiles` tools.

If your organization blocks double-click installs, unzip the `.mcpb` and choose the folder under Settings › Extensions › Advanced settings › Install unpacked extension. The [website](https://kyletaylored.com/chrome-history-mcp/#install) has step-by-step instructions, plus one-command setup for Claude Code.

Requires `uv` on your `PATH`: `brew install uv` on macOS, or see [astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/).

**macOS 27 and later** only let Chrome read Chrome's data folder by default. If queries fail with "Operation not permitted", the error names the app to allow; see the [website](https://kyletaylored.com/chrome-history-mcp/#macos-permission) for the steps.

## What it does

Exposes your local Chrome browsing history to Claude through a read-only SQL tool against a lock-safe snapshot of the History DB. Useful for activity reconstruction, time-tracking backfill, and answering "what did I research last week?" without ever leaving your machine.

See the [README](https://github.com/kyletaylored/chrome-history-mcp#readme) for full usage, the schema the model sees, and timestamp conversion tips.
