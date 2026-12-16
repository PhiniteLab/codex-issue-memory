# Installation

`codex-issue-memory` is documented for Linux and WSL environments with Python 3.10+.

## Before you start

Public users should keep these rules in mind:

- the authoritative MCP registration is the single `issue_memory` block in `~/.codex/config.toml` (written only when you pass `--register-codex`)
- the live custom plugin / skill root is `~/.codex/local-plugins/**`
- bundled skill content in this repository is reference-only; any live custom wrapper should live under `~/.codex/local-plugins/**`
- example files in this repository are reference material, not live registration
- this release adds `~/.codex/local-plugins`-friendly wrapper files (`.codex-plugin/plugin.json` and `.mcp.json`) for distribution only

`README.md` documents two install modes:

- **Mode A:** standard MCP install (`bash install.sh --register-codex` writes the live `~/.codex/config.toml` registration)
- **Mode B:** plugin-wrapper/local plugin install (kept as distribution/reference assets)

Mode B alone does not create the live Python environment or authoritative MCP registration; keep using Mode A or the documented manual `config.toml` flow for the actual server runtime.

## Requirements

Required:

- `bash`
- `git`
- `python3`
- `python3-venv`
- `python3-pip`
- `rsync` (the installer copies the bundle with it)
- a working Codex installation if you want MCP integration

Optional but useful:

- `cron` for scheduled backups (`--enable-backup`)
- `sqlite3` for manual inspection

For Ubuntu-based Linux or WSL:

```bash
sudo apt update
sudo apt install -y git bash python3 python3-venv python3-pip rsync
```

Optional extras:

```bash
sudo apt install -y cron sqlite3
```

## Recommended installed setup

```bash
git clone https://github.com/PhiniteLab/codex-issue-memory.git
cd codex-issue-memory
bash install.sh --dry-run        # print every action, write nothing
bash install.sh                  # install the application only
bash install.sh --register-codex # also register the MCP server with Codex
```

By default the installer changes nothing outside its own directories: it does **not**
edit `~/.codex` and does **not** touch the crontab. Registering with Codex and
scheduling backups are separate, explicit choices.

### Installer flags

| Flag | Effect |
| --- | --- |
| `--dry-run` | Print every action the installer would take (directories, copy, venv, `config/install.env`, database, Codex files, cron line) and write nothing. With an existing database it also prints the read-only schema check. |
| `--register-codex` | Add the `issue_memory` MCP server to `$CODEX_HOME/config.toml` and a short workflow block to `$CODEX_HOME/AGENTS.md`. |
| `--no-agents-md` | With `--register-codex`, leave `AGENTS.md` alone. |
| `--enable-backup` | Add one crontab line (ending in the tag `# codex-issue-memory backup`) that runs `scripts/run_backup.sh`. A rerun replaces only the line that ends in that tag, and the previous crontab is first saved to `$STATE_ROOT/log/crontab.codex-issue-memory.bak.<UTC timestamp>.<suffix>`. A crontab that cannot be read (any `crontab -l` failure other than "no crontab") is never replaced. An install or state path that holds a newline or one of `$` `` ` `` `"` `\` `;` `&` `\|` `<` `>` `'` `%` is refused, because cron or the shell it starts would split the line or run part of the path as a command; `scripts/install_cron.sh` then exits 2. |
| `--help` | Show the usage text. |

An unknown argument prints the usage text and exits with status 2 before anything is written.
Exit status 1 means the install was refused or failed. A failed step (rsync, the virtual
environment, pip, the database) also exits 1, not with that tool's own status. Status 3 means
everything was installed but the requested cron entry could not be added (the error is printed).
The installer never runs `sudo`; if the cron service is not running it tells you what to run.

### What the default install does

1. creates the install, data, state and backup directories
2. copies the bundle into the install root with `rsync --delete` (without `venv/`, `.venv/`, `.git/` and caches) and writes the marker file `.codex-issue-memory-install` there
3. creates a Python virtual environment in the install root and installs the package
4. writes `config/install.env` inside the install root (generated, not tracked by git)
5. creates or upgrades the SQLite database (`init-db`)

