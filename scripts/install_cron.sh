#!/usr/bin/env bash
set -euo pipefail

THIS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_ROOT="$(cd "$THIS_DIR/.." && pwd)"

# shellcheck disable=SC1091
source "$INSTALL_ROOT/config/install.env"

CRON_SCHEDULE="${CRON_SCHEDULE:-17 */2 * * *}"
CRON_TAG="# codex-issue-memory backup"
CRON_COMMAND="bash \"$INSTALL_ROOT/scripts/run_backup.sh\" >/dev/null 2>>\"$STATE_ROOT/log/backup.cron.log\" $CRON_TAG"

# cron ends a line at a newline and turns % into one, so such a path could add a job.
case "$CRON_COMMAND" in
  *$'\n'* | *$'\r'* | *%*)
    echo "Refusing to add the cron entry: the install or state path holds a newline or a %." >&2
    exit 1
    ;;
esac

mkdir -p "$STATE_ROOT/log"

if ! command -v crontab >/dev/null 2>&1; then
  echo "crontab not found. Install cron first, then rerun: bash scripts/install_cron.sh" >&2
  exit 1
fi

existing="$(crontab -l 2>/dev/null || true)"
filtered="$(printf '%s\n' "$existing" | grep -v -- ' # codex-issue-memory backup$' || true)"
if [[ -n "$filtered" ]]; then
  printf '%s\n%s %s\n' "$filtered" "$CRON_SCHEDULE" "$CRON_COMMAND" | crontab -
else
  printf '%s %s\n' "$CRON_SCHEDULE" "$CRON_COMMAND" | crontab -
fi

echo "Installed cron entry:"
echo "$CRON_SCHEDULE $CRON_COMMAND"
echo "If the cron service is not running, start it yourself (for example: sudo systemctl enable --now cron)."
