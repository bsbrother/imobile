#!/usr/bin/env bash
# Re-measure flow 2026 with a WORKING regime detector, with and without the bear gate.
#
# Why: ts_7AZ_96MA_flow_v2._detect_regime_cached imported `backtest.market_regime`, which does
# not exist. A bare `except` turned that into 'normal', so (a) every regime-conditional LHB
# threshold ran on the normal profile and (b) FLOW_SKIP_REGIMES=bear could never match — the
# first bearskip A/B reproduced the baseline to the cent because the gate was dead code.
# Import fixed to backtest.utils.market_regime; this script measures the consequence.
#
#   1. baseline, fixed detector      -> 20260101_20261031_ts_7AZ_96MA_flow_review
#   2. FLOW_SKIP_REGIMES=bear        -> 20260101_20261031_ts_7AZ_96MA_flow_review_bearskip
#
# The pre-fix baseline is kept as ..._regimebug for the record.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/run_flow_2026_regimefix.log

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    mkdir -p logs
    exec setsid "$0" "$@" >> "$LOG" 2>&1 < /dev/null
fi

STAMP=$(date +%Y%m%d_%H%M%S)
say() { echo "[$(date '+%F %T')] $*"; }
RESULTS=backtest/results

.venv/bin/python trading_test/engine_preflight.py || { echo "!! another engine is running"; exit 9; }

# preserve the pre-fix run as evidence
if [ -d "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review" ]; then
    rm -rf "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review_regimebug"
    mv "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review" \
       "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review_regimebug"
    say "pre-fix baseline preserved as ..._regimebug"
fi

run_arm() {   # $1 tag  $2 extra env (may be empty)  $3 destination dir
    local tag=$1
    local extra=$2
    local dest=$3
    local tmp="backtest/results/_tmp_${tag}"
    rm -rf "$tmp"; mkdir -p "$tmp"
    say "start $tag"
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

run_arm flow26_fix "" \
        "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review"

run_arm flow26_bear "FLOW_SKIP_REGIMES=bear" \
        "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review_bearskip"

say "all arms finished"
