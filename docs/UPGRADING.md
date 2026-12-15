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

Migrations run automatically the first time the database is opened: on the first
tool call of the MCP server, or by `issue-memory-maint init-db`. There is no
down-migration. A database at v15 stays at v15 unless you restore a backup.

Check the current version with:

```bash
issue-memory-maint schema-version
```

## The automatic pre-migration backup

Before any pending migration runs on a database that already holds data, a full
SQLite snapshot is taken with the same mechanism as `issue-memory-maint backup`:

- it is written to the backup directory, `ISSUE_MEMORY_BACKUP_DIR` (default
  `$ISSUE_MEMORY_HOME/backups`, that is `~/.local/share/codex-issue-memory/backups`);
- the file is named `issue_memory_<UTC timestamp>.sqlite3`, with a `.json`
  manifest next to it recording its SHA-256 and its schema version;
- the log line `Pre-migration backup of ... written to <path>` names the file.

No backup is taken for a new, empty database or when the database is already up
to date, so a normal restart writes no file.

Routine backups prune the backup directory to the newest
`ISSUE_MEMORY_LOCAL_BACKUP_KEEP` files (default 30), and the pre-migration
snapshot is pruned like any other. Copy it somewhere else if you may need it
later.

To find it after the fact, list the backups and look for the newest one whose
`schema.current_version` is 14:

```bash
issue-memory-maint list-backups
```

## Rolling back to v14

1. Stop every running issue-memory MCP server.
2. Reinstall the release you upgraded from. This step is required: if a release
   with migration 015 opens the restored database, it upgrades it to v15 again.
3. Check and restore the pre-migration backup:

   ```bash
   issue-memory-maint verify-backup /path/to/issue_memory_<timestamp>.sqlite3
   issue-memory-maint restore-backup /path/to/issue_memory_<timestamp>.sqlite3
   ```

   `restore-backup` refuses a file whose manifest checksum does not match. It
   first takes a safety backup of the current (v15) database, unless you pass
   `--no-safety-backup`.
4. Run `issue-memory-maint schema-version` and confirm `current_version` is 14.

Anything written after the upgrade is not in the v14 backup and is lost by the
restore. The safety backup from step 3 keeps a copy of it.

## "Schema upgrade aborted: the pre-migration backup failed"

If the backup cannot be written, the upgrade stops before any migration runs and
a `PreMigrationBackupError` is raised:

```text
Schema upgrade aborted: the pre-migration backup failed, so no migration was
applied and the database <db path> is unchanged at schema v14. Backup attempted
in <backup dir>: <cause>. ...
```

The database and its data are unchanged and still at the old version. Typical
causes are an unwritable or full backup directory, or a configured
`ISSUE_MEMORY_WINDOWS_BACKUP_TARGET` mirror that cannot be written. Fix the
cause named in the message, then start again: the backup and the upgrade are
retried together. Until then, every tool call of the MCP server fails with this
error; nothing is served from a partly upgraded database.
