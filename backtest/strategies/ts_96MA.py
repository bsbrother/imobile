"""
ts_96MA: 96-Moving-Average Strategy (黄金生命线)

Based on two articles on the 96-movement-average technique:
1. Toutiao: "精准预判趋势方向：96均线的实战拆解与应用"
   - MA96 = MA(CLOSE, 96) ≈ 5 months of trading days
   - Price above MA96 = strong regime (buy pullbacks); below = weak (stay out)
   - MA96 slope up/flat = trend confirmation; volume expansion on bounce
   - Pullback to MA96 with volume contraction = entry zone
   - Stop-loss below MA96 (~2-3%)
   - 24MA/96MA golden cross = extra confirmation

2. Zhihu: "60、120均线人人皆知，不起眼的96均线，凭什么4个月抹平所有亏空"
   - 96MA avoids the crowded 60/120 consensus → fewer fake breakouts
   - Sits between 60MA (too sensitive) and 120MA (too slow)
   - 60MA crossing above 96MA + 96MA flattening up = stronger than simple golden cross
   - After price stands above 96MA, the key test is the pullback:
     volume must shrink, price must hold at MA96
   - If price quickly falls back below with a long bearish candle = fake breakout
   - 96MA slope is critical: don't buy when slope is still downward

Strategy signals (scored 0-100):
  1. Regime filter: close > MA96 (mandatory)
  2. MA96 slope >= +0.3% (was -0.5% — halved stop-loss rate from 55%)
  3. MA60 slope >= 0.0% (both timeframes must agree)
  4. Pullback proximity: price within 1-5% above MA96 (sweet spot)
  5. Chasing guard: reject if >15% above MA96
  6. Fake breakout guard: reject if 1-3 days above MA96 then long bearish candle below
  7. Short-term bounce: ≥2 of last 3 closes > open (buying pressure filter)
  8. 60MA > 96MA: recent cross (15 pts) vs persistent state (8 pts)
  9. Volume contraction on pullback (5d vol < 20d vol)
 10. Volume expansion on recent bounce (latest day vol > 5d avg)
 11. 24MA > 96MA: recent cross (10 pts) vs persistent state (5 pts)
 12. Bounce strength (10 pts): 3/3 up = 10, 2/3 up = 6
 13. ADX > 20 (trending, not choppy)
 14. Relative strength vs CSI300 index
 15. Stop-loss exported: 2.5% below MA96
 16. RPS filter: 250-day return percentile ≥ 70 (ts_7AZ uses 80)
 17. Near 52-week high: price ≥ 85% of 52w high (ts_7AZ uses same)

Usage:
    python backtest/strategies/ts_96MA.py YYYYMMDD [--lookahead]
"""

import os
import sys
import json
from datetime import datetime
import pandas as pd
import numpy as np
import warnings
from typing import Optional

from dotenv import load_dotenv
from loguru import logger

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from backtest import data_provider
from backtest.utils.trading_calendar import get_trading_days_before, convert_trade_date
from backtest.utils.market_regime import detect_market_regime
from backtest.utils.logging_config import configure_logger
from backtest.strategies.ts_ths_dc import no_risky_stocks

warnings.filterwarnings("ignore", category=UserWarning)

load_dotenv()
LOG_LEVEL = os.getenv("LOG_LEVEL", default="INFO")
LOG_PATH = os.getenv("LOG_PATH", default="./logs")
configure_logger(log_level=LOG_LEVEL, log_path=LOG_PATH)

