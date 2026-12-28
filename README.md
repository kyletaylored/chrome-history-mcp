# chrome-history-mcp

An MCP server that exposes your local Chrome browsing history to LLMs through a
single read-only SQL tool. Useful for activity reconstruction, time-tracking
backfill, "what did I research last week," and similar workflows.

- **Lock-safe snapshots** via SQLite's online backup API — runs while Chrome is open.
- **Read-only by construction** — the snapshot is opened with `mode=ro`, so any
  `INSERT`/`UPDATE`/`DELETE` the LLM might emit fails at the SQLite layer.
- **Result cap** at 1000 rows with a `truncated` flag, so unbounded queries
  don't blow up the response.
- **One tool**, `query-chrome-history`, with the `urls` + `visits` schema
  inlined in its description so the LLM has what it needs to write SQL.
- **Stays local** — the snapshot lives in your system tempdir under your UID;
  nothing leaves your machine.

![screenshot](snapshot.png)

Once installed, ask the model things like:

> *"What were the top 10 sites I visited yesterday?"*
> *"Find pages I visited last week whose titles mention `kubernetes`."*
> *"How many unique URLs from `github.com` are in my history?"*

## Install

### As a Claude Desktop Extension (one-click)

Grab the latest `chrome-history-mcp.mcpb` from the [Releases](https://github.com/kyletaylored/chrome-history-mcp/releases)
page and double-click it. Claude Desktop's Extensions UI walks you through:

1. **Chrome Profile** — defaults to `Default`. Enter the name shown in Chrome's profile menu (e.g. `Work`), the email signed in to it, or its folder name (`Profile 1`). You can change this later in the extension settings.
2. **Install** — confirms the install and registers the `query-chrome-history` and `list-chrome-profiles` tools.

Requires `uv` on your `PATH` — `brew install uv` on macOS, or see
[astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/).

### In Claude Code

From the cloned repo:

```bash
uv run poe install-cc
```

This runs `claude mcp add chrome-history -- uv run --directory "$PWD" chrome-history-mcp`.
The tool is then available in any Claude Code session.

### Manually (Claude Desktop config)

```json
{
  "mcpServers": {
    "chrome-history": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/chrome-history-mcp", "chrome-history-mcp"]
    }
  }
}
```

Drop that into your Claude Desktop config and restart the app:

| OS | Config path |
|---|---|
| macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Linux | `~/.config/Claude/claude_desktop_config.json` |
| Windows | `%APPDATA%\Claude\claude_desktop_config.json` |

## Usage

```bash
uv run chrome-history-mcp [--profile NAME] [--path FILE] [--verbose]
```

| Flag | Default | Notes |
|---|---|---|
| `--profile` | `Default` | Chrome profile to read by default: its folder name (`Default`, `Profile 1`), the name shown in Chrome's profile menu (`Work`), or its signed-in email. Matching is case-insensitive. Surfaced as a config field when installed as an `.mcpb`. |
| `--path` | _(auto)_ | Full path to a `History` file. Overrides `--profile`. |
| `--verbose` | off | Log snapshot activity + path resolution to stderr. |

### Tools

| Tool | What it does |
|---|---|
| `query-chrome-history` | Runs a read-only SQL query. Takes `sql_statement` and an optional `profile` (folder name, display name, or email); without `profile` it queries the configured one. |
| `list-chrome-profiles` | Lists every Chrome profile on the machine with its folder name, display name, signed-in email, whether it has history, and which one is the default. |

Profile names and emails come from the `Local State` file in Chrome's user data folder (the parent of the profile folders below). You never need to look up a profile's folder name yourself: ask Claude something like "check my Work profile's history" and it will find the profile.

If you have more than one Chrome profile with history and don't say which one to search, Claude lists them and asks which one(s) you mean, then remembers your choice for the rest of the conversation. To search several, it runs the query once per profile.

If the configured profile doesn't match anything (say, a typo in the setting), the server still starts. Queries that don't pass `profile` return an error listing the available profiles and telling Claude to ask you which to search, rather than guess. The same goes for an ambiguous name, such as `work` matching both "Work" and "work".

Default history-file locations:

| OS | Path |
|---|---|
| macOS | `~/Library/Application Support/Google/Chrome/<profile>/History` |
| Linux | `~/.config/google-chrome/<profile>/History` |
| Windows | `%LOCALAPPDATA%\Google\Chrome\User Data\<profile>\History` |

On macOS 27 and later, only Chrome can read Chrome's data folder by default, so queries fail with "Operation not permitted". macOS checks the app it holds responsible for the server, which for a Claude extension is `uv` rather than Claude; the error message names it. In System Settings > Privacy & Security, first try Files & Folders: turn on **Google Chrome** under that app (the entry appears after the server's first failed read). For an app such as a terminal that is enough, but for `uv` the toggle has no effect, so add uv's real binary under **Full Disk Access** instead, e.g. `/opt/homebrew/Cellar/uv/<version>/bin/uv` for Homebrew's uv (not the `/opt/homebrew/bin/uv` link). Homebrew upgrades change that path, so add the new one after upgrading uv. Then restart the server.

