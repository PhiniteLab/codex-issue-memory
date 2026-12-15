from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from typing import Any

from .migrations import inspect_schema, migration_lock
from .security import restrict_permissions
from .settings import Settings

# The names ``create_backup`` writes (older releases wrote no microseconds);
# ``_prune`` never deletes a file not named so.
_BACKUP_NAME = re.compile(r"issue_memory_(\d{8})_(\d{6})(?:_(\d{6}))?\.sqlite3")

# Run by ``source_fingerprint`` in a child process with argv = database, -wal.
# Prints SHA-256 over the hex SHA-256 of the database file, followed by "|" and
# that of the -wal file when it exists: the value earlier releases recorded in
# their pre-migration manifests.
_FINGERPRINT_CODE = """
import hashlib, os, sys

def file_sha256(path):
    hasher = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            hasher.update(chunk)
    return hasher.hexdigest()

db_path, wal_path = sys.argv[1:3]
parts = [file_sha256(db_path)]
if os.path.exists(wal_path):
    parts.append(file_sha256(wal_path))
print(hashlib.sha256("|".join(parts).encode("ascii")).hexdigest())
"""
# Bounds a hung read (a stalled network filesystem); a local hash takes seconds.
_FINGERPRINT_TIMEOUT_S = 600.0


def _stamp_key(path: Path) -> tuple[str, str, str]:
    """Sort key: the UTC timestamp in a backup's name (the mtime can be skewed)."""
    match = _BACKUP_NAME.fullmatch(path.name)
    if match is None:
        return ("", "", "")
    return (match.group(1), match.group(2), match.group(3) or "000000")


def _same_file(path: Path, other: Path) -> bool:
    try:
        return os.path.samefile(path, other)
    except OSError:
        return path.resolve() == other.resolve()


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")


