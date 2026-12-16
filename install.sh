#!/usr/bin/env bash
set -euo pipefail
# A failing step (rsync, venv, pip, init-db, ...) exits 1 rather than with that tool's own
# status, so 2 (unknown argument) and 3 (cron entry not added) keep their documented meaning.
trap 'echo "ERROR: the install stopped at a failed step (status $?); see the message above." >&2; exit 1' ERR

usage() {
  cat <<'EOF'
Usage: bash install.sh [--dry-run] [--register-codex] [--enable-backup] [--no-agents-md] [--help]

By default this installs the application only: it copies the bundle into the
install root, builds a virtual environment, writes config/install.env and
initializes the database. It does not touch the Codex home or the crontab.

  --dry-run         print every action that would be taken and write nothing
  --register-codex  add the MCP server to $CODEX_HOME/config.toml and a short
                    workflow block to $CODEX_HOME/AGENTS.md
  --enable-backup   add one crontab entry that runs scripts/run_backup.sh
  --no-agents-md    with --register-codex, leave AGENTS.md alone
  --help            show this text

Locations come from the environment: INSTALL_ROOT, DATA_ROOT, STATE_ROOT,
BACKUP_ROOT, CODEX_HOME, WINDOWS_BACKUP_TARGET, PYTHON_BIN, SKIP_DEP_INSTALL.
EOF
}

DRY_RUN=0
REGISTER_CODEX=0
ENABLE_BACKUP=0
WRITE_AGENTS=1
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --register-codex) REGISTER_CODEX=1 ;;
    --enable-backup) ENABLE_BACKUP=1 ;;
    --no-agents-md) WRITE_AGENTS=0 ;;
    --help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

SCRIPT_SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

INSTALL_ROOT="${INSTALL_ROOT:-$HOME/infra/codex-issue-memory}"
DATA_ROOT="${DATA_ROOT:-$HOME/.local/share/codex-issue-memory}"
STATE_ROOT="${STATE_ROOT:-$HOME/.local/state/codex-issue-memory}"
BACKUP_ROOT="${BACKUP_ROOT:-$DATA_ROOT/backups}"
WINDOWS_BACKUP_TARGET="${WINDOWS_BACKUP_TARGET:-}"
CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
SKIP_DEP_INSTALL="${SKIP_DEP_INSTALL:-0}"
SENTINEL=".codex-issue-memory-install"
DATA_MARKER=".codex-issue-memory-data"
CRON_TAG="# codex-issue-memory backup"

RAW_INSTALL_ROOT="${INSTALL_ROOT%/}"
INSTALL_ROOT_CANON="$(realpath -m -- "$INSTALL_ROOT")"
SCRIPT_SOURCE_CANON="$(realpath -m -- "$SCRIPT_SOURCE_DIR")"
HOME_CANON="$(realpath -m -- "$HOME")"
COPY_IN_PLACE=0
case "$RAW_INSTALL_ROOT" in
  ""|"/"|"."|".."|"$HOME")
    echo "Refusing destructive copy for dangerous INSTALL_ROOT: $INSTALL_ROOT" >&2
    exit 1
    ;;
