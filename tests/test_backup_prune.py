"""Backup pruning deletes only backups this BackupManager wrote for this database,
oldest by the timestamp in the name, and never the backup it just wrote."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from codex_issue_memory.backup import BackupManager
from codex_issue_memory.storage import IssueMemoryStore


class BackupPruneTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="issue-memory-prune-")
        self.addCleanup(self.temp_dir.cleanup)
        self.base = Path(self.temp_dir.name)
        self.backup_dir = self.base / "backups"
        self._env("a", keep=1)

    def _env(
        self, name: str, *, keep: int, target: int | None = None
    ) -> IssueMemoryStore:
        env = {
            "ISSUE_MEMORY_HOME": str(self.base / name),
            "ISSUE_MEMORY_DB_PATH": str(self.base / name / "issue_memory.sqlite3"),
            "ISSUE_MEMORY_STATE_DIR": str(self.base / name / "state"),
            "ISSUE_MEMORY_BACKUP_DIR": str(self.backup_dir),
            "ISSUE_MEMORY_LOG_DIR": str(self.base / name / "state" / "log"),
            "ISSUE_MEMORY_WINDOWS_BACKUP_TARGET": "",
            "ISSUE_MEMORY_LOCAL_BACKUP_KEEP": str(keep),
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        store = IssueMemoryStore.from_env()
        store.migrate(target_version=target)
        return store

    def _names(self) -> set[str]:
        return {path.name for path in self.backup_dir.iterdir()}

    def _backup(self) -> Path:
        path = Path(BackupManager.from_env().create_backup().local_path)
        time.sleep(0.002)  # distinct microsecond stamps
        return path

    def test_keep_one_keeps_only_the_backup_just_written(self) -> None:
        older = self._backup()
        newer = self._backup()

        self.assertEqual(self._names(), {newer.name, newer.with_suffix(".json").name})
        self.assertFalse(older.exists())
        # The manifest connection is closed: no -wal/-shm litter beside a backup.
        self.assertFalse(any(name.endswith(("-wal", "-shm")) for name in self._names()))

    def test_files_this_manager_did_not_write_are_never_deleted(self) -> None:
        foreign = {
            "issue_memory_old.sqlite3": b"not a stamped name",
            # A user's database copied in under a backup-like name, with a JSON of
            # the same stem that is not a manifest of this database.
            "issue_memory_20200101_000000.sqlite3": b"user database",
            "issue_memory_20200101_000000.json": json.dumps({"note": "mine"}).encode(),
            # Named like a backup but its manifest is a JSON list, not an object.
            "issue_memory_20200102_000000.sqlite3": b"list manifest",
            "issue_memory_20200102_000000.json": b"[1, 2]",
        }
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        for name, data in foreign.items():
            (self.backup_dir / name).write_bytes(data)
        (self.backup_dir / "issue_memory_20200103_000000.sqlite3").symlink_to(
            self.base / "missing.sqlite3"
        )

        newer = self._backup()
        self._backup()

        names = self._names()
        self.assertTrue(set(foreign) <= names, sorted(set(foreign) - names))
        self.assertIn("issue_memory_20200103_000000.sqlite3", names)
        self.assertNotIn(newer.name, names)

    def test_age_is_the_name_stamp_not_the_mtime(self) -> None:
        older = self._backup()
        future = time.time() + 3600
        os.utime(older, (future, future))

        newer = self._backup()

        self.assertTrue(newer.exists())
        self.assertFalse(older.exists())

    def test_two_databases_sharing_a_backup_dir_do_not_prune_each_other(self) -> None:
        a_backup = self._backup()
        self._env("b", keep=1)
        b_first = self._backup()
        b_second = self._backup()

        self.assertTrue(a_backup.exists())
        self.assertFalse(b_first.exists())
        self.assertTrue(b_second.exists())

    def test_stray_entries_in_the_backup_dir_do_not_block_an_upgrade(self) -> None:
        store = self._env("c", keep=30, target=14)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        (self.backup_dir / "issue_memory_20200104_000000.sqlite3").symlink_to(
            self.base / "missing.sqlite3"
        )
        (self.backup_dir / "issue_memory_20200105_000000.sqlite3").write_bytes(b"x")
        (self.backup_dir / "issue_memory_20200105_000000.json").write_bytes(b"[]")

        state = store.migrate()

        self.assertEqual(state.current_version, 15)
        self.assertEqual(len(list(self.backup_dir.glob("issue_memory_2*_*_*.json"))), 1)


if __name__ == "__main__":
    unittest.main()
