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

## Result — 2026-01-01 → 2026-10-31, ¥600k, `EXEC_REALISM=costs`

| arm | hold | trips | turnover | return | maxDD | final ¥ |
|---|---:|---:|---:|---:|---:|---:|
| `size4_dd20_costs` (one session) | 1 | 410 | ¥88.4M | +34.33 % | −19.93 % | 805,968 |
| `flow_hold_hold5` | 5 | 212 | **¥19.8M** | **+42.18 %** | −27.66 % | 853,103 |
| `flow_hold_hold9` | 9 | 129 | ¥11.5M | −9.24 % | −33.36 % | 544,532 |

The thesis half-works. Turnover falls 78 %, friction with it, and the five-session book beats the
one-session book by 8 points of return — but it gives back 8 points of drawdown, and nine sessions
falls apart.

Monthly, hold5:

```
Jan +6.18   Feb +17.83   Mar -10.97   Apr +19.15   May +14.70
Jun +18.07  Jul -3.69    Aug -2.46    Sep -6.30    Oct -10.11
```

Every losing month is a bear-regime month, and a five-session hold is precisely the exit that
cannot dodge a bear leg. hold9 loses more for the same reason with less diversification: it holds
each name through an extra week of tape.

Exits are now only the clock — 182 `ORDER_EXPIRED_BEFORE_SELL` and 30
`STRICT_MAX_HOLD_CLOSE` in hold5, zero stop-outs, zero early cuts — so the book is exactly the
"buy good names, wait five days" rule and nothing else.

### Two defensive arms (same window, same pins)

| arm | change | return | maxDD | final ¥ |
|---|---|---:|---:|---:|
| `hold5_bear` | `FLOW_SKIP_REGIMES=bear` — no new names in bear | **+53.16 %** | **−21.26 %** | 918,950 |
| `hold5_stop8` | 8 % static stop from cost | +9.55 % | −27.31 % | 657,300 |

The bear gate is worth 11 points of return *and* 6 points of drawdown — it removes October's
−10.11 % (→ +1.66 %) and June improves to +19.05 %, but March and September are holdings already
on the book when the tape turns, so no entry filter touches them. September even gets slightly
worse (−10.24 %): fewer new names means less cash rotation to absorb the drop.

The stop is refuted at this horizon. An 8 % stop fires 61 times plus 44 gap exits and cuts the
return to +9.55 % without shrinking the drawdown at all (−27.31 % vs −27.66 %) — a 5-session hold
has a −5.9 % average worst excursion, so an 8 % stop sits inside the normal noise band and exits
winners at the bottom of it. Same lesson as the earlier one-session stop study (2.5–6 % stops cost
¥38k–96k): on these names, protective stops buy drawdown you did not ask for with return you did.

### Concentration ladder (hold5 + bear gate, caps raised with the slots)

| arm | book | return | maxDD | final ¥ | trips |
|---|---|---:|---:|---:|---:|
| `hold5_bear` | 4 × ~¥150k | +53.16 % | −21.26 % | 918,950 | 194 |
| `hold5_bear_c3` | 3 × ~¥200k | +57.43 % | −25.27 % | 944,570 | 177 |
| `hold5_bear_c2` | 2 × ~¥300k | **+110.60 %** | **−26.61 %** | 1,263,575 | 157 |

Monthly, hold5_bear_c2:

```
Jan +24.0  Feb +11.3  Mar -2.3   Apr +30.9  May +21.1
Jun +21.5  Jul -4.3   Aug -5.1   Sep -12.9  Oct +2.6
```

Two names reaches the target and does not pay for it in drawdown (−26.61 % vs hold5's −27.66 %,
peak-to-trough on 2026-09-29): with two positions the book spends more time in cash between
clocks, so the concentration risk and the idle risk cancel.

**This is not new alpha, and it is not free.** Three honest caveats:

1. It is leverage in all but name. Same picks, same exits, ~2× the capital per name. Saying "the
   strategy makes 110 %" would be false; the strategy makes ~53 % at 4 slots and the rest is size.
2. The fill assumption is the weakest link and it gets weaker with size. This arm assumes the open
   always fills, with 0.15 %/side slippage. At ¥300k tickets on 20 %-band ChiNext/STAR names that
   is a much bigger ask than at ¥150k — the one-session book lost 42 points to exactly this
   assumption at 25 % weight. `trading_test/run_flow_2026_c2strict.sh` re-prices the arm with
   strict limit orders; treat the number above as the ceiling until that lands.
