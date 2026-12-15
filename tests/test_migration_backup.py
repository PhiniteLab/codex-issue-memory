"""Pre-migration backup: an existing database is backed up before any pending
migration runs, and a failed backup aborts the upgrade with the data unchanged."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
import unittest
from collections.abc import Callable
from typing import Any
from unittest import mock

from codex_issue_memory.backup import BackupManager
from codex_issue_memory.migrations import MigrationError, MigrationRunner
from codex_issue_memory.storage import IssueMemoryStore

V15_TABLES = (
    "experiment_runs",
    "rl_policy_decisions",
    "rl_reward_components",
    "experiment_metrics",
    "algorithm_comparison_results",
)


def _posix_locks(path: Path) -> list[str]:
    """The POSIX (fcntl) locks this process holds on ``path``'s inode, from /proc/locks."""
    inode = f":{path.stat().st_ino}"
    pid = str(os.getpid())
    held = []
    for line in Path("/proc/locks").read_text().splitlines():
        # "1: POSIX  ADVISORY  READ  <pid> <maj>:<min>:<inode> <start> <end>"
        fields = line.split()
        if (
            len(fields) >= 8
            and fields[1] == "POSIX"
            and fields[4] == pid
            and fields[5].endswith(inode)
        ):
            held.append(f"{fields[3]} {fields[6]}-{fields[7]}")
    return held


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
        live = self.store.settings.db_path
        return sorted(p for p in self.backup_dir.glob("issue_memory_*.sqlite3") if p != live)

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


    def _backup_versions(self) -> list[int]:
        versions = []
        for path in self._backups():
            with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
                versions.append(
                    conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
                )
        return versions

    def test_migrate_to_target_version_takes_the_pre_migration_backup(self) -> None:
        # Kills dropping the backup call in migrate() and `<=` -> `<` on the target.
        pattern_id = self._v14_with_rows()

        state = self.store.migrate(target_version=15)

        self.assertEqual(state.current_version, 15)
        self.assertEqual(self._backup_versions(), [14])
        self._assert_rows_intact(pattern_id)

    def test_user_table_with_sqlite_like_name_counts_as_data(self) -> None:
        # `_` in LIKE 'sqlite_%' is a wildcard: only the reserved `sqlite_` prefix is excluded.
        self.store.settings.ensure_dirs()
        with sqlite3.connect(self.store.settings.db_path) as conn:
            conn.execute("CREATE TABLE SQLiteNotes (id INTEGER PRIMARY KEY, note TEXT)")
            conn.execute("INSERT INTO SQLiteNotes(note) VALUES ('user data')")
        conn.close()

        self.store.initialize()

        self.assertEqual(len(self._backups()), 1)

    def test_prune_never_deletes_the_live_database(self) -> None:
        # Backup dir == DB dir and the live DB carries a backup-style name, keep=1.
        live = self.backup_dir / "issue_memory_20200101_000000_000000.sqlite3"
        with mock.patch.dict(
            os.environ,
            {"ISSUE_MEMORY_DB_PATH": str(live), "ISSUE_MEMORY_LOCAL_BACKUP_KEEP": "1"},
        ):
            self.store = IssueMemoryStore.from_env()
            pattern_id = self._v14_with_rows()
            os.utime(live, (time.time() - 3600, time.time() - 3600))

            self.store.initialize()

            self.assertTrue(live.exists())
            self.assertEqual(self._backup_versions(), [14])
            self.assertEqual(self.store.schema_state().current_version, 15)
            self._assert_rows_intact(pattern_id)

    def test_failing_migration_retries_reuse_the_pre_migration_backup(self) -> None:
        self._v14_with_rows()
        with mock.patch.dict(os.environ, {"ISSUE_MEMORY_LOCAL_BACKUP_KEEP": "3"}):
            earlier = Path(BackupManager.from_env().create_backup().local_path)
            with sqlite3.connect(self.store.settings.db_path) as conn:
                conn.execute("UPDATE schema_migrations SET checksum = 'x' WHERE version = 1")
            conn.close()

            counts = []
            for _ in range(4):
                with self.assertRaises(MigrationError):
                    IssueMemoryStore.from_env().initialize()
                counts.append(len(self._backups()))

        self.assertEqual(counts, [2, 2, 2, 2])
        self.assertTrue(earlier.exists())

    def test_keep_zero_aborts_with_a_message_naming_the_setting(self) -> None:
        from codex_issue_memory.migrations import PreMigrationBackupError

        pattern_id = self._v14_with_rows()
        with mock.patch.dict(os.environ, {"ISSUE_MEMORY_LOCAL_BACKUP_KEEP": "0"}):
            with self.assertRaises(PreMigrationBackupError) as ctx:
                IssueMemoryStore.from_env().initialize()

        self.assertIn("ISSUE_MEMORY_LOCAL_BACKUP_KEEP=0", str(ctx.exception))
        self.assertEqual(self.store.schema_state().current_version, 14)
        self._assert_rows_intact(pattern_id)

    def _hold_lock_for(self, seconds: float) -> Callable[[], None]:
        """Hold ``<db>.migrate.lock`` from this process; released after ``seconds``."""
        import fcntl

        lock_path = Path(str(self.store.settings.db_path) + ".migrate.lock")
        holder = open(lock_path, "a+b")  # noqa: SIM115 - closed by the timer or cleanup
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX)
        timer = threading.Timer(seconds, holder.close)
        timer.start()

        def release() -> None:
            timer.cancel()
            holder.close()

        self.addCleanup(release)
        return release

    @unittest.skipIf(os.name != "posix", "the migration lock is POSIX flock")
    def test_a_held_migration_lock_fails_a_pending_start_with_a_clear_error(
        self,
    ) -> None:
        pattern_id = self._v14_with_rows()
        release = self._hold_lock_for(3.0)
        with mock.patch(
            "codex_issue_memory.migrations.MIGRATION_LOCK_TIMEOUT_S", 0.3, create=True
        ):
            started = time.monotonic()
            with self.assertRaises(MigrationError) as caught:
                IssueMemoryStore.from_env().initialize()
            elapsed = time.monotonic() - started
        release()

        self.assertLess(elapsed, 2.0)
        self.assertIn("issue_memory.sqlite3.migrate.lock", str(caught.exception))
        self.assertEqual(self.store.schema_state().current_version, 14)
        self.assertEqual(self._backups(), [])
        self._assert_rows_intact(pattern_id)

    @unittest.skipIf(os.name != "posix", "the migration lock is POSIX flock")
    def test_an_up_to_date_start_does_not_wait_for_the_migration_lock(self) -> None:
        self.store.initialize()
        release = self._hold_lock_for(3.0)

        started = time.monotonic()
        IssueMemoryStore.from_env().initialize()
        elapsed = time.monotonic() - started
        release()

        self.assertLess(elapsed, 1.0)

    def test_a_database_holding_only_the_ledger_is_not_backed_up(self) -> None:
        db_path = self.store.settings.db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db_path) as conn:
            MigrationRunner.ensure_schema_migrations_table(conn)
        conn.close()

        self.store.initialize()

        self.assertEqual(self._backups(), [])
        self.assertEqual(self.store.schema_state().current_version, 15)

    def test_a_symlinked_db_path_resolves_to_the_file_sqlite_opens(self) -> None:
        self._v14_with_rows()
        real = self.store.settings.db_path
        link = real.parent.parent / "elsewhere" / "im_link.sqlite3"
        link.parent.mkdir()
        link.symlink_to(real)
        with mock.patch.dict(os.environ, {"ISSUE_MEMORY_DB_PATH": str(link)}):
            linked = IssueMemoryStore.from_env()

        self.assertEqual(linked.settings.db_path, real)
        self.assertEqual(
            BackupManager(linked.settings).source_fingerprint(),
            BackupManager(self.store.settings).source_fingerprint(),
        )

    @unittest.skipUnless(sys.platform.startswith("linux"), "reads /proc/locks")
    def test_the_upgrade_keeps_its_sqlite_lock_through_fingerprint_and_backup(
        self,
    ) -> None:
        # Closing a descriptor this process opened on the database releases every
        # POSIX lock the process holds on it, SQLite's included; another process
        # could then delete the -wal under the running upgrade.
        self._v14_with_rows()
        db_path = self.store.settings.db_path
        real_fingerprint = BackupManager.source_fingerprint
        real_create_backup = BackupManager.create_backup
        locks: dict[str, list[str]] = {}

        def fingerprint(manager: BackupManager) -> str:
            locks["before fingerprint"] = _posix_locks(db_path)
            value = real_fingerprint(manager)
            locks["after fingerprint"] = _posix_locks(db_path)
            return value

        def create_backup(manager: BackupManager, **kwargs: Any) -> Any:
            result = real_create_backup(manager, **kwargs)
            locks["after backup"] = _posix_locks(db_path)
            return result

        with (
            mock.patch.object(BackupManager, "source_fingerprint", fingerprint),
            mock.patch.object(BackupManager, "create_backup", create_backup),
        ):
            state = self.store.migrate()

        self.assertEqual(state.current_version, 15)
        held = locks["before fingerprint"]
        self.assertTrue(held, "premise: the upgrade's WAL connection holds a lock")
        self.assertEqual(locks["after fingerprint"], held)
        self.assertEqual(locks["after backup"], held)

    def test_the_fingerprint_format_is_unchanged_so_recorded_manifests_match(
        self,
    ) -> None:
        self._v14_with_rows()
        db_path = self.store.settings.db_path
        wal_path = db_path.with_name(db_path.name + "-wal")
        manager = BackupManager(self.store.settings)

        def digest(*paths: Path) -> str:
            parts = [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]
            return hashlib.sha256("|".join(parts).encode("ascii")).hexdigest()

        self.assertFalse(wal_path.exists())
        self.assertEqual(manager.source_fingerprint(), digest(db_path))
        wal_path.write_bytes(b"frames a manifest recorded")
        self.assertEqual(manager.source_fingerprint(), digest(db_path, wal_path))

    def test_backup_reuse_never_hashes_a_link_to_the_live_database(self) -> None:
        self._v14_with_rows()
        settings = self.store.settings
        settings.backup_dir.mkdir(parents=True, exist_ok=True)
        link = settings.backup_dir / "issue_memory_20250101_000000.sqlite3"
        os.link(settings.db_path, link)
        manager = BackupManager(settings)
        pre = {"from": 14}
        # A manifest that matches, so only the guard keeps the live file unread.
        manager._manifest_path(link).write_text(
            json.dumps({"pre_migration": pre, "source_db": str(settings.db_path)}),
            encoding="utf-8",
        )
        hashed: list[Path] = []
        real_hash = manager._hash_file

        def record(path: Path) -> str:
            hashed.append(Path(path))
            return real_hash(path)

        with mock.patch.object(manager, "_hash_file", side_effect=record):
            self.assertIsNone(manager.find_pre_migration_backup(pre))
        self.assertNotIn(link, hashed)

    def test_a_failed_fingerprint_process_aborts_the_upgrade(self) -> None:
        pattern_id = self._v14_with_rows()

        # No fallback to hashing in this process: the upgrade must not go ahead.
        with (
            mock.patch(
                "codex_issue_memory.backup._FINGERPRINT_CODE", "raise SystemExit(3)"
            ),
            self.assertRaises(MigrationError) as ctx,
        ):
            self.store.initialize()

        self._assert_aborted_unchanged(pattern_id, ctx.exception)
        self.assertEqual(self._backups(), [])

    @unittest.skipIf(os.name != "posix", "the migration lock is POSIX flock")
    def test_concurrent_starts_on_v14_take_one_backup_and_all_succeed(self) -> None:
        self._v14_with_rows()
        # The children import the same source tree as this test process.
        src_root = str(Path(sys.modules[IssueMemoryStore.__module__].__file__ or "").parents[1])
        start = time.time() + 1.5
        child = (
            "import sys, time\n"
            "from codex_issue_memory.storage import IssueMemoryStore\n"
            "store = IssueMemoryStore.from_env()\n"
            "while time.time() < float(sys.argv[1]): pass\n"
            "store.initialize()\n"
        )
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", child, str(start)],
                env={**os.environ, "PYTHONPATH": src_root},
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(4)
        ]
        failures = []
        for proc in procs:
            _, err = proc.communicate(timeout=120)
            if proc.returncode:
                failures.append(err)

        self.assertEqual(failures, [])
        self.assertEqual(self.store.schema_state().current_version, 15)
        self.assertEqual(self._backup_versions(), [14])


if __name__ == "__main__":
    unittest.main()
