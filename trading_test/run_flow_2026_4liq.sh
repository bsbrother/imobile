#!/usr/bin/env bash
# The 4-slot book under the same honest friction as the c2 liq arm, so 2-vs-4 names is compared
# on one cost model instead of two.
#
# The 2%-of-turnover cap alone (+36.50%) did not do this — the pick universe contains rows whose
# "turnover" is a few tens of thousands of yuan (thin names, stale prints), and capping to 2% of
# those turns a ¥300k order into a ¥300 one. The right instrument is a floor: skip the name if it
# does not trade, then cap the ticket at a share of what it does trade.
#
#   FLOW_MIN_ADV=5000000      only names that turned over >= ¥5M the previous session
#   *_SLIPPAGE_PCT=0.005      charge 0.50%/side instead of 0.15% — the strategy's universe
#                             turns over ¥5-15M a day, so a ¥300k ticket is 2-6% of the tape
#                             and cannot plausibly cost 0.15% to cross
#   FLOW_MAX_ADV_PCT=0.05     ticket <= 5% of that turnover (>= ¥1.5M at the floor, so a ¥300k
#                            ticket needs ~¥6M of turnover to be unconstrained)
#   FLOW_SIZE_SLOTS=2         the concentration that reaches the target
#   FLOW_SKIP_REGIMES=bear    no new names in a bear tape
set -u
cd /home/kasm-user/apps/imobile || exit 1
export PYTHONUNBUFFERED=1
START=${START:-20260101}
END=${END:-20261031}
SRC=ts_7AZ_96MA_flow_hold
STAGE=backtest/results/_ab/hold5_bear_4_liq
LOG=logs/run_flow_4liq.log
STAMP=$(date -u +%Y%m%d_%H%M%S)
rm -rf "$STAGE"; mkdir -p "$STAGE" logs
if pgrep -f "[.]venv/bin/python backtest/engine.py" >/dev/null; then
  echo "[$(date -u +%H:%M:%S)] another engine is running — abort" | tee -a "$LOG"; exit 1
fi
echo "[$(date -u +%H:%M:%S)] start hold5_bear_4_liq (min ADV 5M, cap 5%, 4 slots, 0.50%/side)" | tee -a "$LOG"
env -u PYTHONPATH REPORT_DIR="$STAGE" EXEC_REALISM=costs FLOW_SKIP_REGIMES=bear \
    FLOW_SIZE_SLOTS=4 FLOW_MAX_POS_PCT=0.25 \
    FLOW_MIN_ADV=5000000 FLOW_MAX_ADV_PCT=0.05 BUY_SLIPPAGE_PCT=0.005 SELL_SLIPPAGE_PCT=0.005 \
    REVIEW_ADJUSTMENTS_PATH="/tmp/review_adj_c2liq_${STAMP}.json" \
    REVIEW_OUTPUT="/tmp/review_adj_c2liq_${STAMP}.json" \
    TP_PANEL_CACHE_KEY="c2liq_${STAMP}" \
    .venv/bin/python backtest/engine.py "$START" "$END" "$SRC" --no-search --no-ai >> "$LOG" 2>&1
rc=$?
produced="$STAGE/${START}_${END}_${SRC}"
n=$(ls "$produced"/report_orders_*.md 2>/dev/null | wc -l)
echo "[$(date -u +%H:%M:%S)] 4liq: rc=$rc reports=$n" | tee -a "$LOG"
if [ "$rc" = 0 ] && [ "$n" -ge 150 ]; then
  dest=backtest/results/${START}_${END}_${SRC}_hold5_bear_4_liq
  rm -rf "$dest"; mv "$produced" "$dest"; rm -rf "$STAGE"
  echo "[$(date -u +%H:%M:%S)] -> $dest" | tee -a "$LOG"
else
  echo "[$(date -u +%H:%M:%S)] FAILED — left in $STAGE" | tee -a "$LOG"; exit 1
fi