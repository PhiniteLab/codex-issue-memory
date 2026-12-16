#!/usr/bin/env bash
set -euo pipefail

THIS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_ROOT="$(cd "$THIS_DIR/.." && pwd)"

# shellcheck disable=SC1091
source "$INSTALL_ROOT/config/install.env"

CRON_SCHEDULE="${CRON_SCHEDULE:-17 */2 * * *}"
CRON_TAG="# codex-issue-memory backup"
CRON_COMMAND="bash \"$INSTALL_ROOT/scripts/run_backup.sh\" >/dev/null 2>>\"$STATE_ROOT/log/backup.cron.log\" $CRON_TAG"

# cron runs the line with /bin/sh, which acts on these characters even inside the double
# quotes around a path; cron itself ends the entry at a newline and turns % into one.
UNSAFE_CHARS=$'$`"\\;&|<>\'%\n\r'
for path in "$INSTALL_ROOT" "$STATE_ROOT"; do
  if [[ "$path" == *["$UNSAFE_CHARS"]* ]]; then
    {
      echo "Refusing to add the cron entry: the path $(printf '%q' "$path") holds a newline or one of"
      echo "  \$ \` \" \\ ; & | < > ' %, which the shell that cron starts would run as code."
      echo "  Choose install and state paths without them, then run: bash scripts/install_cron.sh"
    } >&2
    exit 2
  fi
done

mkdir -p "$STATE_ROOT/log"

if ! command -v crontab >/dev/null 2>&1; then
  echo "crontab not found. Install cron first, then rerun: bash scripts/install_cron.sh" >&2
  exit 1
fi

# The new crontab replaces the whole old one, so a crontab that cannot be read is never
# replaced: only "no crontab for <user>" means there is none yet.
list_err="$(mktemp "$STATE_ROOT/log/crontab-l.XXXXXX")"
status=0
existing="$(crontab -l 2>"$list_err")" || status=$?
reason="$(cat "$list_err")"
rm -f "$list_err"
if [[ "$status" != "0" ]]; then
  if [[ "$reason" != *"no crontab"* ]]; then
    echo "Refusing to change the crontab: could not read the current crontab (${reason:-crontab -l exited with status $status}). It was not changed." >&2
    exit 1
  fi
  existing=""
fi

line="$CRON_SCHEDULE $CRON_COMMAND"
filtered="$(printf '%s\n' "$existing" | grep -v -- ' # codex-issue-memory backup$' || true)"
if [[ -n "$filtered" ]]; then
  new="$filtered"$'\n'"$line"
else
  new="$line"
fi

if [[ "$new" == "$existing" ]]; then
  echo "The cron entry is already installed:"
else
  if [[ -n "$existing" ]]; then
    saved="$(mktemp "$STATE_ROOT/log/crontab.codex-issue-memory.bak.$(date -u +%Y%m%dT%H%M%SZ).XXXXXX")"
    printf '%s\n' "$existing" > "$saved"
    echo "Saved the previous crontab to $saved"
  fi
  printf '%s\n' "$new" | crontab -
  echo "Installed cron entry:"
fi
echo "$line"
echo "If the cron service is not running, start it yourself (for example: sudo systemctl enable --now cron)."
