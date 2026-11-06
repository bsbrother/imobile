#!/usr/bin/env python3
"""What would a hard stop-loss have done to a finished run?

Every SELL block in report_orders_*.md carries the exit session's OHLC and the entry fill, so a
stop can be simulated trade by trade without re-running the engine: on the sell session, if the
open is already through the stop, fill at the open, else if the low touches it, fill at the stop,
else keep the realised exit. Quantity is recovered from the realised P&L.

Caveat: T+1 is respected by construction (the exit session is after the entry session), and a
stop can only ever be worse than a limit-down open — treat the numbers as an upper bound on stop
benefit, then confirm any promising setting with a real run.

Usage: .venv/bin/python trading_test/stop_study.py <result_dir>
"""
import glob
import os
import re
import sys
from collections import defaultdict

RE_STOCK = re.compile(r"^### (\d{6}\.(?:SH|SZ)) - (.+)$", re.M)
RE_ENTRY = re.compile(r"Entry Price: ¥([\d.]+)")
RE_EXIT = re.compile(r"Exit Price: ¥([\d.]+)")
RE_REASON = re.compile(r"Exit Reason: (\w+)")
RE_PNL = re.compile(r"Realized P&L: ¥?(-?[\d,]+\.\d{2})")
RE_DATE = re.compile(r"Report Date|trade_date|(\d{8})")


def num(pat, body, default=None):
    m = re.search(pat, body)
    return float(m.group(1)) if m else default


def parse(d):
    out = []
    for path in sorted(glob.glob(os.path.join(d, 'report_orders_*.md'))):
        text = open(path, encoding='utf-8').read()
        m = re.search(r"Trading Date:\*\* (\d{8})", text)
        date = m.group(1) if m else os.path.basename(path)[14:22]
        parts = RE_STOCK.split(text)
        for i in range(1, len(parts), 3):
            code, name, body = parts[i], parts[i + 1].strip(), parts[i + 2]
            if 'SELL ORDER FILLED' not in body:
                continue
            e, x, r = RE_ENTRY.search(body), RE_EXIT.search(body), RE_REASON.search(body)
            p = re.search(r"Realized P&L:\*\* ¥(-?[\d,]+\.\d\d)", body)
            if not (e and x and r and p):
                continue
            entry, exit_, pnl = float(e.group(1)), float(x.group(1)), float(p.group(1).replace(',', ''))
            if abs(exit_ - entry) < 1e-9:
                continue
            qty = round(pnl / (exit_ - entry))
            if qty <= 0:
                continue
            low = num(r"Low: ¥?([\d.]+)", body)
            open_ = num(r"Open: ¥?([\d.]+)", body)
            if low is None or open_ is None:
                continue
            out.append(dict(date=date, code=code, name=name, reason=r.group(1), entry=entry,
                            exit=exit_, qty=qty, pnl=pnl, low=low, open=open_))
    return out


def simulate(trades, stop_pct):
    total = 0.0
    by_month = defaultdict(float)
    saved = defaultdict(float)
    for t in trades:
        entry = t['entry']
        stop = entry * (1 - stop_pct / 100)
        if t['open'] <= stop:
            fill = t['open']
        elif t['low'] <= stop:
            fill = stop
        else:
            fill = t['exit']
        pnl = (fill - entry) * t['qty']
        total += pnl
        by_month[t['date'][:6]] += pnl
        if pnl > t['pnl']:
            saved[t['reason']] += pnl - t['pnl']
    return total, by_month, saved


def main():
    d = sys.argv[1]
    trades = parse(d)
    base = sum(t['pnl'] for t in trades)
    print(f"trades with OHLC: {len(trades)}   realised ¥{total_fmt(total) if False else format(sum(t['pnl'] for t in trades), ',.0f')}")
    base_month = defaultdict(float)
    for t in trades:
        base_month[t['date'][:6]] += t['pnl']
    print("\nstop%      total P&L     vs base      worst month moved")
    for s in (1.5, 2, 2.5, 3, 4, 5, 6, 8):
        total, by_month, saved = simulate(trades, s)
        delta = total - base
        worst = min(by_month.items(), key=lambda kv: kv[1])
        print(f"{s:>4.1f}%  {total:>12,.0f}  {delta:>+10,.0f}   {worst[0]} {worst[1]:,.0f} "
              f"(base {base_month[worst[0]]:,.0f})")
    print("\nper month at the best few settings vs actual:")
    months = sorted(base_month)
    print(f"{'month':7} {'actual':>11} " + " ".join(f"{f'stop {s}%':>11}" for s in (2.5, 3, 4, 5)))
    for m in months:
        vals = []
        for s in (2.5, 3, 4, 5):
            _, bm, _ = simulate(trades, s)
            vals.append(bm[m])
        print(f"{m:7} {base_month[m]:>11,.0f} " + " ".join(f"{v:>11,.0f}" for v in vals))
    print("\nwhere the stop helps, by exit reason (at 4%):")
    _, _, saved = simulate(trades, 4)
    for r, v in sorted(saved.items(), key=lambda kv: -kv[1]):
        print(f"  {r:<28} +{v:,.0f}")


if __name__ == '__main__':
    main()
