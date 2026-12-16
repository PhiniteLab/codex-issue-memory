#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: bash uninstall.sh [--dry-run] [--purge-data] [--help]

Removes what install.sh set up and keeps your data:

  - the codex-issue-memory blocks in $CODEX_HOME/config.toml and AGENTS.md
    (everything else in those files is left as it is; timestamped backups of the
    previous files are kept next to them). When they cannot be removed, uninstall
    stops there with exit status 1 and removes nothing else.
  - the crontab line tagged "# codex-issue-memory backup"
  - the install root, only when it holds the .codex-issue-memory-install marker

  --purge-data  also delete the data, state and backup directories, each only
                when it holds the .codex-issue-memory-data marker that install.sh
                writes; any other directory is left in place and the exit status is 1
  --dry-run     print every action that would be taken and change nothing
  --help        show this text

Locations come from the environment (INSTALL_ROOT, DATA_ROOT, STATE_ROOT,
BACKUP_ROOT, CODEX_HOME), then from the install root's config/install.env.
USAGE
}

DRY_RUN=0
PURGE_DATA=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --purge-data) PURGE_DATA=1 ;;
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

SENTINEL=".codex-issue-memory-install"
DATA_MARKER=".codex-issue-memory-data"
CRON_TAG="codex-issue-memory backup"
# Only the line install_cron.sh writes: it ends with this tag.
CRON_LINE_RE=' # codex-issue-memory backup$'

plan() { printf '[dry-run] would %s\n' "$*"; }

# Values already in the environment win over the ones recorded by install.sh.
load_install_env() {
  local file="$1" name
  local -A keep=()
  [[ -f "$file" ]] || return 0
  for name in INSTALL_ROOT DATA_ROOT STATE_ROOT BACKUP_ROOT CODEX_HOME; do
    if [[ -n "${!name+x}" ]]; then keep[$name]="${!name}"; fi
  done
  # shellcheck disable=SC1090
  source "$file"
  for name in "${!keep[@]}"; do
    printf -v "$name" '%s' "${keep[$name]}"
  done
}

