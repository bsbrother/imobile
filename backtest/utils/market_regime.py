"""
Market regime detection for adaptive trading strategies.
"""
from typing import Literal, Dict, Any
from loguru import logger
from backtest import data_provider, global_cm, DB_CACHE_FILE
from backtest.utils.trading_calendar import get_trading_days_before
from backtest.data.sqlite_cache import SQLiteDataCache

MarketRegime = Literal['bull', 'normal', 'volatile', 'bear']
CACHE = SQLiteDataCache(DB_CACHE_FILE)

def detect_market_regime(date: str, index_code: str = '000001.SH') -> Dict[str, Any]:
    """
    Detect current market regime based on index trends and volatility.

    Args:
        date: Trading date in YYYYMMDD or YYYY-MM-DD format
        index_code: Index to analyze (default: SSE Composite)

    Returns:
        Dict containing 'regime' and configuration parameters
    """
    import os
    switch_fast_regime = os.getenv('SWITCH_INDEX_COMBINE_MA', 'false').lower() in ('true', '1', 'yes')
    if switch_fast_regime and index_code == '000001.SH':
        index_code = '000905.SH'  # Switch to CSI500

    # Get 120 trading days of index data (approx 6 months)
    date = date.replace('-', '')
    start_date = get_trading_days_before(date, 120) 
    df = data_provider.get_index_data(index_code, start_date, date)

    if df is None or df.empty or len(df) < 30:
        error_msg = f"Insufficient data for regime detection (got {len(df) if df is not None else 0} records, need at least 30). Index: {index_code}"
        logger.error(error_msg)
        raise ValueError(error_msg)
    else:
        # Calculate indicators
        close = df['close'].astype(float)

        ma20 = close.rolling(20, min_periods=10).mean().iloc[-1]
        ma60 = close.rolling(60, min_periods=30).mean().iloc[-1]
        ma120 = close.rolling(120, min_periods=60).mean().iloc[-1]
        current_price = close.iloc[-1]

        # Calculate volatility (annualized)
        returns = close.pct_change()
        volatility = returns.std() * 100  # Daily volatility as percentage

        # Calculate trend strength
        trend_20d = (current_price - ma20) / ma20 * 100
        trend_60d = (current_price - ma60) / ma60 * 100
        trend_120d = (current_price - ma120) / ma120 * 100

        # Regime classification
        logger.debug(f"Regime indicators - Price: {current_price:.2f}, MA20: {ma20:.2f}, MA60: {ma60:.2f}, "
                    f"MA120: {ma120:.2f}, Vol: {volatility:.2f}%, "
                    f"Trend20d: {trend_20d:.2f}%, Trend60d: {trend_60d:.2f}%, Trend120d: {trend_120d:.2f}%")

        if switch_fast_regime:
            # Bull market: Strong uptrend, low volatility, price above MA20
            if current_price > ma20 and current_price > ma60 > ma120 and volatility < 2.0:
                regime = 'bull'
            # Fast Bear Market / Correction: Price breaks below the 20-day MA
            elif current_price < ma20 and (current_price < ma60 or trend_60d < 0):
                regime = 'bear'
            # Volatile market: High volatility regardless of trend
            elif volatility > 3.0:
                regime = 'volatile'
            # Normal market: Default
            else:
                regime = 'normal'
        else:
            # Bull market: Strong uptrend, low volatility
            if current_price > ma60 > ma120 and trend_60d > 0 and volatility < 2.0:
                regime = 'bull'
            # Bear market: Downtrend
            elif current_price < ma60 < ma120 and trend_60d < 0:
                regime = 'bear'
            # Volatile market: High volatility regardless of trend
            elif volatility > 3.0:
                regime = 'volatile'
            # Normal market: Default
            else:
                regime = 'normal'

    # Get config for this regime
    config = get_regime_config(regime, global_cm)

    # Merge regime name into config
    result = config.copy()
    result['regime'] = regime

    logger.info(f"Market regime detected: {regime.upper()}")
    return result


