#!/usr/bin/env python3
"""Monthly effect of a tape rule on a finished run: what each rule would have blocked.

Usage: .venv/bin/python trading_test/tape_rule_months.py <result_dir> [code]
"""
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from trading_test.tape_study import asof, features, load_index, parse_trades  # noqa: E402


def main():
    d = sys.argv[1]
    code = sys.argv[2] if len(sys.argv) > 2 else '000300.SH'
    trades = parse_trades(d)
    feat = features(load_index(code))
    rows = []
    for t in trades:
        f = asof(feat, t['date'])
        if f is None:
            continue
        r = dict(t)
        for col in ('ret5', 'ret10', 'px_ma20', 'dd20'):
            v = f.get(col)
            r[col] = None if v is None or pd.isna(v) else float(v)
        rows.append(r)

    print(f"#### {code}: 'skip when index 5d return < 0'")
    print(f"{'month':7} {'trades':>6} {'blocked':>7} {'blocked P&L':>12} {'kept P&L':>11} {'kept n':>6}")
    for m in sorted({r['date'][:6] for r in rows}):
        mr = [r for r in rows if r['date'][:6] == m]
        bl = [r for r in mr if r['ret10'] is not None and r['ret5'] < 0]
        kp = [r for r in mr if not (r['ret5'] is not None and r['ret5'] < 0)]
        print(f"{m:7} {len(mr):6d} {len(bl):7d} {sum(r['pnl'] for r in bl):>12,.0f} "
              f"{sum(r['pnl'] for r in kp):>11,.0f} {len(kp):6d}")

    print("\n--- alternative: skip when index 10d return < 0 ---")
    print(f"{'month':7} {'trades':>6} {'blocked':>7} {'blocked P&L':>12} {'kept P&L':>11}")
    for m in sorted({r['date'][:6] for r in rows}):
        mr = [r for r in rows if r['date'][:6] == m]
        bl = [r for r in mr if r['ret10'] is not None and r['ret10'] < 0]
        kp = [r for r in mr if not (r['ret10'] is not None and r['ret10'] < 0)]
        print(f"{m:7} {len(mr):6d} {len(bl):7d} {sum(r['pnl'] for r in bl):>12,.0f} "
              f"{sum(r['pnl'] for r in kp):>11,.0f}")

    tot = sum(r['pnl'] for r in rows)
    for col, thr, label in (('ret5', 0, 'ret5<0'), ('ret5', -2, 'ret5<-2'),
                            ('ret10', 0, 'ret10<0'), ('px_ma20', 0, '<MA20')):
        bl = [r for r in rows if r[col] is not None and r[col] < thr]
        kp = [r for r in rows if not (r[col] is not None and r[col] < thr)]
        print(f"{label:<10} blocks {len(bl):4d}  removed {sum(r['pnl'] for r in bl):>10,.0f}"
              f"  keeps {sum(r['pnl'] for r in kp):>10,.0f}  "
              f"(base {tot:,.0f}, delta {sum(r['pnl'] for r in kp) - tot:+,.0f})")


if __name__ == '__main__':
    main()
