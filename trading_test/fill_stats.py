#!/usr/bin/env python3
"""Fill statistics for a backtest result directory.

Counts, per run: sessions, buy fills, rejected buy attempts (by reason), and empty-fill days.
Reason text comes straight from the engine's own rejection messages, so the same script works for
the no-limit and the realistic-execution arms.

Usage: fill_stats.py <result-dir> [more dirs...]
"""
import re
import sys
from collections import Counter
from pathlib import Path

BUY_FILLED = "BUY ORDER FILLED"
SELL_FILLED = "SELL ORDER FILLED"
REJECT = sys.modules[__name__]

import re as _re

REJECT_RE = _re.compile(r"\*\*Reason:\*\*\s*(.+)")
STATUS_RE = _re.compile(r"\*\*Status:\*\*\s*(\w+)")


def stats(path: str) -> dict:
    d = __import__('pathlib').Path(path)
    files = sorted(d.glob("report_orders_*.md"))
    buys = fills = sells = 0
    reasons = {}
    empty_days = 0
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace")
        f_buy = text.count("BUY ORDER FILLED")
        f_sell = text.count("SELL ORDER FILLED")
        # rejection lines the engine writes for unfilled attempts
        rejs = [m.group(1).strip() for m in _re.finditer(r"\*\*Execution:\*\*\s*❌\s*(.+)", text)]
        fills += f_buy
        sells += f_sell
        buys += f_buy + len(rejs)
        if f_buy == 0:
            empty_days += 1
        for r in rejs:
            key = _re.sub(r"[\d.]+", "N", r)[:60]
            reasons[key] = reasons.get(key, 0) + 1
    return {"sessions": len(files), "buys": buys, "fills": fills, "sells": sells,
            "reasons": reasons, "empty": empty_days}


def main(paths):
    for p in paths:
        s = stats(p)
        rate = 100.0 * s["fills"] / s["buys"] if s["buys"] else 0.0
        print(Path(p).name)
        print(f"  sessions {s['sessions']:3d}  buy attempts {s['buys']:4d}  fills {s['fills']:4d} "
              f"({rate:4.1f}%)  sells {s['sells']:4d}  zero-fill days {s['empty']:3d}")
        for reason, n in sorted(s["reasons"].items(), key=lambda kv: -kv[1])[:6]:
            print(f"    {n:4d}  {reason}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    main(sys.argv[1:])
