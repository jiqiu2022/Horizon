#!/usr/bin/env bash
# Started by cron once a day. Skips if another run is still going, and keeps 30 days of logs.
set -uo pipefail
cd "$(dirname "$0")" || exit 1
mkdir -p logs state
exec 9> state/run.lock
log="logs/daily-$(date -u +%F).log"
if ! flock -n 9; then
    echo "$(date -u '+%F %T') skipped: another run is still going" >> "$log"
    exit 1
fi
echo "$(date -u '+%F %T') started" >> "$log"
./run.sh --hours 24 </dev/null >> "$log" 2>&1
code=$?
echo "$(date -u '+%F %T') finished with exit code $code" >> "$log"
find logs -name 'daily-*.log' -mtime +30 -delete
exit "$code"