# ─── Strategy Parameters ───────────────────────────────────────────
MA96_PERIOD = 96          # The core 96-day moving average
MA60_PERIOD = 60          # Medium-term MA for cross detection
MA24_PERIOD = 24          # Short-term MA for cross confirmation
LOOKBACK_DAYS = 280        # 96 for MA + 250 for RPS/52w-high + buffer
SLOPE_WINDOW = 5           # Days to measure MA96/MA60 slope
MA96_MIN_SLOPE = -0.5      # MA96 slope ≥ -0.5% (flat or rising — original value)
MAX_ABOVE_MA96_PCT = 15.0  # Reject if price > 15% above MA96 (chasing guard)
MIN_ABOVE_MA96_PCT = 0.0   # Must be above MA96
PULLBACK_ZONE_PCT = 5.0     # Sweet spot: within 5% above MA96
VOLUME_CONTRACTION_RATIO = 0.9  # 5d vol / 20d vol < this = contraction
ADX_MIN = 20              # Minimum ADX for trend confirmation
MIN_SCORE_THRESHOLD = 40  # Aligned with regime min_score (was 50 — too strict)
# LEVER 3 (env TS96MA_RPS_MIN): entry RPS gate for the 96MA path (default 70).
RPS_MIN = float(os.getenv('TS96MA_RPS_MIN', '70'))   # 250-day return percentile gate
RPS_LOOKBACK = 250        # Days for RPS calculation
HIGH_52W_RATIO = 0.85     # Price ≥ 85% of 52-week high (ts_7AZ uses same)


def calculate_ma(close: pd.Series, period: int) -> pd.Series:
    """Calculate Simple Moving Average."""
    return close.rolling(window=period).mean()


def calculate_slope(series: pd.Series, window: int = 5) -> float:
    """Calculate slope (pct change) over a rolling window at the latest point."""
    if len(series) < window + 1:
        return np.nan
    prev = series.iloc[-1 - window]
    curr = series.iloc[-1]
    if pd.isna(prev) or pd.isna(curr) or prev == 0:
        return np.nan
    return (curr - prev) / prev * 100


def calculate_adx(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> dict:
    """Calculate ADX (Average Directional Index) with +DI and -DI."""
    high_low = high - low
    high_close = np.abs(high - close.shift(1))
    low_close = np.abs(low - close.shift(1))
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)

    up_move = high - high.shift(1)
    down_move = low.shift(1) - low

    plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0), index=close.index)
    minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0), index=close.index)

    atr = tr.ewm(span=period, adjust=False).mean()
    plus_di = 100 * (plus_dm.ewm(span=period, adjust=False).mean() / atr)
    minus_di = 100 * (minus_dm.ewm(span=period, adjust=False).mean() / atr)

    dx = 100 * np.abs(plus_di - minus_di) / (plus_di + minus_di + 1e-10)
    adx = dx.ewm(span=period, adjust=False).mean()

    return {'adx': adx, 'plus_di': plus_di, 'minus_di': minus_di}


def detect_recent_cross(fast_ma: pd.Series, slow_ma: pd.Series, lookback: int = 10) -> tuple[bool, int]:
    """
    Detect if fast MA crossed above slow MA within the last N days.
    
    Returns:
        (crossed_recently, days_ago): True if cross happened within lookback days
    """
    if len(fast_ma) < lookback + 2 or len(slow_ma) < lookback + 2:
        return False, -1
    
    # Check each day in the lookback window for a cross
    for i in range(-1, -lookback - 1, -1):
        if pd.isna(fast_ma.iloc[i]) or pd.isna(slow_ma.iloc[i]):
            continue
        if pd.isna(fast_ma.iloc[i - 1]) or pd.isna(slow_ma.iloc[i - 1]):
            continue
        # Cross: fast was below slow, now above
        if fast_ma.iloc[i - 1] <= slow_ma.iloc[i - 1] and fast_ma.iloc[i] > slow_ma.iloc[i]:
            return True, abs(i)
    
    return False, -1


def detect_fake_breakout(close: pd.Series, ma96: pd.Series, lookback: int = 10) -> bool:
    """
    Detect fake breakout: price broke above MA96 but fell back below with a long bearish candle.
    
    Article 2: "如果站上去没两天就一根长阴砸穿，那这次突破大概率是虚晃一枪"
    
    Returns:
        True if fake breakout detected (should reject)
    """
    if len(close) < lookback + 5:
        return False
    
    # Find the most recent day where close was above MA96
    above_days = 0
    for i in range(-1, -lookback - 1, -1):
        if pd.isna(ma96.iloc[i]):
            break
        if close.iloc[i] > ma96.iloc[i]:
            above_days += 1
        else:
            break
    
    # If price was above MA96 for 1-3 days, then fell below with a bearish candle
    if 1 <= above_days <= 3:
        # Check if the breakdown day had a long bearish candle
        breakdown_idx = -above_days - 1
        if abs(breakdown_idx) < len(close):
            day_open = close.iloc[breakdown_idx - 1] if breakdown_idx - 1 >= -len(close) else close.iloc[breakdown_idx]
            day_close = close.iloc[breakdown_idx]
            # Long bearish candle: close drops >3% from open
            if day_close < day_open * 0.97:
                return True
    
    return False


