#!/usr/bin/env bash
# Hold-clock and concentration arms, queued behind the review arms.
#
# config.json ships max_hold_days=1 for every regime (with min_hold_days=2, which flatly
# contradicts it), so a position lives one session and the book never stacks. That is why
# tripling the ticket size still left deployed capital near 30%:
#
#   shipped                  +40.55%  -20.16%  expo 29.3%  ticket ¥48k
#   FLOW_SIZE_SLOTS=6        +56.43%  -18.68%  expo 29.1%  ticket ¥94k
#   FLOW_SIZE_SLOTS=4        +65.11%  -24.33%  expo 31.7%  ticket ¥139k
#   FLOW_SIZE_SLOTS=4 +bear  +60.73%  -12.89%  expo 26.1%  ticket ¥133k
#
#   9. FLOW_MAX_HOLD_DAYS=2 (stack two sessions) + size4 + bear gate
#  10. FLOW_SIZE_SLOTS=3 + FLOW_MAX_POS_PCT=0.40 (pairs, ~40% tickets) + bear gate
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/run_flow_2026_hold.log

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    mkdir -p logs
    exec setsid "$0" "$@" >> "$LOG" 2>&1 < /dev/null
fi

STAMP=$(date +%Y%m%d_%H%M%S)
say() { echo "[$(date '+%F %T')] $*"; }
RESULTS=backtest/results

say "waiting for the review arms to clear"
while pgrep -f "[r]un_flow_2026_noreview" >/dev/null || pgrep -f "[e]ngine[.]py" >/dev/null; do
    sleep 120
done
say "engine clear"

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

run_arm flow26_hold2 "FLOW_MAX_HOLD_DAYS=2 FLOW_SIZE_SLOTS=4 FLOW_SKIP_REGIMES=bear" \
        "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review_hold2_bear"

run_arm flow26_size3 "FLOW_SIZE_SLOTS=3 FLOW_MAX_POS_PCT=0.40 FLOW_SKIP_REGIMES=bear" \
        "$RESULTS/20260101_20261031_ts_7AZ_96MA_flow_review_size3par_bear"

say "hold/concentration arms finished"
