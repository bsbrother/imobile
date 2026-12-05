#!/usr/bin/env python3
"""Per-month, per-exit-reason P&L decomposition of a backtest result directory.

Reads report_orders_*.md (the only source of truth for fills) and tabulates every
SELL block: month x exit reason -> count, sum P&L, win rate, mean P&L%.
Also lists the worst individual trades per month.

Usage: .venv/bin/python trading_test/exit_reason_breakdown.py <result_dir> [top_n]
"""
import glob
import os
import re
import sys
from collections import defaultdict

RE_STOCK = re.compile(r"^### (\d{6}\.(?:SH|SZ)) - (.+)$", re.M)
RE_SELL = re.compile(r"SELL ORDER FILLED")
RE_ENTRY = re.compile(r"Entry Price: ¥([\d.]+)")
RE_EXIT = re.compile(r"Exit Price: ¥([\d.]+)")
RE_REASON = re.compile(r"Exit Reason: (\w+)")
RE_PNL = re.compile(r"Realized P&L:\*\* ¥(-?[\d,]+\.\d\d) \((-?\d+\.\d+)%\)")
RE_DATE = re.compile(r"Trading Date:\*\* (\d{8})")


def parse(report_path):
    text = open(report_path, encoding="utf-8").read()
    m = RE_DATE.search(text)
    date = m.group(1) if m else os.path.basename(report_path)[14:22]
    out = []
    # split into stock blocks
    parts = RE_STOCK.split(text)
    # parts: [pre, code, name, body, code, name, body, ...]
    for i in range(1, len(parts), 3):
        code, name, body = parts[i], parts[i + 1].strip(), parts[i + 2]
        if not RE_SELL.search(body):
            continue
        e, x, r, p = RE_ENTRY.search(body), RE_EXIT.search(body), RE_REASON.search(body), RE_PNL.search(body)
        if not (e and x and r and p):
            continue
        out.append(dict(date=date, code=code, name=name, entry=float(e.group(1)),
                        exit=float(x.group(1)), reason=r.group(1),
                        pnl=float(p.group(1).replace(",", "")), pct=float(p.group(2))))
    return out


def main():
    d = sys.argv[1]
    top_n = int(sys.argv[2]) if len(sys.argv) > 2 else 8
    trades = []
    for f in sorted(glob.glob(os.path.join(d, "report_orders_*.md"))):
        trades.extend(parse(f))

    by_month = defaultdict(lambda: defaultdict(lambda: [0, 0.0, 0.0, 0]))  # count, pnl, pctsum, wins
    month_tot = defaultdict(lambda: [0, 0.0])
    for t in trades:
        m = t["date"][:6]
        cell = by_month[m][t["reason"]]
        cell[0] += 1
        cell[1] += t["pnl"]
        cell[2] += t["pct"]
        cell[3] += 1 if t["pnl"] > 0 else 0
        month_tot[m][0] += 1
        month_tot[m][1] += t["pnl"]

    print(f"trades realised: {len(trades)}   total realised ¥{sum(t['pnl'] for t in trades):,.2f}\n")
    months = sorted(by_month)
    print(f"{'month':7} {'n':>4} {'P&L':>12} {'win%':>6}   exit reasons: count / P&L / mean%")
    for m in months:
        n, p = month_tot[m]
        wins = sum(c[3] for c in by_month[m].values())
        print(f"{m:7} {n:4d} {p:>12,.0f} {100*wins/n:5.0f}%")
        for reason, (c, tot, pct, w) in sorted(by_month[m].items(), key=lambda kv: kv[1][1]):
            print(f"        {reason:<26} {c:4d}  {tot:>11,.0f}  {pct/c:+6.1f}%  win {100*w/c:3.0f}%")
        print()

    print(f"=== worst {top_n} trades per losing month ===")
    for m in months:
        if month_tot[m][1] >= 0:
            continue
        mt = sorted([t for t in trades if t["date"][:6] == m], key=lambda t: t["pnl"])[:top_n]
        print(f"\n{m}:")
        for t in mt:
            print(f"  {t['date']} {t['code']} {t['name'][:6]:<7} {t['reason']:<24} "
                  f"{t['entry']:>8.2f}->{t['exit']:>8.2f}  ¥{t['pnl']:>9,.0f}  {t['pct']:+.1f}%")


if __name__ == "__main__":
    main()