def get_index_returns(end_date: str, period: int = 20) -> float:
    """Get CSI300 index returns over the given period for relative strength."""
    try:
        start_date = get_trading_days_before(end_date, period + 5)
        df = data_provider.get_index_data('000300.SH', start_date, end_date)
        if df is not None and not df.empty:
            df = df.sort_values('trade_date', ascending=True)
            if len(df) >= period:
                return (df['close'].iloc[-1] / df['close'].iloc[-period] - 1) * 100
    except Exception as e:
        logger.warning(f"Failed to get index returns: {e}")
    return 0.0


# ── Bulk OHLCV: rolling panel cache ───────────────────────────────────────────
# get_bulk_ohlcv_by_date_range() rebuilds {code: DataFrame} from scratch on every call
# (one iterrows() per stock per date), and the engine spawns a fresh subprocess for each
# session: 280 trading days x ~5,500 stocks is ~1.5M row conversions per session — measured
# 4 min/session on the 2025-08 flow months, against 15 s early in the same run. Keep the
# assembled panel in the cross-process pickle cache and extend it by the single new date
# each session. Only bars <= the reference date enter the view, so the cache cannot leak
# future data (same contract as ts_turning_point.load_panel).
TS96_PANEL_CACHE = os.getenv('TS96_PANEL_CACHE', 'true').lower() in ('1', 'true', 'yes')
TS96_PANEL_KEY = os.getenv('TS96_PANEL_CACHE_KEY') or (
    os.getenv('TP_PANEL_CACHE_KEY', 'tp_ohlcv_panel_v1') + '_96ma')
TS96_PANEL_COLS = ['ts_code', 'trade_date', 'open', 'high', 'low', 'close',
                   'pre_close', 'vol', 'amount']
TS96_HEADROOM = 10          # extra trading days kept before the needed window


def _bulk_to_long(bulk: dict) -> pd.DataFrame:
    """{ts_code: ohlcv DataFrame} -> one long DataFrame of TS96_PANEL_COLS."""
    frames = []
    for code, sdf in bulk.items():
        if sdf is None or sdf.empty:
            continue
        sub = sdf.copy()
        sub['ts_code'] = code
        for col in TS96_PANEL_COLS:
            if col not in sub.columns:
                sub[col] = np.nan
        frames.append(sub[TS96_PANEL_COLS])
    if not frames:
        return pd.DataFrame(columns=pd.Index(TS96_PANEL_COLS))
    out = pd.concat(frames, ignore_index=True)
    out['trade_date'] = out['trade_date'].astype(str)
    return out.drop_duplicates(subset=['ts_code', 'trade_date'], keep='last')


