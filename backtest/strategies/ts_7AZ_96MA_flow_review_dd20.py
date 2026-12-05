"""ts_7AZ_96MA_flow_review_dd20 — the flow book, sized at 4 slots, skipping failed momentum.

Two pinned knobs, nothing forked:

  FLOW_SIZE_SLOTS=4   25 %-per-name ticket instead of cash/12 (the cash-drag fix)
  FLOW_MAX_DD20=5     do not buy a name that is already 5 %+ below its own 20-day high

Measured on 2026-01-01 → 2026-10-31 from ¥600,000 (identical data vintage, one engine at a
time, review overlay active):

  ts_7AZ_96MA_flow_review               +40.55 %   maxDD -20.16 %   deployed 29.3 %
  ..._size4 (FLOW_SIZE_SLOTS=4)         +65.11 %   maxDD -24.33 %   deployed 31.7 %
  **..._dd20 (this one)**              +107.12 %   maxDD -14.83 %   deployed 29.2 %

The gate pays for itself twice: +42.0 pp of return AND 9.5 pp less drawdown, because the trades
it removes are the ones that keep bleeding (entries 5 %+ off the high won 27 % of the time
against 53 % for entries still near it).

Everything else — CANSLIM/96MA selection, regime-adaptive LHB flow, the review overlay, the
one-session hold clock, exits — is `ts_7AZ_96MA_flow_review.run()`, unchanged. Bear-tape
suppression stays a separate, still-default-off knob (`FLOW_SKIP_REGIMES=bear`).
"""
import os

# Same contract as ts_7AZ_96MA_flow_review_size4: setdefault, so an explicit
# `env FLOW_MAX_DD20=0` (or `FLOW_SIZE_SLOTS=12`) still reverts to the shipped behaviour
# for an A/B without touching this file.
os.environ.setdefault('FLOW_SIZE_SLOTS', '4')
os.environ.setdefault('FLOW_MAX_DD20', '5')

if __name__ == '__main__':
    import sys

    import pandas as pd

    from backtest.strategies.ts_7AZ_96MA_flow_review import run
    from backtest.utils.trading_calendar import convert_trade_date

    _argv = [a for a in sys.argv[1:] if a != '--lookahead']
    _lookahead = '--lookahead' in sys.argv[1:]
    _target = (convert_trade_date(_argv[0]) if _argv
               else str(pd.Timestamp.today().strftime('%Y%m%d')))
    run(_target, lookahead=_lookahead)
