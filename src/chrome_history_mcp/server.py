import ctypes
import hashlib
import json
import logging
import os
import platform
import sqlite3
import sys
import tempfile
from contextlib import closing
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from pathlib import Path

import anyio
import click
import mcp.types as types
from mcp.server.lowlevel import Server

logger = logging.getLogger("chrome-history-mcp")

MAX_ROWS = 1000

try:
    __version__ = _pkg_version("chrome-history-mcp")
except PackageNotFoundError:
    __version__ = "0.0.0+dev"


def _default_snapshot_path() -> Path:
    base = Path(tempfile.gettempdir())
    if hasattr(os, "geteuid"):
        return base / f"chrome-history-snapshot-{os.geteuid()}"
    return base / "chrome-history-snapshot"


history_file_original = None
history_file_tmp = str(_default_snapshot_path())
configured_profile = "Default"

# Appended to every error that lists profiles, so the model asks rather than guessing which profile was meant.
ASK_WHICH_PROFILE = "Show these profiles to the user and ask which one(s) to search; don't pick one yourself."


def _macos_responsible_app() -> str | None:
    """The app macOS checks Chrome-data access against for this process.

    That is the "responsible" process, not this one: Claude starts extensions through a helper that hands
    responsibility to the command it runs, so it is usually uv, not Claude or Python. Returns the enclosing
    .app bundle when there is one, since that is what System Settings lists, or None if it can't be found.
    """
    try:
        libc = ctypes.CDLL(None)
        libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
        # Private but long-stable libSystem call; there is no public equivalent.
        responsible = libc.responsibility_get_pid_responsible_for_pid(os.getpid())
        buf = ctypes.create_string_buffer(4096)
        if responsible <= 0 or libproc.proc_pidpath(responsible, buf, len(buf)) <= 0:
            return None
        binary = os.path.realpath(buf.value.decode())
    except (OSError, AttributeError, UnicodeDecodeError) as e:
        logger.debug("Could not resolve the responsible process: %s", e)
        return None
    bundle, sep, _ = binary.partition(".app/")
    return bundle + ".app" if sep else binary


def _check_readable(path: str) -> None:
    # stat() succeeds on files macOS privacy protection blocks, but open() fails
    # with EPERM, which SQLite reports only as "unable to open database file".
    # Probe with a plain open so the real cause reaches the user. Since macOS 27,
    # only Chrome itself may read Chrome's data folder by default.
    try:
        with open(path, "rb"):
            pass
    except PermissionError as e:
        hint = ""
        if platform.system().lower() == "darwin":
            app = _macos_responsible_app() or "the app that launches this server"
            hint = (
                f" macOS is blocking access to Chrome's data. In System Settings > Privacy & Security, allow {app}: "
                "turn on Google Chrome under it in Files & Folders, or, if that has no effect (as with command-line "
                "tools such as uv), add it under Full Disk Access. Then restart the server."
            )
        raise PermissionError(f"Cannot read Chrome file {path}: {e.strerror}.{hint}") from e


def _snapshot_path_for(history_file: str) -> str:
    # The configured profile keeps the historical snapshot path; any other
    # profile queried via the `profile` argument gets its own sibling snapshot.
    if history_file == history_file_original:
        return history_file_tmp
    digest = hashlib.sha256(history_file.encode()).hexdigest()[:12]
    return f"{history_file_tmp}-{digest}"


def _refresh_snapshot(source: str, snapshot: str) -> None:
    _check_readable(source)
    src_mtime = os.stat(source).st_mtime
    try:
        tmp_mtime = os.stat(snapshot).st_mtime
        needs_copy = src_mtime > tmp_mtime
    except FileNotFoundError:
        needs_copy = True

    if not needs_copy:
        logger.debug("Reusing snapshot at %s", snapshot)
        return

    logger.debug("Snapshotting %s -> %s", source, snapshot)
    # Open the source with immutable=1: Chrome holds a write lock that blocks
    # SQLite's backup API from getting a read transaction, causing backup() to
    # spin in SQLITE_BUSY forever. immutable=1 tells SQLite to skip locking
    # entirely. Trade-off: anything still in Chrome's WAL that hasn't been
    # checkpointed is invisible to us — fine for history reconstruction.
    src_uri = Path(source).as_uri() + "?immutable=1"
    with closing(sqlite3.connect(src_uri, uri=True)) as src, closing(sqlite3.connect(snapshot)) as dst:
        src.backup(dst)


