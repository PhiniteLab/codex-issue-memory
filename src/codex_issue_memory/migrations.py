from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from hashlib import sha256
from importlib import resources
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time
from typing import Any, Iterator

try:
    import fcntl
except ImportError:  # Windows: no cross-process migration lock (docs/UPGRADING.md)
    fcntl = None  # type: ignore[assignment]

from .security import restrict_permissions

MIGRATION_NAME_RE = re.compile(
    r"^(?P<version>\d{3})_(?P<name>[a-z0-9_]+)\.sql$", re.IGNORECASE
)


class MigrationError(RuntimeError):
    """Raised when schema migrations are inconsistent or invalid."""


class PreMigrationBackupError(MigrationError):
    """Raised when the backup taken before a schema upgrade fails; no migration ran."""


# How long a start, ``migrate`` or ``restore-backup`` waits for another process's
# migration lock before it gives up with a MigrationError.
MIGRATION_LOCK_TIMEOUT_S = 30.0


@contextmanager
def migration_lock(db_path: Path) -> Iterator[None]:
    """Hold an exclusive lock on ``<db_path>.migrate.lock`` across processes.

    Serializes check+backup+migrate and restores of one database. The wait is
    bounded by ``MIGRATION_LOCK_TIMEOUT_S``; then a MigrationError names the lock
    file. POSIX ``flock``; a no-op where ``fcntl`` is missing (Windows). Closing
    the file releases the lock. ``db_path`` is the resolved path SQLite opens.
    """
    lock_path = db_path.with_name(db_path.name + ".migrate.lock")
    created = not lock_path.exists()
    with open(lock_path, "a+b") as lock_file:
        if created:
            restrict_permissions(lock_path, 0o600)
        if fcntl is not None:
            deadline = time.monotonic() + MIGRATION_LOCK_TIMEOUT_S
            while True:
                try:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise MigrationError(
                            f"Gave up after {MIGRATION_LOCK_TIMEOUT_S:g} s waiting for "
                            f"the migration lock {lock_path}: another process is "
                            "upgrading or restoring this database, or is stopped while "
                            "holding the lock. Let it finish (or stop it) and try again; "
                            "the database was not changed by this attempt."
                        ) from None
                    time.sleep(0.05)
        yield


@dataclass(frozen=True, slots=True)
class MigrationAsset:
    version: int
    name: str
    resource_name: str
    checksum: str
    sql: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class SchemaState:
    current_version: int
    applied_count: int
    migrations: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MigrationRunner:
    """Discover and apply packaged SQL migrations."""

    def __init__(self, package: str = "codex_issue_memory") -> None:
        self.package = package

    def list_migrations(self) -> list[MigrationAsset]:
        sql_dir = resources.files(self.package).joinpath("sql")
        assets: list[MigrationAsset] = []
        for entry in sql_dir.iterdir():
            if not entry.is_file():
                continue
            match = MIGRATION_NAME_RE.match(entry.name)
            if not match:
                continue
            sql = entry.read_text(encoding="utf-8")
            assets.append(
                MigrationAsset(
                    version=int(match.group("version")),
                    name=match.group("name"),
                    resource_name=entry.name,
                    checksum=sha256(sql.encode("utf-8")).hexdigest(),
                    sql=sql,
                )
            )
        assets.sort(key=lambda item: item.version)
        if not assets:
            raise MigrationError("No SQL migrations were discovered")
        return assets

    @staticmethod
    def ensure_schema_migrations_table(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                checksum TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )

    @staticmethod
    def _has_schema_migrations_table(conn: sqlite3.Connection) -> bool:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        return row is not None

    def applied_migrations(
        self, conn: sqlite3.Connection, *, create_if_missing: bool = True
    ) -> list[dict[str, Any]]:
        if create_if_missing:
            self.ensure_schema_migrations_table(conn)
        elif not self._has_schema_migrations_table(conn):
            return []
        rows = conn.execute(
            "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version ASC"
        ).fetchall()
        return [dict(row) for row in rows]

    def schema_state(self, conn: sqlite3.Connection) -> SchemaState:
        applied = self.applied_migrations(conn, create_if_missing=False)
        current_version = max((int(row["version"]) for row in applied), default=0)
        return SchemaState(
            current_version=current_version,
            applied_count=len(applied),
            migrations=applied,
        )

    def pending(
        self, conn: sqlite3.Connection, *, target_version: int | None = None
    ) -> list[MigrationAsset]:
        """Packaged migrations not in the ledger, up to ``target_version``; read-only."""
        applied = {
            int(row["version"])
            for row in self.applied_migrations(conn, create_if_missing=False)
        }
        return [
            migration
            for migration in self.list_migrations()
            if migration.version not in applied
            and (target_version is None or migration.version <= target_version)
        ]

    def check_applied(self, conn: sqlite3.Connection) -> None:
        """Raise MigrationError if an applied migration differs from the package's."""
        packaged = {migration.version: migration for migration in self.list_migrations()}
        for row in self.applied_migrations(conn, create_if_missing=False):
            migration = packaged.get(int(row["version"]))
            if migration is not None and str(row["checksum"]) != migration.checksum:
                raise MigrationError(
                    f"Migration checksum mismatch for version {migration.version}: "
                    f"database has {row['checksum']}, package has {migration.checksum}"
                )

    def apply_all(
        self, conn: sqlite3.Connection, *, target_version: int | None = None
    ) -> list[MigrationAsset]:
        self.ensure_schema_migrations_table(conn)
        self.check_applied(conn)
        executed: list[MigrationAsset] = []
        for migration in self.pending(conn, target_version=target_version):
            # The script and its ledger row commit as one transaction, so an
            # interruption (or a restore) between them cannot leave the ledger
            # naming a migration whose tables are missing. ``executescript`` runs
            # in autocommit mode unless the script opens a transaction itself.
            try:
                conn.executescript(f"BEGIN IMMEDIATE;\n{migration.sql}")
                conn.execute(
                    "INSERT INTO schema_migrations(version, name, checksum, applied_at) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        migration.version,
                        migration.name,
                        migration.checksum,
                        self._utc_now_iso(),
                    ),
                )
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            executed.append(migration)
        return executed

    @staticmethod
    def _utc_now_iso() -> str:
        return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def inspect_schema(conn: sqlite3.Connection) -> dict[str, Any]:
    """Convenience helper for callers that only need schema state."""
    return MigrationRunner().schema_state(conn).to_dict()


