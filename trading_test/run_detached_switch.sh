#!/usr/bin/env bash
# Finish the 2025-26 switch run in a session the gateway cannot touch.
#
# WHY: the gateway watchdog restarts the Hermes gateways (weixin error bursts, ~10 min
# cadence on a bad night), and every restart SIGTERMs Hermes-tracked background children.
# Three attempts at this run died that way — 23:16, 11:47, 12:48 — each time mid-session
# with no traceback in the log. setsid puts the engine in its own session, so the restart
# cannot reach it (this is the same pattern as ~/run_a_detached.sh).
#
# WHY THE RETRY LOOP: even detached, a run can still die (host, OOM, a stray pkill). The
# engine's --resume skips every date that already has a report and keeps the ledger, so a
# retry costs one in-flight session instead of a night.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

END=20260930
OUT=backtest/results/20250101_20260930_ts_switch_momentum
RUNLOG=logs/switch_flatten_detached.log
REVIEW=/tmp/review_adjustments_switch_flatten_20261101_105919.json
CACHE=switch_flatten_20261101_105919
AUDIT=/tmp/momentum_decisions_flatten_20261101_105919.csv

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    exec setsid "$0" "$@" >> "$RUNLOG" 2>&1 < /dev/null
fi

mkdir -p logs
echo "== $(date '+%F %T') detached switch runner start (log $RUNLOG)"

for attempt in $(seq 1 20); do
    last=$(ls "$OUT"/report_orders_*.md 2>/dev/null | tail -1 | sed 's/.*_\([0-9]*\)\.md/\1/')
    if [ -n "${last:-}" ] && [ "$last" -ge "$END" ]; then
        echo "== $(date '+%F %T') already complete (last $last)"
        break
    fi
    echo "== $(date '+%F %T') attempt $attempt from ${last:-scratch}"
    PYTHONPATH= \
    REPORT_DIR=backtest/results \
    SWITCH_SCHEDULE_CSV=trading_test/momentum_schedule_flatten.csv \
    SWITCH_FLATTEN=1 \
    REVIEW_ADJUSTMENTS_PATH="$REVIEW" \
    REVIEW_OUTPUT="$REVIEW" \
    TP_PANEL_CACHE_KEY="$CACHE" \
    SWITCH_AUDIT_CSV="$AUDIT" \
        .venv/bin/python backtest/engine.py 20250101 "$END" ts_switch_momentum \
        --no-search --no-ai --resume >> "$RUNLOG" 2>&1
    echo "== $(date '+%F %T') attempt $attempt rc=$?"
    sleep 5
done

echo "== $(date '+%F %T') detached switch runner done"
