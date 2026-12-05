#!/usr/bin/env python3
"""Backfill the SQLite daily cache with full-market bars for missing sessions.

Why this exists
---------------
The per-symbol cache (`shared/db/db_cache.db:daily_data`) is written lazily:
only symbols the strategy actually asks for get a row. There is no scheduled
full-market refresh, so breadth decays the further a date is from the last
bulk import (on 2026-12-02 only 8 symbols were cached, 4 on 12-03, none on
12-04), and any market-wide scan over that table sees a truncated universe
even though Tushare has ~5,500 bars for the day.

This script fetches `daily` / `daily_basic` per trade date (one bulk call per
date, not one per symbol), and writes the rows in the same compressed
one-row-per-(type, symbol, date) format the provider's SQLiteDataCache uses.
Existing rows are upserted so a re-run is idempotent.

Usage
-----
    .venv/bin/python scripts/backfill_market_cache.py --start 20260730 --end 20261204
    .venv/bin/python scripts/backfill_market_cache.py --start 20261201 --end 20261204 --types ohlcv
    .venv/bin/python scripts/backfill_market_cache.py --start 20260730 --end 20261204 --dry-run
"""
from __future__ import annotations

import argparse
import os
import pickle
import sqlite3
import sys
import time
from pathlib import Path

IMOB = Path(__file__).resolve().parents[1]
os.chdir(IMOB)                      # .env paths are relative to the project root
sys.path.insert(0, str(IMOB))

from backtest.data.sqlite_cache import _compress_blob  # noqa: E402
from backtest.utils.trading_calendar import get_trading_days_between  # noqa: E402

OHLCV_FIELDS = ["ts_code", "trade_date", "open", "high", "low", "close",
                "pre_close", "change", "pct_chg", "vol", "amount"]
FUND_FIELDS = ["ts_code", "trade_date", "close", "turnover_rate",
               "turnover_rate_f", "volume_ratio", "pe", "pe_ttm", "pb", "ps",
               "ps_ttm", "dv_ratio", "dv_ttm", "total_share", "float_share",
               "free_share", "total_mv", "circ_mv", "limit_status"]
INDEXES = ["000300.SH", "000852.SH", "399006.SZ", "000001.SH", "000905.SH"]


def db_path() -> str:
    from backtest import DB_CACHE_FILE
    return DB_CACHE_FILE


def coverage(conn: sqlite3.Connection, data_type: str, trade_date: str) -> int:
    return conn.execute(
        "SELECT COUNT(DISTINCT symbol) FROM daily_data "
        "WHERE data_type = ? AND trade_date = ?",
        (data_type, trade_date),
    ).fetchone()[0]


def _fetch(fn, **kwargs):
    """One retry on a transient empty/error response."""
    for attempt in range(3):
        try:
            df = fn(**kwargs)
            if df is not None and not df.empty:
                return df
        except Exception as exc:  # noqa: BLE001
            print(f"    retry {attempt + 1}: {exc!r}", flush=True)
        time.sleep(2 + 2 * attempt)
    return None


def upsert(conn: sqlite3.Connection, data_type: str, df, rate_limit: float) -> int:
    """Insert one row per (data_type, symbol, trade_date); update on conflict."""
    import pandas as pd

    now = time.time()
    rows = []
    for _, row in df.iterrows():
        sym = str(row["ts_code"])
        trade_date = str(row["trade_date"])
        blob = _compress_blob(pickle.dumps(pd.DataFrame([row])))
        rows.append((data_type, sym, trade_date, blob, now, now))
        time.sleep(rate_limit)
    conn.executemany(
        "INSERT INTO daily_data (data_type, symbol, trade_date, data, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(data_type, symbol, trade_date) DO UPDATE SET "
        "data = excluded.data, updated_at = excluded.updated_at",
        rows,
    )
    conn.commit()
    return len(rows)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--types", default="ohlcv,fundamental,index",
                    help="comma-separated: ohlcv,fundamental,index")
    ap.add_argument("--min-symbols", type=int, default=3000,
                    help="a date below this breadth is treated as missing")
    ap.add_argument("--rate-limit", type=float, default=0.0,
                    help="seconds to sleep per cached row (0 = fast bulk write)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    types = [t.strip() for t in args.types.split(",") if t.strip()]
    dates = get_trading_days_between(args.start, args.end)
    path = db_path()
    print(f"DB: {path}")
    print(f"Trading days {args.start}..{args.end}: {len(dates)}")

    from backtest import data_provider as dp
    pro = getattr(dp, "pro")  # module-level singleton is TushareDataProvider

    total_written = 0
    with sqlite3.connect(path) as conn:
        for d in dates:
            parts = []
            if "ohlcv" in types:
                have = coverage(conn, "ohlcv_data", d)
                if have >= args.min_symbols:
                    parts.append(f"ohlcv={have} skip")
                else:
                    df = _fetch(pro.daily, trade_date=d, fields=OHLCV_FIELDS)
                    n = 0 if df is None else len(df)
                    if args.dry_run:
                        parts.append(f"ohlcv={have}->{n} (dry)")
                    else:
                        nw = 0 if df is None else upsert(conn, "ohlcv_data", df,
                                                         args.rate_limit)
                        total_written += nw
                        parts.append(f"ohlcv={have}->{nw}")
                    time.sleep(0.15)
            if "fundamental" in types:
                have = coverage(conn, "fundamental_data", d)
                if have >= args.min_symbols:
                    parts.append(f"fund={have} skip")
                else:
                    df = _fetch(pro.daily_basic, trade_date=d,
                                fields=FUND_FIELDS)
                    n = 0 if df is None else len(df)
                    if args.dry_run:
                        parts.append(f"fund={have}->{n} (dry)")
                    else:
                        nw = 0 if df is None else upsert(conn, "fundamental_data",
                                                         df, args.rate_limit)
                        total_written += nw
                        parts.append(f"fund={have}->{nw}")
                    time.sleep(0.15)
            if "index" in types:
                wrote = 0
                for code in INDEXES:
                    have = conn.execute(
                        "SELECT 1 FROM daily_data WHERE data_type='index_data' "
                        "AND symbol=? AND trade_date=?", (code, d)).fetchone()
                    if have:
                        continue
                    df = _fetch(pro.index_daily, ts_code=code,
                                start_date=d, end_date=d)
                    if df is None or df.empty:
                        continue
                    if not args.dry_run:
                        wrote += upsert(conn, "index_data", df, args.rate_limit)
                    else:
                        wrote += len(df)
                total_written += wrote
                parts.append(f"index+={wrote}")
            print(f"  {d}: " + "  ".join(parts) if parts else f"  {d}: nothing", flush=True)

    print(f"Done. rows written: {total_written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
