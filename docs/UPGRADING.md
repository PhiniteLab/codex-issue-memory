# Upgrading

This page covers what happens to an existing issue-memory database when a newer
release starts, and how to go back.

## Schema v15

Releases that ship migration `015_rl_storage_logging` move the database from
schema v14 to v15. The migration adds five tables (`experiment_runs`,
`rl_policy_decisions`, `rl_reward_components`, `experiment_metrics`,
`algorithm_comparison_results`) and their indexes, and records the key
`rl_storage_logging` in `app_metadata`. It alters no existing table and deletes
no row.

Migrations run automatically whenever the store is initialized: on every tool
call of the MCP server, and in every `issue-memory-maint` command that opens the
store, for example `init-db`, `migrate-v2`, `doctor` and `prune-retention`. Each
of them upgrades the database (after the backup below) before it does its own
work. There is no down-migration. A database at v15 stays at v15 unless you
restore a backup.

## Checking the schema version without upgrading

`issue-memory-maint schema-version` is a read-only check. It opens the database
read-only (`mode=ro`), runs no migration, takes no backup and creates no file or
directory beside the database, not even when the database does not exist (a
temporary copy, described below, is removed before it returns). It prints:

```json
{
  "current_version": 14,
  "latest_available": 15,
  "pending": ["015_rl_storage_logging"],
  "exists": true
}
```

- `current_version`: the highest applied migration (0 for a missing or empty
  database);
- `latest_available`: the highest migration this release ships;
- `pending`: the migrations the next start or `init-db` would apply, as
  `<version>_<name>`;
- `exists`: whether the database file exists.

Run `issue-memory-maint init-db` (or `migrate-v2`) to apply the pending
migrations. A database path that is a symlink is resolved first, so the check
reads the file SQLite actually uses.

When a `-wal` file sits next to the database (a server has it open, or a crash
left committed transactions in it), the check copies the database and its `-wal`
file into a private temporary directory and reads the copy, so it sees every
committed migration and creates or changes no file next to the database. Only
when a process keeps writing to the database during three copy attempts does the
check read the live database instead; SQLite may then update the `-shm` index
file of that live WAL database (never its data).

Processes that start at the same time on one database (several MCP servers, or a
server and a maintenance command) take turns: when a migration is pending, the
backup and the migrations run under an exclusive lock on
`<database>.migrate.lock` next to the (resolved) database file, and each process
re-reads the schema version once it holds the lock. A database with nothing
pending is opened without taking the lock. A process waits at most 30 seconds
for the lock; then it fails with an error that names the lock file and leaves the
database unchanged (for example when the holder is stopped with Ctrl-Z). Each
migration and its `schema_migrations` row are committed in one transaction.
`restore-backup` takes the same lock. The lock file stays in place; do not delete
it while a process is running. The lock uses POSIX `flock`; on Windows there is
no such lock, so start one process first and let it finish the upgrade.

## The automatic pre-migration backup

Before any pending migration runs on a database that already holds data, a full
SQLite snapshot is taken with the same mechanism as `issue-memory-maint backup`:

- it is written to the backup directory, `ISSUE_MEMORY_BACKUP_DIR` (default
  `$ISSUE_MEMORY_HOME/backups`, that is `~/.local/share/codex-issue-memory/backups`);
- the file is named `issue_memory_<UTC timestamp>.sqlite3`, with a `.json`
  manifest next to it recording its SHA-256 and its schema version;
- the log line `Pre-migration backup of ... written to <path>` names the file.

No backup is taken for a new, empty database or when the database is already up
to date, so a normal restart writes no file. The backup is taken once per
database state: if a migration fails after its backup was written, a retry
(the next tool call or command) finds the verified backup whose manifest records
the same database file contents, from-version and pending migrations, and reuses
it instead of writing another one. A file that changed in any byte (including a
WAL checkpoint) counts as a new state and gets a new backup.

