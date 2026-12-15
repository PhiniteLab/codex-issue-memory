"""`issue-memory-maint schema-version` reads the schema without changing anything."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

from codex_issue_memory import maintenance
from codex_issue_memory.migrations import MigrationRunner
from codex_issue_memory.storage import IssueMemoryStore

SPEC_KEYS = {"current_version", "latest_available", "pending", "exists"}


@pytest.fixture()
def store_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    base = tmp_path / "mem"
    monkeypatch.setenv("ISSUE_MEMORY_HOME", str(base / "share"))
    monkeypatch.setenv("ISSUE_MEMORY_DB_PATH", str(base / "share" / "issue_memory.sqlite3"))
    monkeypatch.setenv("ISSUE_MEMORY_STATE_DIR", str(base / "state"))
    monkeypatch.setenv("ISSUE_MEMORY_BACKUP_DIR", str(base / "share" / "backups"))
    monkeypatch.setenv("ISSUE_MEMORY_LOG_DIR", str(base / "state" / "log"))
    monkeypatch.delenv("ISSUE_MEMORY_WINDOWS_BACKUP_TARGET", raising=False)
    return base


def _snapshot(base: Path) -> dict[str, tuple[int, int, str]]:
    """Every path under ``base`` with its size, mtime and content hash."""
    snapshot: dict[str, tuple[int, int, str]] = {}
    if not base.exists():
        return snapshot
    for path in sorted(base.rglob("*")):
        info = path.stat()
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "dir"
        snapshot[str(path.relative_to(base))] = (info.st_size, info.st_mtime_ns, digest)
    return snapshot


def _run_schema_version(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> dict:
    monkeypatch.setattr(sys, "argv", ["issue-memory-maint", "schema-version"])
    maintenance.main()
    return json.loads(capsys.readouterr().out)


def _latest() -> int:
    return MigrationRunner().list_migrations()[-1].version


def test_schema_version_on_v14_reports_pending_and_writes_nothing(
    store_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    IssueMemoryStore.from_env().migrate(target_version=14)
    before = _snapshot(store_env)
    assert any(name.endswith("issue_memory.sqlite3") for name in before)

    payload = _run_schema_version(monkeypatch, capsys)

    assert set(payload) == SPEC_KEYS
    assert payload["exists"] is True
    assert payload["current_version"] == 14
    assert payload["latest_available"] == _latest()
    assert payload["pending"] == ["015_rl_storage_logging"]
    after = _snapshot(store_env)
    assert after == before
    assert not any(name.endswith(("-wal", "-shm", ".lock")) for name in after if name not in before)


def test_schema_version_on_missing_database_creates_nothing(
    store_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = _run_schema_version(monkeypatch, capsys)

    assert set(payload) == SPEC_KEYS
    assert payload["exists"] is False
    assert payload["current_version"] == 0
    assert payload["pending"] == [
        f"{migration.version:03d}_{migration.name}" for migration in MigrationRunner().list_migrations()
    ]
    assert not store_env.exists()


def test_schema_version_on_current_database_has_nothing_pending(
    store_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    IssueMemoryStore.from_env().initialize()
    before = _snapshot(store_env)

    payload = _run_schema_version(monkeypatch, capsys)

    assert payload == {
        "current_version": _latest(),
        "latest_available": _latest(),
        "pending": [],
        "exists": True,
    }
    assert _snapshot(store_env) == before


def test_init_db_still_upgrades(
    store_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    IssueMemoryStore.from_env().migrate(target_version=14)
    monkeypatch.setattr(sys, "argv", ["issue-memory-maint", "init-db"])
    maintenance.main()
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema"]["current_version"] == _latest()


def test_schema_version_sees_migrations_committed_while_another_process_holds_the_db(
    store_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = IssueMemoryStore.from_env()
    store.migrate(target_version=14)
    holder = store.connect()  # keeps the -wal file in place, as a running server does
    try:
        # An open read transaction stops the checkpoint from copying the new
        # migrations into the main file, so they live only in the -wal file.
        holder.execute("BEGIN")
        holder.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()
        IssueMemoryStore.from_env().migrate()
        live = "issue_memory.sqlite3"
        names_before = {p.name for p in store_env.rglob("*") if p.name.startswith(live)}
        assert "issue_memory.sqlite3-wal" in names_before

        payload = _run_schema_version(monkeypatch, capsys)

        assert payload["current_version"] == _latest()
        assert payload["pending"] == []
        assert {p.name for p in store_env.rglob("*") if p.name.startswith(live)} == names_before
    finally:
        holder.close()


def _crash_left_copy(store_env: Path, target: Path, *, with_shm: bool) -> Path:
    """A database whose v15 migrations live only in a ``-wal`` no process holds."""
    store = IssueMemoryStore.from_env()
    store.migrate(target_version=14)
    holder = store.connect()
    try:
        holder.execute("BEGIN")
        holder.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()
        IssueMemoryStore.from_env().migrate()
        target.mkdir(parents=True)
        suffixes = ("", "-wal", "-shm") if with_shm else ("", "-wal")
        for suffix in suffixes:
            name = "issue_memory.sqlite3" + suffix
            shutil.copyfile(store.settings.db_path.with_name(name), target / name)
    finally:
        holder.close()
    return target / "issue_memory.sqlite3"


@pytest.mark.parametrize("with_shm", [False, True], ids=["wal_only", "wal_and_shm"])
def test_schema_version_on_a_crash_left_wal_reads_it_and_writes_nothing(
    store_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    with_shm: bool,
) -> None:
    crashed = _crash_left_copy(store_env, store_env.parent / "crashed", with_shm=with_shm)
    monkeypatch.setenv("ISSUE_MEMORY_DB_PATH", str(crashed))
    before = _snapshot(crashed.parent)
    dir_mtime = crashed.parent.stat().st_mtime_ns

    payload = _run_schema_version(monkeypatch, capsys)

    assert payload["current_version"] == _latest()
    assert payload["pending"] == []
    assert _snapshot(crashed.parent) == before
    assert crashed.parent.stat().st_mtime_ns == dir_mtime


def test_schema_version_through_a_symlinked_path_sees_the_live_wal(
    store_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = IssueMemoryStore.from_env()
    store.migrate(target_version=14)
    holder = store.connect()
    try:
        holder.execute("BEGIN")
        holder.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()
        IssueMemoryStore.from_env().migrate()
        link = store_env / "elsewhere" / "im_link.sqlite3"
        link.parent.mkdir()
        link.symlink_to(store.settings.db_path)
        monkeypatch.setenv("ISSUE_MEMORY_DB_PATH", str(link))

        payload = _run_schema_version(monkeypatch, capsys)

        assert payload["current_version"] == _latest()
        assert payload["pending"] == []
    finally:
        holder.close()
