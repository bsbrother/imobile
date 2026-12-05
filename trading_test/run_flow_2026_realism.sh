#!/usr/bin/env bash
# Execution-realism run of the dd20 configuration.
#
# Baseline (already measured, nominal fills):
#   2026-01-01 → 2026-10-31, ts_7AZ_96MA_flow_review + FLOW_SIZE_SLOTS=4 + FLOW_MAX_DD20=5
#   = +107.12%, maxDD -14.83%, final ¥1,242,693, 431 fills, 198 sessions.
#
# This arm keeps the selection identical and only changes execution:
#   BUY_OPEN_PRICE=0      an entry is a limit order at the target. Open at/below it fills at the
#                         open; a gap above it fills only if the session trades back down; a gap
#                         that never returns is a no-fill. (Previously: always filled at the open.)
#   COMMISSION_RATE      0.00025 (~0.025 % retail, ¥5 minimum) instead of 0.0000341
#   BUY_SLIPPAGE_PCT     0.0015 (0.15 %) instead of 0
#   SELL_SLIPPAGE_PCT    0.0015 instead of 0
# The limit-board guard stays on, so a limit-up open still cannot be bought.
#
# REPORT_DIR isolation is mandatory: the engine clears report_orders_*.md in its own
# {start}_{end}_{src} directory, so an arm sharing a base would wipe the kept record.
set -u
cd /home/kasm-user/apps/imobile || exit 1
export PYTHONUNBUFFERED=1
START=${START:-20260101}
END=${END:-20261031}
SRC=ts_7AZ_96MA_flow_review
STAGE_ROOT=backtest/results/_ab
LOG=logs/run_flow_realism.log
STAMP=$(date +%Y%m%d_%H%M%S)
mkdir -p logs "$STAGE_ROOT"

run_arm () {   # $1 tag  $2 dest  $3 extra env
  local tag=$1 dest=$2 extra=$3
  local stage="$STAGE_ROOT/$tag"
  if pgrep -f "[.]venv/bin/python backtest/engine.py" >/dev/null; then
    echo "[$(date -u +%H:%M:%S)] another engine is running — abort" | tee -a "$LOG"; return 1
  fi
  rm -rf "$stage"; mkdir -p "$stage"
  echo "[$(date -u +%H:%M:%S)] start ${tag} (${extra})" | tee -a "$LOG"
  # shellcheck disable=SC2086
  env -u PYTHONPATH REPORT_DIR="$stage" $extra \
      REVIEW_ADJUSTMENTS_PATH="/tmp/review_adj_${tag}_${STAMP}.json" \
      REVIEW_OUTPUT="/tmp/review_adj_${tag}_${STAMP}.json" \
      TP_PANEL_CACHE_KEY="${tag}_${STAMP}" \
      .venv/bin/python backtest/engine.py "$START" "$END" "$SRC" --no-search --no-ai \
      >> "$LOG" 2>&1
  local rc=$?
  local produced="$stage/${START}_${END}_${SRC}"
  local n; n=$(ls "$produced"/report_orders_*.md 2>/dev/null | wc -l)
  echo "[$(date -u +%H:%M:%S)] ${tag}: rc=$rc reports=$n" | tee -a "$LOG"
  if [ "$rc" = 0 ] && [ "$n" -ge 150 ]; then
    rm -rf "$dest"; mv "$produced" "$dest"; rm -rf "$stage"
    echo "[$(date -u +%H:%M:%S)] ${tag} -> $dest" | tee -a "$LOG"
  else
    echo "[$(date -u +%H:%M:%S)] ${tag} FAILED — left in $stage" | tee -a "$LOG"; return 1
  fi
}

RESULTS=backtest/results
run_arm dd20_real "$RESULTS/${START}_${END}_${SRC}_size4_dd20_realism" \
        "FLOW_SIZE_SLOTS=4 FLOW_MAX_DD20=5 EXEC_REALISM=1"
echo "[$(date -u +%H:%M:%S)] done" | tee -a "$LOG"
