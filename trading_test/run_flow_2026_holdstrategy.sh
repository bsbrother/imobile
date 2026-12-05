#!/usr/bin/env bash
# The multi-session arms: ts_7AZ_96MA_flow_hold at two hold clocks, priced with real costs.
#
# Same selection as the shipped flow book (CANSLIM/96MA + LHB flow + dd20 gate), same 4-slot
# 25%-per-name sizing, same EXEC_REALISM=costs (fills at the open, 0.025% commission,
# 0.15%/side slippage, stamp). Only the exit contract differs: the churn exits are off and the
# position is carried to the hold clock.
#
# Reference arms, same window (2026-01-01..10-31, ¥600k):
#   size4_dd20_5       431 trips  +107.12%  -14.83%   no costs, open always fills (not real)
#   size4_dd20_costs   410 trips   +34.33%  -19.93%   real costs, 1-session hold
#   size4_dd20_realism 228 fills    -8.07%  -25.10%   real costs, limit fills
#
# Forward-return curve of this book's own picks (net of 0.43% friction):
#   1d +0.56%   3d +1.09%   5d +1.67%   9d +1.71%   20d +1.09%
#   (trading_test/forward_curve.py regenerates it)
#
# Arms:
#   hold5   the default pins (five sessions)
#   hold9   FLOW_MAX_HOLD_DAYS=9 — the top of the measured curve
set -u
cd /home/kasm-user/apps/imobile || exit 1
export PYTHONUNBUFFERED=1
START=${START:-20260101}
END=${END:-20261031}
SRC=ts_7AZ_96MA_flow_hold
STAGE_ROOT=backtest/results/_ab
LOG=logs/run_flow_hold.log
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

R=backtest/results
run_arm hold5 "$R/${START}_${END}_${SRC}_hold5" "EXEC_REALISM=costs TRAILING_STOP_ENABLED=false" || exit 1
run_arm hold9 "$R/${START}_${END}_${SRC}_hold9" "EXEC_REALISM=costs TRAILING_STOP_ENABLED=false FLOW_MAX_HOLD_DAYS=9" || exit 1
echo "[$(date -u +%H:%M:%S)] done" | tee -a "$LOG"
