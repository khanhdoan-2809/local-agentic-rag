#!/bin/sh
# Turn on Redis AOF persistence without losing data. Run it BEFORE
# `docker compose up -d` recreates the redis container with --appendonly yes.
#
# Why: a Redis that starts with --appendonly yes and finds no AOF file starts
# EMPTY. It does not read dump.rdb. Turning AOF on while Redis runs makes it
# write the AOF from memory first, so the restart keeps the data.
#
# Safe to run on every deploy: it changes nothing when AOF is already on, and
# skips when Redis is not running (first deploy). Run it from the folder that
# holds the compose file.
set -eu

cli() { docker compose exec -T redis redis-cli "$@"; }

if ! cli PING >/dev/null 2>&1; then
    echo "Redis is not running: nothing to switch."
    exit 0
fi

cli CONFIG SET appendonly yes >/dev/null

# Wait until Redis has written the whole AOF (at most 2 minutes).
i=0
while [ "$i" -lt 120 ]; do
    info=$(cli INFO persistence)
    case "$info" in
        *aof_rewrite_in_progress:1* | *aof_rewrite_scheduled:1*)
            i=$((i + 1))
            sleep 1
            ;;
        *aof_last_bgrewrite_status:ok*)
            echo "Redis AOF is on."
            exit 0
            ;;
        *)
            echo "Redis could not write its AOF file; not restarting it." >&2
            exit 1
            ;;
    esac
done
echo "Redis did not finish writing its AOF in 2 minutes; not restarting it." >&2
exit 1
