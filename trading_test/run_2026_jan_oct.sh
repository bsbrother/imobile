#!/usr/bin/env bash
# Extend the 2026 window to 2026-10-31 and re-cut the continuous 2024-2026 run.
#
# WHY: the 2026 legs on disk stop at 2026-09-30. October's data is in the cache (last
# trading day 2026-10-28), so the "newest returns" window is 2026-01-01 -> 2026-10-31.
#
# Runs, sequential (each fresh run wipes shared/db/test_imobile.db):
#   1. ts_7AZ_96MA_flow_review  2026-01 -> 2026-10   (the 2026 champion to beat)
#   2. ts_turning_point         2026-01 -> 2026-10   (2-slot arm; the per-year table needs it)
#   3. ts_turning_point         2024-01 -> 2026-10   (continuous headline; full re-run, not a
#      resume: a resumed run would inherit whatever ledger sits in shared/db at the seam)
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/run_2026_jan_oct.log

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    mkdir -p logs
    exec setsid "$0" "$@" >> "$LOG" 2>&1 < /dev/null
fi

STAMP=$(date +%Y%m%d_%H%M%S)
say() { echo "[$(date '+%F %T')] $*"; }

run_one() {   # $1 start  $2 end  $3 strategy  $4 tag
    local start=$1 end=$2 strat=$3 tag=$4
    local dir="backtest/results/${start}_${end}_${strat}"
    say "start $tag: $strat $start->$end"
    env -u PYTHONPATH \
        REPORT_DIR=backtest/results \
        REVIEW_ADJUSTMENTS_PATH="/tmp/review_adjustments_${tag}_${STAMP}.json" \
        REVIEW_OUTPUT="/tmp/review_adjustments_${tag}_${STAMP}.json" \
        TP_PANEL_CACHE_KEY="${tag}_${STAMP}" \
        .venv/bin/python backtest/engine.py "$start" "$end" "$strat" \
        --no-search --no-ai >> "$LOG" 2>&1
    local rc=$?
    # The engine swallows a strategy RuntimeError and still exits 0, which is how an
    # aborted flow run (LHB cache short of the window) left an empty dir behind.
    local n; n=$(ls "$dir"/report_orders_*.md 2>/dev/null | wc -l)
    if [ "$rc" -ne 0 ] || [ "$n" -lt 1 ]; then
        say "FAILED $tag rc=$rc reports=$n — see $LOG"
        exit 1
    fi
    say "done  $tag rc=$rc reports=$n dir=$dir"
}

.venv/bin/python trading_test/engine_preflight.py || { echo "!! another engine is running"; exit 9; }

run_one 20260101 20261031 ts_7AZ_96MA_flow_review flow2026
run_one 20260101 20261031 ts_turning_point        turn2026
run_one 20240101 20261031 ts_turning_point        turn2426

say "all runs finished"
ls -d backtest/results/*2026*/ backtest/results/*20261031*/ 2>/dev/null
