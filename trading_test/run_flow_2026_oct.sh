#!/usr/bin/env bash
# ts_7AZ_96MA_flow 2026-01-01 -> 2026-10-31.
#
# This is the run the first chained attempt lost: ts_7AZ_96MA_flow_v2 aborts in
# check_lhb_coverage() when the LHB institutional cache stops before the run end, and the
# engine swallows that RuntimeError and exits 0 — so the chain moved on and left an empty
# results dir. The cache has since been rebuilt to 20261030, and this script refuses to
# report success unless the run directory actually holds reports for the last month.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/run_flow_2026_oct.log

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    mkdir -p logs
    exec setsid "$0" "$@" >> "$LOG" 2>&1 < /dev/null
fi

DIR=backtest/results/20260101_20261031_ts_7AZ_96MA_flow_review
STAMP=$(date +%Y%m%d_%H%M%S)
say() { echo "[$(date '+%F %T')] $*"; }

.venv/bin/python trading_test/engine_preflight.py || { echo "!! another engine is running"; exit 9; }

say "start flow 20260101->20261031"
env -u PYTHONPATH \
    REPORT_DIR=backtest/results \
    REVIEW_ADJUSTMENTS_PATH="/tmp/review_adjustments_flow26_${STAMP}.json" \
    REVIEW_OUTPUT="/tmp/review_adjustments_flow26_${STAMP}.json" \
    TP_PANEL_CACHE_KEY="flow26_${STAMP}" \
    .venv/bin/python backtest/engine.py 20260101 20261031 ts_7AZ_96MA_flow_review \
    --no-search --no-ai >> "$LOG" 2>&1
rc=$?

n=$(ls "$DIR"/report_orders_*.md 2>/dev/null | wc -l)
oct=$(ls "$DIR"/report_orders_202610*.md 2>/dev/null | wc -l)
say "rc=$rc reports=$n october=$oct"
if [ "$n" -lt 190 ] || [ "$oct" -lt 10 ]; then
    say "FAILED: incomplete run (need ~198 reports, >=10 in October)"
    exit 1
fi
say "OK"
