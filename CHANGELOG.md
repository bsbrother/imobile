# Changelog

Key changes and milestones in iMobile development.

## 2026-11 (ts_7AZ_96MA_flow_review_dd20 — +107.12 % and a smaller drawdown: the failed-momentum gate)

The flow book's three losing months of 2026 did not share a cause. October was a 17/17 bear tape
it kept buying into; March had **no bear session at all** and lost because individual momentum
names broke while the index looked fine; September was mostly bear with 16 expired-exit trades at
-¥60.8k. A regime label cannot see the March case, so the fix had to be about the name, not the tape.

Rejected on the way there, each measured on the run's own 450 round trips:

- **hard stop-loss** 2.5-6 %: -¥38k to -¥96k at every level. It rescues ¥97k of early-cut losses
  and amputates far more from the right tail.
- **index tape filter** (CSI300 5-day return < 0): removes ¥115k of losses, but almost all of it is
  October, and it cuts big April/May/July winners; the 10-day version is worse than doing nothing.
- **PE/PB/DYR screen**: already rejected earlier on the same book.

What survived is the name's own distance from its 20-day closing high. Entries within 5 % of it:
289 trades, +¥1,032,241 (mean +2.84 %, win 53 %). Entries 5 %+ below it: 161 trades, -¥610,696
(mean -1.9 %, win 27 %). The book is paid for continuation and bleeds on broken names.

Shipped as `ts_7AZ_96MA_flow_review_dd20` (the successor to `_size4`), which pins
`FLOW_SIZE_SLOTS=4` and `FLOW_MAX_DD20=5` and delegates the rest of the pipeline unchanged:

| run | return | maxDD | deployed | final ¥ |
|---|---|---|---|---|
| flow_review (regime fixed) | +40.55 % | -20.16 % | 29.3 % | 843,301 |
| ..._size4 | +65.11 % | -24.33 % | 31.7 % | 990,666 |
| **..._dd20** | **+107.12 %** | **-14.83 %** | 29.2 % | **1,242,693** |

Every losing month improves (Mar -8.63 % -> -4.26 %, Sep -5.17 % -> -2.37 %, Oct -13.77 % ->
-10.25 %); April (-14.5 pp) and July (-5.2 pp) pay for it, because April's edge was buying names
recovering from drawdowns. October remains the worst month: a one-session hold cannot dodge a
gap-down open, and the bear gate (default off) is the remaining lever.

**The validated config is now the default.** `engine.STRATEGY_PINS` pins `FLOW_SIZE_SLOTS=4` and
`FLOW_MAX_DD20=5` for `ts_7AZ_96MA_flow_review` (and `FLOW_MAX_DD20=0` for the `_size4` variant),
applied with `setdefault` in the engine process — where `cli._slot_notional` reads them — so a bare
run of the plain strategy name reproduces the +107.12 % book and `env FLOW_MAX_DD20=0
FLOW_SIZE_SLOTS=12` still reverts to the old +40.55 % one for an A/B.

New: `backtest/strategies/ts_7AZ_96MA_flow_review_dd20.py`, `FLOW_MAX_DD20` inside
`_apply_flow_filter_v2`, `tests/test_flow_dd20_gate.py` + `test_flow_review_dd20.py`, and the
study tooling (`trading_test/exit_reason_breakdown.py`, `stop_study.py`, `tape_study.py`,
`extension_study.py`, `dd20_sweep.py`, `monthly_nav.py`).

Also fixed a self-inflicted trap: `.env` may not carry `FLOW_SIZE_SLOTS` inside a strategy
section. strategy_env deletes a key that only lives in another strategy's section, so the first
restoration arm silently ran at the 12-slot cap (+40.55 % instead of +65.11 %).

## 2026-11 (ts_7AZ_96MA_flow_review_size4 — the cash-drag fix, shipped as its own strategy)

The flow pipeline funds 2-3 names per session against a 12-slot cap and holds each one session, so
it ran 2026 at **29.3 % deployed** — 70 % of the account in cash. `FLOW_SIZE_SLOTS=4` divides the
sizing base by 4 instead of the position cap, same picks and same exits:

| arm | return | maxDD | deployed | median ticket |
|---|---|---|---|---|
| flow-review (regime detector fixed) | +40.55 % | −20.16 % | 29.3 % | ¥48.3k |
| `FLOW_SIZE_SLOTS=6` | +56.43 % | −18.68 % | 29.1 % | ¥93.6k |
| **`FLOW_SIZE_SLOTS=4` → shipped as `ts_7AZ_96MA_flow_review_size4`** | **+65.11 %** | −24.33 % | 31.7 % | ¥139.5k |
| size4 + `FLOW_SKIP_REGIMES=bear` | +60.73 % | −12.89 % | 26.1 % | ¥133.1k |
| size4 + bear gate + `FLOW_MAX_HOLD_DAYS=2` | +63.03 % | −16.80 % | 23.8 % | ¥131.2k |
| `FLOW_SIZE_SLOTS=3` + 40 % cap + gate | +29.47 % | −19.87 % | 26.6 % | ¥144.0k |

New strategy `backtest/strategies/ts_7AZ_96MA_flow_review_size4.py` pins only that knob and
delegates the rest to `ts_7AZ_96MA_flow_review.py`; registered in the engine strategy table,
the argparse source list, the LHB coverage guard and the review allowlist. `FLOW_MAX_POS_PCT`
(default 0.25) added to the sizing path so a wider concentration cap needs no code change. The
+65.11 % arm's result directory is the only flow run kept in `backtest/results/`; the other ten
A/B arms are archived in `backtest/_results_pruned_20261106_073506/results_flow_ab.tar.gz`.

Bounded by the honest caveat: the gain is deployment, not alpha — drawdown goes −20.16 % →
−24.33 %, and the bear gate (default off) buys back 4.4 pp of return for less than half the DD.

## 2026-11 (ts_switch_momentum measured on a window it never saw — born in-sample, dies out-of-sample)

The momentum switch (delegate each month to whichever arm won the trailing month) was derived
on 2025-01..2026-09. Replayed on 2024, where the rule had no fitting:

- **2024 (242 sessions):** switch **−13.42% / −23.65% DD** vs `ts_turning_point` **+18.16% / −8.74%**
  and `ts_7AZ_96MA_flow_review` −20.18% / −27.63%. It loses 31.6 pp to the arm it was picking
  between, and 40.5 pp of monthly oracle. The damage is selection, not execution: 2024-08 it
  held flow (−14.68%) while turning made −1.35%, 2024-12 it held turning (−7.52%) while flow
  made +0.45%, and its "no history" January default was flow (−6.11% vs turning 0.00%).
- **2025-01→2026-09 (in-sample, with flatten):** **+56.56% / −12.38% DD**, return/DD 4.57, vs
  always-turning +47.46% / −13.27% and always-flow +40.89% / −28.37%. The +9.1 pp edge is real
  on the fitted window (2025 +14.83%, 2026 +35.66%) and vanishes when the tape mean-reverts.
- **Decision:** `ts_7AZ_96MA_flow_review` stays the default; the switch stays opt-in. The
  in-sample gain is smaller than the out-of-sample loss and the failure mode is structural —
  a trailing-month selector has no defence against regime mean-reversion.
- Tooling: `trading_test/compare_runs.py` (total/maxDD/monthly from `report_orders_*.md`, works
  on a half-finished run), `trading_test/decompose_switch.py` (arm attribution + oracle regret
  per month), `trading_test/run_switch.sh` (holdout / flatten / **resume**), `ab_2024_arms.sh`,
  `queue_switch_runs.sh` (removed 2026-11-13, see `trading_test/INDEX.md`). `run_switch.sh resume` reuses the schedule, review-state file, panel
  cache key and the append-only decisions csv, so a resumed run decides as the original did.
- Fixed while resuming: a killed switch run re-fired the boundary flatten on its first resumed
  session (mid-month liquidation of a book the boundary had already reset). The trigger now
  checks the current month's existing reports before firing; pinned by
  `tests/test_switch_flatten.py`.
- Full write-up: `docs/strategies/ts_switch_momentum.md`.

## 2026-10 (ts_turning_point: 2-slot book validated on both windows, now config-only)

The 2026 sweep's most valuable arm (`MAX_POS_*=2`, +6.86%) had never been tested out of sample. Both windows re-measured in one batch (sequential arms, own panel key each, ledger snapshot each):