esac
# True when canonical path $1 is $2 or lies under it.
at_or_under() { [[ "$1" == "$2" || "$1" == "${2%/}"/* ]]; }
# Every root is judged on its canonical path, so a symlink is judged by what it points at.
for var in INSTALL_ROOT DATA_ROOT STATE_ROOT BACKUP_ROOT; do
  if at_or_under "$HOME_CANON" "$(realpath -m -- "${!var}")"; then
    echo "Refusing to install: $var=${!var} is /, the home directory or one of its parents." >&2
    exit 1
  fi
done
# The install root is replaced on every reinstall and deleted by uninstall.sh, so nothing
# that must survive may live inside it.
for var in DATA_ROOT STATE_ROOT BACKUP_ROOT CODEX_HOME; do
  if at_or_under "$(realpath -m -- "${!var}")" "$INSTALL_ROOT_CANON"; then
    {
      echo "Refusing to install: $var=${!var} is inside INSTALL_ROOT=$INSTALL_ROOT."
      echo "  Every reinstall and uninstall.sh replace or delete the install root, and $var with it."
      echo "  Choose a $var outside the install root."
    } >&2
    exit 1
  fi
done
if [[ "$INSTALL_ROOT_CANON" == "$SCRIPT_SOURCE_CANON" ]]; then
  COPY_IN_PLACE=1
elif [[ "$INSTALL_ROOT_CANON" == "$SCRIPT_SOURCE_CANON"/* ]] || [[ "$SCRIPT_SOURCE_CANON" == "$INSTALL_ROOT_CANON"/* ]]; then
  echo "Refusing destructive copy between nested source/install paths: $INSTALL_ROOT" >&2
  exit 1
fi

# True when directory $1 has an entry, or cannot be listed: contents that cannot be
# checked count as present.
not_empty() {
  [[ ! -r "$1" || ! -x "$1" || -n "$(find "$1" -mindepth 1 -print -quit 2>/dev/null)" ]]
}

# The copy below deletes whatever is in the install root that the bundle does not
# contain, so an existing directory is only reused when an earlier install marked it.
if [[ "$COPY_IN_PLACE" == "0" && -e "$INSTALL_ROOT" ]]; then
  if [[ ! -d "$INSTALL_ROOT" ]]; then
    echo "Refusing to install: $INSTALL_ROOT exists and is not a directory." >&2
    exit 1
  fi
  if [[ ! -f "$INSTALL_ROOT_CANON/$SENTINEL" || -L "$INSTALL_ROOT_CANON/$SENTINEL" ]] \
    && not_empty "$INSTALL_ROOT_CANON"; then
    {
      echo "Refusing to install into $INSTALL_ROOT: it is not empty (or cannot be listed) and has no $SENTINEL marker,"
      echo "so it was not created by this installer and its contents would be deleted."
      echo "Choose another INSTALL_ROOT, or empty the directory."
      echo "If it is an earlier install of this tool, run: touch \"$INSTALL_ROOT/$SENTINEL\""
    } >&2
    exit 1
  fi
fi
# The data, state and backup roots get the .codex-issue-memory-data marker, and
# uninstall.sh --purge-data deletes whatever carries it. So a root is only marked when it
# is new or empty, already marked, or recognisably left by an earlier install of this tool.
# Prints why DIR (a canonical path) may not be marked; prints nothing when it may.
root_refusal() {
  local kind="$1" dir="$2" entry name marker="$2/$DATA_MARKER"
  [[ -e "$dir" ]] || return 0
  if [[ ! -d "$dir" ]]; then
    echo "it exists and is not a directory"
    return 0
  fi
  if [[ -L "$marker" || ( -e "$marker" && ! -f "$marker" ) ]]; then
    echo "its $DATA_MARKER is not a regular file"
    return 0
  fi
  if [[ -f "$marker" ]]; then return 0; fi
  if [[ ! -r "$dir" || ! -x "$dir" ]]; then
    echo "it cannot be listed (no read or search permission), so its contents cannot be checked"
    return 0
  fi
  if ! not_empty "$dir"; then return 0; fi
  if [[ "$kind" == "data" && ! -f "$dir/issue_memory.sqlite3" ]]; then
    echo "it is not empty and holds no issue_memory.sqlite3"
    return 0
  fi
  while IFS= read -r -d '' entry; do
    name="${entry##*/}"
    case "$kind:$name" in
      data:issue_memory.sqlite3 | data:issue_memory.sqlite3-wal | data:issue_memory.sqlite3-shm) ;;
      data:issue_memory.sqlite3.migrate.lock | data:backups) ;;
      state:log | state:run | state:mcp_slots | state:reports | state:calibration_profile.json | state:issue_memory_mcp_*) ;;
      backup:issue_memory_*.sqlite3 | backup:issue_memory_*.json) ;;
      *)
        echo "it is not empty and holds files this tool does not create (for example $name)"
        return 0
        ;;
    esac
  done < <(find "$dir" -mindepth 1 -maxdepth 1 -print0)
}

