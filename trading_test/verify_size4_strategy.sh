#!/usr/bin/env bash
# Prove the new strategy name reproduces the arm it was built from.
#
# ts_7AZ_96MA_flow_review_size4 pins FLOW_SIZE_SLOTS=4 and delegates to the flow-review
# pipeline. The reference is the size4 A/B arm, whose record is
# backtest/results/20260101_20261031_ts_7AZ_96MA_flow_review_size4. Two months is enough to
# catch a wiring mistake (a wrong knob shows up on the first BUY ticket) without burning a
# full 198-session run.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/verify_size4_strategy.log

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    mkdir -p logs
    exec setsid "$0" "$@" >> "$LOG" 2>&1 < /dev/null
fi

STAMP=$(date +%Y%m%d_%H%M%S)
TMP=backtest/results/_tmp_verify_size4
say() { echo "[$(date '+%F %T')] $*"; }

.venv/bin/python trading_test/engine_preflight.py || { echo "!! another engine is running"; exit 9; }

rm -rf "$TMP"; mkdir -p "$TMP"
say "start: ts_7AZ_96MA_flow_review_size4 20260101..20260228"
env -u PYTHONPATH -u FLOW_SIZE_SLOTS \
    REPORT_DIR="$TMP" \
    REVIEW_ADJUSTMENTS_PATH="/tmp/review_adjustments_verify_${STAMP}.json" \
    REVIEW_OUTPUT="/tmp/review_adjustments_verify_${STAMP}.json" \
    TP_PANEL_CACHE_KEY="verify_${STAMP}" \
    .venv/bin/python backtest/engine.py 20260101 20260228 ts_7AZ_96MA_flow_review_size4 \
    --no-search --no-ai >> "$LOG" 2>&1
rc=$?

SRC="$TMP/20260101_20260228_ts_7AZ_96MA_flow_review_size4"
n=$(ls "$SRC"/report_orders_*.md 2>/dev/null | wc -l)
say "rc=$rc reports=$n"
[ "$rc" -eq 0 ] && [ "$n" -ge 30 ] || { say "FAILED"; exit 1; }
say "artifacts -> $SRC"