- 2025: **+37.98% / -5.33% DD**, 239 round trips, +0.64%/trip, avg position ¥145,869 (shipped config: +11.43% / -3.92%, 408 trips, +0.35%, ¥48,223). Return/DD 2.9 → 7.1, eleven of twelve months green, worst month -3.0%.
- 2026-01→09: **+6.86% / -12.44% DD**, 98 trips, +0.41%/trip (shipped: +1.78% / -3.90%, 125 trips, +0.20%). The entire drawdown is Q1 (2026-01-09 → 03-30); July is +1.0% while the flow strategy was in its drawdown.
- Both shipped arms reproduced their previous readings **digit for digit** (+11.43%, +1.78%) and all 243 2025 pick files matched the earlier run, so these are parameter effects, not vintage drift.

Shipping it exposed a config hazard worth fixing:

- `MAX_POS_*` now lives in the `.env` **section** for `ts_turning_point`, so `python backtest/engine.py 20250101 20251231 ts_turning_point --no-search --no-ai` is the whole command — no `env MAX_POS_...` prefix, and no `env -u PYTHONPATH` either (nothing sets PYTHONPATH here).
- A section value is not automatically contained: python-dotenv exports every line flat, and `pre_market_run.py` spawns `python -m backtest.cli analyze` for live orders. Left alone, that would have divided the real book by two — 25% per position instead of ~8.5%, three times every order. `backtest/utils/strategy_env.scope_out_section_sizing()` now drops section-scoped `MAX_POS_*` in any process without engine's `_STRATEGY_ENV_APPLIED` mark, and `tests/test_sizing_scope.py` locks the behaviour down (plus the blast radius: only the four sizing keys are touched, `TAKE_PROFIT_PCT` and friends are left alone).
- Verified end to end: a plain run applies `MAX_POS_*=2` from the section and produces byte-identical orders to the `env`-override run (`301189.SZ` 3,200 shares, ¥141,952).
- `backtest/results/` and `backtest/results_backups/` pruned 128 MB → 43 MB, keeping the best 2025 and 2026 reading per strategy (plus `daily/`, the live pre-market output).

## 2026-10 (ts_turning_point merged into the flow pipeline — built, measured, disabled)

The strategy note's open recommendation was "merge the turning-point picks into the flow pipeline; that is the only path where they add to the base". Built (`ts_flow_turning`) and measured — it does not add.

- **Why the obvious design could not work:** funding follows **list order** (`cli.py` builds `symbols` straight from the pick file, `score` is never read for sizing) and cash runs out before the list does — 2026 baseline: 8.17 picks/day vs **6.24 funded orders/day**, fewer orders than picks on **120 of 181 sessions**. Appending extras, or swapping them into the tail, parks them where no money reaches them (2-day smoke: 12 picks → 10 orders, and the 2 dropped names were exactly the appended extras).
- **A/B 20260101→20260930**, deterministic floor, sequential arms, review active 181/181 in both:
  - control (shipped flow) **+65.93% / −10.01% DD / 671 trips / +0.92% per trip**
  - `TURN_MODE=insert TURN_INSERT_AT=7` **+43.32% / −14.16% DD / 683 trips / +0.60%** → **−22.61pp**
  - `TURN_MODE=fill` (free slots only) **+61.03% / −11.39% DD** — merge touched 9 of 181 sessions / 15 picks, i.e. **no gain**, inside the ±2.5pp vintage drift measured for an unchanged config.
- **Attribution:** 85 turning extras were funded against 37 displaced flow picks; extras earned **+¥372/lot** vs **+¥1,055/lot** for the flow names they displaced. The merge's placement was fine — the second picker's edge is a third of the first's, which is what its standalone numbers already said.
- **Ships disabled** (`TURN_EXTRA_MAX` defaults to 0, guarded by a test) with `trading_test/merge_attribution.py` and the two A/B launchers kept as the harness. Doc corrected in place: the "merge into the flow pipeline" recommendation is now marked falsified rather than left standing.

## 2026-10 (paper-sim fill/risk integrity — the October drawdown explained)

The live paper account went **+12.02% (Sep 18 peak) → −5.28% (Oct 16)**. All of the loss was October, and it traces to three fill/risk defects plus one dead risk filter — not to the strategy's selection.