async def fetch_from_sqlite(
    sql_statement: str,
    history_file: str | None = None,
) -> list[types.TextContent | types.ImageContent | types.EmbeddedResource]:
    source = history_file or _default_history_file()
    snapshot = _snapshot_path_for(source)
    try:
        _refresh_snapshot(source, snapshot)
    except Exception as e:
        raise RuntimeError(f"Failed to snapshot Chrome history: {e}") from e

    snapshot_uri = Path(snapshot).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(snapshot_uri, uri=True)) as conn:
        c = conn.cursor()
        c.execute(sql_statement)
        column_names = [desc[0] for desc in c.description]
        rows = []
        truncated = False
        for i, row in enumerate(c):
            if i >= MAX_ROWS:
                truncated = True
                break
            rows.append(dict(zip(column_names, row, strict=False)))

    payload = {"row_count": len(rows), "truncated": truncated, "rows": rows}
    return [types.TextContent(type="text", text=json.dumps(payload, default=str))]


def _chrome_user_data_dir() -> Path:
    system = platform.system().lower()
    if system == "windows":
        return Path(os.getenv("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"
    if system == "darwin":
        return Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
    if system == "linux":
        return Path.home() / ".config" / "google-chrome"
    raise RuntimeError(f"Unsupported platform: {system}")


def _default_history_path(profile: str) -> Path:
    return _chrome_user_data_dir() / profile / "History"


def list_profiles(user_data_dir: Path | None = None) -> list[dict]:
    """Chrome profiles in ``user_data_dir``, named as they appear in Chrome's profile menu.

    Names and emails come from the ``profile.info_cache`` section of Chrome's ``Local State`` file. Profile
    folders that contain a History file but are missing from ``Local State`` are still listed, named after
    their folder.
    """
    if user_data_dir is None:
        user_data_dir = _chrome_user_data_dir()

    info_cache: dict = {}
    local_state = user_data_dir / "Local State"
    try:
        _check_readable(str(local_state))
        info_cache = json.loads(local_state.read_text(encoding="utf-8")).get("profile", {}).get("info_cache", {})
    except FileNotFoundError:
        pass
    except (ValueError, AttributeError) as e:
        logger.warning("Ignoring unparseable %s: %s", local_state, e)

    directories = set(info_cache) if isinstance(info_cache, dict) else set()
    try:
        directories.update(p.parent.name for p in user_data_dir.glob("*/History"))
    except OSError as e:
        logger.debug("Could not scan %s for profiles: %s", user_data_dir, e)

    profiles = []
    for directory in sorted(directories, key=lambda d: (d != "Default", d)):
        meta = info_cache.get(directory) if isinstance(info_cache, dict) else None
        meta = meta if isinstance(meta, dict) else {}
        history_path = user_data_dir / directory / "History"
        profiles.append(
            {
                "directory": directory,
                "name": meta.get("name") or directory,
                "email": meta.get("user_name") or None,
                "history_path": str(history_path),
                "has_history": history_path.exists(),
            }
        )
    return profiles


def _describe_profile(profile: dict) -> str:
    details = [f'"{profile["name"]}"'] if profile["name"] != profile["directory"] else []
    if profile["email"]:
        details.append(profile["email"])
    return f"{profile['directory']} ({', '.join(details)})" if details else profile["directory"]


def resolve_profile(query: str, profiles: list[dict]) -> dict:
    """Find the profile matching ``query`` by folder name, display name, or signed-in email.

    An exact folder name wins, then a unique exact name or email, then a unique case-insensitive match.
    """
    query = query.strip()
    for profile in profiles:
        if profile["directory"] == query:
            return profile

    exact = [p for p in profiles if query in (p["name"], p["email"])]
    if len(exact) == 1:
        return exact[0]

    needle = query.casefold()
    matches = exact or [
        p
        for p in profiles
        if needle in {p["directory"].casefold(), p["name"].casefold(), (p["email"] or "").casefold()}
    ]
    if len(matches) == 1:
        return matches[0]
    if matches:
        options = "; ".join(_describe_profile(p) for p in matches)
        raise ValueError(
            f"Chrome profile {query!r} is ambiguous: it matches {options}. {ASK_WHICH_PROFILE} "
            "Then pass the chosen profile's folder name."
        )
    available = "; ".join(_describe_profile(p) for p in profiles) or "none found"
    raise ValueError(f"No Chrome profile matches {query!r}. Available profiles: {available}. {ASK_WHICH_PROFILE}")


def _history_file_for_profile(query: str) -> str:
    profile = resolve_profile(query, list_profiles())
    if not profile["has_history"]:
        raise ValueError(f"Chrome profile {_describe_profile(profile)} has no History file yet.")
    return profile["history_path"]


def _default_history_file() -> str:
    """History file of the configured profile.

    A profile that didn't match at startup is resolved again here, so a typo in the setting surfaces as a tool
    error Claude can show the user (with the available profiles) instead of a server that never starts.
    """
    global history_file_original
    if history_file_original is None:
        try:
            history_file_original = _history_file_for_profile(configured_profile)
        except ValueError as e:
            raise ValueError(
                f"The configured Chrome profile doesn't match. {e} Pass each profile the user picks as `profile`, "
                "or suggest they change the Chrome Profile setting."
            ) from e
    return history_file_original


async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="query-chrome-history",
            description=(
                "Run a read-only SQL query against a snapshot of Chrome's History DB. "
                "Connection is opened read-only — INSERT/UPDATE/DELETE will fail. "
                f"Results are capped at {MAX_ROWS} rows; the payload includes "
                "`row_count` and a `truncated` flag. "
                "Queries the configured Chrome profile unless `profile` is given. "
                "Unless the user has named a profile, call list-chrome-profiles first: if more than one profile "
                "has history, show them to the user and ask which one(s) to search before querying, and reuse "
                "that choice for the rest of the conversation. To search several profiles, run the query once "
                "per profile. "
                "Timestamps (last_visit_time, visit_time) use Chrome's WebKit format: "
                "microseconds since 1601-01-01 UTC — NOT Unix epoch. "
                "Always convert them in your SQL using: "
                "datetime(column / 1000000 - 11644473600, 'unixepoch') "
                "(11644473600 is the number of seconds between 1601-01-01 and 1970-01-01). "
                "Example: SELECT url, datetime(last_visit_time/1000000 - 11644473600, 'unixepoch') "
                "AS last_visit FROM urls ORDER BY last_visit_time DESC LIMIT 10;\n\n"
                "Available tables:\n\n"
                "CREATE TABLE urls(id INTEGER PRIMARY KEY AUTOINCREMENT, url LONGVARCHAR, "
                "title LONGVARCHAR, visit_count INTEGER DEFAULT 0 NOT NULL, "
                "typed_count INTEGER DEFAULT 0 NOT NULL, last_visit_time INTEGER NOT NULL, "
                "hidden INTEGER DEFAULT 0 NOT NULL);\n"
                "CREATE INDEX urls_url_index ON urls (url);\n\n"
                "CREATE TABLE visits(id INTEGER PRIMARY KEY AUTOINCREMENT, url INTEGER NOT NULL, "
                "visit_time INTEGER NOT NULL, from_visit INTEGER, transition INTEGER DEFAULT 0 NOT NULL, "
                "segment_id INTEGER, visit_duration INTEGER DEFAULT 0 NOT NULL, "
                "incremented_omnibox_typed_score BOOLEAN DEFAULT FALSE NOT NULL, "
                "opener_visit INTEGER, originator_cache_guid TEXT, originator_visit_id INTEGER, "
                "originator_from_visit INTEGER, originator_opener_visit INTEGER, "
                "is_known_to_sync BOOLEAN DEFAULT FALSE NOT NULL, "
                "consider_for_ntp_most_visited BOOLEAN DEFAULT FALSE NOT NULL, "
                "external_referrer_url TEXT, visited_link_id INTEGER, app_id TEXT);\n"
                "CREATE INDEX visits_url_index ON visits (url);\n"
                "CREATE INDEX visits_from_index ON visits (from_visit);\n"
                "CREATE INDEX visits_time_index ON visits (visit_time);\n"
                "CREATE INDEX visits_originator_id_index ON visits (originator_visit_id);"
            ),
            inputSchema={
                "type": "object",
                "required": ["sql_statement"],
                "properties": {
                    "sql_statement": {
                        "type": "string",
                        "description": "Read-only SQL statement to execute against the snapshot.",
                    },
                    "profile": {
                        "type": "string",
                        "description": (
                            "Chrome profile to query: its folder name (e.g. 'Profile 1'), the name shown in "
                            "Chrome's profile menu (e.g. 'Work'), or its signed-in email. Omit to use the "
                            "configured profile."
                        ),
                    },
                },
            },
        ),
        types.Tool(
            name="list-chrome-profiles",
            description=(
                "List the Chrome profiles on this machine: folder name, the name shown in Chrome's profile "
                "menu, signed-in email, whether it has any history, and which one query-chrome-history uses "
                "by default. Pass any of these identifiers as `profile` to query-chrome-history. When the user "
                "hasn't said which profile to search and more than one has history, show them this list and ask."
            ),
            inputSchema={"type": "object", "properties": {}},
        ),
    ]


