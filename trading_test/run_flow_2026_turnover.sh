#!/usr/bin/env bash
# Turnover-reduction arms, both priced realistically (EXEC_REALISM=costs: fills at the open,
# 0.025% commission, 0.15%/side slippage). Selection is untouched — FLOW_SIZE_SLOTS=4 and
# FLOW_MAX_DD20=5 stay pinned, so every difference comes from how long the book holds and how
# many names it opens per session.
#
# Reference arms for the same window (2026-01-01..10-31, ¥600k):
#   size4_dd20_5       431 round trips  +107.12%  -14.83%   (no costs, open always fills)
#   size4_dd20_costs   410 round trips   +34.33%  -19.93%   (real costs, open fills)
#   size4_dd20_realism 228 fills           -8.07%  -25.10%  (real costs, limit fills)
#
#   A  hold3        = hold up to 3 sessions instead of 1
#   B  hold3_cap2   = hold 3 sessions AND at most 2 new positions per session
#
# REPORT_DIR isolation is mandatory — the engine clears report_orders_*.md in its own
# {start}_{end}_{src} dir, so an arm sharing a base would wipe the kept record.
set -u
cd /home/kasm-user/apps/imobile || exit 1
export PYTHONUNBUFFERED=1
START=${START:-20260101}
END=${END:-20261031}
SRC=ts_7AZ_96MA_flow_review
STAGE_ROOT=backtest/results/_ab
LOG=logs/run_flow_turnover.log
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
run_arm hold3 "$RESULTS/${START}_${END}_${SRC}_dd20_costs_hold3" \
        "FLOW_SIZE_SLOTS=4 FLOW_MAX_DD20=5 EXEC_REALISM=costs FLOW_MAX_HOLD_DAYS=3" || exit 1
run_arm hold3_cap2 "$RESULTS/${START}_${END}_${SRC}_dd20_costs_hold3_cap2" \
        "FLOW_SIZE_SLOTS=4 FLOW_MAX_DD20=5 EXEC_REALISM=costs FLOW_MAX_HOLD_DAYS=3 FLOW_MAX_NEW_PER_DAY=2" || exit 1
echo "[$(date -u +%H:%M:%S)] done" | tee -a "$LOG"
