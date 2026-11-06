#!/usr/bin/env python3
"""Monthly effect of stock-level extension rules on a finished run.

Usage: .venv/bin/python trading_test/extension_months.py <result_dir>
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
    cache = {}
    rows = []
    for t in trades:
        f = cache.get(t['code'])
        if t['code'] not in cache:
            b = bars(t['code'])
            f = feats(b) if b is not None and len(b) > 60 else None
            cache[t['code']] = f
        if f is None:
            continue
        prev = f[f['trade_date'] < t['date']]
        if prev.empty:
            continue
        r0 = prev.iloc[-1]
        r = dict(t)
        for col in ('dd20', 'px_ma20', 'ret20'):
            v = r0.get(col)
            r[col] = None if v is None or pd.isna(v) else float(v)
        rows.append(r)

    rules = [
        ('near 20d high (dd20 > -5)', lambda r: r['dd20'] is not None and r['dd20'] > -5),
        ('above MA20', lambda r: r['px_ma20'] is not None and r['px_ma20'] > 0),
        ('both', lambda r: r['dd20'] is not None and r['dd20'] > -5
         and r['px_ma20'] is not None and r['px_ma20'] > 0),
    ]
    months = sorted({r['date'][:6] for r in rows})
    base = {m: sum(r['pnl'] for r in rows if r['date'][:6] == m) for m in months}
    print(f"{'month':7} {'trades':>6} {'base P&L':>10}", end="")
    for name, _ in rules:
        print(f" {name:>26}", end="")
    print()
    for m in months:
        mr = [r for r in rows if r['date'][:6] == m]
        print(f"{m:7} {len(mr):6d} {base[m]:>10,.0f}", end="")
        for _, cond in rules:
            keep = [r for r in mr if cond(r)]
            print(f" {sum(r['pnl'] for r in keep):>10,.0f} (n={len(keep):2d})     ", end="")
        print()
    print()
    for name, cond in rules:
        keep = [r for r in rows if cond(r)]
        drop = [r for r in rows if not cond(r)]
        print(f"{name:<28} keeps {len(keep):3d}/{len(rows)}  P&L {sum(r['pnl'] for r in keep):>10,.0f}"
              f"  drops {len(drop):3d} worth {sum(r['pnl'] for r in drop):>10,.0f}"
              f"  kept mean {sum(r['pct'] for r in keep)/len(keep):+.2f}%")


if __name__ == '__main__':
    main()
