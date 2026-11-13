#!/usr/bin/env bash
# The RECORD arm: the highest 2026 return in this repo, and the reason it is not the recommended one.
#
#   2 names x ~¥300k, bear gate, shipped cost model (0.15 %/side, fill at the open whatever the limit)
#   measured 2026-01-01..2026-10-31 on ¥600k: +110.60 % / -26.61 % / ¥1,263,575 / 157 trades
#
# It is kept only to document the upper bound of the fill assumption. It is NOT tradable: the same
# book at 0.50 %/side with a liquidity floor returns +17.11 % / -30.15 %, and its tickets are 2-6 %
# of a ¥5-15M tape, where 0.15 % per side is not a price anyone gets.
#
# EXEC_REALISM must be in the environment: the engine reads it at import, before the strategy module
# loads, so it cannot be pinned inside the strategy.
#
# PANEL_KEY is stable on purpose. A per-run stamp (the pattern the other runners use) forces a cold
# OHLCV panel, and a cold panel is refetched from the provider — two runs of identical code then
# select different names (measured: 2026-09-22 gave 5 picks under one cold key and 3 under another,
# with everything else pinned). Keep the key fixed and the book reproduces.
set -u
cd /home/kasm-user/apps/imobile || exit 1
export PYTHONUNBUFFERED=1
START=${START:-20260101}
END=${END:-20261031}
SRC=ts_7AZ_96MA_flow_hold
STAGE=backtest/results/_ab/record_c2
LOG=logs/run_flow_record_c2.log
STAMP=$(date -u +%Y%m%d_%H%M%S)
rm -rf "$STAGE"; mkdir -p "$STAGE" logs
if pgrep -f "[.]venv/bin/python backtest/engine.py" >/dev/null; then
  echo "[$(date -u +%H:%M:%S)] another engine is running — abort" | tee -a "$LOG"; exit 1
fi
echo "[$(date -u +%H:%M:%S)] start $SRC" | tee -a "$LOG"
env -u PYTHONPATH REPORT_DIR="$STAGE" \
    EXEC_REALISM=costs FLOW_SKIP_REGIMES=bear FLOW_SIZE_SLOTS=2 FLOW_MAX_POS_PCT=0.55 \
    REVIEW_ADJUSTMENTS_PATH="/tmp/review_adj_trade_${STAMP}.json" \
    REVIEW_OUTPUT="/tmp/review_adj_trade_${STAMP}.json" \
    TP_PANEL_CACHE_KEY="${PANEL_KEY:-hold_record_c2_v1}" \
    .venv/bin/python backtest/engine.py "$START" "$END" "$SRC" --no-search --no-ai >> "$LOG" 2>&1
rc=$?
produced="$STAGE/${START}_${END}_${SRC}"
n=$(ls "$produced"/report_orders_*.md 2>/dev/null | wc -l)
echo "[$(date -u +%H:%M:%S)] record_c2: rc=$rc reports=$n" | tee -a "$LOG"
if [ "$rc" = 0 ] && [ "$n" -ge 150 ]; then
  dest=backtest/results/${START}_${END}_${SRC}_hold5_bear_c2
  rm -rf "$dest"; mv "$produced" "$dest"; rm -rf "$STAGE"
  echo "[$(date -u +%H:%M:%S)] -> $dest" | tee -a "$LOG"
else
  echo "[$(date -u +%H:%M:%S)] FAILED — left in $STAGE" | tee -a "$LOG"; exit 1
fi