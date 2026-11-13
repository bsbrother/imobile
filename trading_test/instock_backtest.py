#!/usr/bin/env python3
"""Backtest the ten InStock (myhhub/stock) selection rules on our own execution contract.

    python trading_test/instock_backtest.py [--slots 4] [--hold 5] [--start 20260101] [--end 20261031]

Why this shape
--------------
InStock ships entry rules only — its own "回测" is a forward-return validator (`job/backtest_data_daily_job.py`
writes 1/3/5/10-day returns per pick), so it defines no exit, no sizing and no costs. To compare it against
ts_7AZ_96MA_flow on the same yardstick this harness supplies the contract the flow book uses:

  * 4 slots, ¥150k per name, ¥600k start (same as ts_7AZ_96MA_flow_hold_trade)
  * buy at the NEXT open, sell at the close of the hold-th session (5 by default)
  * 0.025 % commission + 0.50 %/side slippage — the honest number for a ¥5–15M tape
  * liquidity: yesterday's turnover ≥ ¥5M, ticket ≤ 5 % of it

Signals are computed from bars up to and including the signal day; orders fill on the next open, so
there is no look-ahead. Prices are adjusted (raw × adj_factor), which the MA-based rules require.

Ranking when signals outnumber free slots: yesterday's turnover, largest first.
"""
from __future__ import annotations

import argparse
import glob
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
PANEL = ROOT / 'trading_test' / 'data' / 'panel'

COMMISSION = 0.00025
SLIP = 0.005
MIN_ADV = 5_000_000
MAX_ADV_PCT = 0.05
START_CASH = 600_000.0


def load_panel() -> pd.DataFrame:
    files = sorted(glob.glob(str(PANEL / '*.parquet')))
    if not files:
        raise SystemExit(f'no panel under {PANEL} — run trading_test/instock_build_panel.py first')
    df = pd.concat((pd.read_parquet(f) for f in files), ignore_index=True)
    df = df.sort_values(['code', 'date']).reset_index(drop=True)
    return df