ROOTS_REFUSED=0
CHECKED_ROOTS=()
for spec in "DATA_ROOT:data" "STATE_ROOT:state" "BACKUP_ROOT:backup"; do
  var="${spec%%:*}"
  dir="${!var}"
  canon="$(realpath -m -- "$dir")"
  seen=0
  for checked in "${CHECKED_ROOTS[@]}"; do
    if [[ "$checked" == "$canon" ]]; then seen=1; fi
  done
  [[ "$seen" == "0" ]] || continue
  CHECKED_ROOTS+=("$canon")
  reason="$(root_refusal "${spec##*:}" "$canon")"
  if [[ -n "$reason" ]]; then
    {
      echo "Refusing to install: $var=$dir was not created by this installer: $reason."
      echo "  Point $var at an empty or new directory, or, if it is an earlier install of this tool,"
      echo "  check it and run: touch \"$dir/$DATA_MARKER\""
    } >&2
    ROOTS_REFUSED=1
  fi
done
[[ "$ROOTS_REFUSED" == "0" ]] || exit 1

if [[ "$COPY_IN_PLACE" == "0" ]] && ! command -v rsync >/dev/null 2>&1; then
  echo "rsync is required to copy the bundle into the install root; install it and rerun." >&2
  exit 1
fi

plan() { printf '[dry-run] would %s\n' "$*"; }

if [[ "$DRY_RUN" == "1" ]]; then
  echo "Dry run: nothing will be written."
fi

echo "[1/7] Directory layout"
if [[ "$DRY_RUN" == "1" ]]; then
  plan "create (if missing) $INSTALL_ROOT, $DATA_ROOT, $STATE_ROOT, $BACKUP_ROOT"
  plan "write the ownership marker $DATA_MARKER into $DATA_ROOT, $STATE_ROOT and $BACKUP_ROOT (uninstall.sh --purge-data deletes only roots that hold it)"
else
  mkdir -p "$INSTALL_ROOT" "$DATA_ROOT" "$STATE_ROOT" "$BACKUP_ROOT"
  for root in "$DATA_ROOT" "$STATE_ROOT" "$BACKUP_ROOT"; do
    echo "codex-issue-memory data directory; uninstall.sh --purge-data only deletes a directory that holds this file." > "$root/$DATA_MARKER"
  done
fi

echo "[2/7] Copying bundle into install root"
if [[ "$COPY_IN_PLACE" == "1" ]]; then
  echo "Install root is the source directory; skipping bundle copy."
elif [[ "$DRY_RUN" == "1" ]]; then
  plan "rsync --delete the bundle from $SCRIPT_SOURCE_DIR into $INSTALL_ROOT (excluding .venv, venv, .git, _PRIVATE-* notes, caches, build output) and write $INSTALL_ROOT/$SENTINEL"
else
  rsync -a --delete \
    --exclude "/.venv" \
    --exclude "/venv" \
    --exclude "/.git" \
    --exclude "/_PRIVATE-*" \
    --exclude "__pycache__" \
    --exclude ".pytest_cache" \
    --exclude "dist" \
    --exclude "build" \
    --exclude "/$SENTINEL" \
    "$SCRIPT_SOURCE_DIR"/ "$INSTALL_ROOT"/
  echo "codex-issue-memory install root; uninstall.sh only removes a directory that holds this file." > "$INSTALL_ROOT/$SENTINEL"
fi

echo "[3/7] Python environment"
if [[ "$DRY_RUN" == "1" ]]; then
  if [[ "$SKIP_DEP_INSTALL" == "1" ]]; then
    plan "create $INSTALL_ROOT/.venv with $PYTHON_BIN and pip install -e $INSTALL_ROOT --no-deps"
  else
    plan "create $INSTALL_ROOT/.venv with $PYTHON_BIN and pip install -e $INSTALL_ROOT (downloads dependencies)"
  fi
else
  "$PYTHON_BIN" -m venv "$INSTALL_ROOT/.venv"
  "$INSTALL_ROOT/.venv/bin/python" -m pip install --upgrade pip setuptools wheel
  if [[ "$SKIP_DEP_INSTALL" == "1" ]]; then
    "$INSTALL_ROOT/.venv/bin/python" -m pip install -e "$INSTALL_ROOT" --no-deps
  else
    "$INSTALL_ROOT/.venv/bin/python" -m pip install -e "$INSTALL_ROOT"
  fi
fi

echo "[4/7] Install environment"
if [[ "$DRY_RUN" == "1" ]]; then
  plan "write $INSTALL_ROOT/config/install.env"
else
  mkdir -p "$INSTALL_ROOT/config"
  # The file is sourced by bash, so every value is written shell-quoted (%q): a path holding
  # $, `, " or a newline reads back as exactly that path and never runs as code.
  env_line() { printf 'export %s=%q\n' "$1" "$2"; }
  {
    env_line INSTALL_ROOT "$INSTALL_ROOT"
    env_line DATA_ROOT "$DATA_ROOT"
    env_line STATE_ROOT "$STATE_ROOT"
    env_line BACKUP_ROOT "$BACKUP_ROOT"
    env_line WINDOWS_BACKUP_TARGET "$WINDOWS_BACKUP_TARGET"
    env_line CODEX_HOME "$CODEX_HOME"
    env_line ISSUE_MEMORY_HOME "$DATA_ROOT"
    env_line ISSUE_MEMORY_DB_PATH "$DATA_ROOT/issue_memory.sqlite3"
    env_line ISSUE_MEMORY_STATE_DIR "$STATE_ROOT"
    env_line ISSUE_MEMORY_BACKUP_DIR "$BACKUP_ROOT"
    env_line ISSUE_MEMORY_WINDOWS_BACKUP_TARGET "$WINDOWS_BACKUP_TARGET"
    # shellcheck disable=SC2016  # expanded when the file is sourced, not now
    printf '%s\n' 'export ISSUE_MEMORY_LOCAL_BACKUP_KEEP="${ISSUE_MEMORY_LOCAL_BACKUP_KEEP:-30}"' \
      'export ISSUE_MEMORY_MIRROR_BACKUP_KEEP="${ISSUE_MEMORY_MIRROR_BACKUP_KEEP:-15}"'
    env_line ISSUE_MEMORY_LOG_DIR "$STATE_ROOT/log"
    env_line ISSUE_MEMORY_SERVER_LOCK_DIR "$STATE_ROOT/run"
    env_line ISSUE_MEMORY_SERVER_DUPLICATE_EXIT_CODE "${ISSUE_MEMORY_SERVER_DUPLICATE_EXIT_CODE:-75}"
    env_line ISSUE_MEMORY_SERVER_REQUIRE_OWNER_KEY "${ISSUE_MEMORY_SERVER_REQUIRE_OWNER_KEY:-1}"
    env_line ISSUE_MEMORY_SERVER_OWNER_KEY_ENV "${ISSUE_MEMORY_SERVER_OWNER_KEY_ENV:-ISSUE_MEMORY_MAIN_CONVERSATION_KEY}"
    env_line ISSUE_MEMORY_SERVER_ALLOW_SYNTHETIC_OWNER_KEY "${ISSUE_MEMORY_SERVER_ALLOW_SYNTHETIC_OWNER_KEY:-1}"
    env_line ISSUE_MEMORY_SERVER_ENFORCE_PARENT_SINGLETON "${ISSUE_MEMORY_SERVER_ENFORCE_PARENT_SINGLETON:-1}"
    env_line ISSUE_MEMORY_SERVER_PARENT_INSTANCE_IDLE_TIMEOUT_SECONDS "${ISSUE_MEMORY_SERVER_PARENT_INSTANCE_IDLE_TIMEOUT_SECONDS:-0}"
    env_line ISSUE_MEMORY_SERVER_PARENT_INSTANCE_MONITOR_INTERVAL_SECONDS "${ISSUE_MEMORY_SERVER_PARENT_INSTANCE_MONITOR_INTERVAL_SECONDS:-1.0}"
    env_line ISSUE_MEMORY_ENFORCE_SINGLE_MCP_INSTANCE "${ISSUE_MEMORY_ENFORCE_SINGLE_MCP_INSTANCE:-0}"
    env_line ISSUE_MEMORY_MAX_MCP_INSTANCES "${ISSUE_MEMORY_MAX_MCP_INSTANCES:-0}"
    env_line ISSUE_MEMORY_ENABLE_CALIBRATION_PROFILE "${ISSUE_MEMORY_ENABLE_CALIBRATION_PROFILE:-1}"
    env_line ISSUE_MEMORY_CALIBRATION_PROFILE_PATH "$STATE_ROOT/calibration_profile.json"
  } > "$INSTALL_ROOT/config/install.env"
fi

echo "[5/7] Database"
DB_FILE="$DATA_ROOT/issue_memory.sqlite3"
if [[ "$DRY_RUN" == "1" ]]; then
  if [[ -f "$DB_FILE" ]]; then
    plan "run init-db on the existing database $DB_FILE (applies pending schema migrations)"
    schema_state="$(
      PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SCRIPT_SOURCE_DIR/src" \
        ISSUE_MEMORY_HOME="$DATA_ROOT" ISSUE_MEMORY_DB_PATH="$DB_FILE" \
        ISSUE_MEMORY_STATE_DIR="$STATE_ROOT" ISSUE_MEMORY_BACKUP_DIR="$BACKUP_ROOT" \
        "$PYTHON_BIN" -m codex_issue_memory.maintenance schema-version 2>&1 | tr -s ' \n' ' '
    )" || schema_state="could not be read"
    echo "[dry-run] database schema (read-only check): $schema_state"
  else
    plan "create the database $DB_FILE with init-db"
  fi
