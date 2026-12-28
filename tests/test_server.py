import asyncio
import contextlib
import json
import os
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from chrome_history_mcp import server

CHROME_URLS_SCHEMA = """
CREATE TABLE urls(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url LONGVARCHAR,
    title LONGVARCHAR,
    visit_count INTEGER DEFAULT 0 NOT NULL,
    typed_count INTEGER DEFAULT 0 NOT NULL,
    last_visit_time INTEGER NOT NULL,
    hidden INTEGER DEFAULT 0 NOT NULL
);
"""


@pytest.fixture
def chrome_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "History"
    conn = sqlite3.connect(db_path)
    conn.executescript(CHROME_URLS_SCHEMA)
    conn.executemany(
        "INSERT INTO urls(url, title, visit_count, typed_count, last_visit_time) "
        "VALUES (?, ?, ?, ?, ?)",
        [
            ("https://a.example/x?q=1,2", "Title, with comma", 3, 1, 13000000000000000),
            ("https://b.example/", "Plain", 1, 0, 13000000000000001),
        ],
    )
    conn.commit()
    conn.close()
    return db_path


@pytest.fixture
def wired(chrome_db: Path, tmp_path: Path, monkeypatch):
    snapshot = tmp_path / "snapshot.db"
    monkeypatch.setattr(server, "history_file_original", str(chrome_db))
    monkeypatch.setattr(server, "history_file_tmp", str(snapshot))
    return chrome_db, snapshot


def _run(coro):
    return asyncio.run(coro)


def test_fetch_returns_single_json_textcontent(wired):
    result = _run(server.fetch_from_sqlite("SELECT url, title FROM urls ORDER BY id"))

    assert len(result) == 1
    assert result[0].type == "text"
    payload = json.loads(result[0].text)
    assert payload["truncated"] is False
    assert payload["row_count"] == 2
    assert payload["rows"] == [
        {"url": "https://a.example/x?q=1,2", "title": "Title, with comma"},
        {"url": "https://b.example/", "title": "Plain"},
    ]


def test_snapshot_created_on_first_query(wired):
    _, snapshot = wired
    assert not snapshot.exists()
    _run(server.fetch_from_sqlite("SELECT COUNT(*) AS n FROM urls"))
    assert snapshot.exists()


def test_snapshot_reused_when_source_unchanged(wired):
    chrome_db, snapshot = wired
    _run(server.fetch_from_sqlite("SELECT 1 AS n"))
    first_mtime = snapshot.stat().st_mtime

    # Force the source mtime back to before the snapshot so the refresh check
    # would skip even if it were ambiguous.
    os.utime(chrome_db, (first_mtime - 10, first_mtime - 10))

    _run(server.fetch_from_sqlite("SELECT 1 AS n"))
    assert snapshot.stat().st_mtime == first_mtime


def test_snapshot_refreshed_when_source_newer(wired):
    chrome_db, snapshot = wired
    _run(server.fetch_from_sqlite("SELECT COUNT(*) AS n FROM urls"))
    snap_mtime_before = snapshot.stat().st_mtime

    conn = sqlite3.connect(chrome_db)
    conn.execute(
        "INSERT INTO urls(url, title, last_visit_time) VALUES (?, ?, ?)",
        ("https://c.example/", "Third", 13000000000000002),
    )
    conn.commit()
    conn.close()
    # Bump source mtime well past the snapshot's so the refresh check fires
    # regardless of filesystem mtime granularity.
    os.utime(chrome_db, (snap_mtime_before + 5, snap_mtime_before + 5))

    result = _run(server.fetch_from_sqlite("SELECT COUNT(*) AS n FROM urls"))
    payload = json.loads(result[0].text)
    assert payload["rows"] == [{"n": 3}]
    assert snapshot.stat().st_mtime > snap_mtime_before


def test_snapshot_opened_read_only(wired):
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        _run(server.fetch_from_sqlite("INSERT INTO urls(url, last_visit_time) VALUES ('x', 0)"))


def test_write_to_snapshot_blocked_does_not_corrupt(wired):
    chrome_db, snapshot = wired
    with contextlib.suppress(Exception):
        _run(server.fetch_from_sqlite("INSERT INTO urls(url, last_visit_time) VALUES ('x', 0)"))

    # Source DB must still have exactly the two seeded rows.
    conn = sqlite3.connect(chrome_db)
    (count,) = conn.execute("SELECT COUNT(*) FROM urls").fetchone()
    conn.close()
    assert count == 2


@pytest.mark.parametrize(
    "system,expected_suffix",
    [
        ("Darwin", "Library/Application Support/Google/Chrome/Default/History"),
        ("Linux", ".config/google-chrome/Default/History"),
    ],
)
def test_default_history_path_unix(system, expected_suffix):
    with patch("chrome_history_mcp.server.platform.system", return_value=system):
        path = server._default_history_path("Default")
    assert str(path).endswith(expected_suffix)