Because step 2 deletes files in the install root that are not part of the bundle, the
installer refuses to reuse an existing install root that is non-empty and lacks the
`.codex-issue-memory-install` marker. If that directory is an earlier install of this tool,
create the marker (`touch "$INSTALL_ROOT/.codex-issue-memory-install"`) and rerun.

Every root is judged by the directory it really is, so a symbolic link is judged by its
target. Before writing anything the installer also stops with exit status 1 when:

- the install, data, state or backup root is `/`, the home directory or one of its parents;
- `DATA_ROOT`, `STATE_ROOT`, `BACKUP_ROOT` or `CODEX_HOME` is the install root or lies inside
  it (every reinstall replaces the install root and `uninstall.sh` deletes it, so they would
  be deleted with it).

The paths are written to `config/install.env` shell-quoted, so a path that holds `$`, a
backtick, a quote or a newline is read back exactly and never runs as a command.

### What `--register-codex` does

- the `issue_memory` table is written inside a `# >>> codex-issue-memory >>>` / `# <<< codex-issue-memory <<<` block, so the rest of your `config.toml` is kept byte for byte; the block goes before the first table header of the file (after the top-level keys; comment lines directly above that header stay with it), so `codex mcp add` puts a new server after your other `[mcp_servers.*]` tables, outside the markers; a file with no table gets the block at its end, and registering again moves a block written at the end of the file to the new place
- an existing `[mcp_servers.issue_memory]` table outside that block aborts the registration with a message; nothing is changed (there is no `--force`; rename or remove your table first)
- a TOML parser is needed to read or write `config.toml`: Python 3.11 or later, or the `tomli` package on Python 3.10 (the install's own `.venv` has it unless it was built with `SKIP_DEP_INSTALL=1`). Without one, registering and `--remove` exit 1 and change nothing; only `AGENTS.md` is cleaned by `--remove` when there is no `config.toml` at all
- an invalid `config.toml`, or a missing, repeated or reversed marker, also aborts without changes; a marker counts only as a comment line of its own, so the marker text quoted in a comment or inside a string is ignored
- `codex mcp remove <name>`, or `codex mcp add <name>` for a server that already exists, deletes the closing marker when that server's table sits right after our block (Codex keeps the comment lines above a table with that table). Registering again, or `--remove`, puts the closing marker back after our last table, but only when removing the block that way leaves every other setting exactly as it was; otherwise the run stops with nothing changed
- a whole table that another tool added between the markers (`codex mcp add` does this when the issue-memory server is your only MCP server) is healed: registering again, or `--remove`, puts the closing marker right after our tables and keeps that table, byte for byte, after it; a backup is taken. Tables are told apart by their parsed name, so `["mcp_servers".issue_memory.extra]` counts as part of our server and `[mcp_servers."issue_memory.x"]` as another server. A setting inside our own tables (including any sub-table of our server), or a foreign table before them, stops the run with nothing changed (see the problem entry below)
- the `AGENTS.md` block may hold only the lines this installer writes there; a line you added inside it stops registering and `--remove` with nothing changed, so move it above or below the markers first
- if another program changes `config.toml` or `AGENTS.md` while the registration runs, the file is not overwritten and the run exits 1; rerun it
- files are replaced atomically; the previous `config.toml` and `AGENTS.md` are kept next to them as `<name>.codex-issue-memory.bak.<UTC timestamp>`; if a write or the final check fails, the originals are restored, but only into a file that still holds exactly what the run wrote: a file another program wrote in the meantime is left as it is, its backup is kept, and the message names the backup
- when the `codex` command is on `PATH`, `codex mcp get issue_memory` is run against the new config as a final check
- running it again produces identical files

See [CONFIGURATION.md](CONFIGURATION.md) for the registration helper itself.

### Uninstall

```bash
bash uninstall.sh --dry-run      # print what would be removed
bash uninstall.sh                # remove the registration, the cron line and the install root; keep the data
bash uninstall.sh --purge-data   # also delete the data, state and backup directories
```

`uninstall.sh` removes only the marked blocks from `config.toml` and `AGENTS.md`
(restoring the text you had before the install), the crontab line that ends in
`# codex-issue-memory backup`, and the install root when it contains the
`.codex-issue-memory-install` marker. Your data is kept unless you pass `--purge-data`:
when a data, state or backup root or the Codex home lies inside the install root,
`uninstall.sh` stops with exit status 1 before changing anything. When the marked blocks
cannot be removed (for example a stray marker line, or no TOML parser), `uninstall.sh` stops
right there with exit status 1 and removes nothing else, so Codex is never left registered to
a deleted install root. It runs the registration script with the install's own
`.venv/bin/python` unless `PYTHON_BIN` is set.
The `.codex-issue-memory.bak.*` copies next to your Codex files are never deleted.
It exits with status 2 on an unknown argument.

`--purge-data` deletes a data, state or backup directory only when that directory
belongs to this tool, using the same rule as the install root. `install.sh` writes a
`.codex-issue-memory-data` marker into all three directories, and `uninstall.sh --purge-data`
deletes a directory only if it holds that marker. It leaves a directory in place, says why
and how to remove it by hand, finishes the rest of the uninstall and exits with status 1 when it:

- has no marker (a wrong `DATA_ROOT` such as `~/Documents`, or a stale `install.env`);
- is a symbolic link, however it is spelled (`link`, `link/`, `link//`, `link/.`; the target is never touched);
- holds a marker that is not a regular file (a symbolic link or a directory);
- is, or contains, the install root or the Codex home;
- is the home directory, one of its parents or `/`.

An install made before the marker existed has no marker, so its directories are refused too.
Check each directory, then run `touch <directory>/.codex-issue-memory-data` and repeat
`--purge-data`; running `install.sh` again with the same roots also writes the markers.
`install.sh` writes the marker only into a root that is new or empty, already marked, or
recognisably left by an earlier install: the data root holds `issue_memory.sqlite3` and
otherwise only its `-wal`, `-shm` and `.migrate.lock` files and a `backups` directory, the state
root holds only `log`, `run`, `mcp_slots`, `reports`, `calibration_profile.json` and
`issue_memory_mcp_*` files, and the backup root holds only `issue_memory_*.sqlite3` and
`issue_memory_*.json` files. A directory it cannot list (no read or search permission)
counts as not empty. For any other non-empty directory it stops with exit status 1
before writing anything (`--dry-run` reports the same refusal): point `DATA_ROOT`,
`STATE_ROOT` or `BACKUP_ROOT` at an empty or new directory, or check the directory and
`touch` the marker yourself.
`--dry-run --purge-data` prints which directories it would delete and which it would refuse,
exits with the status the real run would have, and writes nothing.

By default, the installer uses:

- install root: `~/infra/codex-issue-memory`
- data root: `~/.local/share/codex-issue-memory`
- state root: `~/.local/state/codex-issue-memory`
- backup root: `~/.local/share/codex-issue-memory/backups`
- Codex home: `~/.codex`

After `--register-codex`, treat these as the live public surfaces:

- `~/.codex/config.toml` for MCP registration
- `~/.codex/AGENTS.md` for home-level instructions
- `~/.codex/local-plugins/**` for live custom plugin / skill assets

The repository still contains bundled skill content under `skills/`, but public users should treat `~/.codex/local-plugins/**` as the live custom skill / plugin root.
The `.mcp.json` file is a template surface (`remote` + `local command`) and does **not** replace the authoritative `~/.codex/config.toml` MCP registration.

## Verify the live setup

After installation with `--register-codex`, restart Codex and verify the public surfaces:

```bash
issue-memory-maint smoke
issue-memory-maint doctor --mode shadow --max-instances 0
issue-memory-maint server-status
issue-memory-maint e2e-mcp-reuse-harness --json
issue-memory-maint metrics --window-days 14
grep -n '^\[mcp_servers.issue_memory\]' ~/.codex/config.toml
```

Check that:

- `~/.codex/config.toml` contains exactly one `[mcp_servers.issue_memory]` block
- the block points at the installed Python entrypoint and current runtime paths
- the generated env sets `ISSUE_MEMORY_SERVER_REQUIRE_OWNER_KEY = "1"`
- the generated env sets `ISSUE_MEMORY_SERVER_OWNER_KEY_ENV = "ISSUE_MEMORY_MAIN_CONVERSATION_KEY"`
- the generated env sets `ISSUE_MEMORY_MAX_MCP_INSTANCES = "0"`
- the generated env includes `ISSUE_MEMORY_SERVER_LOCK_DIR` and duplicate exit code `75`
- `ISSUE_MEMORY_ENABLE_STRATEGY_BANDIT = "1"`
- `ISSUE_MEMORY_ENABLE_STRATEGY_BANDIT_SHADOW_MODE = "1"`
- preference rules, redaction, and calibration are enabled
- any live custom plugin or skill asset you rely on is under `~/.codex/local-plugins/**`

The intended live integration is:

- Codex resolves one stable owner key per main conversation
- the preferred path is explicit `ISSUE_MEMORY_MAIN_CONVERSATION_KEY` injection for main and subagent launches
- current Codex runtimes can also derive that key from `CODEX_THREAD_ID` session lineage
- `ISSUE_MEMORY_MAIN_CONVERSATION_KEY`, `ISSUE_MEMORY_SERVER_OWNER_KEY`, and `ISSUE_MEMORY_MCP_OWNER_KEY` are still supported aliases when needed
- fallback is attempted in this order when explicit injection is unavailable:
  - alias envs (`..._KEY_ENV`)
  - parent-process lineage
  - recent-session inference
  - optional synthetic fallback (`ISSUE_MEMORY_SERVER_ALLOW_SYNTHETIC_OWNER_KEY`)
- subagents for the same conversation must resolve to the same owner key
- duplicate exit code `75` is treated as a reuse signal for the already-owned conversation MCP

## Common installer overrides

You can override installer defaults with environment variables:

```bash
INSTALL_ROOT="$HOME/infra/codex-issue-memory" \
DATA_ROOT="$HOME/.local/share/codex-issue-memory" \
STATE_ROOT="$HOME/.local/state/codex-issue-memory" \
CODEX_HOME="$HOME/.codex" \
bash install.sh
```

Useful toggles:

- `SKIP_DEP_INSTALL=1`
  Install the package without resolving dependencies.
- `WINDOWS_BACKUP_TARGET=/mnt/c/...`
  Mirror backups to a Windows-visible path while keeping the live database inside Linux or WSL storage.

## Manual setup

Use this path if you want to run the package from a checkout without the opinionated installer.

### 1. Install the package

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip setuptools wheel
python -m pip install -e .[dev]
```

### 2. Configure runtime paths

```bash
export ISSUE_MEMORY_HOME="$HOME/.local/share/codex-issue-memory"
export ISSUE_MEMORY_DB_PATH="$ISSUE_MEMORY_HOME/issue_memory.sqlite3"
export ISSUE_MEMORY_STATE_DIR="$HOME/.local/state/codex-issue-memory"
export ISSUE_MEMORY_BACKUP_DIR="$ISSUE_MEMORY_HOME/backups"
export ISSUE_MEMORY_LOG_DIR="$ISSUE_MEMORY_STATE_DIR/log"
```

### 3. Initialize the database

```bash
python -m codex_issue_memory.maintenance init-db
```

### 4. Run the server

```bash
python -m codex_issue_memory.server
```

### 5. Register one live MCP block in Codex

Add a single `issue_memory` MCP block to `~/.codex/config.toml` that launches:

```bash
python -m codex_issue_memory.server
```

Use the example snippets in `templates/` only as references. The live source of truth remains `~/.codex/config.toml`.

### 6. Optional custom plugin / skill asset

If you want a live custom plugin or skill wrapper for Codex, install it under:

```text
~/.codex/local-plugins/**
```

The repository's `skills/issue-memory-self-learning/` directory is bundled reference content. If you install a live custom wrapper, keep it under `~/.codex/local-plugins/**`.

## Path safety

Keep the live SQLite database inside the Linux or WSL filesystem:

- recommended: `~/.local/share/codex-issue-memory/issue_memory.sqlite3`

Avoid these locations for the active writable database:

- `/mnt/c/...`
- cloud-synced live folders
- network-mounted directories

These are acceptable for backup mirrors, but not ideal for the main writable SQLite file.

## Common installation problems

### `[verify] Missing install environment: .../config/install.env`

- Cause: `scripts/verify_install.sh` was run from a fresh clone instead of the installed copy. `config/install.env` is generated by `install.sh` inside the install root and is not part of the repository.
- Effect: the script falls back to source-checkout defaults (it prints `Mode: source-checkout`) and still runs the smoke test; it is not an error.
- Fix: to check the installed bundle, run the script from `INSTALL_ROOT`.

### `Refusing to install ... has no .codex-issue-memory-install marker`

- Cause: the install root exists, is not empty (or cannot be listed) and was not created by this installer.
- Fix: pick another `INSTALL_ROOT`, or, if it is an earlier install of this tool, `touch "$INSTALL_ROOT/.codex-issue-memory-install"` and rerun.

### `config.toml already defines [mcp_servers.issue_memory] outside the codex-issue-memory markers`

- Cause: you (or another tool) already registered a server with that name.
- Fix: rename or remove that table, then rerun `bash install.sh --register-codex`. Nothing was changed.

### `config.toml holds something between the codex-issue-memory markers`

- Cause: a setting that is not ours sits inside `[mcp_servers.issue_memory]` or its `.env`, or a foreign table sits before our tables inside the block. (A whole table added after our tables, for example by `codex mcp add`, is moved out by the next registration or removal and does not cause this.)
- Effect: neither `install.sh --register-codex` nor `uninstall.sh` changes the file, because replacing or removing the block would delete that setting.
- Fix: move the setting above the `# >>> codex-issue-memory >>>` line or below the `# <<< codex-issue-memory <<<` line, then rerun.

### `Refusing to change the crontab: could not read the current crontab`

- Cause: `crontab -l` failed for a reason other than "no crontab" (for example a busy or unreadable spool). Replacing the crontab now could drop your other jobs.
- Effect: the crontab is not changed; `install.sh --enable-backup` exits 3 with everything else installed.
- Fix: check that `crontab -l` works, then run `bash scripts/install_cron.sh` from the install root.

### `ERROR: the Codex files could not be unregistered ... so uninstall stopped`

- Cause: `uninstall.sh` could not remove the marked blocks (the message above it says why).
- Effect: nothing else was removed; the install root, the crontab line and your data are in place, so Codex still finds the server it is registered to.
- Fix: fix the reported problem (or remove the marked blocks by hand), then rerun `bash uninstall.sh`.

### `crontab not found`

- Cause: cron is not installed.
- Fix: install cron, or leave out `--enable-backup`.

### Codex does not show `issue_memory`

- Restart Codex after installation.
- Inspect `~/.codex/config.toml` and confirm there is exactly one `[mcp_servers.issue_memory]` block.
- Run `issue-memory-maint doctor --mode shadow --max-instances 0`.
- Confirm the configured command points to the correct Python environment.

### Custom plugin or skill content seems ignored

- Confirm you are using `~/.codex/local-plugins/**` for live custom assets.
- Restart Codex after changing plugin or MCP configuration.