else
  # shellcheck disable=SC1091
  source "$INSTALL_ROOT/config/install.env"
  "$INSTALL_ROOT/.venv/bin/python" -m codex_issue_memory.maintenance init-db
fi

REGISTER_ARGS=(
  --install-root "$INSTALL_ROOT"
  --data-root "$DATA_ROOT"
  --state-root "$STATE_ROOT"
  --backup-root "$BACKUP_ROOT"
  --codex-home "$CODEX_HOME"
)
[[ "$WRITE_AGENTS" == "1" ]] || REGISTER_ARGS+=(--no-agents-md)

echo "[6/7] Codex registration"
if [[ "$REGISTER_CODEX" != "1" ]]; then
  echo "Skipped: $CODEX_HOME is not touched (pass --register-codex to opt in)."
elif [[ "$DRY_RUN" == "1" ]]; then
  if [[ "$WRITE_AGENTS" == "1" ]]; then
    plan "update $CODEX_HOME/config.toml and $CODEX_HOME/AGENTS.md (previous files are kept as timestamped backups); planned changes:"
  else
    plan "update $CODEX_HOME/config.toml (AGENTS.md left alone); planned changes:"
  fi
  if ! "$PYTHON_BIN" "$SCRIPT_SOURCE_DIR/scripts/register_codex.py" "${REGISTER_ARGS[@]}" --dry-run; then
    echo "[dry-run] the real run would stop here: the Codex registration check failed (see above)." >&2
    exit 1
  fi
