#!/usr/bin/env bash
# Turnover arms: the review overlay is what pins the book to one-day holds.
#
# Every concentration arm so far logs "HOLD_DAYS_MULT=0.5: bull max_hold 1 → 1d" — the review's
# holding_days_mult has already cut max_hold to 1 by the time HOLD_DAYS_MULT multiplies it. One-day
# holds mean ~2-3 names open at a time, which is why deployed capital sat at 29-32% even after the
# ticket size tripled:
#
#   shipped                  +40.55%  -20.16%  expo 29.3%  ticket ¥48k
#   FLOW_SIZE_SLOTS=6        +56.43%  -18.68%  expo 29.1%  ticket ¥94k
#   FLOW_SIZE_SLOTS=4        +65.11%  -24.33%  expo 31.7%  ticket ¥139k
#   FLOW_SIZE_SLOTS=4 +bear  +60.73%  -12.89%  expo 26.1%  ticket ¥133k   <- gate halves DD
#
# REVIEW_DISABLE=1 restores multi-day holds so positions stack.
#   7. size4 + no review
#   8. size4 + no review + bear gate
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/run_flow_2026_noreview.log

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    mkdir -p logs
    exec setsid "$0" "$@" >> "$LOG" 2>&1 < /dev/null
fi

STAMP=$(date +%Y%m%d_%H%M%S)
say() { echo "[$(date '+%F %T')] $*"; }
RESULTS=backtest/results

.venv/bin/python trading_test/engine_preflight.py || { echo "!! another engine is running"; exit 9; }

run_arm() {   # $1 tag  $2 extra env  $3 destination dir
    local tag=$1
    local extra=$2
    local dest=$3
    local tmp="backtest/results/_tmp_${tag}"
    rm -rf "$tmp"; mkdir -p "$tmp"
    say "start $tag ($extra)"
    # shellcheck disable=SC2086
    env -u PYTHONPATH REPORT_DIR="$tmp" $extra \
        REVIEW_ADJUSTMENTS_PATH="/tmp/review_adjustments_${tag}_${STAMP}.json" \
        REVIEW_OUTPUT="/tmp/review_adjustments_${tag}_${STAMP}.json" \
        TP_PANEL_CACHE_KEY="${tag}_${STAMP}" \
        .venv/bin/python backtest/engine.py 20260101 20261031 ts_7AZ_96MA_flow_review \
        --no-search --no-ai >> "$LOG" 2>&1
    local rc=$?
    local src="$tmp/20260101_20261031_ts_7AZ_96MA_flow_review"
    local n; n=$(ls "$src"/report_orders_*.md 2>/dev/null | wc -l)
    say "done $tag rc=$rc reports=$n"
    if [ "$rc" -ne 0 ] || [ "$n" -lt 190 ]; then say "FAILED $tag"; return 1; fi
    rm -rf "$dest"; mv "$src" "$dest"; rm -rf "$tmp"
    say "artifacts -> $dest"
}

run_arm flow26_size4_norev "FLOW_SIZE_SLOTS=4 REVIEW_DISABLE=1" \
        "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review_size4_norev"

run_arm flow26_size4_norev_bear "FLOW_SIZE_SLOTS=4 REVIEW_DISABLE=1 FLOW_SKIP_REGIMES=bear" \
        "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review_size4_norev_bear"

say "turnover arms finished"