def _file_state(path: Path) -> tuple[int, int, int] | None:
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return (info.st_ino, info.st_size, info.st_mtime_ns)


def _applied_versions(uri: str) -> set[int]:
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.row_factory = sqlite3.Row
        applied = MigrationRunner().applied_migrations(conn, create_if_missing=False)
    finally:
        conn.close()
    return {int(row["version"]) for row in applied}


def _applied_versions_from_copy(db_path: Path, wal_path: Path) -> set[int] | None:
    """Read the ledger from a private copy of the database and its ``-wal`` file.

    The copy is opened in a temporary directory, so SQLite builds its ``-shm`` index
    there and nothing beside ``db_path`` is created or changed. Returns None when a
    writer kept changing either file during three copy attempts.
    """
    for _attempt in range(3):
        before = (_file_state(db_path), _file_state(wal_path))
        with tempfile.TemporaryDirectory(prefix="issue-memory-schema-") as tmp:
            copy = Path(tmp) / db_path.name
            shutil.copyfile(db_path, copy)
            try:
                shutil.copyfile(wal_path, copy.with_name(copy.name + "-wal"))
            except FileNotFoundError:
                pass  # checkpointed and removed since the check; the state test decides
            if (_file_state(db_path), _file_state(wal_path)) == before:
                return _applied_versions(f"{copy.as_uri()}?mode=ro")
    return None


def read_schema_status(db_path: Path) -> dict[str, Any]:
    """Report the schema version of ``db_path`` without changing anything.

    The path is resolved first, so a symlinked database is read where SQLite keeps
    its ``-wal`` file. A missing file is reported as ``exists: false`` and is not
    created. No migration and no backup runs. Without a ``-wal`` file the database
    is opened ``mode=ro&immutable=1``. With one (a running server, or a crash that
    left committed transactions in it) a private copy of both files is read, so
    the answer includes every committed migration and no ``-shm`` file is created
    or rewritten. Only when a writer keeps changing the files during the copy is
    the live database opened ``mode=ro``, through which SQLite may update the
    ``-shm`` index of that live WAL (never the data). Call it from a process that
    holds no connection to ``db_path``: closing the copy's file descriptors would
    release that connection's POSIX locks.
    """
    db_path = Path(os.path.realpath(db_path))
    available = MigrationRunner().list_migrations()
    applied_versions: set[int] = set()
    exists = db_path.is_file()
    if exists:
        uri = db_path.as_uri()
        wal_path = db_path.with_name(db_path.name + "-wal")
        if not wal_path.exists():
            applied_versions = _applied_versions(f"{uri}?mode=ro&immutable=1")
        else:
            copied = _applied_versions_from_copy(db_path, wal_path)
            applied_versions = (
                copied if copied is not None else _applied_versions(f"{uri}?mode=ro")
            )
    return {
        "current_version": max(applied_versions, default=0),
        "latest_available": available[-1].version,
        "pending": [
            f"{migration.version:03d}_{migration.name}"
            for migration in available
            if migration.version not in applied_versions
        ],
        "exists": exists,
    }