else
  if ! "$INSTALL_ROOT/.venv/bin/python" "$INSTALL_ROOT/scripts/register_codex.py" "${REGISTER_ARGS[@]}"; then
    echo "ERROR: Codex registration failed; the application is installed, the Codex files were left as they were." >&2
    exit 1
  fi
fi

echo "[7/7] Cron backup"
CRON_FAILED=0
if [[ "$ENABLE_BACKUP" != "1" ]]; then
  echo "Skipped: the crontab is not touched (pass --enable-backup to opt in)."
elif [[ "$DRY_RUN" == "1" ]]; then
  plan "add one crontab line tagged '$CRON_TAG' (schedule ${CRON_SCHEDULE:-17 */2 * * *}) that runs $INSTALL_ROOT/scripts/run_backup.sh"
elif ! bash "$INSTALL_ROOT/scripts/install_cron.sh"; then
  CRON_FAILED=1
fi

if [[ "$DRY_RUN" == "1" ]]; then
  echo "Dry run complete: nothing was written."
  exit 0
fi

cat <<EOF

Install complete.

Install root:        $INSTALL_ROOT
Data root:           $DATA_ROOT
State root:          $STATE_ROOT
Backup root:         $BACKUP_ROOT
Windows mirror root: ${WINDOWS_BACKUP_TARGET:-<not configured>}
Codex home:          $CODEX_HOME
EOF

if [[ "$REGISTER_CODEX" == "1" ]]; then
  cat <<EOF

Next:
  1. Restart Codex (or open a new Codex session).
  2. Run: bash $INSTALL_ROOT/scripts/verify_install.sh
  3. Optionally inspect: $CODEX_HOME/config.toml
EOF
else
  cat <<EOF

Codex was not changed. To register the MCP server, rerun with --register-codex.
Then restart Codex and run: bash $INSTALL_ROOT/scripts/verify_install.sh
EOF
fi

if [[ "$CRON_FAILED" == "1" ]]; then
  echo "ERROR: the cron backup was not installed (see the message above); everything else is installed." >&2
  exit 3
fi
