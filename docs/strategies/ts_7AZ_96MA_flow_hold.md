# ts_7AZ_96MA_flow_hold — a multi-session version of the flow book

The one-session book pays ~0.43 % of round-trip friction against a measured gross edge of ~1.1 %
per trade. That is why it cannot survive realistic execution. The obvious fix — "hold longer so
the friction amortises" — turns out to be a data question, and the data says yes: the picks keep
appreciating for about a week.

## The measurement (`trading_test/forward_curve.py`)

Every one of the 410 fills from the realistic-cost run, marked forward from its fill price, net of
0.43 % friction:

```
hold    n     mean%   median%   win%    MFE%    MAE%
   1   410     +0.56     -0.09   49.5    3.26   -2.43
   2   410     +0.79     -0.31   47.6    4.99   -3.63
   3   410     +1.09     +0.13   50.2    6.37   -4.53
   5   410     +1.67     +0.74   51.2    8.54   -5.90
   7   410     +1.66     +0.23   51.0   10.15   -6.84
   9   408     +1.71     +0.82   52.7   11.48   -7.76
  10   408     +1.62     +0.48   52.5   12.28   -8.25
  20   403     +1.09     -0.14   49.4   17.80  -12.10
```

The edge does not vanish after the first session — it *grows* to about +1.7 % by day 5–9. The
one-session book exits before the part of the move that pays for the friction. Note the trade-off:
the 5-day path also has a −5.9 % average worst excursion, so a multi-day book is a levered bet on
staying in.

## What the strategy changes

Selection is unchanged (CANSLIM/96MA, regime-adaptive LHB flow, the dd20 gate, the same review
overlay inputs). Only the exit contract changes:

| knob | value | why |
|---|---|---|
| `FLOW_MAX_HOLD_DAYS` | 5 | the measured peak of the forward curve |
| `EARLY_CUT_CLOSE_PCT` / `EARLY_CUT_GAP_PCT` | −99 | the weak-close/weak-open cuts were the churn engine |
| `STAGNATION_CUT_LIMIT` | −99 | "flat for N days" exit fires on normal noise |
| `ER_EXIT_ENABLED` | false | ER trend exit closed positions at the first efficient run |
| `SL_ENABLED` | false | no hard stop; the clock is the exit |
| `TRAILING_STOP_ENABLED` | false | the trailing ladder locks 0.5–16 % the moment a day's **high** clears it |
| `HOLD_SL_ADAPT` | false | `tp_sl.adaptive_tp_sl`'s breakeven shield moves the stop to **cost** the day a position goes green, then trails 5 % |
| `FLOW_SIZE_SLOTS` | 4 | 25 %-per-name, same concentration as the dd20 book |
| `FLOW_MAX_DD20` | 5 | unchanged failed-momentum gate |

The last three were not obvious and each one alone reverted the strategy to a one-session book:
measured on a 9-session smoke, they produced 24 `STOP_LOSS` exits at exactly the entry price
before they were disabled. With them off the same window held to the clock — 9 exits, all
`ORDER_EXPIRED_BEFORE_SELL`.

## Running it

```
# five sessions, real costs
env EXEC_REALISM=costs python backtest/engine.py 20260101 20261031 ts_7AZ_96MA_flow_hold --no-search --no-ai

# nine sessions (the top of the curve)
env EXEC_REALISM=costs FLOW_MAX_HOLD_DAYS=9 python backtest/engine.py 20260101 20261031 ts_7AZ_96MA_flow_hold --no-search --no-ai
```

`trading_test/run_flow_2026_holdstrategy.sh` runs both arms sequentially with staged report dirs.

## Result

Pending — the two arms are running. Filled in when they finish.