Routine backups prune the backup directory to the newest
`ISSUE_MEMORY_LOCAL_BACKUP_KEEP` backups of the same database (default 30), and
the pre-migration snapshot is pruned like any other. Copy it somewhere else if
you may need it later. The prune deletes only backups this tool wrote of this
database: a file named `issue_memory_<UTC timestamp>.sqlite3` whose `.json`
manifest names that file, its size and this database (together with the
manifest and any `-wal`/`-shm` file left beside it). Age is the timestamp in the
name, not the file's modification time. It never deletes the live database, the
backup it has just written, the backup being restored, a symlink, a file without
such a manifest, or another database's backups in a shared backup directory.

`ISSUE_MEMORY_LOCAL_BACKUP_KEEP` must be 1 or more for an upgrade: with 0 no
backup could be kept, so the upgrade is aborted with an error that names the
setting, and the database stays at its old version.

To find it after the fact, list the backups and look for the newest one whose
`schema.current_version` is 14:

```bash
issue-memory-maint list-backups
```

## Rolling back to v14

1. Stop every running issue-memory MCP server.
2. Reinstall the release you upgraded from. This step is required: if a release
   with migration 015 opens the restored database, it upgrades it to v15 again.
3. Copy the pre-migration backup and its `.json` manifest to a directory
   outside the backup directory, then check and restore the copy:

   ```bash
   mkdir -p ~/issue-memory-rollback
   cp /path/to/backups/issue_memory_<timestamp>.sqlite3 /path/to/backups/issue_memory_<timestamp>.json ~/issue-memory-rollback/
   issue-memory-maint verify-backup ~/issue-memory-rollback/issue_memory_<timestamp>.sqlite3
   issue-memory-maint restore-backup ~/issue-memory-rollback/issue_memory_<timestamp>.sqlite3
   ```

   `restore-backup` first takes a safety backup of the current (v15) database,
   unless you pass `--no-safety-backup`. In releases before this one, that
   safety backup's prune could delete the restore source when it was the oldest
   backup in a full backup directory, and the restore then replaced the live
   database with an empty one; a source outside the backup directory is never
   pruned. This release refuses a file whose manifest checksum does not match or
   that is not a readable SQLite database with tables, never prunes the restore
   source, and changes nothing in the live database when it refuses.
4. With the old release installed, run `issue-memory-maint schema-version` and
   confirm `current_version` is 14. The old release has no migration pending on
   a v14 database, so the command leaves it at v14. To check without opening
   the database for writing at all, use the read-only one-liner instead; it
   must print 14:

   ```bash
   python3 -c 'import sqlite3, sys; print(sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True).execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0])' /path/to/issue_memory.sqlite3
   ```

Anything written after the upgrade is not in the v14 backup and is lost by the
restore. The safety backup from step 3 keeps a copy of it.

## "Schema upgrade aborted: the pre-migration backup failed"

If the backup cannot be written, the upgrade stops before any migration runs and
a `PreMigrationBackupError` is raised:

```text
Schema upgrade aborted: the pre-migration backup failed, so no migration was
applied and the database <db path> is unchanged at schema v14 (same tables and
rows; SQLite may have switched its journal to WAL). Backup attempted in
<backup dir>: <cause>. ...
```

The database is logically unchanged and still at the old version: the same
schema version, tables and rows. It is not guaranteed to be byte-identical:
opening it may have switched its journal to WAL, or merged a leftover `-wal`
file into the main file. Typical causes are an unwritable or full backup
directory, or a configured `ISSUE_MEMORY_WINDOWS_BACKUP_TARGET` mirror that
cannot be written. Fix the cause named in the message, then start again: the
backup and the upgrade are retried together.

If the backup directory itself cannot be created (for example a regular file
already has its name, or its parent is not writable), the error is the operating
system's (`FileExistsError`, `PermissionError`) rather than
`PreMigrationBackupError`. It is raised before the check runs, and the database
is unchanged in that case too.

In server mode the MCP server process keeps running: every tool call returns
this error until the cause is fixed, and the next tool call after the fix retries
the backup and the upgrade. Nothing is served from a partly upgraded database.
