#!/usr/bin/env bash
# 2026 A/B: does withholding NEW entries in a bear tape fix the months that hurt?
#
# The 2026 flow run lost 8.77 % (Mar), 2.95 % (Sep) and 10.99 % (Oct). October was 17/17 bear
# sessions and September 16/21 — the same tape on which ts_turning_point (TP_SKIP_REGIMES=bear)
# sat in cash and lost nothing. FLOW_SKIP_REGIMES=bear gives the flow picker the same gate.
# Writes into its own REPORT_DIR so the baseline directory is not clobbered, then renames.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/run_flow_2026_bear.log

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    mkdir -p logs
    exec setsid "$0" "$@" >> "$LOG" 2>&1 < /dev/null
fi

TMP=backtest/results/_tmp_flow_bear
STAMP=$(date +%Y%m%d_%H%M%S)
say() { echo "[$(date '+%F %T')] $*"; }

.venv/bin/python trading_test/engine_preflight.py || { echo "!! another engine is running"; exit 9; }

rm -rf "$TMP"; mkdir -p "$TMP"
say "start flow 2026-01..10 with FLOW_SKIP_REGIMES=bear"
env -u PYTHONPATH \
    REPORT_DIR="$TMP" \
    FLOW_SKIP_REGIMES=bear \
    REVIEW_ADJUSTMENTS_PATH="/tmp/review_adjustments_flowbear_${STAMP}.json" \
    REVIEW_OUTPUT="/tmp/review_adjustments_flowbear_${STAMP}.json" \
    TP_PANEL_CACHE_KEY="flowbear_${STAMP}" \
    .venv/bin/python backtest/engine.py 20260101 20261031 ts_7AZ_96MA_flow_review \
    --no-search --no-ai >> "$LOG" 2>&1
rc=$?

SRC="$TMP/20260101_20261031_ts_7AZ_96MA_flow_review"
DST=backtest/results/20260101_20261031_ts_7AZ_96MA_flow_review_bearskip
n=$(ls "$SRC"/report_orders_*.md 2>/dev/null | wc -l)
say "rc=$rc reports=$n"
if [ "$rc" -ne 0 ] || [ "$n" -lt 190 ]; then say "FAILED"; exit 1; fi

rm -rf "$DST"; mv "$SRC" "$DST"; rm -rf "$TMP"
say "artifacts -> $DST"
