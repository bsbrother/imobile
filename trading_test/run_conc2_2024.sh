#!/usr/bin/env bash
# 2024 A/B: the 2-slot concentration arm ("conc2") against the kept plain 2024 run.
#
# There is no strategy module named ts_turning_point_conc2 — the suffix is a directory
# label used by trading_test/ab_turning_*.sh for "ts_turning_point with MAX_POS_*=2".
# The strategy's own .env section already pins MAX_POS_*=2, so this run states the
# override explicitly and writes into its own REPORT_DIR (a fresh run wipes the report
# dir it is given), then drops the artifacts beside the kept run as
# 20240101_20241231_ts_turning_point_conc2.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/run_conc2_2024.log

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    mkdir -p logs
    exec setsid "$0" "$@" >> "$LOG" 2>&1 < /dev/null
fi

STAMP=$(date +%Y%m%d_%H%M%S)
TMP=backtest/results/_tmp_conc2_2024
DST=backtest/results/20240101_20241231_ts_turning_point_conc2
say() { echo "[$(date '+%F %T')] $*"; }

.venv/bin/python trading_test/engine_preflight.py || { echo "!! another engine is running"; exit 9; }

rm -rf "$TMP"; mkdir -p "$TMP"
say "start conc2 2024: ts_turning_point with MAX_POS_*=2"
env -u PYTHONPATH \
    REPORT_DIR="$TMP" \
    REVIEW_ADJUSTMENTS_PATH="/tmp/review_adjustments_conc2_${STAMP}.json" \
    REVIEW_OUTPUT="/tmp/review_adjustments_conc2_${STAMP}.json" \
    TP_PANEL_CACHE_KEY="conc2_2024_${STAMP}" \
    MAX_POS_BULL=2 MAX_POS_NORMAL=2 MAX_POS_VOLATILE=2 MAX_POS_BEAR=2 \
    .venv/bin/python backtest/engine.py 20240101 20241231 ts_turning_point \
    --no-search --no-ai >> "$LOG" 2>&1
rc=$?

SRC="$TMP/20240101_20241231_ts_turning_point"
n=$(ls "$SRC"/report_orders_*.md 2>/dev/null | wc -l)
say "rc=$rc reports=$n"
if [ "$rc" -ne 0 ] || [ "$n" -lt 200 ]; then say "FAILED"; exit 1; fi

rm -rf "$DST"
mv "$SRC" "$DST"
cp shared/db/test_imobile.db "$DST/ledger.db" 2>/dev/null || true
rm -rf "$TMP"
say "artifacts -> $DST"