def get_regime_config(regime: MarketRegime, config_manager) -> dict:
    """
    Get trading configuration for specific market regime.

    Args:
        regime: Market regime
        config_manager: ConfigManager instance

    Environment overrides (set in .env for easy SL testing):
        SL_BULL, SL_NORMAL, SL_VOLATILE, SL_BEAR
    """
    import os as _os
    config_path = f'trading_rules.risk_reward_ratios.{regime}_market'
    config = config_manager.get(config_path, {})

    if not config:
        logger.warning(f"No config found for {regime} market, using defaults")
        config = {
            'take_profit_pct': 0.15,
            'stop_loss_pct': 0.06,
            'trailing_stop_enabled': True,
            'max_hold_days': 7,
            'min_hold_days': 2
        }
    else:
        # Copy before mutating. ConfigManager.get() returns the live nested dict
        # by reference (config.py:58-63), so the in-place writes below would
        # persist into the manager's cache and make this function
        # non-idempotent. The multiplicative overrides — HOLD_DAYS_MULT /
        # REVIEW_HOLD_MULT on max_hold_days, and REVIEW_SL_TIGHT on
        # stop_loss_pct — would then compound on every call for the same regime.
        # Observed in a real run: normal max_hold 5 -> 3 -> 2, bull 7 -> 3 -> 1.
        config = dict(config)

    # Override stop_loss_pct from env var if set (for easy SL testing)
    _sl_env = _os.getenv(f'SL_{regime.upper()}')
    if _sl_env is not None:
        try:
            _sl_val = float(_sl_env)
            logger.info(f"SL_{regime.upper()}={_sl_val:.1%} (from .env, overriding config)")
            config['stop_loss_pct'] = _sl_val
        except ValueError:
            logger.warning(f"Invalid SL_{regime.upper()}={_sl_env}, using config value")

    # Override take_profit_pct from env (TP_{REGIME}, else TAKE_PROFIT_PCT).
    # Mirrors the SL_{REGIME} override above. Needed because take_profit_pct lives
    # in the shared config.json (every strategy), while a strategy may want its own
    # bracket: the shipped value is 2.0, which the engine reads as a FRACTION, so the
    # nominal TP lands at x3 the entry price and never fires. A strategy section in
    # .env can now set TAKE_PROFIT_PCT=0.04 for itself without touching the shared
    # config — sections are forced into os.environ per strategy and neutralized for
    # the ones that do not own the key (see utils/strategy_env.py).
    _tp_env = _os.getenv(f'TP_{regime.upper()}') or _os.getenv('TAKE_PROFIT_PCT')
    if _tp_env is not None:
        try:
            _tp_val = float(_tp_env)
            logger.info(f"TAKE_PROFIT={_tp_val:.1%} (from .env, overriding config)")
            config['take_profit_pct'] = _tp_val
        except ValueError:
            logger.warning(f"Invalid TAKE_PROFIT={_tp_env}, using config value")

    # Review-based SL tightness (from ts_7AZ_96MA_flow_review)
    # REVIEW_SL_TIGHT = 0.5 -> halve SL (= tighter, exit faster in ice)
    # REVIEW_SL_TIGHT = 1.5 -> widen SL (= looser, allow more room in frenzy)
    _review_sl = _os.getenv('REVIEW_SL_TIGHT')
    if _review_sl is not None:
        try:
            _factor = float(_review_sl)
            config['stop_loss_pct'] = config['stop_loss_pct'] * _factor
            config['stop_loss_pct'] = min(config['stop_loss_pct'], 0.3)
            logger.info(f"REVIEW_SL_TIGHT={_factor:.1f}: SL -> {config['stop_loss_pct']:.1%}")
        except ValueError:
            pass

    # Disable SL entirely (only MAX_HOLD + TP exits)
    if _os.getenv('SL_ENABLED', 'true').lower() in ('false', '0', 'no'):
        config['stop_loss_pct'] = 0.99  # SL = 1% of buy price — never triggers
        logger.info(f"SL_{regime.upper()}=DISABLED (SL_ENABLED=false, MAX_HOLD only)")

    # Apply hold days multiplier from env
    # REVIEW_HOLD_MULT (from ts_7AZ_96MA_flow_review) takes priority
    # over global HOLD_DAYS_MULT. Both multiply the regime's base max_hold_days.
    # Default 0.5 (aligned to .env): max_hold 7/5/4/2 -> 3/2/2/1. Part of the
    # shipped 139.04%/137.55% config — without this default a run lacking .env
    # would silently use the full config.json holds.
    _hold_mult = _os.getenv('REVIEW_HOLD_MULT') or _os.getenv('HOLD_DAYS_MULT', '0.5')
    if _hold_mult is not None:
        try:
            _mult = float(_hold_mult)
            _orig = config.get('max_hold_days', 7)
            config['max_hold_days'] = max(1, int(_orig * _mult))
            if _mult != 1.0:
                logger.info(f"HOLD_DAYS_MULT={_mult}: {regime} max_hold {_orig} → {config['max_hold_days']}d")
        except ValueError:
            pass

    # Hard override for the hold clock, after the multipliers. config.json ships
    # max_hold_days=1 for every regime (with min_hold_days=2, which contradicts it), and a
    # one-day hold is what keeps the book at ~30% deployed: positions never stack, so however
    # large a ticket gets the account only ever has two or three names open. FLOW_MAX_HOLD_DAYS
    # overrides the number outright, for A/B only — unset keeps the shipped behaviour.
    _hold_override = (_os.getenv('FLOW_MAX_HOLD_DAYS', '') or '').strip()
    if _hold_override:
        try:
            _h = max(1, int(_hold_override))
            if _h != config.get('max_hold_days'):
                logger.info(f"FLOW_MAX_HOLD_DAYS={_h}: {regime} max_hold "
                            f"{config.get('max_hold_days')} → {_h}d")
            config['max_hold_days'] = _h
        except ValueError:
            logger.warning(f"FLOW_MAX_HOLD_DAYS={_hold_override!r} is not an integer — ignored")

    # Add late_trend_filter config
    filter_path = f'trading_rules.late_trend_filter.{regime}_market'
    filter_config = config_manager.get(filter_path, {})
    if filter_config:
        # Copy for the same reason as the regime config above — never hand the
        # cached dict out (callers may mutate what they receive).
        config['late_trend_filter'] = dict(filter_config)

    # Max open-gap risk cap (skip BUY if the day opens too far above prev close).
    # Mirrors SL_: per-regime default, overridable via MAX_GAP_{REGIME} in .env.
    _gap_env = _os.getenv(f'MAX_GAP_{regime.upper()}')
    if _gap_env is not None:
        try:
            _gap_val = float(_gap_env)
            logger.info(f"MAX_GAP_{regime.upper()}={_gap_val:.1%} (from .env, overriding config)")
            config['max_open_gap_pct'] = _gap_val
        except ValueError:
            logger.warning(f"Invalid MAX_GAP_{regime.upper()}={_gap_env}, using config value")
    else:
        config['max_open_gap_pct'] = float(config.get('max_open_gap_pct', 0.05))

    return config
