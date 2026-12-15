"""restore-backup: the restore source survives its own safety backup, an unusable
source aborts before the live database is touched, and a restore waits for the
migration lock."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from codex_issue_memory.backup import BackupManager
from codex_issue_memory.migrations import MigrationError
from codex_issue_memory.storage import IssueMemoryStore


class RestoreBackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="issue-memory-restore-")
        self.addCleanup(self.temp_dir.cleanup)
        base = Path(self.temp_dir.name)
        self.backup_dir = base / "share" / "backups"
        env = {
            "ISSUE_MEMORY_HOME": str(base / "share"),
            "ISSUE_MEMORY_DB_PATH": str(base / "share" / "issue_memory.sqlite3"),
            "ISSUE_MEMORY_STATE_DIR": str(base / "state"),
            "ISSUE_MEMORY_BACKUP_DIR": str(self.backup_dir),
            "ISSUE_MEMORY_LOG_DIR": str(base / "state" / "log"),
            "ISSUE_MEMORY_WINDOWS_BACKUP_TARGET": "",
            "ISSUE_MEMORY_LOCAL_BACKUP_KEEP": "1",
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store = IssueMemoryStore.from_env()
        self.store.migrate(target_version=14)
        self.db = self.store.settings.db_path

    def _version(self) -> int:
        with sqlite3.connect(self.db) as conn:
            row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        conn.close()
        return int(row[0] or 0)

    def _tables(self) -> set[str]:
        with sqlite3.connect(self.db) as conn:
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            names = {str(row[0]) for row in rows}
        conn.close()
        return names

    def test_restoring_the_only_backup_with_a_full_dir_keeps_the_source(self) -> None:
        # KEEP=1 and the restore source is the only backup: the safety backup's
        # prune would otherwise delete the very file being restored.
        source = Path(BackupManager.from_env().create_backup().local_path)
        with sqlite3.connect(self.db) as conn:
            conn.execute("CREATE TABLE restore_marker (x INTEGER)")
        conn.close()

        result = BackupManager.from_env().restore_backup(source)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(self._version(), 14)
        self.assertNotIn("restore_marker", self._tables())
        self.assertTrue(source.exists())
        self.assertTrue(source.with_suffix(".json").exists())
        self.assertTrue(BackupManager.from_env().verify_backup(source)["verified"])
        safety = Path(result["safety_backup"]["local_path"])
        self.assertTrue(safety.exists())

    def test_an_empty_source_with_a_matching_manifest_leaves_the_live_db(self) -> None:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        source = self.backup_dir / "issue_memory_20200101_000000.sqlite3"
        source.write_bytes(b"")
        source.with_suffix(".json").write_text(
            json.dumps({"sha256": hashlib.sha256(b"").hexdigest()}), encoding="utf-8"
        )
        before = self.db.read_bytes()

        with self.assertRaises(ValueError):
            BackupManager.from_env().restore_backup(source, create_safety_backup=False)

        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self._version(), 14)

    def test_restore_waits_for_the_migration_lock_and_then_fails_clearly(self) -> None:
        source = Path(BackupManager.from_env().create_backup().local_path)
        lock_path = Path(str(self.db) + ".migrate.lock")
        with open(lock_path, "a+b") as holder, mock.patch(
            "codex_issue_memory.migrations.MIGRATION_LOCK_TIMEOUT_S", 0.3, create=True
        ):
            fcntl.flock(holder.fileno(), fcntl.LOCK_EX)
            with self.assertRaises(MigrationError) as caught:
                BackupManager.from_env().restore_backup(source)
        self.assertIn(".migrate.lock", str(caught.exception))
        self.assertEqual(self._version(), 14)


if __name__ == "__main__":
    unittest.main()