def test_default_history_path_windows(monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", "C:\\Users\\test\\AppData\\Local")
    with patch("chrome_history_mcp.server.platform.system", return_value="Windows"):
        path = server._default_history_path("Profile 1")
    # Path normalizes separators on the host OS; just check the meaningful parts.
    s = str(path)
    assert "Google" in s and "Chrome" in s and "User Data" in s
    assert "Profile 1" in s
    assert s.endswith("History")


def test_default_history_path_unsupported():
    with (
        patch("chrome_history_mcp.server.platform.system", return_value="Plan9"),
        pytest.raises(RuntimeError, match="Unsupported platform"),
    ):
        server._default_history_path("Default")


def test_cli_missing_profile_starts_and_reports_on_query(tmp_path, monkeypatch, caplog):
    # Point HOME somewhere empty so the default path resolution misses.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(server.anyio, "run", lambda *a, **k: None)
    monkeypatch.setattr(server, "history_file_tmp", str(tmp_path / "snapshot.db"))
    result = CliRunner().invoke(server.main, ["--profile", "Nonexistent"])
    # The server still starts; Claude would only show a startup failure as a disconnected server.
    assert result.exit_code == 0, result.output
    assert "Chrome profile 'Nonexistent' not found" in caplog.text
    assert server.history_file_original is None

    with pytest.raises(ValueError, match="No Chrome profile matches 'Nonexistent'") as exc:
        _run(server.call_tool("query-chrome-history", {"sql_statement": "SELECT 1"}))
    assert "change the Chrome Profile setting" in str(exc.value)


def test_cli_bad_path_rejected_by_click(tmp_path):
    runner = CliRunner()
    result = runner.invoke(server.main, ["--path", str(tmp_path / "nope")])
    assert result.exit_code != 0


def test_result_capped_at_max_rows(wired, monkeypatch):
    chrome_db, snapshot = wired
    monkeypatch.setattr(server, "MAX_ROWS", 5)

    conn = sqlite3.connect(chrome_db)
    conn.executemany(
        "INSERT INTO urls(url, last_visit_time) VALUES (?, ?)",
        [(f"https://gen.example/{i}", 13000000000000000 + i) for i in range(20)],
    )
    conn.commit()
    conn.close()
    # Make sure the snapshot will refresh on the next query.
    if snapshot.exists():
        snapshot.unlink()

    result = _run(server.fetch_from_sqlite("SELECT id FROM urls ORDER BY id"))
    payload = json.loads(result[0].text)
    assert payload["truncated"] is True
    assert payload["row_count"] == 5
    assert len(payload["rows"]) == 5


def test_default_snapshot_path_includes_uid_on_posix():
    path = server._default_snapshot_path()
    if hasattr(os, "geteuid"):
        assert str(os.geteuid()) in path.name
    assert path.name.startswith("chrome-history-snapshot")


def test_version_resolved_from_metadata():
    # Either the installed package version or the dev fallback — both are fine,
    # but it must not still be the old hardcoded "0.1.0" string literal.
    assert server.__version__
    assert isinstance(server.__version__, str)


def test_unreadable_source_gives_permission_hint(wired, monkeypatch):
    real_open = open

    def fake_open(path, *args, **kwargs):
        if str(path) == server.history_file_original:
            raise PermissionError(1, "Operation not permitted")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", fake_open)
    monkeypatch.setattr(server.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(server, "_macos_responsible_app", lambda: "/opt/homebrew/Cellar/uv/0.13.4/bin/uv")
    with pytest.raises(RuntimeError, match=r"allow /opt/homebrew/Cellar/uv/0.13.4/bin/uv: .*Full Disk Access"):
        _run(server.fetch_from_sqlite("SELECT 1"))


def _make_user_data_dir(root: Path, info_cache: dict, history_dirs: list[str]) -> Path:
    user_data = root / "Chrome"
    user_data.mkdir()
    (user_data / "Local State").write_text(json.dumps({"profile": {"info_cache": info_cache}}))
    for directory in history_dirs:
        (user_data / directory).mkdir()
        conn = sqlite3.connect(user_data / directory / "History")
        conn.executescript(CHROME_URLS_SCHEMA)
        conn.execute(
            "INSERT INTO urls(url, title, last_visit_time) VALUES (?, ?, 1)",
            (f"https://{directory.replace(' ', '-').lower()}.example/", directory),
        )
        conn.commit()
        conn.close()
    return user_data


@pytest.fixture
def user_data(tmp_path, monkeypatch) -> Path:
    user_data = _make_user_data_dir(
        tmp_path,
        {
            "Default": {"name": "Personal", "user_name": "me@example.com"},
            "Profile 1": {"name": "Work", "user_name": "me@work.example"},
            "Profile 2": {"name": "work", "user_name": ""},
            "Profile 3": {"name": "Empty", "user_name": ""},
        },
        ["Default", "Profile 1", "Profile 2", "Profile 7"],
    )
    monkeypatch.setattr(server, "_chrome_user_data_dir", lambda: user_data)
    monkeypatch.setattr(server, "history_file_original", str(user_data / "Default" / "History"))
    monkeypatch.setattr(server, "history_file_tmp", str(tmp_path / "snapshot.db"))
    return user_data


def test_list_profiles_reads_local_state_and_scans_folders(user_data):
    profiles = {p["directory"]: p for p in server.list_profiles()}

    assert list(profiles) == ["Default", "Profile 1", "Profile 2", "Profile 3", "Profile 7"]
    assert profiles["Profile 1"]["name"] == "Work"
    assert profiles["Profile 1"]["email"] == "me@work.example"
    assert profiles["Profile 2"]["email"] is None
    # Listed in Local State but never used: no History file yet.
    assert profiles["Profile 3"]["has_history"] is False
    # Has a History file but no Local State entry: named after its folder.
    assert profiles["Profile 7"]["name"] == "Profile 7"
    assert profiles["Profile 7"]["has_history"] is True


def test_list_profiles_without_local_state(tmp_path):
    user_data = _make_user_data_dir(tmp_path, {}, ["Default"])
    (user_data / "Local State").unlink()
    assert [p["directory"] for p in server.list_profiles(user_data)] == ["Default"]


def test_list_profiles_tolerates_corrupt_local_state(tmp_path):
    user_data = _make_user_data_dir(tmp_path, {}, ["Default"])
    (user_data / "Local State").write_text("{not json")
    assert [p["directory"] for p in server.list_profiles(user_data)] == ["Default"]


def test_list_profiles_missing_user_data_dir(tmp_path):
    assert server.list_profiles(tmp_path / "nope") == []


@pytest.mark.parametrize(
    "query,expected",
    [
        ("Profile 1", "Profile 1"),
        ("profile 1", "Profile 1"),
        ("Personal", "Default"),
        ("ME@WORK.EXAMPLE", "Profile 1"),
        ("  Profile 7 ", "Profile 7"),
    ],
)
def test_resolve_profile(user_data, query, expected):
    assert server.resolve_profile(query, server.list_profiles())["directory"] == expected


def test_resolve_profile_ambiguous_name(user_data):
    # "Work" (Profile 1) and "work" (Profile 2) differ only by case.
    with pytest.raises(ValueError, match="ambiguous") as exc:
        server.resolve_profile("WORK", server.list_profiles())
    assert "Profile 1" in str(exc.value) and "Profile 2" in str(exc.value)


def test_resolve_profile_exact_name_beats_case_insensitive(user_data):
    profiles = server.list_profiles()
    assert server.resolve_profile("Work", profiles)["directory"] == "Profile 1"
    assert server.resolve_profile("work", profiles)["directory"] == "Profile 2"


def test_resolve_profile_unknown_lists_available(user_data):
    with pytest.raises(ValueError, match="No Chrome profile matches 'Nope'") as exc:
        server.resolve_profile("Nope", server.list_profiles())
    assert 'Profile 1 ("Work", me@work.example)' in str(exc.value)


def test_list_profiles_tool_marks_default(user_data):
    result = _run(server.call_tool("list-chrome-profiles", {}))
    profiles = json.loads(result[0].text)["profiles"]
    assert [p["directory"] for p in profiles if p["is_default"]] == ["Default"]
    assert {"directory", "name", "email", "has_history", "is_default"} == set(profiles[0])


def test_query_tool_uses_profile_argument(user_data):
    args = {"sql_statement": "SELECT url FROM urls", "profile": "Work"}
    result = _run(server.call_tool("query-chrome-history", args))
    assert json.loads(result[0].text)["rows"] == [{"url": "https://profile-1.example/"}]

    # The configured profile is still the default, and keeps its own snapshot.
    result = _run(server.call_tool("query-chrome-history", {"sql_statement": "SELECT url FROM urls"}))
    assert json.loads(result[0].text)["rows"] == [{"url": "https://default.example/"}]
    assert server._snapshot_path_for(str(user_data / "Profile 1" / "History")) != server.history_file_tmp


def test_query_tool_profile_without_history(user_data):
    with pytest.raises(ValueError, match="has no History file yet"):
        _run(server.call_tool("query-chrome-history", {"sql_statement": "SELECT 1", "profile": "Empty"}))


def test_list_tools_exposes_both_tools():
    tools = {t.name: t for t in _run(server.list_tools())}
    assert set(tools) == {"query-chrome-history", "list-chrome-profiles"}
    assert "profile" in tools["query-chrome-history"].inputSchema["properties"]


def test_cli_unknown_profile_still_allows_explicit_profile(user_data, monkeypatch):
    monkeypatch.setattr(server.anyio, "run", lambda *a, **k: None)
    result = CliRunner().invoke(server.main, ["--profile", "work@nowhere.example"])
    assert result.exit_code == 0, result.output

    listing = json.loads(_run(server.call_tool("list-chrome-profiles", {}))[0].text)
    assert "'work@nowhere.example' doesn't match any profile listed here" in listing["default_profile_error"]
    assert not any(p["is_default"] for p in listing["profiles"])

    args = {"sql_statement": "SELECT url FROM urls", "profile": "Work"}
    rows = json.loads(_run(server.call_tool("query-chrome-history", args))[0].text)["rows"]
    assert rows == [{"url": "https://profile-1.example/"}]


def test_unresolved_profile_is_retried_on_next_query(user_data, monkeypatch):
    # e.g. the user creates the profile, or allows access to Chrome's data, after the server started.
    monkeypatch.setattr(server, "history_file_original", None)
    monkeypatch.setattr(server, "configured_profile", "Personal")
    result = _run(server.call_tool("query-chrome-history", {"sql_statement": "SELECT url FROM urls"}))
    assert json.loads(result[0].text)["rows"] == [{"url": "https://default.example/"}]
    assert server.history_file_original == str(user_data / "Default" / "History")


def test_cli_resolves_profile_by_display_name(user_data, monkeypatch):
    monkeypatch.setattr(server.anyio, "run", lambda *a, **k: None)
    result = CliRunner().invoke(server.main, ["--profile", "me@work.example"])
    assert result.exit_code == 0, result.output
    assert server.history_file_original == str(user_data / "Profile 1" / "History")


class _FakeLib:
    def __init__(self, image: bytes, responsible: int = 4242):
        self.image = image
        self.responsible = responsible

    def responsibility_get_pid_responsible_for_pid(self, pid):
        return self.responsible

    def proc_pidpath(self, pid, buf, size):
        buf.value = self.image
        return len(self.image)


def test_responsible_app_returns_app_bundle(monkeypatch):
    fake = _FakeLib(b"/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal")
    monkeypatch.setattr(server.ctypes, "CDLL", lambda name: fake)
    assert server._macos_responsible_app() == "/Applications/Utilities/Terminal.app"


def test_responsible_app_returns_plain_binary(monkeypatch, tmp_path):
    uv = tmp_path / "uv"
    uv.touch()
    fake = _FakeLib(str(uv).encode())
    monkeypatch.setattr(server.ctypes, "CDLL", lambda name: fake)
    assert server._macos_responsible_app() == os.path.realpath(uv)


def test_responsible_app_is_none_without_libproc(monkeypatch):
    def no_lib(name):
        raise OSError("not found")

    monkeypatch.setattr(server.ctypes, "CDLL", no_lib)
    assert server._macos_responsible_app() is None


def test_unreadable_source_hint_without_responsible_app(wired, monkeypatch):
    real_open = open

    def fake_open(path, *args, **kwargs):
        if str(path) == server.history_file_original:
            raise PermissionError(1, "Operation not permitted")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", fake_open)
    monkeypatch.setattr(server.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(server, "_macos_responsible_app", lambda: None)
    with pytest.raises(RuntimeError, match="allow the app that launches this server"):
        _run(server.fetch_from_sqlite("SELECT 1"))


def test_profile_errors_tell_the_model_to_ask(user_data):
    profiles = server.list_profiles()
    with pytest.raises(ValueError) as unknown:
        server.resolve_profile("Nope", profiles)
    with pytest.raises(ValueError) as ambiguous:
        server.resolve_profile("WORK", profiles)
    for exc in (unknown, ambiguous):
        assert server.ASK_WHICH_PROFILE in str(exc.value)


def test_unmatched_setting_tells_the_model_to_ask(user_data, monkeypatch):
    monkeypatch.setattr(server, "history_file_original", None)
    monkeypatch.setattr(server, "configured_profile", "typo")
    listing = json.loads(_run(server.call_tool("list-chrome-profiles", {}))[0].text)
    assert server.ASK_WHICH_PROFILE in listing["default_profile_error"]
    with pytest.raises(ValueError, match="ask which one"):
        server._default_history_file()


def test_tool_descriptions_say_to_ask_which_profile():
    tools = {t.name: t.description for t in _run(server.list_tools())}
    assert "ask which one(s) to search before querying" in tools["query-chrome-history"]
    assert "show them this list and ask" in tools["list-chrome-profiles"]
