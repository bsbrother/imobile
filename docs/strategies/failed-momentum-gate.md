# The failed-momentum gate (`FLOW_MAX_DD20`)

Where the flow book's losing months actually come from, what was tried against them, and what
survived. Measured on `ts_7AZ_96MA_flow_review_size4` — the +65.11 % / −24.33 % 2026 run — using
its own 198 reports, not a re-run.

## The three bad months, decomposed

Realised P&L per month by exit reason (450 round trips, `trading_test/exit_reason_breakdown.py`):

| month | realised | win% | biggest contributor |
|---|---:|---:|---|
| 202603 | −¥56,861 | 30 % | `EARLY_CUT_DROP` 4 trades −¥35,077 (mean −10.5 %), `GAP_EXIT` 11 / −¥16,968 |
| 202609 | −¥41,181 | 29 % | `ORDER_EXPIRED` 16 / −¥60,751 (mean −2.0 %), 5 of 5 max-hold winners +¥52,705 |
| 202610 | −¥156,323 | 25 % | `ORDER_EXPIRED` 7 / −¥94,979 (mean −5.5 %), `EARLY_CUT_DROP` 1 / −¥34,838 |

Regime by month: March was 11 bull / 11 normal (no bear session at all), September 16 bear / 5
normal, October 17 bear / 17.

So the three months are **not one problem**. October is a bear tape the picker kept buying into.
March is a bull-labelled tape whose individual momentum names broke — a lagging regime label
cannot see it.

## What was tried and rejected

**1. A hard stop-loss.** Simulated trade by trade from each report's own OHLC
(`trading_test/stop_study.py`): at 2.5 %/−4.0 %/−6.0 % the book ends at ¥327k/¥384k/¥322k against
¥422k realised, i.e. −¥38k to −¥96k. It rescues ¥97k of `EARLY_CUT_DROP` losses and ¥29k of
max-hold losses but amputates far more from the right tail. Every stop level loses money.

**2. A tape filter on the index.** `ret5 < 0` on CSI300 blocks 202 trades and removes −¥114,919,
but the gain is almost entirely October (which the bear gate already handles more precisely), and
it truncates April (+¥62k), May (+¥8.8k) and July (+¥65k) winners. `ret10 < 0` is worse than
doing nothing (−¥80k). Direction of the index is not the useful variable.

**3. PE/PB/DYR screens.** Rejected earlier on the same book: winners and losers have the same
median valuation, every hard rule removes net profit (`docs/strategies/valuation-screen-study.md`).

## What survived: how far the name already is from its own high

`trading_test/extension_study.py` rebuilds each traded name's daily bars up to the session before
entry and buckets realised P&L by how extended the stock was at the signal close.

| distance from the name's 20-day closing high | trades | realised P&L | mean | win% |
|---|---:|---:|---:|---:|
| −2 % … 0 % (at the high) | 212 | **+¥999,609** | +3.65 % | 67 % |
| −5 % … −2 % | 77 | +¥32,631 | +0.61 % | 49 % |
| −10 % … −5 % | 107 | **−¥411,791** | −2.31 % | 27 % |
| more than −10 % | 54 | **−¥198,905** | −3.09 % | 22 % |

The same split appears on other axes — 20-day run, price vs MA20, price vs MA60 — always in the
same direction: the book earns its money in names that are still holding up, and bleeds in names
whose momentum has already failed. It is the opposite of the "buy the pullback" instinct, and the
opposite of what the PE screen assumed.

Monthly, keeping only entries within 5 % of the 20-day high (`trading_test/extension_months.py`):

| month | base | gated |
|---|---:|---:|
| 202601 | +¥52,772 | +¥74,235 |
| 202602 | +¥28,337 | +¥45,832 |
| 202603 | **−¥56,861** | **+¥26,923** |
| 202604 | +¥186,974 | +¥220,697 |
| 202605 | +¥162,476 | +¥201,009 |
| 202606 | +¥140,893 | +¥257,639 |
| 202607 | +¥63,000 | +¥81,511 |
| 202608 | +¥41,457 | +¥147,516 |
| 202609 | **−¥41,181** | **+¥24,075** |
| 202610 | **−¥156,324** | −¥47,195 |

Ten months out of ten improve, and the three losing months are the largest moves. That monotonicity
is what separates this from the valuation screen: a rule that only helps where it was fitted would
not flip March and September both.

## The knob

```
FLOW_MAX_DD20=5        # skip a pick more than 5% below its own 20-day closing high
```

- computed in `_dd20_pct()` from bars truncated at the reference date — no look-ahead;
- applied inside `_apply_flow_filter_v2`, the function the production entry point actually calls;
- unset or 0 = shipped behaviour, byte-identical;
- no history = neutral (the pick survives), never an invented rejection.

`tests/test_flow_dd20_gate.py` locks the contract: default off, boundary inclusive at exactly
−5 %, missing history neutral, and the helper's window/truncation maths.

## Verdict

Gate ON above 5 % below the 20-day high; keep the bear gate as a separate, still-default-off knob
for the bear-tape half of the problem.

Confirmed by a full run, not just the study: `ts_7AZ_96MA_flow_review_dd20` (size4 + the gate)
returns **+107.12 % / −14.83 % maxDD** over 2026-01-01 → 10-31 against +65.11 % / −24.33 % for
size4 alone — +42.0 pp of return and 9.5 pp less drawdown, 431 round trips instead of 450.

The study over-credited the gate in two places and the run says so: it predicted March flipping
from −¥56.9k to +¥26.9k (the run delivered −¥38.8k realised, still better than −¥56.9k) because
blocking names changes which names are picked, not just which trades are removed; and April, the
gate's worst month, fell from +25.9 % to +11.4 % of NAV. Report the run, not the estimate.

