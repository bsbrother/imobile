#!/usr/bin/env bash
# The honest check on the winning book: same pins, same window, but fills are LIMIT orders at the
# picker's price (EXEC_REALISM=1) instead of "the open always fills".
#
# hold5_bear_c2 measures +110.60% with fill-at-open and 0.15%/side slippage. At 300k tickets on
# 20%-band ChiNext/STAR names, "the open fills you at the open" is the weakest assumption in the
# model — the one-session book lost 42 points to exactly that assumption at 25% weight. This arm
# prices it.
set -u
cd /home/kasm-user/apps/imobile || exit 1
export PYTHONUNBUFFERED=1
START=${START:-20260101}
END=${END:-20261031}
SRC=ts_7AZ_96MA_flow_hold
STAGE=backtest/results/_ab/hold5_bear_c2_strict
LOG=logs/run_flow_holconv_strict.log
STAMP=$(date -u +%Y%m%d_%H%M%S)
rm -rf "$STAGE"; mkdir -p "$STAGE" logs
if pgrep -f "[.]venv/bin/python backtest/engine.py" >/dev/null; then
  echo "[$(date -u +%H:%M:%S)] another engine is running — abort" | tee -a "$LOG"; exit 1
fi
echo "[$(date -u +%H:%M:%S)] start hold5_bear_c2_strict" | tee -a "$LOG"
env -u PYTHONPATH REPORT_DIR="$STAGE" EXEC_REALISM=1 FLOW_SKIP_REGIMES=bear \
    FLOW_SIZE_SLOTS=2 FLOW_MAX_POS_PCT=0.55 \
    REVIEW_ADJUSTMENTS_PATH="/tmp/review_adj_c2strict_${STAMP}.json" \
    REVIEW_OUTPUT="/tmp/review_adj_c2strict_${STAMP}.json" \
    TP_PANEL_CACHE_KEY="c2strict_${STAMP}" \
    .venv/bin/python backtest/engine.py "$START" "$END" "$SRC" --no-search --no-ai >> "$LOG" 2>&1
rc=$?
produced="$STAGE/${START}_${END}_${SRC}"
n=$(ls "$produced"/report_orders_*.md 2>/dev/null | wc -l)
echo "[$(date -u +%H:%M:%S)] strict: rc=$rc reports=$n" | tee -a "$LOG"
if [ "$rc" = 0 ] && [ "$n" -ge 150 ]; then
  dest=backtest/results/${START}_${END}_${SRC}_hold5_bear_c2_strict
  rm -rf "$dest"; mv "$produced" "$dest"; rm -rf "$STAGE"
  echo "[$(date -u +%H:%M:%S)] -> $dest" | tee -a "$LOG"
else
  echo "[$(date -u +%H:%M:%S)] FAILED — left in $STAGE" | tee -a "$LOG"; exit 1
fi