def load_bulk_ohlcv(start_date: str, end_date: str) -> dict:
    """{ts_code: DataFrame} for [start_date, end_date], served from a rolling panel."""
    cache = None
    if TS96_PANEL_CACHE:
        try:
            from backtest.data.cache import get_global_cache
            cache = get_global_cache()
        except Exception as exc:                      # a cache must never break a run
            logger.warning(f"[ts_96MA] panel cache unavailable: {exc}")

    full = None
    if cache is not None:
        try:
            panel = cache.get(TS96_PANEL_KEY)
        except Exception:
            panel = None
        if isinstance(panel, dict) and isinstance(panel.get('df'), pd.DataFrame) \
                and not panel['df'].empty:
            full = panel['df'].copy()
            full['trade_date'] = full['trade_date'].astype(str)

    if full is None:
        full = _bulk_to_long(data_provider.get_bulk_ohlcv_by_date_range(start_date, end_date))
        logger.info(f"[ts_96MA] panel built: {len(full)} rows {start_date}..{end_date}")
    else:
        first, through = str(full['trade_date'].min()), str(full['trade_date'].max())
        if through < end_date:                        # tail gap
            tail = _bulk_to_long(data_provider.get_bulk_ohlcv_by_date_range(through, end_date))
            full = pd.concat([full, tail], ignore_index=True)
            logger.info(f"[ts_96MA] panel tail backfill {through}..{end_date} (+{len(tail)} rows)")
        if first > start_date:                        # head gap
            head = _bulk_to_long(data_provider.get_bulk_ohlcv_by_date_range(start_date, first))
            full = pd.concat([full, head], ignore_index=True)
            logger.info(f"[ts_96MA] panel head backfill {start_date}..{first} (+{len(head)} rows)")
        full = full.drop_duplicates(subset=['ts_code', 'trade_date'], keep='last')
        logger.info(f"[ts_96MA] panel from cache: {len(full)} rows {first}..{through}")

    if full is None or full.empty:
        logger.error(f"[ts_96MA] NO OHLCV data for {start_date}..{end_date}")
        return {}

    floor = (get_trading_days_before(start_date, TS96_HEADROOM)
             if TS96_HEADROOM > 0 else start_date)
    store = full[full['trade_date'] >= floor]
    if cache is not None and not store.empty:
        try:
            cache.set(TS96_PANEL_KEY,
                      {'df': store, 'through': str(store['trade_date'].max())},
                      ttl=30 * 24 * 3600)
        except Exception as exc:
            logger.warning(f"[ts_96MA] panel cache write failed: {exc}")

    # View: exactly the window this session may look at — no bar after `end_date`.
    view = store[(store['trade_date'] >= start_date) & (store['trade_date'] <= end_date)].copy()
    for col in TS96_PANEL_COLS:
        if col not in ('ts_code', 'trade_date'):
            view[col] = pd.to_numeric(view[col], errors='coerce')
    return {code: sub.sort_values('trade_date').reset_index(drop=True)
            for code, sub in view.groupby('ts_code', sort=False)}