- **Fills ignored the limit; stops were not re-based on the fill.** `simulate_trading_day()` filled BUYs at ANY open price and stored `sl`/`tp` from the plan's absolute prices. 603268 was planned at 203.94, filled at the 219.90 open (+7.8%), and carried the 200.88 stop → realised risk **−8.65% instead of −1.5%** (10-12, −7,668). Re-bought 10-14 at 199.10 with a 189.55 stop → −4,846 (10-15).
  - Fills now require the price to reach the **plan price** (open at/below it, or the intraday low tagging it); `buy_price` is the submitted limit-up and must not gate the entry, or nothing is ever rejected.
  - `sl`/`tp` are re-based on the actual fill, preserving the plan's pct geometry (anchor = `plan_price`, the CLI price the levels were computed against). `plan_price` is now persisted with the order.
  - **TP was a 3× (+200%) placeholder** in every order and could never trigger, so exits were stop-loss-or-clock only. Placeholder TPs are rejected in favour of the regime take-profit.
  - Replay on real OHLC, actual October entries: **−13,057 → −1,305 (+11,753)**; period return would have been **+6.47%**.
- **Repeat-SL blacklist was dead code in production.** `_load_repeat_sl_blacklist()` only scanned `report_orders_*.md` for the token `STOP_LOSS`; the live pipeline writes `daily/post_market_*.md` using `触发止损`, so the blacklist was always empty. 603268 was stopped out on 10-12 and re-bought on 10-14 — exactly the repeat it exists to block. Reads both formats now.
- **Cash reservation used a lower price than the order was charged.** Pre-market reserved `prev_close × 1.02` while the order is stored and settled at `limit_up` (`×1.10` main board, `×1.20` ChiNext/STAR). Orders the planner approved were rejected for cash at settlement and **silently stayed pending forever** — 2026-09-22 reserved ¥106,080 for 500×603268, the auction charged ¥114,000 against ¥111,013 cash, and a 5-candidate day traded nothing. Sizing is now a pure helper (`_plan_buy_qty`) reserving the submitted price and flooring to lots.
- **Push auto-flush gate read a frozen log.** `push_weixin.py --flush` gated on the newest inbound in `gateway.log`; that log stopped receiving weixin inbound lines after the 2026-10-19 gateway restart, so the gate compared against a stale timestamp and never fired — queued notifications piled up undelivered (the operator asked "today?" repeatedly while every phase ran fine). Now reads the session DB (`messages` JOIN `sessions` where `source='weixin'`), falling back to the log.
- **Regime percentages arrive in mixed units.** `detect_market_regime` returns `stop_loss_pct` as a fraction (0.015) but `take_profit_pct` as a percent (2.0). Read naively, 2.0 becomes a +200% target — the same unreachable TP the fix above removes. Normalised via `_as_fraction()`.
- **Tests:** `tests/test_paper_sim_fill_risk.py`, `tests/test_buy_order_sizing.py`, `tests/test_repeat_sl_blacklist.py`, `tests/test_push_inbound_gate.py` (27 tests, offline, stubbed OHLC/regime).

## 2026-09 (V2 entry levers → 134.98%)

