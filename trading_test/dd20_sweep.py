#!/usr/bin/env python3
"""Threshold sweep for the failed-momentum gate: realised P&L by dd20 cut, per month.

Usage: .venv/bin/python trading_test/dd20_sweep.py <result_dir>
"""
import os
import sys

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from trading_test.extension_study import bars, feats  # noqa: E402
from trading_test.tape_study import parse_trades  # noqa: E402


def main():
    d = sys.argv[1]
    trades = parse_trades(d)
    cache, rows = {}, []
    for t in trades:
        if t['code'] not in cache:
            b = bars(t['code'])
            cache[t['code']] = feats(b) if b is not None and len(b) > 60 else None
        f = cache[t['code']]
        if f is None:
            continue
        prev = f[f['trade_date'] < t['date']]
        if prev.empty:
            continue
        dd = prev.iloc[-1].get('dd20')
        r = dict(t)
        r['dd20'] = None if dd is None or pd.isna(dd) else float(dd)
        rows.append(r)

    months = sorted({r['date'][:6] for r in rows})
    print(f"{'cut':>5} {'kept':>5} {'kept P&L':>11} {'mean%':>7} {'win%':>5}   worst month")
    for cut in (2, 3, 4, 5, 6, 7, 8, 10):
        keep = [r for r in rows if r['dd20'] is None or r['dd20'] >= -cut]
        pnl = sum(r['pnl'] for r in keep)
        bm = {m: sum(r['pnl'] for r in keep if r['date'][:6] == m) for m in months}
        worst = min(bm.items(), key=lambda kv: kv[1])
        mean = sum(r['pct'] for r in keep) / len(keep)
        win = 100 * sum(1 for r in keep if r['pnl'] > 0) / len(keep)
        print(f"{-cut:>5} {len(keep):5d} {pnl:>11,.0f} {mean:+7.2f} {win:5.0f}%   "
              f"{worst[0]} {worst[1]:,.0f}")

    print("\nper-month P&L at cuts 3/4/5/6 (base vs gated):")
    base = {m: sum(r['pnl'] for r in rows if r['date'][:6] == m) for m in months}
    print(f"{'month':7} {'base':>10} " + " ".join(f"{f'-{c}%':>10}" for c in (3, 4, 5, 6)))
    for m in months:
        line = f"{m:7} {base[m]:>10,.0f} "
        for c in (3, 4, 5, 6):
            keep = [r for r in rows if r['date'][:6] == m
                    and (r['dd20'] is None or r['dd20'] >= -c)]
            line += f"{sum(r['pnl'] for r in keep):>10,.0f} "
        print(line)


if __name__ == '__main__':
    main()
