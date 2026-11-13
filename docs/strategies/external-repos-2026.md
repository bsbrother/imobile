# Two external repos, tested on our 2026 window

Question: does either repo ship a strategy that reaches ~90 % on 2026-01-01 → 2026-10-31, and can it
be combined with `ts_7AZ_96MA_flow`?

Answer, measured: **no.** One of the two contains no strategies at all, the other's ten rules top out
at **+10.95 %** on our execution contract — 17 pp *below* the flow book's +28.05 % arm — and none of
them improves the flow book's picks when used as a filter.

## simonlin1212/a-stock-data — a data layer, not a strategy library

15 layers, 87 endpoints, 34 sources, zero auth. Every endpoint is a *reader*: quotes, K-lines, TDX
post-close packages, fund flow, 龙虎榜, limit-up pools, 研报, 机构调研, macros, futures, convertibles.
There is no selection rule, no portfolio, no backtest — the repo is one 442 KB `SKILL.md` plus tests
for its parsers, and its "install" step is copying that file into an agent's skills directory.

For a 2026 backtest it contributes nothing: the endpoints that carry signal (hot lists, minute fund
flow, 人气榜, news, 盘口) are **real-time only** and cannot be replayed onto January. Its historical
endpoints duplicate data we already hold (Tushare daily + adjust factors, which is what the panel
below is built from).

Where it *would* help: live execution, or a wider universe via `tdx_daily_package(date)`. Neither is
a source of alpha in a backtest.

## myhhub/stock (InStock) — ten entry rules, no exit contract

`instock/core/strategy/` ships ten screeners: 放量上涨 (enter), 海龟 (turtle_trade), 均线多头
(keep_increasing), 低波动 (low_atr), 低回撤上涨 (low_backtrace_increase), 放量跌停
(climax_limitdown), 高而窄的旗形 (high_tight_flag), 平台突破 (breakthrough_platform), 回踩年线
(backtrace_ma250), 停机坪 (parking_apron).

They are entry rules only. The repo's own "回测" (`job/backtest_data_daily_job.py` → `rate_stats`) is
a forward-return validator: for each pick it records the 1/3/5/10-day return. It defines no exit, no
sizing and no costs, so its numbers cannot be compared with ours as they stand.

### What was measured

All ten were ported to `trading_test/instock_backtest.py` and run on **our** contract, so the only
variable is the selection rule:

* 4 slots × ¥150k, ¥600k start (identical to `ts_7AZ_96MA_flow_hold_trade`)
* signal at the close, **fill at the next open**, exit at the close of the 5th session
* 0.025 % commission + 0.50 %/side, liquidity floor ¥5M and a 5 %-of-turnover ticket cap
* prices adjusted (raw × `adj_factor`); the MA rules are meaningless on unadjusted bars

Panel: Tushare `daily` + `adj_factor`, one call per session, 441 sessions 20250102–20261030,
5,632 codes, cached as parquet under `trading_test/data/panel/` (built by
`trading_test/instock_build_panel.py`).

The tape matters. Equal-weighted, 2026-01→10 was **−9.18 %**; the median stock made **−24.01 %** and
83 % of stocks fell. A long-only, always-invested book paying 1 % round-trip loses heavily in that.
That is what the ungated column is showing — not a bug in the rules:

| rule | signals | ungated | gated (no new entries below market MA20) |
|---|---:|---:|---:|
| breakthrough_platform | 26,442 | −32.41 % | −4.54 % |
| turtle_trade | 116,407 | −36.69 % | −33.51 % |
| high_tight_flag | 9,902 | −41.48 % | −34.27 % |
| enter | 26,036 | −47.97 % | **+6.31 %** |
| backtrace_ma250 | 2,214 | −53.02 % | **+10.95 %** |
| parking_apron | 4,160 | −61.79 % | −21.87 % |
| keep_increasing | 141,851 | −67.69 % | +0.73 % |
| low_backtrace_increase | 69,497 | −69.71 % | −2.89 % |
| low_atr | 510,872 | −69.85 % | −45.75 % |
| climax_limitdown | 1 | +1.46 % | 0 trades |

Best result in the whole directory: **backtrace_ma250 +10.95 % / −20.97 % / 48 trades**, and it only
gets there because the market gate keeps it out of the drawdowns. Trade-level check: the turtle book
averaged **−1.46 % per trade** over 119 trades, of which 1.05 % is the round-trip cost — i.e. the
rules pick stocks that behave like the universe (−0.33 % per 5 sessions) and then pay to own them.

### Combination test: do these rules improve the flow book's picks?

`trading_test/instock_overlay.py` joins the 198 daily pick files of
`ts_7AZ_96MA_flow_hold_trade` (1,175 matched picks) to the panel and asks whether the picks that also
satisfy each rule did better. Baseline: fwd1 **+0.38 %**, fwd5 **+1.71 %**, 53.2 % five-day win rate —
the flow book's edge is real and it is not the same edge these rules describe.

| rule | picks also hit | fwd5 if hit | gap vs other picks |
|---|---:|---:|---:|
| breakthrough_platform | 32 | +6.68 % | **+5.10 pp** |
| low_atr | 90 | −0.06 % | −1.92 pp |
| turtle_trade | 34 | −3.23 % | −5.09 pp |
| enter / keep_increasing / low_backtrace_increase | 1–9 | — | too few |
| high_tight_flag, backtrace_ma250, parking_apron, climax_limitdown | 0 | — | never fires on liquid picks |

Only `breakthrough_platform` looks additive. It is not usable as a filter: it fires on **2.72 %** of
the book's picks (32 of 1,175), and splitting by half-year shows all 32 in H1 (+4.89 pp) and **zero**
in H2 — a 32-observation effect inside one half-year, and a book that would sit in cash 97 % of the
time. Multiple comparisons across ten rules make even that weak.

## Verdict

* Neither repo reaches ~90 % on 2026-01→10. a-stock-data has no strategies; InStock's best is +10.95 %.
* The current book still wins on the same contract: `ts_7AZ_96MA_flow_hold_trade` **+27.70 %** /
  −21.42 % (its 4-slot arm **+28.05 %** / −20.66 %), versus +10.95 % for the best InStock rule.
* Nothing here combines usefully. The one candidate rule (`breakthrough_platform`) is a 32-pick
  H1 artefact and would idle the book; the gates that make InStock's numbers less bad are the same
  bear-regime gate the flow book already runs.
* The 90 % target is not a selection problem that another repo solves. At ¥600k in a universe turning
  over ¥5–15M a day, 0.50 %/side is the honest cost, and every arm that reaches 90 % in this project
  does it by not paying costs or by assuming fills the tape cannot give.

## Reproducing

```
python trading_test/instock_build_panel.py 20250101 20261031   # once, ~35 min, resumable
python trading_test/instock_backtest.py --start 20260101 --end 20261031
python trading_test/instock_backtest.py --start 20260101 --end 20261031 --gate
python trading_test/instock_overlay.py
```

Results: `trading_test/data/instock_results.csv`, `..._gate.csv`, `instock_overlay.csv`, plus one
`nav_instock_<rule>.csv` per rule. The upstream repo is vendored, unmodified, at
`trading_test/vendor/myhhub-stock/` (gitignored).