@dataclass(slots=True)
class BackupResult:
    local_path: str
    mirror_path: str | None
    sha256: str
    created_at_utc: str
    bytes: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class BackupManager:
    """Create, inspect, and restore safe SQLite snapshots using the sqlite3 backup API."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @classmethod
    def from_env(cls) -> "BackupManager":
        return cls(Settings.from_env())

    def _manifest_path(self, sqlite_path: Path) -> Path:
        return sqlite_path.with_suffix(".json")

    def _hash_file(self, path: Path) -> str:
        hasher = sha256()
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(1 << 20)  # 1 MiB chunks
                if not chunk:
                    break
                hasher.update(chunk)
        return hasher.hexdigest()

    def _load_manifest(self, sqlite_path: Path) -> dict[str, Any] | None:
        manifest_path = self._manifest_path(sqlite_path)
        if not manifest_path.is_file():
            return None
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, TypeError, ValueError):
            return None
        return manifest if isinstance(manifest, dict) else None

    def _write_manifest(
        self,
        sqlite_path: Path,
        *,
        digest: str,
        created_at_utc: str,
        pre_migration: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        manifest = {
            "created_at_utc": created_at_utc,
            "source_db": str(self.settings.db_path),
            "local_path": str(sqlite_path),
            "sha256": digest,
            "bytes": sqlite_path.stat().st_size,
            "hostname": self.settings.hostname,
        }
        if pre_migration is not None:
            manifest["pre_migration"] = pre_migration
        # Closed here, so SQLite removes the -wal/-shm files the read creates.
        with closing(sqlite3.connect(sqlite_path)) as manifest_conn:
            manifest_conn.row_factory = sqlite3.Row
            manifest["schema"] = inspect_schema(manifest_conn)
        manifest_path = self._manifest_path(sqlite_path)
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        restrict_permissions(manifest_path, 0o600)
        return manifest

    def source_fingerprint(self) -> str:
        """SHA-256 over the live database file and its ``-wal`` file, if present.

        The files are read in a child process. The caller (``migrate``) holds a
        SQLite connection to the database, and closing a descriptor this process
        opened on the file would release every POSIX lock the process holds on
        it, SQLite's included; another process could then delete the ``-wal``
        under the upgrade (sqlite.org/howtocorrupt.html, section 2.2). A child
        holds none of those locks. A failed child raises: there is no fallback
        to reading the files in this process.
        """
        db_path = self.settings.db_path
        wal_path = db_path.with_name(db_path.name + "-wal")
        try:
            child = subprocess.run(
                [sys.executable, "-I", "-c", _FINGERPRINT_CODE]
                + [str(db_path), str(wal_path)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=_FINGERPRINT_TIMEOUT_S,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"The process that fingerprints {db_path} did not finish within "
                f"{_FINGERPRINT_TIMEOUT_S:g} s"
            ) from exc
        except OSError as exc:
            raise RuntimeError(
                f"Could not start the process that fingerprints {db_path}: {exc}"
            ) from exc
        digest = child.stdout.strip()
        if child.returncode != 0 or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise RuntimeError(
                f"The process that fingerprints {db_path} failed with exit code "
                f"{child.returncode}: {child.stderr.strip()[-500:]}"
            )
        return digest

    def find_pre_migration_backup(self, pre_migration: dict[str, Any]) -> Path | None:
        """Return a verified backup of this database whose manifest records ``pre_migration``."""
        if not self.settings.backup_dir.is_dir():
            return None
        for sqlite_path in self.settings.backup_dir.glob("issue_memory_*.sqlite3"):
            if not _BACKUP_NAME.fullmatch(sqlite_path.name):
                continue
            # Never open the live database here: closing it would drop this
            # process's SQLite locks (a backup name may link to the live file).
            if _same_file(sqlite_path, self.settings.db_path):
                continue
            manifest = self._load_manifest(sqlite_path) or {}
            if (
                manifest.get("pre_migration") == pre_migration
                and manifest.get("source_db") == str(self.settings.db_path)
                and manifest.get("sha256") == self._hash_file(sqlite_path)
            ):
                return sqlite_path
        return None

    def create_backup(
        self,
        *,
        pre_migration: dict[str, Any] | None = None,
        protect: tuple[Path, ...] = (),
    ) -> BackupResult:
        """Back up the live database; pruning never deletes a path in ``protect``."""
        self.settings.ensure_dirs()
        if not self.settings.db_path.exists():
            raise FileNotFoundError(f"Database not found: {self.settings.db_path}")

        stamp = utc_stamp()
        local_path = self.settings.backup_dir / f"issue_memory_{stamp}.sqlite3"

        src_conn = sqlite3.connect(self.settings.db_path, timeout=30.0)
        try:
            dst_conn = sqlite3.connect(local_path)
            restrict_permissions(local_path, 0o600)
            try:
                src_conn.backup(dst_conn)
                dst_conn.commit()
            finally:
                dst_conn.close()
        finally:
            src_conn.close()

        digest = self._hash_file(local_path)
        created_at_utc = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        self._write_manifest(
            local_path,
            digest=digest,
            created_at_utc=created_at_utc,
            pre_migration=pre_migration,
        )

        mirror_path: Path | None = None
        if self.settings.windows_backup_target:
            self.settings.windows_backup_target.mkdir(parents=True, exist_ok=True)
            mirror_path = self.settings.windows_backup_target / local_path.name
            shutil.copy2(local_path, mirror_path)
            shutil.copy2(
                self._manifest_path(local_path), self._manifest_path(mirror_path)
            )

        self._prune(
            self.settings.backup_dir,
            keep=self.settings.local_backup_keep,
            protect=(self.settings.db_path, local_path, *protect),
        )
        if self.settings.windows_backup_target and mirror_path is not None:
            self._prune(
                self.settings.windows_backup_target,
                keep=self.settings.mirror_backup_keep,
                protect=(self.settings.db_path, mirror_path, *protect),
            )

        return BackupResult(
            local_path=str(local_path),
            mirror_path=str(mirror_path) if mirror_path else None,
            sha256=digest,
            created_at_utc=created_at_utc,
            bytes=local_path.stat().st_size,
        )

    def list_backups(self, *, limit: int = 20) -> list[dict[str, Any]]:
        self.settings.ensure_dirs()
        backups = sorted(
            (
                path
                for path in self.settings.backup_dir.glob("issue_memory_*.sqlite3")
                if path.is_file()
            ),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        rows: list[dict[str, Any]] = []
        for sqlite_path in backups[: max(limit, 1)]:
            manifest = self._load_manifest(sqlite_path) or {}
            actual_digest = self._hash_file(sqlite_path)
            manifest_digest = str(manifest.get("sha256", ""))
            rows.append(
                {
                    "path": str(sqlite_path),
                    "bytes": sqlite_path.stat().st_size,
                    "created_at_utc": str(manifest.get("created_at_utc", "")),
                    "sha256": actual_digest,
                    "manifest_present": bool(manifest),
                    "verified": bool(manifest) and manifest_digest == actual_digest,
                    "schema": manifest.get("schema"),
                }
            )
        return rows

    def verify_backup(self, backup_path: str | Path) -> dict[str, Any]:
        sqlite_path = Path(backup_path).expanduser()
        if sqlite_path.suffix.lower() == ".json":
            sqlite_path = sqlite_path.with_suffix(".sqlite3")
        if not sqlite_path.exists():
            raise FileNotFoundError(f"Backup not found: {sqlite_path}")
        manifest = self._load_manifest(sqlite_path)
        actual_digest = self._hash_file(sqlite_path)
        manifest_digest = str((manifest or {}).get("sha256", ""))
        return {
            "path": str(sqlite_path),
            "verified": bool(manifest) and manifest_digest == actual_digest,
            "manifest_present": bool(manifest),
            "actual_sha256": actual_digest,
            "manifest_sha256": manifest_digest or None,
            "schema": (manifest or {}).get("schema"),
        }

    def restore_backup(
        self, backup_path: str | Path, *, create_safety_backup: bool = True
    ) -> dict[str, Any]:
        """Replace the live database with a verified backup.

        Nothing is replaced unless the source exists, its manifest checksum matches,
        and it opens as a SQLite database that passes ``quick_check`` and holds a
        table. The source is opened read-only before the safety backup, and the
        safety backup's prune never deletes it. The restore holds the migration
        lock, so it cannot interleave with an upgrade of the same database.
        """
        self.settings.ensure_dirs()
        sqlite_path = Path(backup_path).expanduser()
        if sqlite_path.suffix.lower() == ".json":
            sqlite_path = sqlite_path.with_suffix(".sqlite3")
        if not sqlite_path.is_file():
            raise FileNotFoundError(f"Backup not found: {sqlite_path}")

        verification = self.verify_backup(sqlite_path)
        if not verification["verified"]:
            raise ValueError(f"Backup manifest verification failed for {sqlite_path}")

        db_path = self.settings.db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        safety_backup: BackupResult | None = None
        with migration_lock(db_path):
            # mode=ro: a source that vanished fails here instead of being created
            # as an empty database; immutable=1: a backup file is never written
            # while it is read, and the read creates no -wal/-shm beside it.
            src_conn = sqlite3.connect(
                f"{sqlite_path.resolve().as_uri()}?mode=ro&immutable=1",
                uri=True,
                timeout=30.0,
            )
            try:
                self._check_restore_source(src_conn, sqlite_path)
                if create_safety_backup and db_path.exists():
                    safety_backup = self.create_backup(protect=(sqlite_path,))
                created = not db_path.exists()
                dst_conn = sqlite3.connect(db_path, timeout=30.0)
                if created:
                    restrict_permissions(db_path, 0o600)
                try:
                    src_conn.backup(dst_conn)
                    dst_conn.commit()
                finally:
                    dst_conn.close()
            finally:
                src_conn.close()

            with closing(sqlite3.connect(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                schema = inspect_schema(conn)

        return {
            "status": "ok",
            "restored_from": str(sqlite_path),
            "schema": schema,
            "safety_backup": safety_backup.to_dict()
            if safety_backup is not None
            else None,
        }

    @staticmethod
    def _check_restore_source(conn: sqlite3.Connection, sqlite_path: Path) -> None:
        try:
            check = conn.execute("PRAGMA quick_check").fetchone()
            tables = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'"
            ).fetchone()[0]
        except sqlite3.DatabaseError as exc:
            raise ValueError(
                f"Backup {sqlite_path} is not a readable SQLite database ({exc}); "
                "the live database was not changed"
            ) from exc
        if check is None or check[0] != "ok" or not tables:
            raise ValueError(
                f"Backup {sqlite_path} is not a usable database (quick_check "
                f"{check[0] if check else None!r}, {tables} tables); the live "
                "database was not changed"
            )

    def _is_own_backup(self, sqlite_path: Path) -> bool:
        """True if ``sqlite_path`` is a backup this manager wrote of this database.

        The manifest beside it must be a JSON object written for exactly this file
        (``local_path`` names it, ``bytes`` is its size) and for this database
        (``source_db``, resolved, as older releases stored it unresolved).
        """
        manifest = self._load_manifest(sqlite_path)
        if manifest is None:
            return False
        source_db = manifest.get("source_db")
        return (
            isinstance(source_db, str)
            and os.path.realpath(source_db) == str(self.settings.db_path)
            and Path(str(manifest.get("local_path", ""))).name == sqlite_path.name
            and manifest.get("bytes") == sqlite_path.stat().st_size
        )

    def _prune(self, directory: Path, *, keep: int, protect: tuple[Path, ...]) -> None:
        """Delete all but the newest ``keep`` backups of this database in ``directory``.

        Candidates are regular files named as ``create_backup`` names them that
        ``_is_own_backup`` accepts; anything else (another database's backups, a
        user's file, a symlink, a file without a valid manifest) is never deleted.
        Age is the timestamp in the name. A path in ``protect`` (the live database,
        the backup just written, a restore source) counts toward ``keep`` but is
        never deleted. A pruned backup's manifest and ``-wal``/``-shm`` go with it.
        """
        own: list[Path] = []
        for path in directory.glob("issue_memory_*.sqlite3"):
            try:
                if (
                    _BACKUP_NAME.fullmatch(path.name)
                    and not path.is_symlink()
                    and path.is_file()
                    and self._is_own_backup(path)
                ):
                    own.append(path)
            except OSError:
                continue  # removed meanwhile (a concurrent prune) or unreadable
        own.sort(key=_stamp_key, reverse=True)
        for old_file in own[keep:]:
            if any(_same_file(old_file, protected) for protected in protect):
                continue
            for path in (
                old_file,
                old_file.with_suffix(".json"),
                old_file.with_name(old_file.name + "-wal"),
                old_file.with_name(old_file.name + "-shm"),
            ):
                path.unlink(missing_ok=True)
