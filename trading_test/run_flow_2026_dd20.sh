#!/usr/bin/env bash
# Rebuild the size4 record, then test the failed-momentum gate on the same pipeline.
#
#   arm 1  FLOW_SIZE_SLOTS=4                    -> ..._flow_review_size4      (the kept record)
#   arm 2  FLOW_SIZE_SLOTS=4 + FLOW_MAX_DD20=5  -> ..._flow_review_size4_dd20_5
#
# Mirrors trading_test/run_flow_2026_conc.sh exactly for arm 1: same strategy
# (ts_7AZ_96MA_flow_review), same FLOW_SIZE_SLOTS override, same per-arm review/adjustment
# state under /tmp and per-arm TP_PANEL_CACHE_KEY. That is what makes arm 1 a regression
# check against ¥990,666.25 rather than a new run that merely looks similar.
#
# REPORT_DIR isolation is mandatory: the engine clears report_orders_*.md in its own
# {start}_{end}_{src} directory, so two arms sharing a base would wipe each other.
set -u
cd /home/kasm-user/apps/imobile || exit 1
export PYTHONUNBUFFERED=1
START=${START:-20260101}
END=${END:-20261031}
SRC=ts_7AZ_96MA_flow_review
STAGE_ROOT=backtest/results/_ab
LOG=logs/run_flow_dd20.log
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
[ "${SKIP_DD20_ONLY:-0}" = "1" ] || run_arm dd20_5 "$RESULTS/${START}_${END}_${SRC}_size4_dd20_5" "FLOW_SIZE_SLOTS=4 FLOW_MAX_DD20=5"
run_arm dd20_5_bear "$RESULTS/${START}_${END}_${SRC}_size4_dd20_5_bear" "FLOW_SIZE_SLOTS=4 FLOW_MAX_DD20=5 FLOW_SKIP_REGIMES=bear"
echo "[$(date -u +%H:%M:%S)] done" | tee -a "$LOG"
