#!/usr/bin/env bash
# Concentration arms. Measured so far (2026-01-01..10-31, 600k start):
#
#   shipped (dead regime)             +51.31%   expo 28.8%   med ticket ¥48.5k   3.4 pos/session
#   shipped (regime fixed)            +40.55%   expo 29.3%   med ticket ¥48.3k   3.4 pos/session
#   FLOW_SIZE_SLOTS=6                 +56.43%   expo 29.1%   med ticket ¥93.6k   2.7 pos/session
#
# Two things that arm proved: the ticket size doubles (knob works) and the book stays at ~29%
# because only ~3 names get funded per session and holds are one day. Bigger tickets did buy
# better-ranked names, so return AND drawdown both improved. Next: keep concentrating.
#
#   5. FLOW_SIZE_SLOTS=4                     -> 25% per name, ~3 names ~= 75% deployed
#   6. FLOW_SIZE_SLOTS=4 + FLOW_SKIP_REGIMES=bear (gate now inside _apply_flow_filter_v2)
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/run_flow_2026_conc.log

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

run_arm flow26_size4 "FLOW_SIZE_SLOTS=4" \
        "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review_size4"

run_arm flow26_size4bear "FLOW_SIZE_SLOTS=4 FLOW_SKIP_REGIMES=bear" \
        "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review_size4_bear"

say "concentration arms finished"
