"""ts_7AZ_96MA_flow_hold_trade — the hold book configured to survive its own trading costs.

Why this exists
---------------
`ts_7AZ_96MA_flow_hold` is a research book: it measures what the selection is worth when the exit
contract stops churning. It is not tradable as shipped, because its picks live in names that turn
over ¥5-15M a day, so a ¥150-300k ticket is 1-6 % of the tape and 0.15 %/side is not a cost anyone
would pay to cross it.

Measured on the same window (2026-01-01..2026-10-31, ¥600k), moving from the shipped cost model to
honest costs plus a liquidity gate:

    arm                                        friction      return    maxDD
    2 names, no gate                           0.15 %/side  +110.60 %  -26.61 %
    2 names, strict limits                     limit fills   +23.52 %  -26.04 %
    2 names, min ADV ¥5M + 5 % cap             0.50 %/side   +17.11 %  -30.15 %
    4 names, min ADV ¥5M + 5 % cap             0.50 %/side   +28.05 %  -20.66 %   <- this file

Concentration only looked like alpha because the fills were free. At honest cost two names is worse
on both axes than four.

What this file pins (all `setdefault`, except the exit knobs the hold book already forces):

    FLOW_SIZE_SLOTS=4        ¥150k tickets — ~1-3 % of a ¥10M name's turnover, not 5 %
    FLOW_MAX_POS_PCT=0.25    the cap that goes with it (raising slots alone does nothing)
    FLOW_SKIP_REGIMES=bear   no new names into a bear tape; the book cannot dodge a leg it is in
    FLOW_MIN_ADV=5000000     skip names that do not trade at all (the ¥15k-turnover junk rows)
    FLOW_MAX_ADV_PCT=0.05    ticket <= 5 % of the previous session's turnover

`EXEC_REALISM=costs` (real 0.025 % commission + slippage) cannot be pinned from here: the engine
reads it at import time, before any strategy module loads. Run this strategy with

    env EXEC_REALISM=costs BUY_SLIPPAGE_PCT=0.005 SELL_SLIPPAGE_PCT=0.005 \
        .venv/bin/python backtest/engine.py <start> <end> ts_7AZ_96MA_flow_hold_trade --no-search --no-ai

or just `bash trading_test/run_flow_2026_trade.sh`. Without those two env values the engine books
0.15 %/side and the result is the +53 % number that does not pay for its fills.

Selection and the 5-session clock are unchanged: this file adds no new signal, only the sizing and
liquidity rules that make the existing one executable.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

os.environ.setdefault('FLOW_SIZE_SLOTS', '4')
os.environ.setdefault('FLOW_MAX_POS_PCT', '0.25')
os.environ.setdefault('FLOW_SKIP_REGIMES', 'bear')
os.environ.setdefault('FLOW_MIN_ADV', '5000000')
os.environ.setdefault('FLOW_MAX_ADV_PCT', '0.05')

if __name__ == '__main__':
    import pandas as pd

    # importing the hold module applies its exit-contract pins (all setdefault, so an explicit
    # env still wins); `run` itself lives in the review module it delegates to.
    import backtest.strategies.ts_7AZ_96MA_flow_hold  # noqa: F401  (env pins)
    from backtest.strategies.ts_7AZ_96MA_flow_review import run
    from backtest.utils.trading_calendar import convert_trade_date

    _argv = [a for a in sys.argv[1:] if a != '--lookahead']
    _lookahead = '--lookahead' in sys.argv[1:]
    _target = (convert_trade_date(_argv[0]) if _argv
               else str(pd.Timestamp.today().strftime('%Y%m%d')))
    run(_target, lookahead=_lookahead)