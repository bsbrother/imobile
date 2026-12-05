#!/usr/bin/env python3
"""Month-by-month NAV return for one or more result directories, side by side.

    .venv/bin/python trading_test/monthly_nav.py <dir> [dir ...]

NAV comes from each report's "True Total Portfolio Value" (equity incl. unrealised), month
return is last session of the month vs last session of the previous month, first month vs the
¥600,000 start. Also prints max drawdown on the daily series and mean capital deployed.
"""
from __future__ import annotations

import glob
import os
import re
import sys

RE_NAV = re.compile(r"True Total Portfolio Value:\*\*[^\d¥]*¥?([\d,]+\.\d\d)")
RE_INV = re.compile(r"Total Invested:\*\*[^\d¥]*¥?([\d,]+\.\d\d)")
START = 600000.0


def series(d):
    out = []
    for path in sorted(glob.glob(os.path.join(d, 'report_orders_*.md'))):
        text = open(path, encoding='utf-8').read()
        m = RE_NAV.search(text)
        if not m:
            continue
        inv = RE_INV.search(text)
        out.append((os.path.basename(path)[14:22], float(m.group(1).replace(',', '')),
                    float(inv.group(1).replace(',', '')) if inv else None))
    return out


def monthly(rows):
    last = {}
    for date, nav, _ in rows:
        last[date[:6]] = nav
    months = sorted(last)
    prev = START
    out = []
    for m in months:
        out.append((m, last[m], (last[m] / prev - 1) * 100))
        prev = last[m]
    return out


def stats(rows):
    peak, dd = START, 0.0
    for _, nav, _ in rows:
        peak = max(peak, nav)
        dd = min(dd, nav / peak - 1)
    expo = [inv / nav * 100 for _, nav, inv in rows if inv is not None]
    return (rows[-1][1], (rows[-1][1] / START - 1) * 100, dd * 100,
            sum(expo) / len(expo) if expo else 0.0, len(rows))


def main():
    dirs = sys.argv[1:]
    if not dirs:
        print(__doc__)
        return
    data = {}
    for d in dirs:
        rows = series(d)
        if not rows:
            print(f"{d}: no reports")
            continue
        data[os.path.basename(d.rstrip('/'))] = (rows, monthly(rows), stats(rows))

    print(f"{'run':<52} {'final ¥':>12} {'return':>9} {'maxDD':>8} {'expo':>6} {'sess':>5}")
    for name, (_, _, (nav, ret, dd, expo, n)) in data.items():
        print(f"{name:<52} {nav:>12,.0f} {ret:>8.2f}% {dd:>7.2f}% {expo:>5.1f}% {n:>5d}")

    months = sorted({m for _, mm, _ in data.values() for m, _, _ in mm})
    print(f"\n{'month':7} " + " ".join(f"{n[:22]:>23}" for n in data))
    for m in months:
        line = f"{m:7} "
        for name, (_, mm, _) in data.items():
            got = {mm_[0]: mm_[2] for mm_ in mm}
            line += f"{(f'{got[m]:+.2f}%' if m in got else '—'):>23} "
        print(line)


if __name__ == '__main__':
    main()
