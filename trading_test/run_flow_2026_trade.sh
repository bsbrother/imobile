#!/usr/bin/env bash
# The recommended configuration, runnable by name.
#
#   ts_7AZ_96MA_flow_hold_trade  = hold book (5-session clock, no churn exits)
#                                + 4 slots at ¥150k
#                                + bear-regime gate
#                                + liquidity floor/cap (min ADV ¥5M, ticket <= 5 % of ADV)
#                                + honest costs: 0.025 % commission, 0.50 %/side slippage
#
# Measured 2026-01-01..2026-10-31 on ¥600k: +28.05 % / -20.66 % / ¥768,273 / 114 trades.
# Every concentration arm above this (+110.60 %, +57.43 %) only worked because the fills were free;
# at 0.50 %/side two names is *worse* than four on both return and drawdown.
#
# EXEC_REALISM and the slippage values must be in the environment: the engine reads them at import,
# before the strategy module loads, so they cannot be pinned inside the strategy.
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
SRC=ts_7AZ_96MA_flow_hold_trade
STAGE=backtest/results/_ab/trade
LOG=logs/run_flow_trade.log
STAMP=$(date -u +%Y%m%d_%H%M%S)
rm -rf "$STAGE"; mkdir -p "$STAGE" logs
if pgrep -f "[.]venv/bin/python backtest/engine.py" >/dev/null; then
  echo "[$(date -u +%H:%M:%S)] another engine is running — abort" | tee -a "$LOG"; exit 1
fi
echo "[$(date -u +%H:%M:%S)] start $SRC" | tee -a "$LOG"
env -u PYTHONPATH REPORT_DIR="$STAGE" \
    EXEC_REALISM=costs BUY_SLIPPAGE_PCT=0.005 SELL_SLIPPAGE_PCT=0.005 \
    REVIEW_ADJUSTMENTS_PATH="/tmp/review_adj_trade_${STAMP}.json" \
    REVIEW_OUTPUT="/tmp/review_adj_trade_${STAMP}.json" \
    TP_PANEL_CACHE_KEY="${PANEL_KEY:-hold_trade_panel_v1}" \
    .venv/bin/python backtest/engine.py "$START" "$END" "$SRC" --no-search --no-ai >> "$LOG" 2>&1
rc=$?
produced="$STAGE/${START}_${END}_${SRC}"
n=$(ls "$produced"/report_orders_*.md 2>/dev/null | wc -l)
echo "[$(date -u +%H:%M:%S)] trade: rc=$rc reports=$n" | tee -a "$LOG"
if [ "$rc" = 0 ] && [ "$n" -ge 150 ]; then
  dest=backtest/results/${START}_${END}_${SRC}
  rm -rf "$dest"; mv "$produced" "$dest"; rm -rf "$STAGE"
  echo "[$(date -u +%H:%M:%S)] -> $dest" | tee -a "$LOG"
else
  echo "[$(date -u +%H:%M:%S)] FAILED — left in $STAGE" | tee -a "$LOG"; exit 1
fi