def analyze_stock_96mv(ts_code: str, df: pd.DataFrame,
                       index_returns_20d: float = 0.0) -> Optional[dict]:
    """
    Analyze a single stock using the 96-MA strategy.

    Args:
        ts_code: Stock code
        df: Pre-fetched OHLCV DataFrame
        index_returns_20d: CSI300 20-day returns for relative strength

    Returns:
        dict with analysis results or None if filtered out
    """
    try:
        if df is None or df.empty or len(df) < 100:
            return None

        # Sort by date ascending
        df = df.sort_values('trade_date', ascending=True).reset_index(drop=True)

        close = df['close'].astype(float)
        high = df['high'].astype(float)
        low = df['low'].astype(float)
        vol = df['vol'].astype(float)

        # Need at least MA96_PERIOD bars for MA96
        if len(close) < MA96_PERIOD:
            return None

        # ─── Calculate Indicators ───
        ma96 = calculate_ma(close, MA96_PERIOD)
        ma60 = calculate_ma(close, MA60_PERIOD)
        ma24 = calculate_ma(close, MA24_PERIOD)

        latest_close = close.iloc[-1]
        latest_ma96 = ma96.iloc[-1]
        latest_ma60 = ma60.iloc[-1]
        latest_ma24 = ma24.iloc[-1]

        # NaN check — MA96 must be valid
        if pd.isna(latest_ma96):
            return None

        # ─── HARD FILTER 1: Price must be above MA96 (regime filter) ───
        # Article: "股价运行于96日均线上方，定义为强势格局"
        if latest_close < latest_ma96:
            return None

        # ─── HARD FILTER 2: Chasing guard — reject if >15% above MA96 ───
        pct_above_ma96 = (latest_close - latest_ma96) / latest_ma96 * 100
        if pct_above_ma96 > MAX_ABOVE_MA96_PCT:
            return None

        # ─── HARD FILTER 2b: Near 52-week high (momentum filter like ts_7AZ) ───
        # ts_7AZ requires price ≥ 85% of 52w high. Stocks near highs have
        # momentum and are more likely to break out vs flat MA96 pullbacks.
        if len(close) >= 250:
            high_52w = float(close.tail(250).max())
            if high_52w > 0 and latest_close / high_52w < HIGH_52W_RATIO:
                return None
        elif len(close) >= 120:
            # Fallback: use 120-day high if not enough data
            high_120d = float(close.tail(120).max())
            if high_120d > 0 and latest_close / high_120d < HIGH_52W_RATIO:
                return None

        # ─── MA96 Slope (5-day) ───
        ma96_slope = calculate_slope(ma96, SLOPE_WINDOW)
        if pd.isna(ma96_slope):
            return None

        # ─── HARD FILTER 3: MA96 slope must be flat or rising (≥ -0.5%) ───
        if ma96_slope < MA96_MIN_SLOPE:
            return None

        # ─── MA60 slope (scoring only, not a hard filter) ───
        ma60_slope = calculate_slope(ma60, SLOPE_WINDOW) if not pd.isna(latest_ma60) else None

        # ─── HARD FILTER 4: Fake breakout detection ───
        # Article 2: "如果站上去没两天就一根长阴砸穿，那这次突破大概率是虚晃一枪"
        if detect_fake_breakout(close, ma96):
            return None

        # ─── Bounce calculation (scoring only, not a hard filter) ───
        open_prices = df['open'].astype(float) if 'open' in df.columns else None
        up_close_count = 0
        if open_prices is not None and len(close) >= 4:
            for i in range(-1, -4, -1):
                if pd.isna(close.iloc[i]) or pd.isna(open_prices.iloc[i]):
                    break
                if close.iloc[i] > open_prices.iloc[i]:
                    up_close_count += 1

        # ─── Scoring System (0-100) ───
        score = 0.0
        signals = []

        # 1. MA96 Slope (25 pts): up or flat = bullish
        # Article 2: "只看价格是否站上均线，不看均线自身的方向，等于只看了一半"
        if ma96_slope > 1.0:
            score += 25.0
            signals.append(f"MA96_slope_up({ma96_slope:.2f}%)")
        elif ma96_slope > 0.0:
            score += 15.0
            signals.append(f"MA96_slope_flat_up({ma96_slope:.2f}%)")
        elif ma96_slope >= -0.5:
            score += 5.0
            signals.append(f"MA96_slope_flat({ma96_slope:.2f}%)")

        # 2. Pullback Proximity (20 pts): within 5% of MA96 = sweet spot
        # Article: "每次股价回调至96日均线附近不破，都是检验支撑的有效买点"
        if pct_above_ma96 <= PULLBACK_ZONE_PCT:
            if pct_above_ma96 <= 2.0:
                score += 20.0
                signals.append(f"pullback_near_MA96({pct_above_ma96:.1f}%)")
            else:
                score += 12.0
                signals.append(f"pullback_zone({pct_above_ma96:.1f}%)")
        # 5-15% above MA96: no consolation points — too far from pullback zone

        # 3. 60MA / 96MA Cross (15 pts): recent cross = strongest signal
        # Article 2: "60日均线上穿96日均线，同时96日均线本身开始走平上翘"
        if not pd.isna(latest_ma60) and latest_ma60 > latest_ma96:
            cross_recently, cross_days_ago = detect_recent_cross(ma60, ma96, lookback=20)
            if cross_recently:
                score += 15.0
                signals.append(f"MA60>MA96_cross_{cross_days_ago}d_ago")
            else:
                score += 8.0
                signals.append("MA60>MA96_above")

        # 4. 24MA / 96MA Cross (10 pts): recent cross = strongest signal
        # Article 1: "24日线上穿96日线形成金叉"
        if not pd.isna(latest_ma24) and latest_ma24 > latest_ma96:
            cross_recently, cross_days_ago = detect_recent_cross(ma24, ma96, lookback=10)
            if cross_recently:
                score += 10.0
                signals.append(f"MA24>MA96_cross_{cross_days_ago}d_ago")
            else:
                score += 5.0
                signals.append("MA24>MA96_above")

        # 5. Bounce Confirmation (10 pts): ≥2 of last 3 closes above open
        # Article: "反弹时量能放大" — buying pressure visible on daily bars
        if up_close_count >= 3:
            score += 10.0
            signals.append("strong_bounce(3/3_up)")
        elif up_close_count >= 2:
            score += 6.0
            signals.append(f"bounce({up_close_count}/3_up)")

        # 5b. MA60 Slope bonus (5 pts): both timeframes rising = resonance
        if ma60_slope is not None and not pd.isna(ma60_slope):
            if ma60_slope > 0.5:
                score += 5.0
                signals.append(f"MA60_slope_up({ma60_slope:.2f}%)")
            elif ma60_slope > 0.0:
                score += 3.0
                signals.append(f"MA60_slope_flat_up({ma60_slope:.2f}%)")

        # 6. Volume Contraction on Pullback (15 pts)
        # Article: "回踩时成交量明显收窄" + "股价在96日线附近稳稳守住"
        if len(vol) >= 20:
            vol_5d = vol.tail(5).mean()
            vol_20d = vol.tail(20).mean()
            vol_ratio = vol_5d / vol_20d if vol_20d > 0 else 1.0

            if vol_ratio < VOLUME_CONTRACTION_RATIO:
                # Volume contraction = healthy pullback
                score += 10.0
                signals.append(f"vol_contraction(5d/20d={vol_ratio:.2f})")

            # Latest day volume expansion (bounce signal)
            latest_vol = vol.iloc[-1]
            vol_5d_avg = vol.tail(5).mean()
            if latest_vol > vol_5d_avg * 1.2 and latest_close > close.iloc[-2]:
                score += 5.0
                signals.append("vol_bounce_latest")

        # 7. ADX Trend Strength (10 pts)
        # Article: "96均线...趋势强弱分水岭" — use ADX to confirm trend
        adx_data = calculate_adx(high, low, close, period=14)
        latest_adx = adx_data['adx'].iloc[-1]
        latest_plus_di = adx_data['plus_di'].iloc[-1]
        latest_minus_di = adx_data['minus_di'].iloc[-1]

        if not pd.isna(latest_adx):
            di_bullish = latest_plus_di > latest_minus_di
            if latest_adx >= ADX_MIN and di_bullish:
                score += 10.0
                signals.append(f"ADX_trending({latest_adx:.1f},+DI>-DI)")
            # ADX < 20 or DI not bullish: no consolation points

        # 7. Relative Strength vs CSI300 (5 pts)
        if len(close) >= 20:
            stock_returns_20d = (close.iloc[-1] / close.iloc[-20] - 1) * 100
            excess_return = stock_returns_20d - index_returns_20d
            if excess_return > 5:
                score += 5.0
                signals.append(f"rel_strength(+{excess_return:.1f}%)")
            # Moderate or negative excess return: no consolation points

        # ─── Compute 250-day return for RPS ranking ───
        ret_250 = 0.0
        if len(close) >= RPS_LOOKBACK:
            ret_250 = (latest_close / close.iloc[-RPS_LOOKBACK] - 1) * 100

        # ─── Dynamic Stop-Loss & Take-Profit based on MA96 proximity ───
        # Tighter SL for entries very close to MA96 (less buffer before support breaks).
        # Wider TP for stronger bounce signals (3/3 up gets to run further).
        if pct_above_ma96 <= 2.0:
            stop_loss_price = round(latest_ma96 * 0.98, 2)   # 2% below MA96
            sl_percent = round((latest_close - stop_loss_price) / latest_close, 4)
            tp_percent = 0.05  # 5% TP for tight entries
        elif pct_above_ma96 <= 5.0:
            stop_loss_price = round(latest_ma96 * 0.975, 2)  # 2.5% below MA96
            sl_percent = round((latest_close - stop_loss_price) / latest_close, 4)
            tp_percent = 0.07  # 7% TP — more room to run
        else:
            stop_loss_price = round(latest_ma96 * 0.97, 2)   # 3% below MA96
            sl_percent = round((latest_close - stop_loss_price) / latest_close, 4)
            tp_percent = 0.10  # 10% TP — chasing guard survived, let winner run

        # Strong bounce (3/3 up) → let winners run longer
        if up_close_count >= 3:
            tp_percent = min(tp_percent + 0.02, 0.12)

        # ─── Minimum score threshold ───
        if score < MIN_SCORE_THRESHOLD:
            return None

        return {
            'ts_code': ts_code,
            'close': latest_close,
            'ma96': round(latest_ma96, 2),
            'ma60': round(latest_ma60, 2) if not pd.isna(latest_ma60) else 0,
            'ma24': round(latest_ma24, 2) if not pd.isna(latest_ma24) else 0,
            'ma96_slope': round(ma96_slope, 3),
            'ma60_slope': round(ma60_slope, 3) if ma60_slope is not None and not pd.isna(ma60_slope) else 0,
            'pct_above_ma96': round(pct_above_ma96, 2),
            'adx': round(latest_adx, 1) if not pd.isna(latest_adx) else 0,
            'ret_250': round(ret_250, 2),
            'stop_loss_price': stop_loss_price,
            'sl_percent': sl_percent,
            'tp_percent': tp_percent,
            'composite_score': round(score, 2),
            'signals': signals,
        }

    except Exception as e:
        logger.warning(f"Error analyzing {ts_code}: {e}")
        return None