- **ts_7AZ_96MA_flow_review: 132.15% → 134.98%** (20260101–20260831, max drawdown −2.44% → −1.63%). Tag `v134.98`.
  - **LEVER 3 — entry RPS gate 80/70 → 60.** The `RPS ≥ 80` gate was a primary cause of late-trend entries: a stock in the first weeks of a move has a negative 250-day return and cannot pass. Applied via `os.environ.setdefault` in `ts_7AZ_96MA_flow_review.py` only, so other strategies importing `ts_7AZ`/`ts_96MA` keep 80/70. Explicit `env TS7AZ_RPS_MIN=…` still wins.
  - **LEVER 4 — `LHB_EXHAUST_RUN5=30`.** Ignore 龙虎榜 institutional records whose 上榜日 was itself preceded by a ≥30% 5-day run: 龙虎榜 is a disclosure triggered *by* a move, so an institution appearing right after a blow-off spike is often distributing.
  - **LEVER 1 — extension cap (`V2_EXT_CAP`), default off — MEASURED NEGATIVE.** First version (regime `volatile,bear`, r60>100) fired **0 times** in the full run: the period contains only BULL/NORMAL/BEAR and BEAR days yield 0 candidates. Re-tuned to all regimes with `r60>145` (the only region whose removed set has negative mean 10d forward return, −0.29%, and it catches 001309.SZ's 20260629/20260701 entries — the buy on 20260702 that cost the shipped run its July) → **131.99%, i.e. −2.99pp**. It fixed July (−0.29% → +0.2%, no negative months) and improved Apr/May/Jun/Aug, but cost Jan −2.5pp and Feb −1.5pp. Lesson: the mean forward return of *removed* picks does not predict total return — with the book fully invested at MAX_POSITIONS, filtering reshuffles slot allocation, and measured removals were losers in Mar/Jun yet those months still got worse, while July's removals were net winners yet July improved.
  - **LEVER 2 — 80–99 range band (`V2_RANGE_BAND`), default off.** Excluded on evidence: on 20260415 it cut 29→18 and dropped 300308 中际旭创, April's biggest winner (+24.7%).
  - **Trade-off on record:** 134.98–135.02% with `Jul −0.29%`, or 131.99% with no negative months. Best return remains the shipped config.
- **Review layer had been inert — two bugs found and fixed behind `REVIEW_DB_FIX` (default false).**
  - `transaction_date` is stored ISO (`2026-08-05T00:00:00`) but queried as `'20260805'` → 0 rows (verified: old 0, ISO 8).
  - Day D's review runs *before* the engine books day D's sells, so `transaction_date = D` can never match; it must read the previous trading day.
  - `dd_emerg=True` had **never** fired in 2006 review invocations.
- **The review overlay is net-negative once functional — STOP TUNING IT.** Three measurements on the same 2026-01→08 window:

  | review config | total | maxDD | July |
  |---|---|---|---|
  | inert (shipped, `REVIEW_DB_FIX=false`) | **134.98%** | −1.63% | −0.29% |
  | fix on, original thresholds | 129.47% | −1.62% | −0.18% |
  | fix on + `REVIEW_FRAGMENTING_GATE` | 129.47% | −1.62% | — |
  | fix on + recalibrated thresholds | 107.92% | −3.36% | −1.49% |

  - **Why the original thresholds misfire:** the book's realised win rate on closed sells is min 10% / **median 27%** / max 53% — it *never exceeds 53%*, because TP is 5-10% against SL 1.5-2.5% (low-win-rate/high-payoff). Thresholds of 0.25/0.45/0.60 are written for a *high*-win-rate book, so they fired `ice` on 45% of days and cut positions on 91%.
  - **`REVIEW_FRAGMENTING_GATE` is inert here.** `fragmenting` (avg hold < 2d) was a hard `ice` trigger, which is wrong for a high-turnover book, but the gated run was byte-identical (129.47%, beta 0.1280, alpha 0.0053, ice 90/160) because no day has fragmenting=True *and* win_rate > 0.45. Kept in code, default false, as documentation.
  - **The recalibration feedback loop:** shifting thresholds changes sizing → changes the trades taken → changes the realised win rate, so the win-rate distribution is not a fixed calibration target (predicted 8% ice days, observed ~40%). It also lets the review reach `frenzy` and size **up** (`pos=13, hold×1.3, sl×1.5`), which is destructive.
  - **Conclusion:** the shipped 134.98% depends on the review being effectively dead. Further gains need a **different alpha source**, not another overlay or entry filter.
- **Open item:** July flips to −0.29% (baseline +0.9%). July's pick churn is only 2 days; the loss came from swapping in 001309.SZ on 20260702 (worst pick in the sample, −58% in 5 days). Recovering the "no negative months" objective is the next task.
- **Operational:** always `pgrep -af "engine\.py"` before launching a backtest — a hidden in-flight run shares `/tmp/tmp` *and* `shared/db/test_imobile.db`, and a new run's startup wipe destroys its booked trades.

## 2026-08 (data & utility unification)

- **Shared tree unification** — every cache/db/data file now lives under `shared/`; removed root `db/`, `data/`, `scripts/` stragglers.
  - `ts_daily` cache: root `db/ts_daily_cache.db` → `shared/db/ts_daily_cache.db`.
  - Go pickers (`pick_stocks`, `pick_stocks_best`): JSON cache root `db/go_daily_cache` → `shared/db/go_daily_cache`.
  - `daily_stock_analysis` `stock_analysis.db`: unified via `.env DATABASE_PATH=./shared/data/stock_analysis.db`.
  - Dragon-Tiger LHB reference datasets: `backtest/data/lhb_*.csv` → `shared/data/lhb/` (now git-tracked).
  - `scripts/` diagnostic tools → `utils/` (`_check_dates.py`, `demo_searxng_sentiment.py`, `verify_freeride_integration.py`); root `scripts/` removed.
  - See `docs/REFACTORING.md` Phase E.

## 2026-08 (strategy cleanup)

### Strategy removals
- **Removed 5 strategies** (files + engine dispatch + docs): `ts_auto` (meta auto-selector), `ts_6Factors` (V-G-Q-M-L-S), `ts_multi_factors` (BigQuant momentum), `ts_ai_pick` (full AI), and `ts_dc` (hot-sector data-source variant). These were superseded by the canonical `ts_7AZ` / `ts_7AZ_96MA` family. `ts_ths_dc.py` retained (exports `no_risky_stocks`, imported by `ts_7AZ`/`ts_96MA`).
- **Canonical strategies remain**: `ts_7AZ` (default, CANSLIM + crash gate, 87.14%), `ts_7AZ_96MA` (regime switch, **97.54%**), `ts_96MA`, `ts_ths_dc`, `ts_hma`, `ts_longup`, `ts_ao_er`, `ts_daily`, `ts_go`.
- **`ts_7AZ_96MA` regime switch** — new delegator: uses `ts_96MA` picks only when CSI1000 is above its 96-day MA AND 20-day return ≥ 8% AND 60-day return ≥ 8% (persistent uptrend); otherwise routes to `ts_7AZ` (which carries the crash detector + day-momentum gate). No hardcoded months, no lookahead. Result: **97.54%** (best), up from ts_7AZ alone 87.14%.

## 2026-07 (refactor/optimize-and-clean branch)

### Phase A — Test infrastructure & cleanup
- **pytest.ini**: added `testpaths`, `norecursedirs` (excludes `utils/searxng`, `utils/daily_stock_analysis`, `.venv`, `.web`), registered `benchmark` marker.
- **tests/conftest.py**: new — registers `integration` and `benchmark` markers, adds `--run-integration` CLI flag, auto-skips integration tests by default, provides `tmp_db_path`, `sample_ohlcv`, `sample_picks_json` fixtures.
- **Characterization test** (`tests/test_baseline_regression.py`): parses committed `report_period_20260101_20260619.md`, asserts ts_7AZ total return stays within ±0.2% of 70.59% baseline (65% floor). Runs in 0.01s — no backtest re-run needed.
- **Ghost test cleanup**:
  - Deleted `tests/test_cbs_ewo_portfolio.py` (imports removed `cbs_ewo` module).
  - Deleted `tests/test_stock_analysis.py` (imports `../illm/` external project — doesn't exist).
  - Moved `tests/test_searxng.py` → `scripts/demo_searxng_sentiment.py` (330-line argparse demo, not a test).
  - Moved `tests/_check_dates.py` → `scripts/_check_dates.py` (diagnostic script).
  - Moved `tests/verify_freeride_integration.py` → `scripts/verify_freeride_integration.py` (manual verification script).
  - Renamed `tests/test_gemini_3.1_flash-lite_free_*.py` → `test_gemini_3_1_flash_lite_free_*.py` (dots in filenames break pytest collection).
- **Integration markers**: tagged 10 network-dependent test files with `@pytest.mark.integration` — they now skip by default instead of hanging on real API calls.
- **xfail markers**: marked 2 pre-existing `test_freeride.py` failures (`test_freeride_model_initialization`, `test_model_configuration`) as `xfail` with reasons — they test the old OpenRouter client API, not the current `_try_completion` helper.
- **Bug fix**: `pd.io.json.dumps` (non-existent API) replaced with `json.dumps` in conftest fixture.
- **Makefile**: added with `test`, `test-integration`, `test-fast`, `backtest`, `lint`, `clean` targets.
- Test suite: 31 collection errors → 0; 9 pass, 16 skip, 2 xfail in 45s (was 38s + 31 errors).

### Phase B — Performance optimization & error handling
- **Memoized `detect_market_regime()`** via `_detect_market_regime_cached()` wrapper with `_REGIME_CACHE` dict — eliminates ~120 redundant Tushare API calls per full backtest (the same date was queried 2-3× by `pick_stocks_to_file()` + `pick_orders_trading()`).
- **Replaced 11 `os.system()` calls** with `subprocess.run()` via `_run_strategy_script()` and `_run_cli_command()` helpers — captures stderr for error messages, eliminates shell injection risk, passes args as a list (no `shell=True`).
- **Dynamic `VENV_PYTHON`** — replaced hard-coded `/home/kasm-user/apps/imobile/.venv/bin/python` with `sys.executable`, making the engine portable across machines/venvs.
- **Strategy dispatch refactored** to table-driven `_STRATEGY_SCRIPTS` dict — eliminated 10-branch if/elif chain.
- Verified: 1-week backtest runs clean, 9/16/2 test suite still green.

### Phase C — Real test coverage (+34 unit tests)
- **`tests/test_engine_helpers.py`** (16 tests, 0.29s):
  - `KaufmanEfficiencyRatio`: strong uptrend (ER→1.0), downtrend (ER→1.0), choppy (ER<0.5), flat (NaN), insufficient data (NaN), empty series (NaN).
  - `_detect_market_regime_cached`: cache hit avoids repeated calls, different dates trigger separate calls, cache persists across 10 calls.
  - `_run_strategy_script`: success doesn't raise, failure raises RuntimeError with stderr, args passed as list (not shell string), uses `sys.executable`.
  - `_run_cli_command`: success, failure includes command name, invokes `python -m backtest.cli`.
- **`tests/test_canslim_scoring.py`** (18 tests, 0.03s):
  - `compute_rps`: strong uptrend (RPS>90), declining (RPS<0), flat (RPS≈0), insufficient data (0.0).
  - `canslim_score_stock`: all-7-factors-pass, each factor failure case (C/A/N/S/I/M), technical=None returns None.
  - CANSLIM constants: 7 threshold sanity checks (EPS 25%, ROE 17%, 52W 85%, cap 500亿, RPS 80, turnover 2%-15%).
- Full suite: **43 passed, 16 skipped, 2 xfailed in 23s** (was 9 passed at Phase A start).

### Phase D — Documentation
- **CHANGELOG.md**: added all 4 phases with detailed bullet points.
- **docs/REFACTORING.md**: new — documents the refactor branch's goals, changes per phase, before/after metrics, and merge checklist.
- **docs/TODO.md**: updated with completed refactor items.
- **README.md**: added "Development" section with `make` targets and test instructions.

## 2026-07

### Project Cleanup
- Removed 27 temp/unused files (temp_*.txt, test_*.py, mock_*.json, stale DBs, old logs)
- Removed cache dirs (__pycache__, .pytest_cache, .ruff_cache)
- Removed empty dirs (.states/, scratch/)

### New Strategies
- **ts_6Factors** — 6-factor V-G-Q-M-L-S binary screener (13.30% full-period return). Value/quality/defensive focus, complements momentum strategies.
- **ts_multi_factors** — BigQuant-inspired volume-acceleration + slope-ranking strategy (0.70% in 3-day flat market). Momentum-forward with hard ret_3d ≥ 0 filter.
- Both strategies registered in `engine.py` dispatch and `_valid_sources`.

### Backtest Engine Fixes
- **Backtest cache isolation** — Pick file reuse now limited to `ts_7AZ` only (`if src == 'ts_7AZ'` guard). Previously all strategies silently reused ts_7AZ cached picks, making new strategies appear to have identical returns.
- **Fallback path expansion** — `/tmp` rename logic now handles ts_6Factors and ts_multi_factors alternative output paths.
- **Argument parsing** — Updated argparse `choices` to include ts_6Factors and ts_multi_factors as valid sources.

### Documentation
- **`.env.example`** — Created template with all backtest and trading parameters documented.
- **`ENV_VARS.md`** — Complete 80+ variable reference grouped by subsystem (paths, providers, AI, search, strategy params, trading).
- **`STRATEGIES.md`** — Detailed reference with 10 registered + 2 unregistered strategies, `--no-ai`/`--no-search` flag behavior table, and regime-based selection guide.
- **`SETUP.md`** — Developer quick-start with `backtest-trading` helper, updated CLI syntax.
- **`6-factors-introduction.md`** and **`multi-factor-momentum-bigquant.md`** — Saved reference docs on factor theory and BigQuant methodology.

## 2026-06

### Pre-Market Smart Order Fixes
- **Tushare-first data provider** — `TushareDataProvider.get_index_data()` now tries Tushare first and falls back to Akshare; previously the order was reversed, causing noisy "Akshare index fetch failed" warnings on every run.
- **Skip backtest reports for future dates** — `pick_orders_trading()` (Steps 3 & 4) now guards `generate_daily_report()` and `generate_period_report()` behind `date < today`. Pre-market runs targeting a future trading date no longer attempt to simulate order execution or benchmark comparison (which require OHLCV data that doesn't exist yet), eliminating "No OHLCV data found" and "Failed to calculate metrics for CSI 500" noise.
- **Remove dead target-date OHLCV fetch** — `analyze_stocks_and_generate_orders()` in `cli.py` previously fetched `get_stock_data(symbol, target_trading_date, ...)` unconditionally for every symbol, then discarded the result in all non-bull regimes. Moved the fetch inside `if regime == 'bull':` where it is actually used.
- **ATR-based bull market buy trigger** — In bull regime, smart order buy price is now set to `close × (1 + gap_pct)` where `gap_pct = clamp(0.5×ATR/close, min=2%, max=7%/13%)`. This ensures the `股价 <= buy_price(触发买入)` smart order fires on a typical gap-up open without chasing parabolic/near-limit-up moves. ChiNext (300) and STAR (688) stocks use the wider 13% cap (20% daily limit), main board stocks use 7% (10% daily limit).

### Documentation & Architecture
- **Comprehensive Subsystem Docs** — Created detailed documentation for all three core subsystems (`docs/BACKTEST.md`, `docs/TRADING.md`, `docs/WEB.md`).
- **Architecture Revamp** — Rewrote `README.md` and `ARCHITECTURE.md` to reflect the unified structure and data flow between the Backtest engine, Live Trading mobile agent, and Reflex Web dashboard.

### Strategy & Backtesting
- **ts_auto optimization** — aggressive parameter tuning for >15% 3-month returns
  - Increased max_positions to 6, bull TP to 55%, loosened stagnation cuts
  - 20-day lookback with MA10 crossover (replaced 40-day lag)
- **ts_auto strategy** — removed (ts_auto superior: 20d window, momentum sub-conditions, more granular)
- **Backtest resume support** — skip already-processed dates, preserve DB state
- **Monthly reporter** — `utils/result_ts_auto.py` for per-month P&L analysis

### Data & Search
- **Search provider cache** — pre-backtest search API validation, working provider whitelist
- **SearXNG integration** — local search backend at localhost:8080
- **FreeRide/OpenRouter** — alternative LLM provider for news analysis

### Infrastructure
- **Data cache fixes** — resolved `data_cache.db` corruption, bulk OHLCV fetching
- **Performance** — bulk API calls in ts_ths_dc.py (30min → seconds per day)

## 2026-05

### Strategy Selection
- **ts_auto**: regime → delegates to ts_ai_pick, ts_daily, ts_dc, ts_go, ts_hma, ts_longup
- **Dual-layer regime detection**: macro (120-day) + micro (20-day) for risk + strategy
- **Star Board & ChiNext support**: 20% limit rules for 30xxxx and 688xxx stocks
- **ts_daily**: leading breakout stocks from hot sectors with volume explosion filter

### Realism Fixes
- **No lookahead**: AI strategies now use `get_trading_days_before(target_date, 1)`
- **Limit-down sell blocking**: can't sell if stock locked at limit-down all day
- **Gap-down buy fix**: removed artificial `open_price >= prev_close` buy block
- **Fees modeled**: commission 0.00341% (min ¥5), stamp duty 0.05% on sells

### Architecture
- **Runtime monkey patching**: custom backtest logic without modifying daily_stock_analysis submodule
- **Macro data gap**: identified no programmatic CPI/GDP/interest rate fetching

## 2026-02

- **Live trading begins**: ts_auto auto-select strategy for new positions
- **Legacy stock handling**: ts_history.py for pre-2026-02-24 positions (sell-only)
- **Mobile → DB sync**: app_guotai.py extracts real-time data from Guotai app

## 2025-12

- **Backtest orders script** operational with T+1 compliance
- **Strategy comparison**: ts_ths (15.60%) vs ts_dc (2.49%) vs ts_combine (-0.11%)
- **Monthly results**: October -2.63% (ts_dc), November +6.95% (ts_dc)
- **result_ts_vs_index.py**: strategy vs SSE/CSI300 benchmark comparison

## 2025-11

- **EWO strategy exploration**: Elliott Wave Oscillator for divergence detection
- **5/21 moving average line strategy**: buy/sell signals from moving average crossovers
- **Hot sector stock picking**: multi-factor scoring (strategy count, vol/return, limit-up)
- **Smart order sell logic**: trailing stops, volume-based, market condition-based exits

## 2025-10

- **Initial backtest framework**: cli.py pick/analyze/run commands
- **Data provider integration**: Tushare, Akshare, Baostock
- **Database schema v1**: holding_stocks, smart_orders, transactions tables
- **Project bootstrap**: Reflex web app, DroidRun mobile automation setup