See [Chrome history file location](https://www.foxtonforensics.com/browser-history-examiner/chrome-history-location)
for the full rundown.

### Timestamp format

`last_visit_time` and `visit_time` use Chrome's Webkit timestamps —
microseconds since `1601-01-01 UTC`. To convert to a unix timestamp in SQL:

```sql
SELECT
    url,
    title,
    datetime(last_visit_time / 1000000 - 11644473600, 'unixepoch', 'localtime') AS visited_at
FROM urls
ORDER BY last_visit_time DESC
LIMIT 20;
```

## Development

This repo uses `uv` for dependency management and `poethepoet` for task running.

```bash
uv sync --group dev    # install
uv run poe             # list tasks
```

| Task | What it does |
|---|---|
| `uv run poe test` | Run the pytest suite |
| `uv run poe lint` | `ruff check .` |
| `uv run poe fmt` | `ruff format .` |
| `uv run poe dev` | Run the server locally with `--verbose` |
| `uv run poe inspect` | Launch [MCP Inspector](https://github.com/modelcontextprotocol/inspector) against the server (needs Node.js) |
| `uv run poe smoke` | End-to-end smoke test: spawn the server via stdio and fire 5 canonical queries against your real Chrome history |
| `uv run poe install-cc` | Register with Claude Code in the current scope |
| `uv run poe pack` | Build the `.mcpb` extension bundle (needs `npm i -g @anthropic-ai/mcpb`) |

### Local testing without an LLM

Two complementary options:

**Scripted smoke test (recommended for "does it actually work?").** Spawns
the server via stdio, fires five canonical queries through the MCP
protocol, and prints pass/fail for each. Covers the wire layer plus your
real Chrome history file:

```bash
uv run poe smoke
```

The five queries and what they verify:

| # | What it checks |
|---|---|
| 1 | Both `urls` and `visits` tables are visible (`SELECT name FROM sqlite_master ...`) |
| 2 | Snapshot is non-empty (`SELECT COUNT(*) FROM urls`) |
| 3 | Webkit-timestamp conversion works (recent visits with human-readable `visited` column) |
| 4 | Read-only guarantee — `INSERT` must fail with `readonly database` |
| 5 | Result cap kicks in — `SELECT id, url FROM urls` returns `truncated: true` if you have >1000 rows |

**MCP Inspector (recommended for interactive exploration).** Browser UI
to list tools and invoke them with raw JSON arguments. The Inspector
prints an auth-token URL — use that URL, click **Connect**, leave the
terminal running:

```bash
uv run poe inspect
```

### Releasing

The CI workflow builds and attaches a `.mcpb` to any `v*` tag push:

```bash
git tag v0.1.0
git push --tags
```

After CI succeeds, edit the auto-created GitHub Release to add notes.
Bump the `version` field in `manifest.json` and `pyproject.toml` to
match each new tag.

## License

Apache 2.0 — see [LICENSE](LICENSE).