3. Two positions means one bad name is half the book. The −26.61 % drawdown is a *backtest* peak
   to trough that happened to be gentle; it is not a risk budget you can count on repeating.

### Pricing the fill: c2 with strict limits

| c2 arm | fills | return | maxDD | final ¥ | buys |
|---|---|---:|---:|---:|---:|
| `EXEC_REALISM=costs` (open fills, 0.15 %/side) | open always fills | **+110.60 %** | −26.61 % | 1,263,575 | 157 |
| `EXEC_REALISM=1` (limit at the picker's price) | 116 | **+23.52 %** | −26.04 % | 741,123 | 116 |

Same picks, same exits, same size — 87 points of the result is the fill assumption. Note September
and October trade exactly 0.0 % in the strict arm: at ¥300k limits the book simply stops getting
filled and sits in cash for the last two months.

Which number is real? Measured against the names it actually bought
(`shared/data/stock_analysis.db.stock_daily.amount`, prior session):

```
ticket as % of that day's turnover:  p10 0.00   p50 0.20   p90 8.43   max 74.79
fills above 10 % of turnover: 2 of 23 matched (the tail includes a ¥292k ticket in a ¥391k name)
```

The median fill is trivially small — the fill-at-open assumption is *fine* for those. The tail is
not: a handful of orders are a tenth to three quarters of the day's turnover, and those are the
ones that book imaginary profit. So neither arm is right: `+23.52 %` throws away every fill the
model could plausibly get, `+110.60 %` keeps the ones it cannot.

`FLOW_MAX_ADV_PCT` and `FLOW_MIN_ADV` (new, `backtest/cli.py`) move the question from the fill
model to the order size: skip names that do not trade, then cap the ticket at a share of what they
do trade. Both read the `target_date - 1` row the picker already saw.

Two measurements shaped the gates:

| gate | result |
|---|---|
| `FLOW_MAX_ADV_PCT=0.02` alone | **+36.50 %** / −22.36 % — ticket median collapses ¥98k → ¥15.9k, because some picked rows carry a "turnover" of ¥15k–¥150k and 2 % of that is a ¥300 order |
| `FLOW_MIN_ADV=30,000,000` floor | **rejected all 12 picks on day one**: 中国卫通 ¥9.3M, 中国卫星 ¥13.6M, 天赐材料 ¥5.2M |

The second one is the finding that matters: **the strategy's universe turns over ¥5–15M a day.** A
¥300k ticket is therefore 2–6 % of the tape, not 0.2 %, and 0.15 %/side is not a defensible cost
for crossing that spread. It also explains the strict-limit collapse — not rare fills, expensive
ones.

`hold5_bear_c2_liq` is the arm that pays for it: `FLOW_MIN_ADV=5,000,000` (kills the junk rows),
`FLOW_MAX_ADV_PCT=0.05`, and **0.50 %/side** slippage (~3× the shipped assumption, matching 2–6 %
participation).

### The result at honest friction

| c2 arm (2 names, bear gate) | friction | return | maxDD | final ¥ | buys |
|---|---|---:|---:|---:|---:|
| shipped model | 0.15 %/side | +110.60 % | −26.61 % | 1,263,575 | 157 |
| ADV cap 2 % only | 0.15 %/side | +36.50 % | −22.36 % | 818,998 | 252 |
| strict limits | limit at pick price | +23.52 % | −26.04 % | 741,123 | 116 |
| liquidity gate + real cost | 0.50 %/side | **+17.11 %** | **−30.15 %** | 702,640 | 90 |

Monthly (liquidity gate): Jan +22.8, Feb +7.5, Mar −10.0, Apr +20.0, May +5.7, Jun −2.7, Jul −9.9,
Aug −3.7, Sep −7.7, Oct −0.2. It was +33.65 % at session 63; the back half gave all of it back.

### Two names vs four, one cost model

| arm (bear gate, min ADV ¥5M, cap 5 %, 0.50 %/side) | return | maxDD | final ¥ | buys | gross |
|---|---:|---:|---:|---:|---:|
| **4 slots** (`hold5_bear_4_liq`) | **+28.05 %** | **−20.66 %** | 768,273 | 114 | ¥11.1M |
| 2 slots (`hold5_bear_c2_liq`) | +17.11 % | −30.15 % | 702,640 | 90 | ¥13.1M |

Monthly, 4 slots: Jan +8.7, Feb +9.4, Mar −6.1, Apr +14.4, May +6.1, Jun +11.4, Jul −10.0, Aug −2.5,
Sep −3.4, Oct +0.0.

**Concentration was an artefact of free fills.** At 0.15 %/side, going from four names to two is
worth +57 points (+53.16 → +110.60). At 0.50 %/side it is worth **−11 points** and eight more points
of drawdown. Two names is not a better book; it was a book that could not pay for its own trades.

**93 points of the c2 result is friction this universe cannot support.** The edge per trip is ~2.8 %
net of 0.43 %; raising round-trip cost to ~1.1 % (0.50 %/side + stamp) eats most of it, and the
drawdown gets *worse* (−30.15 %), because the trades that survive a higher cost hurdle are not the
trades that were making money — they are the ones that happened to be large.

**Verdict on the 90 % goal: not reachable at ¥600k in this universe.** Every arm that priced its
own fills lands between +17 % and +36 %. The paths to 90 % each required something the market does
not give: fills at the open whatever the limit was (+110.60 %), limits that fill at the picker's
price (+23.52 %), or 0.15 %/side on orders that are 1-3 % of a ¥10M tape (+110.60 % again, +36.50 %
once the order is size-capped).

What holding five sessions did buy: turnover fell 78 % (¥88.4M -> ¥19.8M) for +8 points at the
shipped cost model, and that 78 % is what makes the book survivable at all once friction is charged
honestly. It did not buy 55 points, because the constraint was never turnover — it was participation
and gross edge per trade (~2.8 % per trip on the concentrated book against ~1.1 % round-trip cost at
2-6 % of the tape).

**Recommended configuration** — the one this document stands behind:

```
ts_7AZ_96MA_flow_hold     5-session clock, trailing/adaptive stops off, no exits before the clock
FLOW_SIZE_SLOTS=4         ¥150k tickets, ~1-3 % of a ¥10M name's turnover
FLOW_MAX_POS_PCT=0.25
FLOW_SKIP_REGIMES=bear    no new names into a bear tape
FLOW_MIN_ADV=5000000      skip names that do not trade
FLOW_MAX_ADV_PCT=0.05     ticket <= 5 % of the previous session's turnover
EXEC_REALISM=costs        real commission + 0.50 %/side slippage
->  +28.05 % / -20.66 %, 2026-01-01..2026-10-31, ¥768,273, 114 trades
```

### Second-run recipe

Two dirs are kept under `backtest/results/` (2026-11-13 pruning; everything else is in
`backtest/results_backups/_results_archive_20261113_054859.tar.gz`):

```
python backtest/engine.py 20260101 20261031 ts_7AZ_96MA_flow_hold_trade
python backtest/engine.py 20260101 20261031 ts_7AZ_96MA_flow_hold_hold5_bear_c2
```

No env prefix on either. Sizing, the gates and the exit contract are `STRATEGY_PINS`; the execution
costs are `engine._EXEC_DEFAULTS`, keyed by strategy name and applied from argv at import, because
`EXEC_REALISM` is read before any strategy module loads. `env BUY_SLIPPAGE_PCT=0.0015 ...` still
overrides, which is how the "+53 % but it does not pay for its fills" arm is run.

### Reproducibility caveat: the OHLCV panel cache

The strategy's own full-year run gives **+27.70 % / −21.42 % / ¥766,172 / 115 trades**, against the
env-driven arm's +28.05 % / −20.66 % / 114 trades. The two are identical for 170 sessions and
diverge on 2026-09-22, where one selected five names and the other three.

Cause, verified: `TP_PANEL_CACHE_KEY`. Every runner in `trading_test/` stamps a fresh key per run,
which forces a **cold** OHLCV panel; a cold panel is refetched from the provider, and the refetch is
not byte-identical to the warm one. Measured on that single session, same code and same pins:

```
cold key 'ka' -> 5 picks    cold key 'kb' -> 3 picks    warm key 'ka' again -> 5 picks
```

So the book is deterministic *given a warm panel* and drifts by ~0.3 pp between cold builds. Runs
that must reproduce should pin `TP_PANEL_CACHE_KEY` (the trade runner now defaults to
`hold_trade_panel_v1` instead of a timestamp). Any earlier number in this document carries the same
caveat at the ±0.5 pp level.

Anything above this needs either far more capital — so a ticket is a trivial share of the tape and
0.15 %/side becomes true — or a genuinely better gross edge, which five sessions of holding did not
produce.