async def call_tool(
    name: str, arguments: dict
) -> list[types.TextContent | types.ImageContent | types.EmbeddedResource]:
    if name == "list-chrome-profiles":
        payload: dict = {}
        try:
            _default_history_file()
        except ValueError:
            # Fixed text rather than the exception message: the profiles below already say what's available.
            payload["default_profile_error"] = (
                f"The configured Chrome profile {configured_profile!r} doesn't match any profile listed here. "
                f"{ASK_WHICH_PROFILE} Pass each one they pick as `profile`, or suggest they change the Chrome "
                "Profile setting."
            )
        payload["profiles"] = [
            {
                "directory": p["directory"],
                "name": p["name"],
                "email": p["email"],
                "has_history": p["has_history"],
                "is_default": p["history_path"] == history_file_original,
            }
            for p in list_profiles()
        ]
        return [types.TextContent(type="text", text=json.dumps(payload))]
    if name != "query-chrome-history":
        raise ValueError(f"Unknown tool: {name}")
    if "sql_statement" not in arguments:
        raise ValueError("Missing required argument 'sql_statement'")
    history_file = _history_file_for_profile(arguments["profile"]) if arguments.get("profile") else None
    return await fetch_from_sqlite(sql_statement=arguments["sql_statement"], history_file=history_file)


