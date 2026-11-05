#!/usr/bin/env bash
# Capital deployment arms: the 2026 flow run only ever had 29.3 % of NAV invested (mean), so
# 70 % of the account earned nothing. Every BUY was sized `base / max_positions` = cash/12 while
# the run held ~6 names. FLOW_SIZE_SLOTS divides by the number of names actually held.
#
#   3. FLOW_SIZE_SLOTS=6                 -> expects ~2x exposure, same picks
#   4. FLOW_SIZE_SLOTS=6 + bear gate     -> removes the September/October entries too
#
# Waits for the regimefix chain (baseline + bearskip) to finish first: one engine at a time.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/run_flow_2026_size.log

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    mkdir -p logs
    exec setsid "$0" "$@" >> "$LOG" 2>&1 < /dev/null
fi

STAMP=$(date +%Y%m%d_%H%M%S)
say() { echo "[$(date '+%F %T')] $*"; }
RESULTS=backtest/results

say "waiting for the regimefix chain to finish"
while pgrep -f "[r]un_flow_2026_regimefix" >/dev/null || pgrep -f "[e]ngine[.]py" >/dev/null; do
    sleep 60
done
say "previous chain clear"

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

run_arm flow26_size6 "FLOW_SIZE_SLOTS=6" \
        "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review_size6"

run_arm flow26_size6bear "FLOW_SIZE_SLOTS=6 FLOW_SKIP_REGIMES=bear" \
        "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review_size6_bear"

say "sizing arms finished"
