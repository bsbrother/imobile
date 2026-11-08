#!/usr/bin/env bash
# Concentration ladder on the 5-session hold book with the bear gate on.
#
# hold5 measured +42.18% / -27.66% against the one-session baseline's +34.33% / -19.93%: a little
# more return for a lot more drawdown. The 198-session path says why — the book gives back March
# (-10.97%), September (-6.30%) and October (-10.11%), all of them bear-regime months, because a
# 5-session hold is exactly the exit that cannot dodge a bear leg.
#
# Arms:
#   hold5_bear   FLOW_SKIP_REGIMES=bear — no NEW candidates while the tape is bear; open positions
#                still run to their clock. This is the regime gate the one-session book ships
#                default-off (+60.73% / -12.89% there).
#   hold5_stop8  SL_ENABLED=true with an 8% static stop from cost — a floor for the -5.9% average
#                worst excursion turning into a -15% one (HOLD_SL_ADAPT stays off, so the stop
#                never ratchets to breakeven).
set -u
cd /home/kasm-user/apps/imobile || exit 1
export PYTHONUNBUFFERED=1
START=${START:-20260101}
END=${END:-20261031}
SRC=ts_7AZ_96MA_flow_hold
STAGE_ROOT=backtest/results/_ab
LOG=logs/run_flow_holdconv.log
STAMP=$(date -u +%Y%m%d_%H%M%S)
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
# Concentration ladder on the winning book (hold5 + bear gate). FLOW_SIZE_SLOTS alone cannot
# concentrate: _slot_notional() caps every ticket at initial_cash * FLOW_MAX_POS_PCT (0.25), so the
# cap has to be raised with it or the book still buys four 150k names.
run_arm hold5_bear_c3 "$R/${START}_${END}_${SRC}_hold5_bear_c3" \
        "EXEC_REALISM=costs FLOW_SKIP_REGIMES=bear FLOW_SIZE_SLOTS=3 FLOW_MAX_POS_PCT=0.40" || exit 1
run_arm hold5_bear_c2 "$R/${START}_${END}_${SRC}_hold5_bear_c2" \
        "EXEC_REALISM=costs FLOW_SKIP_REGIMES=bear FLOW_SIZE_SLOTS=2 FLOW_MAX_POS_PCT=0.55" || exit 1
echo "[$(date -u +%H:%M:%S)] done" | tee -a "$LOG"