@click.command()
@click.option(
    "--path",
    required=False,
    default=None,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Full path to the Chrome History sqlite file. Overrides --profile.",
)
@click.option(
    "--profile",
    required=False,
    default="Default",
    show_default=True,
    help=(
        'Chrome profile: folder name (e.g. "Default", "Profile 1"), the name shown in Chrome\'s profile menu, '
        "or its signed-in email. Ignored if --path is provided."
    ),
)
@click.option(
    "--verbose",
    is_flag=True,
    default=False,
    help="Log snapshot activity and path resolution to stderr.",
)
def main(path: Path | None, profile: str, verbose: bool) -> int:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.WARNING,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    app = Server("chrome-history-mcp", version=__version__)
    app.call_tool()(call_tool)
    app.list_tools()(list_tools)

    global history_file_original, configured_profile
    configured_profile = profile
    if path is None:
        path = _default_history_path(profile)
        if not path.exists():
            # Don't refuse to start: Claude only shows a startup failure as a disconnected server. Leave the
            # profile unresolved and let queries report the mismatch along with the available profiles.
            try:
                path = Path(_history_file_for_profile(profile))
            except (ValueError, OSError) as e:
                logger.warning("Chrome profile %r not found; queries without `profile` will fail: %s", profile, e)
                path = None
        logger.debug("Resolved history path for profile %r: %s", profile, path)

    history_file_original = str(path) if path else None
    logger.debug("Using snapshot path %s", history_file_tmp)

    from mcp.server.stdio import stdio_server

    async def arun():
        async with stdio_server() as (read_stream, write_stream):
            await app.run(read_stream, write_stream, app.create_initialization_options())

    anyio.run(arun)

    return 0