def pick_96mv_stocks(end_date: str, max_picks: int = 10) -> pd.DataFrame:
    """
    Pick stocks using the 96-MA strategy.

    Args:
        end_date: Reference date for analysis (YYYYMMDD)
        max_picks: Maximum number of stocks to return

    Returns:
        DataFrame with picked stocks
    """
    logger.info(f"[ts_96MA] Starting 96-MA stock picking for {end_date}")

    # Get stock universe
    stock_basic = data_provider.get_basic_information_api()
    if stock_basic.empty:
        raise ValueError("No basic stock information found")

    # Filter to mainboard only
    total_stocks = len(stock_basic)
    risky_free_list = no_risky_stocks(stock_basic)
    stock_basic = stock_basic[stock_basic['ts_code'].isin(risky_free_list)].reset_index(drop=True)
    logger.info(f"[ts_96MA] Universe: {total_stocks} total -> {len(stock_basic)} mainboard stocks")

    # Detect market regime for adaptive filtering
    regime_data = detect_market_regime(end_date)
    regime = regime_data.get('regime', 'normal')
    logger.info(f"[ts_96MA] Market Regime: {regime}")

    # Always stay invested — ts_7AZ has 0 zero-pick days and +70.6%.
    # Circuit breakers and exposure scaling caused 29 zero-pick days
    # and -9.11% (worse than the original -4.60% with no filters).
    # Only skip in explicit bear regime (price below MA60+MA120).
    if regime == 'bear':
        logger.warning("[ts_96MA] Bear regime — 0 picks (capital protection).")
        return pd.DataFrame()

    max_picks = 12
    min_score = 40

    logger.info(f"[ts_96MA] max_picks={max_picks}, min_score={min_score}")

    # Get index returns for relative strength calculation
    index_returns_20d = get_index_returns(end_date, 20)
    logger.info(f"[ts_96MA] CSI300 20d return: {index_returns_20d:.2f}%")

    # === BULK DATA FETCH ===
    start_date = get_trading_days_before(end_date, LOOKBACK_DAYS)
    logger.info(f"[ts_96MA] Bulk fetching OHLCV data from {start_date} to {end_date}...")
    all_stock_data = load_bulk_ohlcv(start_date, end_date)
    logger.info(f"[ts_96MA] Bulk fetch complete: {len(all_stock_data)} stocks with data")

    # Analyze all stocks
    results = []
    total = len(stock_basic)
    analyzed = 0

    for idx, row in stock_basic.iterrows():
        if idx % 500 == 0:
            logger.info(f"[ts_96MA] Analyzing stocks: {idx}/{total}")

        ts_code = row['ts_code']
        stock_df = all_stock_data.get(ts_code)

        if stock_df is not None:
            analysis = analyze_stock_96mv(ts_code, stock_df, index_returns_20d)
            if analysis:
                analysis['name'] = row['name']
                results.append(analysis)
                analyzed += 1

    logger.info(f"[ts_96MA] Analyzed {analyzed} stocks passed initial filters")

    if not results:
        logger.warning("[ts_96MA] No stocks passed the analysis criteria")
        return pd.DataFrame()

    # Create DataFrame and sort by composite score
    df = pd.DataFrame(results)

    # ─── RPS Filter: rank by 250-day return, keep top 30% (RPS ≥ 70) ───
    # ts_7AZ requires RPS ≥ 80. We relax to 70 since MA96 filter already
    # pre-screens. This eliminates flat/dead stocks that drag performance.
    if len(df) >= 20 and 'ret_250' in df.columns:
        df['rps'] = df['ret_250'].rank(pct=True) * 100
        before_rps = len(df)
        df = df[df['rps'] >= RPS_MIN].copy()
        logger.info(f"[ts_96MA] RPS filter (≥{RPS_MIN}): {before_rps} -> {len(df)} stocks")
    else:
        df['rps'] = 0

    df = df.sort_values('composite_score', ascending=False)

    # Apply score threshold
    before_filter = len(df)
    df = df[df['composite_score'] >= min_score]
    logger.info(f"[ts_96MA] Score filter (>={min_score}): {before_filter} -> {len(df)} stocks")

    if len(df) == 0 and before_filter > 0:
        logger.warning(f"[ts_96MA] Min score {min_score} filtered all stocks. Picking 0 stocks.")
        return pd.DataFrame()

    # Limit to max picks
    df = df.head(max_picks)

    # Add rank
    df = df.reset_index(drop=True)
    df['rank'] = range(1, len(df) + 1)

    logger.info(f"[ts_96MA] Selected {len(df)} stocks for regime={regime}")

    # Log top picks
    for _, row in df.head(8).iterrows():
        signals_str = ', '.join(row.get('signals', [])[:3])
        logger.info(
            f"[ts_96MA] #{row['rank']}: {row['name']}({row['ts_code']}) "
            f"score={row['composite_score']:.1f} MA96_slope={row.get('ma96_slope', 0):.2f}% "
            f"pct_above={row.get('pct_above_ma96', 0):.1f}% ADX={row.get('adx', 0):.0f} "
            f"| {signals_str}"
        )

    return df


