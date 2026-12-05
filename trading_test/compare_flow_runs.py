#!/usr/bin/env python3
"""Compare flow backtest result dirs: return, drawdown, exposure, holdings, block count.

    .venv/bin/python trading_test/compare_flow_runs.py [dir ...]

Defaults to every backtest/results/*flow_review* directory. Exposure comes from each report's
"Total Invested" against that session's closing equity, so it is the real capital-at-work
number, not a configuration guess.
"""
from __future__ import annotations

import glob
import os
import re
import sys

RE_NAV = re.compile(r"True Total Portfolio Value:\*\*[^\d¥]*¥?([\d,]+\.\d\d)")
RE_INV = re.compile(r"Total Invested:\*\*\s*¥?([\d,]+\.\d\d)")
RE_REG = re.compile(r"Market Pattern:\*\*\s*(\w+)")
RE_BUY = re.compile(r"-\s*Cost:\s*¥([\d,]+\.\d\d)")
START = 600000.0


def load(run_dir: str):
    rows = []
    for path in sorted(glob.glob(os.path.join(run_dir, 'report_orders_*.md'))):
        text = open(path, encoding='utf-8').read()
        nav = RE_NAV.search(text)
        if not nav:
            continue
        inv = RE_INV.search(text)
        rows.append(dict(
            date=os.path.basename(path)[14:22],
            nav=float(nav.group(1).replace(',', '')),
            invested=float(inv.group(1).replace(',', '')) if inv else None,
            regime=(RE_REG.search(text).group(1) if RE_REG.search(text) else '?'),
            blocks=len(re.findall(r'^### ', text, re.M)),
            buys=[float(x.replace(',', '')) for x in RE_BUY.findall(text)],
        ))
    return rows


def summarise(name: str, rows) -> dict:
    peak, dd, trough = START, 0.0, None
    for r in rows:
        peak = max(peak, r['nav'])
        if r['nav'] / peak - 1 < dd:
            dd, trough = r['nav'] / peak - 1, r['date']
    exp = [r['invested'] / r['nav'] * 100 for r in rows if r['invested'] is not None]
    buys = [b for r in rows for b in r['buys']]
    return dict(name=name, n=len(rows), ret=(rows[-1]['nav'] / START - 1) * 100,
                final=rows[-1]['nav'], dd=dd * 100, trough=trough,
                exp=sum(exp) / len(exp) if exp else float('nan'),
                exp_max=max(exp) if exp else float('nan'),
                blocks=sum(r['blocks'] for r in rows) / len(rows),
                nbuys=len(buys),
                buy_med=sorted(buys)[len(buys) // 2] if buys else float('nan'))


def main() -> int:
    dirs = sys.argv[1:] or sorted(d for d in glob.glob('backtest/results/*flow_review*') if os.path.isdir(d))
    rows = []
    for d in dirs:
        data = load(d)
        if data:
            rows.append(summarise(os.path.basename(d), data))
    rows.sort(key=lambda r: r['ret'])
    print(f"{'run':<58} {'n':>4} {'return':>8} {'maxDD':>8} {'final ¥':>11} {'expo':>6} {'max':>6} {'blk':>5} {'buys':>5} {'medBuy ¥':>9}")
    for r in rows:
        print(f"{r['name']:<58} {r['n']:4d} {r['ret']:+7.2f}% {r['dd']:7.2f}% {r['final']:>11,.0f} "
              f"{r['exp']:5.1f}% {r['exp_max']:5.1f}% {r['blocks']:5.1f} {r['nbuys']:5d} {r['buy_med']:>9,.0f}")
    # per-month table for the winner
    if rows:
        best = rows[-1]
        data = load(next(d for d in dirs if os.path.basename(d) == best['name']))
        prev, month = START, {}
        for r in data:
            month.setdefault(r['date'][:6], [prev, r['nav'], []])
            month[r['date'][:6]][1] = r['nav']
            if r['invested'] is not None:
                month[r['date'][:6]][2].append(r['invested'] / r['nav'] * 100)
            prev = r['nav']
        print(f"\n{best['name']} by month:")
        print('  month     return   exposure')
        for k, (s, e, x) in month.items():
            print(f"  {k} {(e / s - 1) * 100:+7.2f}%   {sum(x) / len(x) if x else 0:5.1f}%")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
