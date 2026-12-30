# Chrome History MCP

[![Latest release](https://img.shields.io/github/v/release/kyletaylored/chrome-history-mcp)](https://github.com/kyletaylored/chrome-history-mcp/releases/latest)
[![CI](https://github.com/kyletaylored/chrome-history-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/kyletaylored/chrome-history-mcp/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/github/license/kyletaylored/chrome-history-mcp)](LICENSE)

**Ask Claude about your Chrome browsing history.** Chrome History MCP is a local [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server that lets Claude Desktop, Claude Code and other MCP clients answer questions from your Google Chrome history, using read-only SQL on a snapshot that stays on your machine. Useful for activity reconstruction, time-tracking backfill, "what did I research last week," and similar workflows.

**Website:** [kyletaylored.com/chrome-history-mcp](https://kyletaylored.com/chrome-history-mcp/) · **Download:** [latest `.mcpb` for Claude Desktop](https://github.com/kyletaylored/chrome-history-mcp/releases/latest/download/chrome-history-mcp.mcpb)

- **Lock-safe snapshots** via SQLite's online backup API, so it runs while Chrome is open.
- **Read-only by construction**: the snapshot is opened with `mode=ro`, so any `INSERT`/`UPDATE`/`DELETE` the LLM might emit fails at the SQLite layer.
- **Every Chrome profile**: pick one by its display name, email or folder, and Claude asks which to search when you have several.
- **Result cap** at 1000 rows with a `truncated` flag, so unbounded queries don't blow up the response.
- **Two tools**: `query-chrome-history`, with the `urls` + `visits` schema inlined in its description so the LLM has what it needs to write SQL, and `list-chrome-profiles`.
- **Stays local**: the snapshot lives in your system tempdir under your UID. Only the rows a query returns are shared with your AI assistant.
- **Cross-platform**: macOS, Windows and Linux.

![Chrome History MCP: ask Claude about your Chrome history](site/public/og.png)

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

Requires `uv` on your `PATH` — `brew install uv` on macOS, or see [astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/).

### As an unpacked extension (if double-click installs are blocked)

Some organizations stop Claude Desktop from installing extensions by double-click. You can install the same extension from a folder instead:

1. Download [`chrome-history-mcp.mcpb`](https://github.com/kyletaylored/chrome-history-mcp/releases/latest/download/chrome-history-mcp.mcpb).
2. Unzip it into a folder (a `.mcpb` file is a zip archive). On Windows, rename it to `.zip` and choose **Extract All**.

   ```bash
   unzip ~/Downloads/chrome-history-mcp.mcpb -d ~/Downloads/chrome-history-mcp
   ```

3. In Claude Desktop, open **Settings › Extensions › Advanced settings** and, under **Extension developer**, click **Install unpacked extension**.
4. Choose the folder you unzipped, the one that contains `manifest.json`. Claude copies it into its own extensions folder, so you can delete the unzipped copy afterwards.

### In Claude Code

One command registers the server for all your projects. `uvx` runs it straight from GitHub, so there's nothing to clone:

```bash
claude mcp add --scope user chrome-history -- uvx --from git+https://github.com/kyletaylored/chrome-history-mcp chrome-history-mcp
```

Start a new Claude Code session to use it. To pin a release, add its tag to the URL, e.g. `git+https://github.com/kyletaylored/chrome-history-mcp@v0.3.0`. The [website](https://kyletaylored.com/chrome-history-mcp/#claude-code) also has a prompt you can paste into Claude Code to have it do the setup and check the connection.

From a clone of the repo, `uv run poe install-cc` registers your working copy instead.

### Manually (Claude Desktop or another MCP client)

```json
{
  "mcpServers": {
    "chrome-history": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/kyletaylored/chrome-history-mcp", "chrome-history-mcp"]
    }
  }
}
```

Desktop apps don't always see your shell's `PATH`; if the client can't find `uvx`, replace it with the full path that `command -v uvx` prints. To read a profile other than Default, add `"--profile", "Work"` to `args`. For Claude Desktop, drop that into its config and restart the app:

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

On macOS 27 and later, only Chrome can read Chrome's data folder by default, so queries fail with "Operation not permitted". macOS checks the app it holds responsible for the server, and the error message names it: `uv` for the Claude Desktop extension, `uvx` for the manual config, or the app you run Claude Code in. In System Settings > Privacy & Security, first try Files & Folders: turn on **Google Chrome** under that app (the entry appears after the server's first failed read). For an app such as a terminal that is enough, but for `uv` or `uvx` the toggle has no effect, so add the program under **Full Disk Access** instead. Full Disk Access needs the real file, not a link such as Homebrew's `/opt/homebrew/bin/uv`, so get its path with `realpath "$(command -v uv)"` (or `uvx`); if you have more than one uv installed, go by the path in the error. In the Full Disk Access file picker, press ⌘⇧G to paste the path. The path can change when uv is upgraded, so add the new one if the error comes back. Then restart the server.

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

### Website

The marketing site at [kyletaylored.com/chrome-history-mcp](https://kyletaylored.com/chrome-history-mcp/) is a static [Astro](https://astro.build) site in `site/`. The `pages` workflow builds it on every pull request that touches it and deploys it to GitHub Pages on pushes to `main`. It reads the version number from `manifest.json`, so a release bump updates the site too.

```bash
cd site
npm ci
npm run dev       # local preview at http://localhost:4321/chrome-history-mcp/
npm run build     # static output in site/dist
npm run og        # re-render public/og.png from og/og.html (needs Google Chrome)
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
