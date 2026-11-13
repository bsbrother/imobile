"""ts_7AZ_96MA_flow_hold_hold5_bear_c2 — the record arm: two names, bear gate, shipped fill model.

This is the highest 2026 return in the repo (+110.60 % / -26.61 % / ¥1,263,575, 157 trades,
2026-01-01..2026-10-31 on ¥600k) and it is kept as documentation, not as a recommendation.

Why it is not tradable
----------------------
Same picks and exits as `ts_7AZ_96MA_flow_hold`; the only difference is size — two slots at
`FLOW_MAX_POS_PCT=0.55` instead of four at 0.25. Priced honestly the ordering inverts:

    two names, shipped 0.15 %/side                 +110.60 %  -26.61 %
    two names, 0.50 %/side + liquidity gate         +17.11 %  -30.15 %
    four names, 0.50 %/side + liquidity gate        +28.05 %  -20.66 %   <- tradable book

The book's tickets are 2-6 % of a ¥5-15M tape, so the 0.15 %/side that this arm books is not a cost
anyone pays there; and the trades that survive a higher cost hurdle are the large ones, which is why
the drawdown gets *worse* when costs go up. See docs/strategies/ts_7AZ_96MA_flow_hold.md.

Pinned knobs (setdefault, so `env FLOW_SIZE_SLOTS=3 ...` still runs an A/B):

    FLOW_SIZE_SLOTS=2          two names
    FLOW_MAX_POS_PCT=0.55      ~¥330k per name; raising slots without this does nothing
    FLOW_SKIP_REGIMES=bear     no new names into a bear tape
    FLOW_MAX_HOLD_DAYS=5       the exit clock (same as the hold book)
    EARLY_CUT_*/STAGNATION_CUT_LIMIT=-99, ER_EXIT_ENABLED=false, SL_ENABLED=false,
    TRAILING_STOP_ENABLED=false, HOLD_SL_ADAPT=false   -- the three mechanisms that silently put the
                                                         hold book back to one session

`EXEC_REALISM=costs` comes from engine._EXEC_DEFAULTS, keyed by this module's name, so the plain

    python backtest/engine.py 20260101 20261031 ts_7AZ_96MA_flow_hold_hold5_bear_c2

reproduces the measured arm with no env prefix.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

os.environ.setdefault('FLOW_SIZE_SLOTS', '2')
os.environ.setdefault('FLOW_MAX_POS_PCT', '0.55')
os.environ.setdefault('FLOW_SKIP_REGIMES', 'bear')

if __name__ == '__main__':
    import pandas as pd

    import backtest.strategies.ts_7AZ_96MA_flow_hold  # noqa: F401  (exit-contract pins)
    from backtest.strategies.ts_7AZ_96MA_flow_review import run
    from backtest.utils.trading_calendar import convert_trade_date

    _argv = [a for a in sys.argv[1:] if a != '--lookahead']
    _lookahead = '--lookahead' in sys.argv[1:]
    _target = (convert_trade_date(_argv[0]) if _argv
               else str(pd.Timestamp.today().strftime('%Y%m%d')))
    run(_target, lookahead=_lookahead)
