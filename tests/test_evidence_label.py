"""Evidence label: what the caller reported about a fix, computed at read time.

The server never runs a verification command, so ``server_checked`` is always
false. The label is derived from the stored episode columns
``verification_command`` and ``verification_output`` (after redaction), so rows
written before the label existed are labelled the same way as new ones.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

import pytest

LEVELS = ("none", "command_reported", "output_reported", "command_and_output_reported")

# One case per level: (level, verification_command, verification_output, scope, error).
CASES = (
    ("none", "", "", "ev-none", "ModuleNotFoundError: No module named 'alpha_widget'"),
    (
        "command_reported",
        "pytest -q tests/test_beta.py",
        "",
        "ev-cmd",
        "KeyError: 'beta_config_section'",
    ),
    (
        "output_reported",
        "",
        "3 passed in 0.12s",
        "ev-out",
        "ZeroDivisionError: division by zero in gamma_ratio",
    ),
    (
        "command_and_output_reported",
        "make check-delta",
        "all delta checks passed",
        "ev-both",
        "PermissionError: [Errno 13] Permission denied: '/srv/delta/lockfile'",
    ),
)


@pytest.fixture()
def memory_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    base = tmp_path / "mem"
    monkeypatch.setenv("ISSUE_MEMORY_HOME", str(base / "share"))
    monkeypatch.setenv(
        "ISSUE_MEMORY_DB_PATH", str(base / "share" / "issue_memory.sqlite3")
    )
    monkeypatch.setenv("ISSUE_MEMORY_STATE_DIR", str(base / "state"))
    monkeypatch.setenv("ISSUE_MEMORY_BACKUP_DIR", str(base / "share" / "backups"))
    monkeypatch.setenv("ISSUE_MEMORY_LOG_DIR", str(base / "state" / "log"))
    monkeypatch.setenv("ISSUE_MEMORY_ENABLE_DENSE_RETRIEVAL", "0")
    monkeypatch.setenv("ISSUE_MEMORY_ENABLE_STRATEGY_BANDIT", "0")
    monkeypatch.delenv("ISSUE_MEMORY_WINDOWS_BACKUP_TARGET", raising=False)
    return base


def _record(
    app: Any, *, scope: str, error: str, command: str = "", output: str = ""
) -> dict[str, Any]:
    return app.issue_record_resolution(
        title=f"Fix for {error[:40]}",
        raw_error=error,
        canonical_fix="Apply the documented fix.",
        prevention_rule="Check the precondition first.",
        project_scope=scope,
        verification_command=command,
        verification_output=output,
    )


def _raw_episode(
    pattern_id: int, variant_id: int | None, command: str, output: str
) -> int:
    """Insert an episode with raw SQL, bypassing every application code path."""
    conn = sqlite3.connect(os.environ["ISSUE_MEMORY_DB_PATH"])
    try:
        cur = conn.execute(
            "INSERT INTO issue_episodes(pattern_id, variant_id, verification_command, "
            "verification_output, created_at, resolved_at) "
            "VALUES (?, ?, ?, ?, '2025-01-01T00:00:00+00:00', '2025-01-01T00:00:00+00:00')",
            (pattern_id, variant_id, command, output),
        )
        conn.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("command", "output", "expected"),
    [
        ("", "", "none"),
        ("   \n\t", " \r\n", "none"),
        (None, None, "none"),
        ("pytest", "", "command_reported"),
        ("", "ok", "output_reported"),
        ("pytest", "ok", "command_and_output_reported"),
        ("pytest", "[REDACTED]", "command_and_output_reported"),
    ],
)
def test_evidence_level_from_stored_fields(
    command: Any, output: Any, expected: str
) -> None:
    from codex_issue_memory.storage import evidence_label, evidence_level

    assert evidence_level(command, output) == expected
    assert evidence_label(expected) == {"level": expected, "server_checked": False}


def test_four_records_show_their_level_in_record_match_and_get(
    memory_env: Path,
) -> None:
    from codex_issue_memory.app import IssueMemoryApp

    app = IssueMemoryApp()
    for level, command, output, scope, error in CASES:
        stored = _record(app, scope=scope, error=error, command=command, output=output)
        assert stored["evidence"] == {"level": level, "server_checked": False}

        match = app.issue_match(
            error_text=error, project_scope=scope, session_id=f"s-{scope}"
        )
        top = [m for m in match["matches"] if m["pattern_id"] == stored["pattern_id"]]
        assert top, match["decision"]
        assert top[0]["evidence"] == {"level": level, "server_checked": False}
        for candidate in match["matches"]:
            assert candidate["evidence"]["level"] in LEVELS
            assert candidate["evidence"]["server_checked"] is False

        bundle = app.issue_get(pattern_id=int(stored["pattern_id"]))
        assert bundle["episodes"]
        for episode in bundle["episodes"]:
            assert episode["evidence"] == {"level": level, "server_checked": False}
            # Back-compat: the stored caller statement is returned unchanged.
            assert episode["outcome"] == "verified"


def test_variant_takes_its_strongest_episode_and_raw_sql_rows_are_labelled(
    memory_env: Path,
) -> None:
    from codex_issue_memory.app import IssueMemoryApp

    app = IssueMemoryApp()
    error = (
        "ConnectionRefusedError: [Errno 111] Connection refused to epsilon-cache:6379"
    )
    stored = _record(app, scope="ev-mixed", error=error)
    pattern_id, variant_id = int(stored["pattern_id"]), int(stored["variant_id"])

    both_id = _raw_episode(pattern_id, variant_id, "redis-cli ping", "PONG")
    output_only_id = _raw_episode(pattern_id, None, "", "service restarted")

    match = app.issue_match(
        error_text=error, project_scope="ev-mixed", session_id="s-mixed"
    )
    top = [m for m in match["matches"] if m.get("variant_id") == variant_id]
    assert top, match["decision"]
    assert top[0]["evidence"] == {
        "level": "command_and_output_reported",
        "server_checked": False,
    }

    levels = {
        int(e["id"]): e["evidence"]["level"]
        for e in app.issue_get(pattern_id=pattern_id)["episodes"]
    }
    assert levels[both_id] == "command_and_output_reported"
    assert levels[output_only_id] == "output_reported"
    assert sorted(levels.values()).count("none") == 1


def test_pattern_only_key_uses_the_pattern_episodes(memory_env: Path) -> None:
    from codex_issue_memory.app import IssueMemoryApp

    app = IssueMemoryApp()
    stored = _record(
        app, scope="ev-pattern", error="TimeoutError: zeta upstream timed out after 30s"
    )
    pattern_id, variant_id = int(stored["pattern_id"]), int(stored["variant_id"])
    _raw_episode(pattern_id, None, "curl -sf http://zeta/health", "")

    labels = app.store.evidence_labels(
        [(pattern_id, None), (pattern_id, variant_id), (999999, None)]
    )
    assert [label["level"] for label in labels] == ["command_reported", "none", "none"]
    assert all(label["server_checked"] is False for label in labels)
    assert app.store.evidence_labels([]) == []


def test_search_results_carry_the_label(memory_env: Path) -> None:
    from codex_issue_memory.app import IssueMemoryApp

    app = IssueMemoryApp()
    level, command, output, scope, error = CASES[3]
    stored = _record(app, scope=scope, error=error, command=command, output=output)
    result = app.issue_search(
        query="PermissionError lockfile delta", project_scope=scope
    )
    hits = [p for p in result["patterns"] if p["pattern_id"] == stored["pattern_id"]]
    assert hits
    assert hits[0]["evidence"] == {"level": level, "server_checked": False}


def test_abstain_response_is_unchanged(
    memory_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codex_issue_memory.app import IssueMemoryApp

    app = IssueMemoryApp()
    calls: list[int] = []
    original = app.store.evidence_labels

    def spy(pairs: list[tuple[int, int | None]]) -> list[dict[str, Any]]:
        calls.append(len(pairs))
        return original(pairs)

    monkeypatch.setattr(app.store, "evidence_labels", spy)
    result = app.issue_match(
        error_text="SegmentationFault in eta_kernel", session_id="s-abstain"
    )
    assert result["decision"]["status"] == "abstain"
    assert result["matches"] == []
    assert set(result) == {
        "query_profile",
        "decision",
        "retrieval_event_id",
        "matches",
        "reasoning",
        "next_action",
    }
    assert calls in ([], [0])


def test_label_costs_at_most_one_query_per_match_call(
    memory_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codex_issue_memory.app import IssueMemoryApp

    app = IssueMemoryApp()
    for _level, command, output, scope, error in CASES:
        _record(app, scope="ev-shared", error=error, command=command, output=output)

    calls: list[int] = []
    original = app.store.evidence_labels

    def spy(pairs: list[tuple[int, int | None]]) -> list[dict[str, Any]]:
        calls.append(len(pairs))
        return original(pairs)

    monkeypatch.setattr(app.store, "evidence_labels", spy)
    match = app.issue_match(
        error_text=CASES[3][4], project_scope="ev-shared", session_id="s-q", limit=5
    )
    assert calls == [len(match["matches"])]

    # The label lookup itself is one SQL statement, whatever the number of keys.
    statements: list[str] = []
    real_connect = app.store.connect

    def traced_connect() -> sqlite3.Connection:
        conn = real_connect()
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(app.store, "connect", traced_connect)
    pairs = [(int(m["pattern_id"]), m.get("variant_id")) for m in match["matches"]] + [
        (1, None)
    ]
    original(pairs)
    queries = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(queries) == 1, statements


# Blank characters: Python and SQL must agree on the same value grid. The rule
# is defined for TEXT values (no MCP tool writes a BLOB); the blank set is the
# six ASCII characters space, \t, \n, \v, \f, \r. Any other character, including
# Unicode spaces and the ASCII separators \x1c-\x1f, counts as content.
BLANK_GRID = (
    "",
    " ",
    "\t",
    "\n",
    "\r",
    "\x0b",
    "\x0c",
    " \t\r\n\x0b\x0c ",
    "\x1c",
    "\x1f",
    "\x85",
    "\xa0",
    " ",
    "　",
    "﻿",
    "a",
    " ok ",
)


def test_blank_set_is_the_six_ascii_whitespace_characters() -> None:
    from codex_issue_memory.storage import evidence_level

    for blank in " \t\n\r\x0b\x0c":
        assert evidence_level("", blank) == "none", repr(blank)
    for content in ("\x1c", "\x1f", "\x85", "\xa0", " ", "　", "﻿"):
        assert evidence_level("", content) == "output_reported", repr(content)
        assert evidence_level(content, "") == "command_reported", repr(content)


def test_python_and_sql_rules_agree_on_every_blank_grid_pair() -> None:
    from codex_issue_memory.storage import (
        EVIDENCE_LEVELS,
        _SQL_EVIDENCE_RANK,
        evidence_level,
    )

    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE TABLE e (verification_command TEXT, verification_output TEXT)")
        pairs = [(c, o) for c in BLANK_GRID for o in BLANK_GRID]
        conn.executemany("INSERT INTO e VALUES (?, ?)", pairs)
        rows = conn.execute(
            f"SELECT verification_command, verification_output, {_SQL_EVIDENCE_RANK} FROM e"
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == len(BLANK_GRID) ** 2
    mismatches = [
        (c, o, EVIDENCE_LEVELS[rank], evidence_level(c, o))
        for c, o, rank in rows
        if EVIDENCE_LEVELS[rank] != evidence_level(c, o)
    ]
    assert mismatches == []
