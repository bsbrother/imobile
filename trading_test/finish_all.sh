#!/usr/bin/env bash
# Finish both remaining measurements in one detached session.
#
# 1. resume the 2025-26 ts_switch_momentum run to 2026-09-30 (now ~13 s/session: the
#    ts_96MA rolling panel cache replaced a 280-day x 5.5k-symbol rebuild per session)
# 2. run ts_switch_by_regime on 2024 — the best measured 2025-26 configuration
#    (+79.8% / -11.3% DD vs flow +40.9%/-28.4% and turning +47.5%/-13.3%) that has never
#    been tested on the only window none of these rules was fitted to.
#
# Sequential: every engine run wipes shared/db/test_imobile.db.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
LOG=logs/finish_all.log

if [ -z "${DETACHED:-}" ]; then
    export DETACHED=1
    mkdir -p logs
    exec setsid "$0" "$@" >> "$LOG" 2>&1 < /dev/null
fi

echo "== $(date '+%F %T') finish_all start"
export DETACHED=1
bash trading_test/run_detached_switch.sh
echo "== $(date '+%F %T') switch window done -> 2024 regime hold-out"
bash trading_test/run_regime_switch.sh
echo "== $(date '+%F %T') finish_all done"