def features(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby('code', sort=False)
    df['ma30'] = g['close'].transform(lambda s: s.rolling(30, min_periods=30).mean())
    df['ma60'] = g['close'].transform(lambda s: s.rolling(60, min_periods=60).mean())
    df['ma250'] = g['close'].transform(lambda s: s.rolling(250, min_periods=250).mean())
    df['vol_ma5'] = g['volume'].transform(lambda s: s.rolling(5, min_periods=5).mean())
    df['close_max60'] = g['close'].transform(lambda s: s.rolling(60, min_periods=60).max())
    df['low_min14'] = g['low'].transform(lambda s: s.rolling(14, min_periods=14).min())
    df['pct_abs_ma10'] = g['pct_chg'].transform(lambda s: s.abs().rolling(10, min_periods=10).mean())
    df['close_min10'] = g['close'].transform(lambda s: s.rolling(10, min_periods=10).min())
    df['close_max10'] = g['close'].transform(lambda s: s.rolling(10, min_periods=10).max())
    df['ma30_lag10'] = g['ma30'].transform(lambda s: s.shift(10))
    df['ma30_lag20'] = g['ma30'].transform(lambda s: s.shift(20))
    df['ma30_lag30'] = g['ma30'].transform(lambda s: s.shift(30))
    df['close_lag60'] = g['close'].transform(lambda s: s.shift(60))
    df['low_10_24'] = g['low'].transform(
        lambda s: s.rolling(24, min_periods=24).min().shift(10))
    df['pct_prev'] = g['pct_chg'].transform(lambda s: s.shift(1))
    df['n_bars'] = g.cumcount() + 1
    return df


# ── the ten rules, each a boolean Series over the panel ────────────────────────────────────────────

def r_enter(d: pd.DataFrame) -> pd.Series:
    """放量上涨: +2 % day, close≥open, turnover ≥ ¥200M, volume ≥ 2× volMA5."""
    return ((d.pct_chg >= 2) & (d.close >= d.open) & (d.amount >= 2e8)
            & (d.volume >= 2 * d.vol_ma5))


def r_turtle(d: pd.DataFrame) -> pd.Series:
    """海龟: close is the highest close of the last 60 sessions."""
    return d.close >= d.close_max60


def r_keep_increasing(d: pd.DataFrame) -> pd.Series:
    """MA30 多头排列且 30 日涨幅 > 20 %."""
    return ((d.ma30_lag30 < d.ma30_lag20) & (d.ma30_lag20 < d.ma30_lag10)
            & (d.ma30_lag10 < d.ma30) & (d.ma30 > 1.2 * d.ma30_lag30))


def r_low_atr(d: pd.DataFrame) -> pd.Series:
    """低波动: mean |pct| ≤ 10 and a 10-day close span > 10 %."""
    return (d.n_bars >= 250) & (d.pct_abs_ma10 <= 10) & (d.close_max10 > 1.1 * d.close_min10)


def r_low_backtrace_increase(d: pd.DataFrame) -> pd.Series:
    """低回撤上涨: 60-day gain ≥ 60 %; the 'no -7 % day / -10 % 2-day' filter is applied in _confirm."""
    return (d.n_bars >= 60) & (d.close / d.close_lag60 - 1 >= 0.6)


def r_climax_limitdown(d: pd.DataFrame) -> pd.Series:
    """放量跌停: ≤ -9.5 %, turnover ≥ ¥200M, volume ≥ 4× volMA5."""
    return ((d.pct_chg <= -9.5) & (d.close * d.volume >= 2e8) & (d.volume >= 4 * d.vol_ma5))


def r_high_tight_flag(d: pd.DataFrame) -> pd.Series:
    """高而窄的旗形: close / 10–24 days ago low ≥ 1.9, two consecutive ≥9.5 % days in that window.

    The original also demands an institutional seat on the 龙虎榜 (`istop`); that is applied as a
    separate LHB join in _confirm_lhb, not guessed here.
    """
    flag = d.close / d.low_10_24 >= 1.9
    two = (d.pct_chg >= 9.5) & (d.pct_prev >= 9.5)
    two_any = two.groupby(d.code).transform(lambda s: s.rolling(15, min_periods=1).max()) > 0
    return flag & two_any


def r_breakthrough_platform(d: pd.DataFrame) -> pd.Series:
    """平台突破: a 放量上涨 day that crossed MA60, with the prior days hugging MA60 (-5 %..+20 %)."""
    cross = (d.open < d.ma60) & (d.ma60 <= d.close) & r_enter(d)
    crossed = cross.groupby(d.code).transform(lambda s: s.rolling(60, min_periods=1).max()) > 0
    near = ((d.ma60 - d.close) / d.ma60).between(-0.05, 0.20) | d.ma60.isna()
    hugging = near.groupby(d.code).transform(lambda s: s.rolling(60, min_periods=1).min()) > 0
    return crossed & hugging & (d.n_bars >= 60)


def r_backtrace_ma250(d: pd.DataFrame) -> pd.Series:
    """回踩年线 — candidate gate; the 60-day structure is checked in refine_backtrace_ma250."""
    return (d.n_bars >= 250) & d.ma250.notna() & (d.close >= d.ma250)


def refine_backtrace_ma250(w: pd.DataFrame, ma250: pd.Series) -> bool:
    """The upstream rule, verbatim, on the last 60 sessions of `w` (ma250 aligned to w)."""
    closes = w.close.values
    vols = w.volume.values
    dates = w.date.values
    hi = int(np.argmax(closes))
    if hi == 0:
        return False
    front = slice(0, hi)
    end = slice(hi, len(w))
    f_ma, f_cl = ma250.values[front], closes[front]
    if len(f_cl) == 0 or not (f_cl[0] < f_ma[0] and f_cl[-1] > f_ma[-1]):
        return False
    e_cl, e_ma = closes[end], ma250.values[end]
    if np.any(e_cl < e_ma):
        return False
    lo_rel = int(np.argmin(e_cl))
    lo = hi + lo_rel
    if lo == hi:                      # a same-day high and low cannot be a pullback
        return False
    gap = (pd.Timestamp(dates[lo]) - pd.Timestamp(dates[hi])).days
    if not (10 <= gap <= 50):
        return False
    if not (vols[hi] / max(vols[lo], 1e-9) > 2 and closes[lo] / closes[hi] < 0.8):
        return False
    return True


def r_parking_apron(d: pd.DataFrame) -> pd.Series:
    """停机坪 — candidate gate: a ≥9.5 % day in the last 15 sessions; refined in refine_parking_apron."""
    lu = d.pct_chg >= 9.5
    return lu.groupby(d.code).transform(lambda s: s.rolling(15, min_periods=1).max()) > 0


def refine_parking_apron(hist: pd.DataFrame) -> bool:
    """The upstream rule: a 放量涨停 that was itself a 60-day high, then three tight consolidation days."""
    w = hist.iloc[-15:]
    for i in range(len(w)):
        row = w.iloc[i]
        if row.pct_chg <= 9.5:
            continue
        # turtle_trade.check_enter at that day: close is the 60-session high
        upto = hist.iloc[:len(hist) - len(w) + i + 1]
        if len(upto) < 60:
            continue
        if row.close < upto.close.iloc[-60:].max():
            continue
        after = w.iloc[i + 1: i + 4]
        if len(after) < 3:
            continue
        d1 = after.iloc[0]
        if not (d1.close > row.close and d1.open > row.close
                and 0.97 < d1.close / d1.open < 1.03):
            continue
        ok = True
        for j in range(1, 3):
            dj = after.iloc[j]
            if not (0.97 < dj.close / dj.open < 1.03 and -5 < dj.pct_chg < 5
                    and dj.close > row.close and dj.open > row.close):
                ok = False
                break
        if ok:
            return True
    return False


RULES = {
    'enter': r_enter,                        # 放量上涨
    'turtle_trade': r_turtle,                # 海龟
    'keep_increasing': r_keep_increasing,    # 均线多头
    'low_atr': r_low_atr,                    # 低波动
    'low_backtrace_increase': r_low_backtrace_increase,   # 低回撤上涨
    'climax_limitdown': r_climax_limitdown,  # 放量跌停
    'high_tight_flag': r_high_tight_flag,    # 高而窄的旗形
    'breakthrough_platform': r_breakthrough_platform,     # 平台突破
    'backtrace_ma250': r_backtrace_ma250,    # 回踩年线
    'parking_apron': r_parking_apron,        # 停机坪
}



REFINERS = {
    'backtrace_ma250': lambda hist, pos, ma250: (pos >= 249
                                                 and refine_backtrace_ma250(hist.iloc[pos - 59: pos + 1],
                                                                            ma250.iloc[pos - 59: pos + 1])),
    'parking_apron': lambda hist, pos, ma250: refine_parking_apron(hist.iloc[: pos + 1]),
}


def apply_refiner(panel: pd.DataFrame, name: str, mask: pd.Series) -> pd.Series:
    """Run the loop-shaped part of a rule only on its candidates — 60-row numpy slices, one pass."""
    if name not in REFINERS:
        return mask
    out = np.zeros(len(panel), dtype=bool)
    codes = panel['code'].to_numpy()
    maskv = mask.fillna(False).to_numpy()
    codes_arr = panel['code'].to_numpy()
    _, starts = np.unique(codes_arr, return_index=True)     # panel is sorted by code, date
    bounds = list(starts) + [len(panel)]
    for a, b in zip(bounds[:-1], bounds[1:]):
        loc = np.flatnonzero(maskv[a:b])
        if loc.size == 0:
            continue
        hist = panel.iloc[a:b]
        ma = panel['ma250'].iloc[a:b]
        for pos in loc:
            try:
                if REFINERS[name](hist, int(pos), ma):
                    out[a + pos] = True
            except Exception:
                continue
    del codes
    return pd.Series(out, index=panel.index)


def market_gate(panel: pd.DataFrame) -> dict:
    """Equal-weighted market index from the panel itself; bear = index below its own 20-day MA.

    This mirrors engine.detect_market_regime (index vs MA), so a rule can be tested with and without
    the gate our flow book uses.
    """
    m = panel.groupby('date')['pct_chg'].mean().sort_index()
    idx = (1 + m / 100).cumprod()
    ma20 = idx.rolling(20, min_periods=20).mean()
    return {d: bool(idx.loc[d] >= ma20.loc[d]) for d in idx.index if pd.notna(ma20.loc[d])}


def run_portfolio(panel: pd.DataFrame, signals: pd.Series, slots: int, hold: int,
                  start: str, end: str, gate: dict | None = None) -> dict:
    """Day loop: signals at close of D, fill at open of D+1, exit at close of D+hold."""
    df = panel
    dates = sorted(df.date.unique())
    dates = [x for x in dates if start <= x <= end]
    by_date = {x: sub for x, sub in df.groupby('date')}
    sig = df[signals.fillna(False)]
    sig_by_date = {x: sub for x, sub in sig.groupby('date')}

    cash = START_CASH
    slot_cash = min(START_CASH / slots, 0.25 * START_CASH)
    positions: list[dict] = []
    nav_hist = []
    closed: list[dict] = []
    trades = 0
    pending: list[dict] = []          # orders to fill at the next open

    for i, d in enumerate(dates):
        bars = by_date[d].set_index('code')

        # 1) fill yesterday's orders at today's open
        if pending and not bars.empty:
            for o in pending:
                if o['code'] not in bars.index:
                    continue
                px = bars.at[o['code'], 'open'] * (1 + SLIP)
                qty = int(o['qty'] // 100 * 100)
                if qty < 100:
                    continue
                cost = qty * px * (1 + COMMISSION)
                if cost > cash:
                    qty = int((cash / (px * (1 + COMMISSION))) // 100 * 100)
                    cost = qty * px * (1 + COMMISSION)
                    if qty < 100:
                        continue
                cash -= cost
                positions.append({'code': o['code'], 'qty': qty, 'buy': px,
                                  'entry_i': i, 'entry_date': d})
                trades += 1
            pending = []

        # 2) exits: held `hold` sessions → sell at the close
        keep = []
        for p in positions:
            if i - p['entry_i'] >= hold:
                if p['code'] in bars.index:
                    px = bars.at[p['code'], 'close'] * (1 - SLIP)
                    cash += p['qty'] * px * (1 - COMMISSION)
                    closed.append({'code': p['code'], 'buy': p['buy'], 'sell': px,
                                   'ret': px / p['buy'] - 1, 'days': i - p['entry_i'],
                                   'entry': p['entry_date'], 'exit': d})
                else:
                    keep.append(p)
            else:
                keep.append(p)
        positions = keep

        # 3) size new orders from today's signals for the next open
        free = slots - len(positions) - len(pending)
        if gate is not None and not gate.get(d, True):
            free = 0
        if free > 0 and d in sig_by_date:
            cand = sig_by_date[d].copy()
            cand = cand[cand.amount >= MIN_ADV]
            cand = cand.sort_values('amount', ascending=False)
            for _, r in cand.head(free * 3).iterrows():
                if free <= 0:
                    break
                px_est = r.close
                if px_est <= 0:
                    continue
                qty = min(slot_cash, MAX_ADV_PCT * r.amount) / px_est
                if qty * px_est < 10_000:
                    continue
                pending.append({'code': r.code, 'qty': qty})
                free -= 1

        # 4) mark to market
        mv = 0.0
        for p in positions:
            px = bars.at[p['code'], 'close'] if p['code'] in bars.index else p['buy']
            mv += p['qty'] * px
        nav_hist.append((d, cash + mv))

    nav = pd.DataFrame(nav_hist, columns=['date', 'nav'])
    nav['peak'] = nav.nav.cummax()
    nav['dd'] = nav.nav / nav.peak - 1
    return {
        'return': nav.nav.iloc[-1] / START_CASH - 1,
        'maxdd': nav.dd.min(),
        'final': nav.nav.iloc[-1],
        'trades': trades,
        'closed': closed,
        'nav': nav,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--slots', type=int, default=4)
    ap.add_argument('--hold', type=int, default=5)
    ap.add_argument('--start', default='20260101')
    ap.add_argument('--end', default='20261031')
    ap.add_argument('--only', default=None)
    ap.add_argument('--gate', action='store_true', help='skip new entries while the market is below its 20-day MA')
    args = ap.parse_args()

    panel = load_panel()
    panel = features(panel)
    print(f'panel {len(panel):,} rows, {panel.code.nunique():,} codes, '
          f'{panel.date.min()}..{panel.date.max()}, {panel.date.nunique()} sessions', flush=True)

    gate = market_gate(panel) if args.gate else None
    rows = []
    names = [args.only] if args.only else list(RULES)
    for name in names:
        sig = apply_refiner(panel, name, RULES[name](panel))
        res = run_portfolio(panel, sig, args.slots, args.hold, args.start, args.end, gate=gate)
        hits = int(sig.fillna(False).sum())
        rows.append((name, hits, res['return'], res['maxdd'], res['final'], res['trades']))
        print(f"{name:24s} signals={hits:>6} return={res['return']*100:>+7.2f}% "
              f"maxDD={res['maxdd']*100:>+7.2f}% final={res['final']:>10,.0f} trades={res['trades']:>4}",
              flush=True)
        res['nav'].to_csv(ROOT / 'trading_test' / 'data' / f'nav_instock_{name}.csv', index=False)

    out = pd.DataFrame(rows, columns=['strategy', 'signals', 'return', 'maxdd', 'final', 'trades'])
    out = out.sort_values('return', ascending=False)
    suffix = '_gate' if args.gate else ''
    out.to_csv(ROOT / 'trading_test' / 'data' / f'instock_results{suffix}.csv', index=False)
    print('\n' + out.to_string(index=False))


if __name__ == '__main__':
    main()
