#!/usr/bin/env bash
# The c2 book with a liquidity cap: no order may exceed 2% of the name's previous-day turnover.
#
# Why: the c2 arm's tickets run ¥98k median / ¥321k p90 / ¥394k max. Measured against the names it
# actually bought, the median ticket was 0.20% of that day's turnover — fine — but the tail was 8%
# and, on one name, 75% of a ¥390k-turnover stock. Those fills cannot happen at the open at the
# backtest's price, and they are what the fill-at-open model quietly pays for.
#
# FLOW_MAX_ADV_PCT=0.02 caps each ticket at 2% of the previous session's turnover, so a ¥300k order
# now requires a ¥15M-turnover name. The row used is the one the picker saw (target_date - 1).
set -u
cd /home/kasm-user/apps/imobile || exit 1
export PYTHONUNBUFFERED=1
START=${START:-20260101}
END=${END:-20261031}
SRC=ts_7AZ_96MA_flow_hold
STAGE=backtest/results/_ab/hold5_bear_c2_adv
LOG=logs/run_flow_c2adv.log
STAMP=$(date -u +%Y%m%d_%H%M%S)
rm -rf "$STAGE"; mkdir -p "$STAGE" logs
if pgrep -f "[.]venv/bin/python backtest/engine.py" >/dev/null; then
  echo "[$(date -u +%H:%M:%S)] another engine is running — abort" | tee -a "$LOG"; exit 1
fi
echo "[$(date -u +%H:%M:%S)] start hold5_bear_c2_adv (2% of ADV)" | tee -a "$LOG"
env -u PYTHONPATH REPORT_DIR="$STAGE" EXEC_REALISM=costs FLOW_SKIP_REGIMES=bear \
    FLOW_SIZE_SLOTS=2 FLOW_MAX_POS_PCT=0.55 FLOW_MAX_ADV_PCT=0.02 \
    REVIEW_ADJUSTMENTS_PATH="/tmp/review_adj_c2adv_${STAMP}.json" \
    REVIEW_OUTPUT="/tmp/review_adj_c2adv_${STAMP}.json" \
    TP_PANEL_CACHE_KEY="c2adv_${STAMP}" \
    .venv/bin/python backtest/engine.py "$START" "$END" "$SRC" --no-search --no-ai >> "$LOG" 2>&1
rc=$?
produced="$STAGE/${START}_${END}_${SRC}"
n=$(ls "$produced"/report_orders_*.md 2>/dev/null | wc -l)
echo "[$(date -u +%H:%M:%S)] adv: rc=$rc reports=$n" | tee -a "$LOG"
if [ "$rc" = 0 ] && [ "$n" -ge 150 ]; then
  dest=backtest/results/${START}_${END}_${SRC}_hold5_bear_c2_adv
  rm -rf "$dest"; mv "$produced" "$dest"; rm -rf "$STAGE"
  echo "[$(date -u +%H:%M:%S)] -> $dest" | tee -a "$LOG"
else
  echo "[$(date -u +%H:%M:%S)] FAILED — left in $STAGE" | tee -a "$LOG"; exit 1
fi