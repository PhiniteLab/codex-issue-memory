"""Pre-migration backup: an existing database is backed up before any pending
migration runs, and a failed backup aborts the upgrade with the data unchanged."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path
import unittest
from unittest import mock

from codex_issue_memory.backup import BackupManager
from codex_issue_memory.migrations import MigrationError
from codex_issue_memory.storage import IssueMemoryStore

V15_TABLES = (
    "experiment_runs",
    "rl_policy_decisions",
    "rl_reward_components",
    "experiment_metrics",
    "algorithm_comparison_results",
)


class MigrationBackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="issue-memory-mig-backup-")
        base = Path(self.temp_dir.name)
        self.backup_dir = base / "share" / "backups"
        env = {
            "ISSUE_MEMORY_HOME": str(base / "share"),
            "ISSUE_MEMORY_DB_PATH": str(base / "share" / "issue_memory.sqlite3"),
            "ISSUE_MEMORY_STATE_DIR": str(base / "state"),
            "ISSUE_MEMORY_BACKUP_DIR": str(self.backup_dir),
            "ISSUE_MEMORY_LOG_DIR": str(base / "state" / "log"),
            "ISSUE_MEMORY_WINDOWS_BACKUP_TARGET": "",
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)
        self.store = IssueMemoryStore.from_env()

    def _backups(self) -> list[Path]:
        return sorted(self.backup_dir.glob("issue_memory_*.sqlite3"))

    def _tables(self) -> set[str]:
        with self.store.managed_connection() as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        return {str(row["name"]) for row in rows}

    def _v14_with_rows(self) -> int:
        self.store.migrate(target_version=14)
        self.assertEqual(self.store.schema_state().current_version, 14)
        pattern = self.store.create_pattern(
            {
                "title": "Upgrade keeps this pattern",
                "project_scope": "global",
                "domain": "python",
                "error_family": "sqlite_error",
                "root_cause_class": "cwd_relative_path_bug",
                "canonical_symptom": "sqlite file not found outside repo root",
                "canonical_fix": "Resolve the path relative to __file__.",
                "prevention_rule": "Do not depend on cwd for DB paths.",
                "verification_steps": "Run from repo root and a foreign cwd.",
                "tags": ["sqlite", "upgrade"],
                "signature": "global|sqlite_error|cwd_relative_path_bug|upgrade",
            }
        )
        self.store.add_example(
            pattern_id=int(pattern["id"]),
            raw_error="FileNotFoundError: issue_memory.sqlite3",
            normalized_error="filenotfounderror path_issue_memory.sqlite3",
            command="python -m app.main",
            file_path="services/db_loader.py",
            verified_fix="Resolve the path relative to __file__.",
        )
        self.assertEqual(self._backups(), [])
        return int(pattern["id"])

    def _assert_rows_intact(self, pattern_id: int) -> None:
        bundle = self.store.get_pattern(pattern_id, include_examples=True)
        assert bundle is not None
        self.assertEqual(bundle.pattern["title"], "Upgrade keeps this pattern")
        self.assertEqual(len(bundle.examples), 1)

    def test_v14_upgrade_takes_one_restorable_v14_backup(self) -> None:
        pattern_id = self._v14_with_rows()

        with self.assertLogs("codex_issue_memory.storage", level="WARNING") as logs:
            self.store.initialize()

        self.assertEqual(self.store.schema_state().current_version, 15)
        self._assert_rows_intact(pattern_id)
        backups = self._backups()
        self.assertEqual(len(backups), 1)
        self.assertIn(str(backups[0]), "\n".join(logs.output))

        with sqlite3.connect(f"file:{backups[0]}?mode=ro", uri=True) as conn:
            version = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
            titles = conn.execute("SELECT title FROM issue_patterns").fetchall()
            tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
        self.assertEqual(version[0], 14)
        self.assertEqual(titles, [("Upgrade keeps this pattern",)])
        self.assertTrue(tables.isdisjoint(V15_TABLES))

        # The stated rollback path: restore the automatic backup.
        manager = BackupManager(self.store.settings)
        self.assertTrue(manager.verify_backup(backups[0])["verified"])
        restored = manager.restore_backup(backups[0])
        self.assertEqual(restored["schema"]["current_version"], 14)
        self.assertEqual(self.store.schema_state().current_version, 14)
        self._assert_rows_intact(pattern_id)

    def _assert_aborted_unchanged(self, pattern_id: int, exc: BaseException) -> None:
        from codex_issue_memory.migrations import PreMigrationBackupError

        self.assertIsInstance(exc, PreMigrationBackupError)
        message = str(exc)
        self.assertIn("upgrade aborted", message)
        self.assertIn("pre-migration backup failed", message)
        self.assertIn(str(self.backup_dir), message)
        self.assertIn("unchanged", message)
        self.assertEqual(self.store.schema_state().current_version, 14)
        self.assertTrue(self._tables().isdisjoint(V15_TABLES))
        self._assert_rows_intact(pattern_id)

    def test_failed_backup_aborts_upgrade_and_leaves_v14(self) -> None:
        pattern_id = self._v14_with_rows()

        with mock.patch.object(
            BackupManager, "create_backup", side_effect=OSError("No space left on device")
        ):
            with self.assertRaises(MigrationError) as ctx:
                self.store.initialize()

        self._assert_aborted_unchanged(pattern_id, ctx.exception)
        self.assertIsInstance(ctx.exception.__cause__, OSError)

    @unittest.skipIf(os.name != "posix" or os.geteuid() == 0, "needs a non-root POSIX user")
    def test_unwritable_backup_dir_aborts_upgrade_and_leaves_v14(self) -> None:
        pattern_id = self._v14_with_rows()
        self.backup_dir.chmod(0o500)
        try:
            with self.assertRaises(MigrationError) as ctx:
                self.store.initialize()
        finally:
            self.backup_dir.chmod(0o700)

        self._assert_aborted_unchanged(pattern_id, ctx.exception)
        self.assertEqual(self._backups(), [])

    def test_fresh_database_takes_no_backup(self) -> None:
        self.store.initialize()

        self.assertEqual(self.store.schema_state().current_version, 15)
        self.assertEqual(self._backups(), [])

    def test_up_to_date_database_takes_no_backup_on_restart(self) -> None:
        self._v14_with_rows()
        self.store.initialize()
        self.assertEqual(len(self._backups()), 1)

        IssueMemoryStore.from_env().initialize()

        self.assertEqual(len(self._backups()), 1)


if __name__ == "__main__":
    unittest.main()
