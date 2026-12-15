"""RSCB-MC shadow write under lock contention: the row is dropped after a short wait,
so the request is not held for the full busy timeout and its payload is unchanged."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from codex_issue_memory.app import IssueMemoryApp
from codex_issue_memory.storage import IssueMemoryStore

QUERY = {
    "error_text": (
        "FileNotFoundError: references/contractsDatabase.sqlite3 while running "
        "python -m app.main from another directory"
    ),
    "command": "python -m app.main",
    "file_path": "services/db_loader.py",
    "project_scope": "global",
    "session_id": "shadow-lock",
    "limit": 3,
}


class ShadowWriteTimeoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="issue-memory-shadow-lock-")
        self.addCleanup(self.temp_dir.cleanup)
        self._apps = 0

    def _make_app(self, *, shadow: bool) -> IssueMemoryApp:
        self._apps += 1
        base = Path(self.temp_dir.name) / f"app{self._apps}"
        env = {
            "ISSUE_MEMORY_HOME": str(base / "share"),
            "ISSUE_MEMORY_DB_PATH": str(base / "share" / "issue_memory.sqlite3"),
            "ISSUE_MEMORY_STATE_DIR": str(base / "state"),
            "ISSUE_MEMORY_BACKUP_DIR": str(base / "share" / "backups"),
            "ISSUE_MEMORY_LOG_DIR": str(base / "state" / "log"),
            "ISSUE_MEMORY_TELEMETRY_ENABLED": "1",
            "ISSUE_MEMORY_ENABLE_RSCB_MC_SHADOW": "1" if shadow else "0",
        }
        with mock.patch.dict(os.environ, env):
            app = IssueMemoryApp()
            app.issue_record_resolution(
                title="Relative sqlite path breaks outside repo root",
                raw_error="FileNotFoundError: references/contractsDatabase.sqlite3",
                canonical_fix="Resolve the SQLite path relative to __file__.",
                prevention_rule="No production DB path may depend on cwd.",
                project_scope="global",
                canonical_symptom="sqlite database path fails outside repo root",
                verification_steps="Run from repo root and external cwd.",
                tags="sqlite,path,cwd",
                error_family="sqlite_error",
                root_cause_class="cwd_relative_path_bug",
                command="python -m app.main",
                file_path="services/db_loader.py",
                stack_excerpt='File "services/db_loader.py", line 12, in load_db',
                domain="python",
            )
        return app

    def test_shadow_insert_under_a_held_write_lock_returns_fast_and_writes_nothing(
        self,
    ) -> None:
        expected = self._make_app(shadow=False).issue_match(**QUERY)
        on_app = self._make_app(shadow=True)
        original = IssueMemoryStore.insert_rl_policy_decision

        def insert_while_locked(store: IssueMemoryStore, **kwargs: Any) -> Any:
            # Another connection holds the write lock for the whole shadow insert.
            blocker = sqlite3.connect(store.settings.db_path, timeout=0)
            blocker.execute("BEGIN IMMEDIATE")
            try:
                return original(store, **kwargs)
            finally:
                blocker.rollback()
                blocker.close()

        with mock.patch.object(
            IssueMemoryStore, "insert_rl_policy_decision", insert_while_locked
        ), self.assertLogs("codex_issue_memory.rl_shadow", level="WARNING") as logs:
            started = time.perf_counter()
            actual = on_app.issue_match(**QUERY)
            elapsed = time.perf_counter() - started

        self.assertLess(elapsed, 0.5)
        self.assertEqual(actual, expected)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("database is locked", logs.output[0])
        with on_app.store.managed_connection() as conn:
            rows = conn.execute("SELECT COUNT(*) FROM rl_policy_decisions").fetchone()[0]
        self.assertEqual(rows, 0)

    def test_shadow_insert_under_a_reader_blocking_lock_returns_fast(self) -> None:
        # A holder in exclusive locking mode blocks even the journal-mode switch a
        # new connection runs first, so the short wait must already apply there.
        expected = self._make_app(shadow=False).issue_match(**QUERY)
        on_app = self._make_app(shadow=True)
        original = IssueMemoryStore.insert_rl_policy_decision

        def insert_while_exclusive(store: IssueMemoryStore, **kwargs: Any) -> Any:
            blocker = sqlite3.connect(store.settings.db_path, timeout=0)
            blocker.execute("PRAGMA locking_mode = EXCLUSIVE")
            blocker.execute("BEGIN IMMEDIATE")
            blocker.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()
            try:
                return original(store, **kwargs)
            finally:
                blocker.rollback()
                blocker.close()

        with mock.patch.object(
            IssueMemoryStore, "insert_rl_policy_decision", insert_while_exclusive
        ), self.assertLogs("codex_issue_memory.rl_shadow", level="WARNING") as logs:
            started = time.perf_counter()
            actual = on_app.issue_match(**QUERY)
            elapsed = time.perf_counter() - started

        self.assertLess(elapsed, 0.5)
        self.assertEqual(actual, expected)
        self.assertEqual(len(logs.output), 1)


if __name__ == "__main__":
    unittest.main()