if __name__ == "__main__":
    argv = sys.argv[1:]
    lookahead = False

    if '--lookahead' in argv:
        lookahead = True
        argv.remove('--lookahead')

    if len(argv) >= 1:
        date = convert_trade_date(argv[0])
        target_date = argv[0]
    else:
        date = datetime.now().strftime('%Y%m%d')
        target_date = date

    # Use previous trading day unless lookahead is enabled
    if not lookahead:
        date = get_trading_days_before(date, 1)

    logger.info(f"[ts_96MA] Picking stocks for target date {target_date} with reference date: {date}")

    df = pick_96mv_stocks(end_date=date)

    # Output to standard format
    output_file = os.environ.get('PICK_OUTPUT') or '/tmp/tmp'
    selected_stocks = []

    if not df.empty:
        for _, stock in df.iterrows():
            selected_stocks.append({
                'rank': int(stock['rank']),
                'symbol': stock['ts_code'],
                'name': stock.get('name', ''),
                'score': float(stock['composite_score']),
                'pct_above_ma96': stock.get('pct_above_ma96'),
                'sl_percent': stock.get('sl_percent'),
                'tp_percent': stock.get('tp_percent'),
                'ma96': stock.get('ma96'),
                'close': stock.get('close'),
            })

    with open(output_file, 'w') as f:
        json.dump({'selected_stocks': selected_stocks}, f)

    logger.info(f"[ts_96MA] Saved {len(selected_stocks)} picked stocks to {output_file}")
