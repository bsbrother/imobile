"""ts_7AZ_96MA_flow_hold — the flow book held for several sessions instead of one.

Why this exists
---------------
The one-session book pays ~0.43 % a round trip (0.025 % commission, 0.15 %/side slippage,
0.05 % stamp) against a measured gross of ~1.1 % per trade. Trading less does not fix that
(holding 3 sessions or capping entries at 2/day both lost money — see
docs/strategies/execution-realism.md), because the *exits* were still signal-driven: stops,
stagnation cuts and early-cut drops closed positions on the first or second session anyway.

This strategy changes the exit contract instead, so the friction is amortised over a real
holding period. Measured on this book's own 410 fills, forward returns net of 0.43 % friction:

    hold  1d  +0.56 %   median -0.09 %   win 49.5 %
    hold  3d  +1.09 %   median +0.13 %   win 50.2 %
    hold  5d  +1.67 %   median +0.74 %   win 51.2 %
    hold  9d  +1.71 %   median +0.82 %   win 52.7 %
    hold 20d  +1.09 %   median -0.14 %   win 49.4 %

The edge peaks around 5-9 sessions, which is where the hold clock is set. `trading_test/
forward_curve.py` regenerates that table.

Pinned knobs (all `setdefault`, so an explicit `env FLOW_MAX_HOLD_DAYS=9` still runs an A/B):

    FLOW_SIZE_SLOTS=4        25 %-per-name ticket (same concentration as the dd20 book)
    FLOW_MAX_DD20=5          skip names already 5 %+ below their own 20-day high
    FLOW_MAX_HOLD_DAYS=5     the exit clock: five sessions, close of day five
    EARLY_CUT_CLOSE_PCT=-99  no cut on a weak close — that is what made the 1-day book churn
    EARLY_CUT_GAP_PCT=-99    no cut on a weak open
    STAGNATION_CUT_LIMIT=-99 no "flat for N days" exit
    ER_EXIT_ENABLED=false    no ER trend exit
    SL_ENABLED=false         no hard stop; the hold clock is the exit (re-enable via SL_BULL etc.)
    TRAILING_STOP_ENABLED=false  the trailing ladder in engine.py would lock 0.5-16% of profit
    HOLD_SL_ADAPT=false      adaptive_tp_sl's breakeven shield + 5% trail — the actual churner:
                             it moves the stop to cost the day a position goes green

Selection is untouched: CANSLIM/96MA, regime-adaptive LHB flow, the dd20 gate and the review
overlay all come from ts_7AZ_96MA_flow_review.run().
"""
import os
import sys

# The engine runs strategy files as scripts (`python backtest/strategies/x.py`), so only the
# strategies dir is on sys.path — put the repo root back before importing `backtest.*`
# (same preamble as ts_7AZ_96MA_flow_review.py, which this module delegates to).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

os.environ.setdefault('FLOW_SIZE_SLOTS', '4')
os.environ.setdefault('FLOW_MAX_DD20', '5')
os.environ.setdefault('FLOW_MAX_HOLD_DAYS', '5')
os.environ.setdefault('EARLY_CUT_CLOSE_PCT', '-99')
os.environ.setdefault('EARLY_CUT_GAP_PCT', '-99')
os.environ.setdefault('STAGNATION_CUT_LIMIT', '-99')
os.environ.setdefault('ER_EXIT_ENABLED', 'false')
os.environ.setdefault('SL_ENABLED', 'false')
os.environ.setdefault('TRAILING_STOP_ENABLED', 'false')
# utilities/tp_sl.adaptive_tp_sl applies a breakeven shield + 5% trail to any position
# in profit; that is the one-session book's exit, and it closes every hold at entry.
os.environ.setdefault('HOLD_SL_ADAPT', 'false')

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
