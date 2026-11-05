#!/usr/bin/env bash
# Continuous 2024-01-01 -> 2026-09-30 run of ts_turning_point (the 2-slot arm).
#
# WHY: every 2024/2025/2026 figure in the study comes from per-year runs, and chaining
# them re-bases to ¥600,000 each January with no positions carried over. This is the one
# measurement that answers "would a single 33-month run have returned the same?"
#
# ts_turning_point's own .env section already pins MAX_POS_*=2, so no env override here —
# that is what makes it the same arm as 2024 (+18.16%) and 2025 (+37.99%).
# Detached under setsid: a gateway restart SIGTERMs Hermes-tracked children.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/turning_2024_2026.log

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    mkdir -p logs
    exec setsid "$0" "$@" >> "$LOG" 2>&1 < /dev/null
fi

START=${1:-20240101}
END=${2:-20260930}
REPORT_DIR=${REPORT_DIR:-backtest/results}
STAMP=$(date +%Y%m%d_%H%M%S)
say() { echo "[$(date '+%F %T')] $*"; }

say "continuous turning run $START->$END into $REPORT_DIR; log=$LOG"
.venv/bin/python trading_test/engine_preflight.py || { echo "!! another engine is running"; exit 9; }

env -u PYTHONPATH \
    REPORT_DIR="$REPORT_DIR" \
    REVIEW_ADJUSTMENTS_PATH="/tmp/review_adjustments_t2426_${STAMP}.json" \
    REVIEW_OUTPUT="/tmp/review_adjustments_t2426_${STAMP}.json" \
    TP_PANEL_CACHE_KEY="turning_2426_${STAMP}" \
    .venv/bin/python backtest/engine.py "$START" "$END" ts_turning_point \
    --no-search --no-ai >> "$LOG" 2>&1
rc=$?
say "finished rc=$rc dir=${REPORT_DIR}/${START}_${END}_ts_turning_point"