# True when removing PATH could take out the home directory or something above it.
is_dangerous() {
  local canon
  canon="$(realpath -m -- "$1")"
  case "$canon" in
    ""|"/"|"$HOME_CANON") return 0 ;;
  esac
  [[ "$HOME_CANON" == "$canon"/* ]]
}

# Prints why PATH must not be deleted by --purge-data; prints nothing when it is ours.
purge_refusal() {
  local path="$1" canon other
  # realpath -s normalises every trailing '/', '//' and '/.' without following links, so
  # "link", "link/" and "link//" are all recognised as the link itself.
  if [[ -L "$(realpath -s -m -- "$path")" ]]; then
    echo "it is a symbolic link"
    return
  fi
  canon="$(realpath -m -- "$path")"
  other="$(realpath -m -- "$INSTALL_ROOT")"
  if [[ "$other" == "$canon" || "$other" == "$canon"/* ]]; then
    echo "it is, or contains, the install root"
    return
  fi
  other="$(realpath -m -- "$CODEX_HOME")"
  if [[ "$other" == "$canon" || "$other" == "$canon"/* ]]; then
    echo "it is, or contains, the Codex home"
    return
  fi
  if [[ ! -d "$path" ]]; then
    echo "it is not a directory"
  elif [[ ! -f "$path/$DATA_MARKER" || -L "$path/$DATA_MARKER" ]]; then
    echo "it has no $DATA_MARKER marker, so install.sh did not create it"
  fi
}

main() {
  local script_dir failed=0 existing filtered path reason
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  HOME_CANON="$(realpath -m -- "$HOME")"

  if [[ -z "${INSTALL_ROOT:-}" && -e "$script_dir/$SENTINEL" ]]; then
    INSTALL_ROOT="$script_dir"
  fi
  load_install_env "${INSTALL_ROOT:-$HOME/infra/codex-issue-memory}/config/install.env"
  INSTALL_ROOT="${INSTALL_ROOT:-$HOME/infra/codex-issue-memory}"
  DATA_ROOT="${DATA_ROOT:-$HOME/.local/share/codex-issue-memory}"
  STATE_ROOT="${STATE_ROOT:-$HOME/.local/state/codex-issue-memory}"
  BACKUP_ROOT="${BACKUP_ROOT:-$DATA_ROOT/backups}"
  CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"
  # The install's own interpreter has a TOML parser (tomli on Python 3.10); python3 may not.
  local python_bin="${PYTHON_BIN:-python3}"
  if [[ -z "${PYTHON_BIN:-}" && -x "$INSTALL_ROOT/.venv/bin/python" ]]; then
    python_bin="$INSTALL_ROOT/.venv/bin/python"
  fi

  local target name install_canon
  for target in "$INSTALL_ROOT" "$DATA_ROOT" "$STATE_ROOT" "$BACKUP_ROOT"; do
    if is_dangerous "$target"; then
      echo "Refusing to continue: $target is the home directory, one of its parents or /." >&2
      return 1
    fi
  done
  # Step 3 deletes the install root, so a data root or Codex home inside it would go too.
  install_canon="$(realpath -m -- "$INSTALL_ROOT")"
  for name in DATA_ROOT STATE_ROOT BACKUP_ROOT CODEX_HOME; do
    target="$(realpath -m -- "${!name}")"
    if [[ "$target" == "$install_canon" || "$target" == "$install_canon"/* ]]; then
      {
        echo "Refusing to continue: $name=${!name} is inside the install root $INSTALL_ROOT,"
        echo "  which uninstall deletes. Nothing was changed. Move it out of the install root first."
      } >&2
      return 1
    fi
  done

  if [[ "$DRY_RUN" == "1" ]]; then
    echo "Dry run: nothing will be removed."
  fi

  echo "[1/4] Codex registration"
  if [[ -e "$CODEX_HOME/config.toml" || -e "$CODEX_HOME/AGENTS.md" ]]; then
    local reg_args=(--remove --codex-home "$CODEX_HOME")
    if [[ "$DRY_RUN" == "1" ]]; then
      plan "remove the codex-issue-memory blocks from $CODEX_HOME/config.toml and AGENTS.md; planned changes:"
      reg_args+=(--dry-run)
    fi
    # Deleting the install root while Codex is still registered would leave Codex starting a
    # command that no longer exists, so a failure here stops the whole uninstall.
    if ! "$python_bin" "$script_dir/scripts/register_codex.py" "${reg_args[@]}"; then
      if [[ "$DRY_RUN" == "1" ]]; then
        echo "[dry-run] the real run would stop here: the Codex files could not be unregistered (see above); nothing else would be removed." >&2
      else
        {
          echo "ERROR: the Codex files could not be unregistered (see the message above), so uninstall stopped."
          echo "  Nothing else was removed: the install root, the crontab line and your data are in place,"
          echo "  and Codex still finds the server it is registered to. Fix the problem above, then rerun uninstall.sh."
        } >&2
      fi
      return 1
    fi
  else
    echo "No Codex files at $CODEX_HOME; nothing to unregister."
  fi

  echo "[2/4] Cron backup"
  existing=""
  if command -v crontab >/dev/null 2>&1; then
    existing="$(crontab -l 2>/dev/null || true)"
  fi
  if grep -q -- "$CRON_LINE_RE" <<<"$existing"; then
    filtered="$(grep -v -- "$CRON_LINE_RE" <<<"$existing" || true)"
    if [[ "$DRY_RUN" == "1" ]]; then
      plan "remove the crontab line tagged '$CRON_TAG'"
    elif [[ -n "$filtered" ]]; then
      printf '%s\n' "$filtered" | crontab -
      echo "Removed the tagged crontab line."
    else
      crontab -r
      echo "Removed the tagged crontab line (the crontab is now empty)."
    fi
  else
    echo "No crontab line tagged '$CRON_TAG'."
  fi

  echo "[3/4] Install root"
  if [[ ! -e "$INSTALL_ROOT" ]]; then
    echo "No install root at $INSTALL_ROOT."
  elif [[ ! -e "$INSTALL_ROOT/$SENTINEL" ]]; then
    echo "Leaving $INSTALL_ROOT in place: it has no $SENTINEL marker (installs before 0.3.0 did not write one, or the directory is not ours)."
    echo "If it holds only this project's install, remove it yourself: rm -rf -- \"$INSTALL_ROOT\""
  elif [[ "$DRY_RUN" == "1" ]]; then
    plan "delete the install root $INSTALL_ROOT"
  else
    rm -rf -- "${INSTALL_ROOT:?}"
    echo "Removed $INSTALL_ROOT."
  fi

  echo "[4/4] Data"
  if [[ "$PURGE_DATA" == "1" ]]; then
    for path in "$DATA_ROOT" "$STATE_ROOT" "$BACKUP_ROOT"; do
      [[ -e "$path" || -L "$path" ]] || continue
      reason="$(purge_refusal "$path")"
      if [[ -n "$reason" ]]; then
        if [[ "$DRY_RUN" == "1" ]]; then
          plan "NOT delete $path: $reason"
        else
          echo "Not deleting $path: $reason." >&2
        fi
        if [[ "$reason" == "it has no "* ]]; then
          echo "  If it holds codex-issue-memory data (an install from before this marker existed), check it, then run: touch \"$path/$DATA_MARKER\"" >&2
        fi
        echo "  To remove it yourself, check it and delete it by hand." >&2
        failed=1
      elif [[ "$DRY_RUN" == "1" ]]; then
        plan "delete $path (--purge-data)"
      else
        rm -rf -- "${path:?}"
        echo "Removed $path."
      fi
    done
  else
    echo "Kept your data (pass --purge-data to delete it):"
    echo "  data:    $DATA_ROOT"
    echo "  state:   $STATE_ROOT"
    echo "  backups: $BACKUP_ROOT"
  fi

  if [[ -d "$CODEX_HOME" ]]; then
    while IFS= read -r path; do
      echo "Kept backup of a Codex file: $path (delete it by hand if you no longer need it)"
    done < <(find "$CODEX_HOME" -maxdepth 1 -name '*.codex-issue-memory.bak.*' | sort)
  fi

  if [[ "$DRY_RUN" == "1" ]]; then
    echo "Dry run complete: nothing was removed."
  fi
  return "$failed"
}

# The whole script is parsed before main runs, so deleting this very file (when it
# lives in the install root) cannot break the run.
main
exit $?
