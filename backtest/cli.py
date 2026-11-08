#!/usr/bin/env python3
"""
Command-line interface for backtest.

This module provides a command-line interface for running China A-shares backtests
with various configuration options and output formats.
"""

import os
import sys
from loguru import logger
import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, Tuple, Optional, List
import pandas as pd

from .strategies.manager import StrategyManager
from .strategies.normal import NormalMarketStrategy
from .strategies.bull import BullMarketStrategy
from .strategies.bear import BearMarketStrategy
from .strategies.volatile import VolatileMarketStrategy
from .analysis.pattern_detector import ChinaMarketPatternDetector
from .strategies.picker import ASharesStockPicker
from .utils.exceptions import IBacktestError

from . import CONFIG_FILE, data_provider, global_cm
from .utils.config import ConfigManager
from .utils.util import convert_trade_date
from .utils.trading_calendar import get_trading_days_after, get_trading_days_before
from .analysis.indicators import TechnicalIndicators
from .utils.market_regime import detect_market_regime
from .utils.limit_board import board_band

def _slot_notional(initial_cash, sizing_cash, max_positions, env=None) -> float:
    """Per-slot notional for one BUY — the whole sizing contract in one testable place.

    base      initial capital, or the cash actually available when REVIEW_COMPOUND_SIZING
              is on (max of the two, so early months are unchanged)
    slots     FLOW_SIZE_SLOTS when set, otherwise the position cap
    cap       25 % of base per position, whatever the slot maths says

    The denominator matters more than the multiplier: with max_positions=12 and ~6 names
    actually held, sizing at base/12 leaves the book ~29 % invested (2026 measured), so
    FLOW_SIZE_SLOTS=6 is the knob that removes the cash drag.
    """
    env = os.environ if env is None else env
    base = float(initial_cash or 0.0)
    if env.get('REVIEW_COMPOUND_SIZING', 'false').lower() in ('1', 'true', 'yes'):
        base = max(base, float(sizing_cash or 0.0))
    override = (env.get('FLOW_SIZE_SLOTS', '') or '').strip()
    try:
        slots = int(override) if override else max(1, int(max_positions or 1))
    except ValueError:  # a typo must not kill a run — fall back to the position cap
        slots = max(1, int(max_positions or 1))
    per_slot = base / max(1, slots)
    try:
        cap_pct = float(env.get('FLOW_MAX_POS_PCT', '0.25') or 0.25)
    except ValueError:
        cap_pct = 0.25
    return min(per_slot, base * cap_pct)


def create_parser() -> argparse.ArgumentParser:
    """Create and configure the argument parser."""
    parser = argparse.ArgumentParser(
        description='China A-shares Backtesting Framework',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
** Notes **: All not default value, if config.json exist, then loaded it. Examples:
  # Run a basic backtest
  ibacktest run --start-date 2023-01-01 --end-date 2023-12-31

  # Run with custom configuration
  ibacktest run --config config.json --output-dir results/

  # Run with specific strategy
  ibacktest run --start-date 2023-01-01 --end-date 2023-12-31 --strategy bull_market

  # Generate reports in multiple formats
  ibacktest run --start-date 2023-01-01 --end-date 2023-12-31 --formats json,html,csv

  # Pick top 10 stocks for next trading date (from today)
  ibacktest pick

  # Pick top 10 stocks for next trading date after a specific date
  ibacktest pick --date 2024-03-15
        """
    )

    subparsers = parser.add_subparsers(dest='command', help='Available commands')

    # Config command
    config_parser = subparsers.add_parser('config', help='Manage configuration')
    config_subparsers = config_parser.add_subparsers(dest='config_action')
    # Create default config
    create_config_parser = config_subparsers.add_parser('create', help='Create default configuration file')
    create_config_parser.add_argument(
        '--output', '-o',
        type=str,
        help='Output file path.'
    )
    # Validate config
    validate_config_parser = config_subparsers.add_parser('validate', help='Validate configuration file')
    validate_config_parser.add_argument(
        'config_file',
        type=str,
        help='Path to configuration file'
    )

    # Pick command - Pick top 10 stocks for next trading date
    pick_parser = subparsers.add_parser('pick', help='Pick top 10 stocks for next trading date')
    pick_parser.add_argument(
        '--date',
        type=str,
        help='Date in YYYY-MM-DD format. Will pick stocks for next trading date after this date.'
    )
    pick_parser.add_argument(
        '--config',
        type=str,
        help='Path to configuration file (JSON format)'
    )
    pick_parser.add_argument(
        '--output', '-o',
        type=str,
        help='Output file path for picked stocks JSON'
    )

    # Analyze command - Analyze stocks and generate smart orders
    analyze_parser = subparsers.add_parser('analyze', help='Analyze stocks and generate smart orders')
    analyze_parser.add_argument(
        '--stocks-file',
        type=str,
        help='Path to JSON file with picked stocks'
    )
    analyze_parser.add_argument(
        '--symbols',
        type=str,
        help='Comma-separated list of stock symbols to analyze (e.g., 000001.SZ,600519.SH)'
    )
    analyze_parser.add_argument(
        '--config',
        type=str,
        help='Path to configuration file (JSON format)'
    )
    analyze_parser.add_argument(
        '--output', '-o',
        type=str,
        help='Output file path for smart orders JSON'
    )
    analyze_parser.add_argument(
        '--initial-cash',
        type=float,
        help='Override initial cash for position sizing (used for compounding)'
    )
    analyze_parser.add_argument(
        '--remaining-slots',
        type=int,
        help='Number of slots remaining for new orders'
    )
    analyze_parser.add_argument(
        '--current-cash',
        type=float,
        help='Current available cash to restrict new buy orders'
    )
    analyze_parser.add_argument('--date', type=str, help='Target trading date (YYYY-MM-DD or YYYYMMDD)')
    analyze_parser.add_argument(
        '--held-symbols',
        type=str,
        help='Comma-separated list of symbols currently held (e.g. 000001,600519)'
    )

    subparsers.add_parser('version', help='Show version information')

    return parser


def create_components() -> Tuple[ChinaMarketPatternDetector, ASharesStockPicker, StrategyManager]:
    """Create and initialize all backtest components."""
    logger.debug("Initializing components...")

    pattern_detector = ChinaMarketPatternDetector(
        lookback_days=global_cm.get('pattern_detector.lookback_days'),
        confidence_threshold=global_cm.get('pattern_detector.confidence_threshold')
    )

    strategy_manager = StrategyManager(pattern_detector=pattern_detector)
    stock_picker = ASharesStockPicker(data_provider=data_provider, strategy_manager=strategy_manager)

    # Register strategies with actual instances
    strategy_configs = global_cm.get('strategies')
    strategy_classes = {
        'normal_market': NormalMarketStrategy,
        'bull_market': BullMarketStrategy,
        'bear_market': BearMarketStrategy,
        'volatile_market': VolatileMarketStrategy
    }
    for pattern, strategy_config in strategy_configs.items():
        if pattern in strategy_classes:
            strategy_class = strategy_classes[pattern]
            strategy_instance = strategy_class(strategy_config)
            strategy_manager.register_strategy(pattern, strategy_instance)
        else:
            raise ValueError(f"Unknown strategy pattern '{pattern}' in configuration.")

    logger.debug(f"✓ Registered {len([p for p in strategy_configs.keys() if p in strategy_classes])} strategies")
    logger.debug(f"✓ Pattern detector configured with {global_cm.get('pattern_detector.lookback_days')} day lookback")
    logger.debug(f"✓ Stock picker configured for max {global_cm.get('stock_picker.max_pick')} stocks")

    return pattern_detector, stock_picker, strategy_manager

def create_default_config(output_path: str):
    """Create a default configuration file."""
    try:
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(global_cm.config, f, indent=2)
        logger.debug(f"✓ Default configuration created at {output_path}")
        logger.debug("Edit this file to customize your backtest settings.")
    except IOError as e:
        raise IBacktestError(f"Failed to create configuration file: {e}")


def validate_config_file(config_path: str):
    """Validate a configuration file."""
    try:
        # Load and validate the configuration file
        config_manager = ConfigManager(config_path)
        config = config_manager.config

        # Ensure config is a dictionary
        if not isinstance(config, dict):
            raise ValueError(f"Configuration must be a dictionary, got {type(config)}")

        logger.debug(f"✓ Configuration file {config_path} is valid")

        # Print configuration summary
        logger.debug("Configuration Summary:")
        logger.debug(f"- Data provider settings: {len(config.get('data_provider', {}))} options")
        logger.debug(f"- Pattern detector settings: {len(config.get('pattern_detector', {}))} options")
        logger.debug(f"- Stock picker settings: {len(config.get('stock_picker', {}))} options")
        logger.debug(f"- Strategies configured: {len(config.get('strategies', {}))}")
        logger.debug(f"- Reporting settings: {len(config.get('reporting', {}))} options")

    except Exception as e:
        logger.error(f"✗ Configuration validation failed: {e}")
        sys.exit(1)


def show_version():
    """Show version information."""
    try:
        from . import __version__
        version = __version__
    except ImportError:
        version = "unknown"

    logger.info(f"ibacktest version {version}")
    logger.info("China A-shares Backtesting Framework")
    logger.info("Built with backtesting.py and Tushare integration")


def pick_next_trading_date_stocks(config_path: Optional[str] = None,
                                   output_file: Optional[str] = None,
                                   base_date: Optional[str] = None) -> Dict[str, Any]:
    """
    Pick top 10 stocks for the next trading date based on current market strategy.

    Args:
        config_path: Path to configuration file. If None, uses default config.
        output_file: Path to save picked stocks JSON. If None, uses default location.
        base_date: Base date in YYYY-MM-DD format. Will pick stocks for next trading date after this date.
                   If None, uses current date. If is not trading date, uses previous trading date.

    Returns:
        Dictionary containing picked stocks and metadata

    Raises:
        IBacktestError: If stock picking fails
    """
    try:
        # Load configuration
        config_path = config_path or CONFIG_FILE
        config_manager = ConfigManager(config_path)

        # Get current date and next trading date, Validate and use base_date if provided
        if base_date:
            current_date = convert_trade_date(base_date)
        else:
            current_date = convert_trade_date(datetime.now().strftime('%Y-%m-%d'))
        current_date = get_trading_days_before(current_date, 1) # pyright: ignore
        next_trading_date = get_trading_days_after(current_date, 1)
        logger.info(f"Base date: {current_date}")
        logger.info(f"Picking stocks for next trading date: {next_trading_date}")

        # Create components for stock picking
        pattern_detector, stock_picker, strategy_manager = create_components()

        # Pick stocks for next trading date
        selected_stocks = stock_picker.pick_stocks(next_trading_date)

        # Get detailed information about picked stocks
        pool_with_scores = stock_picker.get_pool_with_scores()
        pool_stats = stock_picker.get_pool_status()

        # Prepare result data
        result = {
            'pick_date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'base_date': current_date,
            'target_trading_date': next_trading_date,
            'market_pattern': stock_picker.pattern,
            'strategy_mode': stock_picker.strategy_mode,
            'total_candidates': pool_stats.get('size', 0),
            'selected_count': len(selected_stocks),
            'selected_stocks': []
        }

        # Add detailed stock information
        for rank, symbol in enumerate(selected_stocks, 1):
            score = pool_with_scores.get(symbol, 0.0)
            stock_info = {
                'rank': rank,
                'symbol': symbol,
                'score': round(score, 2)
            }
            result['selected_stocks'].append(stock_info)

        # Save to file
        if output_file is None:
            output_dir = config_manager.get('reporting.output_dir', './backtest_results')
            Path(output_dir).mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            output_file = os.path.join(output_dir, f'picked_stocks_{timestamp}.json')

        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(result, f, indent=2, ensure_ascii=False)

        logger.info(f"✓ Picked {len(selected_stocks)} stocks for {next_trading_date}")
        logger.info(f"✓ Results saved to {output_file}")

        # Print summary
        logger.info("Picked Stocks Summary:")
        logger.info(f"Base Date: {current_date}")
        logger.info(f"Target Date: {next_trading_date}")
        logger.info(f"Market Pattern: {stock_picker.pattern}")
        logger.info(f"Strategy Mode: {stock_picker.strategy_mode}")
        logger.info("Top 10 Selected Stocks:")
        for stock_info in result['selected_stocks']:
            logger.info(f"  {stock_info['rank']}. {stock_info['symbol']} (score: {stock_info['score']:.2f})")

        return result
    except Exception as e:
        raise IBacktestError(f"Stock picking failed: {str(e)}")


def _get_sse_change_pct(base_date: str) -> float | None:
    """Get SSE Composite change % for the most recent trading session."""
    try:
        from ..utils.trading_calendar import calendar
        prev = calendar.get_trading_days_before(base_date, 1)
        df = data_provider.get_index_data('000001.SH', prev, base_date)
        if len(df) >= 2:
            return ((float(df.iloc[-1]['close']) - float(df.iloc[-2]['close']))
                    / float(df.iloc[-2]['close'])) * 100
    except Exception:
        pass
    return None


def analyze_stocks_and_generate_orders(stocks_file: Optional[str] = None,
                                       symbols: List[str] = [],
                                       config_path: Optional[str] = None,
                                       output_file: Optional[str] = None,
                                       initial_cash: Optional[float] = None,
                                       remaining_slots: Optional[int] = None,
                                       base_date: Optional[str] = None,
                                       held_symbols: Optional[List[str]] = None,
                                       current_cash: Optional[float] = None) -> Dict[str, Any]:
    """
    Analyze picked stocks and generate smart orders with entry/exit prices and quantities.

    This function performs comprehensive technical and fundamental analysis to generate
    smart trading orders including:
    - Buy price (entry point based on support levels and technical indicators)
    - Sell take-profit price (target exit based on resistance and profit targets)
    - Sell stop-loss price (risk management based on volatility and support)
    - Buy/sell quantity (position sizing based on risk management and portfolio balance)

    Args:
        stocks_file: Path to JSON file with picked stocks. If None, must provide symbols.
        symbols: List of stock symbols to analyze. Used if stocks_file is None.
        config_path: Path to configuration file. If None, uses default config.
        output_file: Path to save smart orders JSON. If None, uses default location.

    Returns:
        Dictionary containing smart orders for each stock

    Raises:
        IBacktestError: If analysis fails or inputs are invalid
    """
    try:
        # Validate inputs
        if not stocks_file and not symbols:
            raise IBacktestError("Must provide either stocks_file or symbols list")

        # Load configuration
        config_path = config_path or CONFIG_FILE
        config_manager = ConfigManager(config_path)

        # Get analysis parameters from config
        # Use provided initial_cash if available (for compounding), otherwise from config
        config_initial_cash = config_manager.get('init_info.initial_cash', 600000)
        initial_cash = initial_cash if initial_cash is not None else config_initial_cash
        
        max_positions = config_manager.get('trading_rules.position_sizing.max_positions', 10)
        lookback_days = config_manager.get('pattern_detector.lookback_days', 20)

        # Get stock symbols to analyze
        market_pattern = None
        
        if base_date:
            current_date = convert_trade_date(base_date)
        else:
            current_date = convert_trade_date(datetime.now().strftime('%Y-%m-%d'))
            
        current_date_trading = get_trading_days_before(current_date, 1)
        target_trading_date = get_trading_days_after(current_date_trading, 1)
        base_date = get_trading_days_before(target_trading_date, 1)
        
        logger.info(f"Target trading date for analysis: {target_trading_date}, Base date: {base_date}")

        symbol_scores = {}
        if stocks_file:
            logger.info(f"Loading picked stocks from {stocks_file}")
            with open(stocks_file, 'r', encoding='utf-8') as f:
                picked_data = json.load(f)

            symbols = [s['symbol'] for s in picked_data.get('selected_stocks', [])]
            symbol_scores = {s['symbol']: s.get('score', 0) for s in picked_data.get('selected_stocks', [])}
            market_pattern = picked_data.get('market_pattern')
            base_date = picked_data.get('base_date')
            target_trading_date = picked_data.get('target_trading_date')
        else:
            logger.info("Using provided symbols list for analysis, current date is today.")
            # Determine market pattern if not provided
            pattern_detector, _, strategy_manager = create_components()
            # We will fetch index_df below, but for pattern detection in non-file mode we do it here if needed
            start_date = get_trading_days_before(base_date, lookback_days)
            index_df = data_provider.get_index_data('000300.SH', start_date, base_date)
            market_pattern = pattern_detector.detect_pattern(index_df, base_date)

        # Always fetch index data for trend filtering using the correct base_date
        start_date = get_trading_days_before(base_date, lookback_days)
        index_df = data_provider.get_index_data('000300.SH', start_date, base_date)

        # Index trend filter: skip all new buy orders if CSI 300 is below MA10
        _index_filter = os.getenv('INDEX_TREND_FILTER', 'false').lower() in ('true', '1', 'yes')
        if _index_filter and not index_df.empty and len(index_df) >= 10:
            index_close = index_df['close']
            ma10 = index_close.rolling(10).mean().iloc[-1]
            latest_close = index_close.iloc[-1]
            if latest_close < ma10:
                logger.info(f"Market Index (CSI 300) is in a downtrend: Close ({latest_close:.2f}) < MA10 ({ma10:.2f}). Skipping all new BUY orders.")
                symbols = []

        if not symbols:
            logger.warning("No symbols to analyze")
        logger.info(f"Analyzing {len(symbols)} stocks for smart order generation, market pattern: {market_pattern}")

        # Detect market regime to get dynamic TP/SL ratios
        regime_data: Any = detect_market_regime(base_date)
        stop_loss_ratio = regime_data.get('stop_loss_pct', 0.10)
        take_profit_ratio = regime_data.get('take_profit_pct', 0.10)
        
        regime = regime_data.get('regime', 'normal')
        # Same knobs (and defaults) as engine.py's per-session limit. This map used
        # to be hardcoded while engine.py logged a line built from MAX_POS_<REGIME>
        # and position_sizing.max_positions — so the log said "4 positions" while
        # per_slot_cash below was still initial_cash / 12, i.e. the knob was inert
        # and every position stayed at ~8.5% of equity.
        # Re-strip section sizing here, not only in main(): strategy modules call
        # load_dotenv() at import and dotenv re-adds whatever it does not find, so a
        # section value can reappear between main() and this read (measured: importing
        # the flow picker re-added MAX_POS_BULL=2 from the ts_turning_point section).
        try:
            from .utils.strategy_env import (
                ENV_APPLIED_MARK,
                export_scoped_out,
                scope_out_section_sizing,
            )
            if not os.environ.get(ENV_APPLIED_MARK):
                export_scoped_out(scope_out_section_sizing())
        except Exception:
            pass

        regime_max_positions = {
            'bull': int(os.getenv('MAX_POS_BULL', '12')),
            'normal': int(os.getenv('MAX_POS_NORMAL', '10')),
            'volatile': int(os.getenv('MAX_POS_VOLATILE', '8')),
            'bear': int(os.getenv('MAX_POS_BEAR', '5')),
        }
        max_positions = regime_max_positions.get(regime, max_positions)
        
        logger.info(f"Market Regime: {regime.upper()}, Max Positions: {max_positions}, "
                    f"SL Ratio: {stop_loss_ratio:.2%}, TP Ratio: {take_profit_ratio:.2%}")

        # Get strategy configuration for current market pattern
        strategy_config = config_manager.get(f'strategies.{market_pattern}',
                                             config_manager.get('strategies.normal_market'))
        # Extract profit/loss parameters from strategy
        sell_signals = strategy_config.get('sell_signals', [])
        profit_target_pct = 5.0  # default 5%
        stop_loss_pct = 3.0  # default 3%

        for signal in sell_signals:
            if signal is None:
                continue
            if 'profit_target' in str(signal):
                try:
                    profit_target_pct = float(str(signal).split('_')[-1].replace('pct', ''))
                except (ValueError, IndexError):
                    pass
            if 'stop_loss' in str(signal):
                try:
                    stop_loss_pct = float(str(signal).split('_')[-1].replace('pct', ''))
                except (ValueError, IndexError):
                    pass
        logger.debug(f"Using profit target: {profit_target_pct}%, stop loss: {stop_loss_pct}%")

        start_date = get_trading_days_before(base_date, lookback_days)
        end_date = base_date
        logger.info(f"Fetching historical data from {start_date} to {end_date}")
        # Analyze each stock and generate smart orders
        smart_orders = []
        skipped_buy_orders = []
        if current_cash is not None:
            remaining_cash = float(current_cash)
        else:
            remaining_cash = float(initial_cash)
        remaining_slots = remaining_slots if remaining_slots is not None else int(max_positions)
        # Cash available at the START of the day. Captured once here because remaining_cash is
        # spent down inside the loop below, which would otherwise shrink later slots.
        sizing_cash_base = float(remaining_cash)

        # Cap how many NEW positions one session may open. Turnover is the whole cost story at
        # this holding period (410 round trips = ~0.33% each = 24% of capital a year), and the
        # number of entries per day is the only lever that does not touch the entry signal.
        # 0/unset keeps the shipped behaviour.
        try:
            _max_new_per_day = int(os.getenv('FLOW_MAX_NEW_PER_DAY') or 0)
        except ValueError:
            logger.warning(f"FLOW_MAX_NEW_PER_DAY={os.getenv('FLOW_MAX_NEW_PER_DAY')!r} is not an integer — ignored")
            _max_new_per_day = 0
        _new_entries = 0

        for symbol in symbols:
            try:
                if _max_new_per_day and _new_entries >= _max_new_per_day:
                    logger.info(f"Entry cap {_max_new_per_day}/day reached — skipping the rest of today's picks.")
                    break
                logger.info(f"Analyzing {symbol}...")
                # Get historical data (up to base_date — always available)
                stock_data = data_provider.get_stock_data(symbol, start_date, base_date)
                if stock_data.empty:
                    logger.warning(f"No data found for {symbol}, skipping")
                    continue

                # Get latest data point
                latest = stock_data.iloc[-1]
                close_price = float(latest['close'])
                # Calculate technical indicators for entry/exit points
                close_prices = stock_data['close']
                high_prices = stock_data['high']
                low_prices = stock_data['low']

                # RSI for entry timing
                rsi = TechnicalIndicators.rsi(close_prices)
                latest_rsi = rsi.iloc[-1] if not pd.isna(rsi.iloc[-1]) else 50

                # Bollinger Bands for price levels
                upper_bb, middle_bb, lower_bb = TechnicalIndicators.bollinger_bands(close_prices)
                latest_upper = upper_bb.iloc[-1] if not pd.isna(upper_bb.iloc[-1]) else close_price * 1.02
                latest_middle = middle_bb.iloc[-1] if not pd.isna(middle_bb.iloc[-1]) else close_price
                latest_lower = lower_bb.iloc[-1] if not pd.isna(lower_bb.iloc[-1]) else close_price * 0.98

                # Support and resistance levels
                recent_high = high_prices.tail(5).max()
                recent_low = low_prices.tail(5).min()

                # Average True Range (ATR) for volatility-based stop loss
                atr = TechnicalIndicators.average_true_range(high_prices, low_prices, close_prices)
                latest_atr = atr.iloc[-1] if not pd.isna(atr.iloc[-1]) else close_price * 0.02

                # Calculate buy price (entry point)
                # Use lower Bollinger Band or recent support, adjusted for RSI.
                # Goal: get fills at better-than-close prices; avoid unfilled orders
                #       in bullish markets where CANSLIM stocks rarely drop to close.
                if latest_rsi < 30:  # Oversold — deep discount
                    buy_price = min(close_price * 0.98, latest_lower)
                elif latest_rsi < 50:  # Mild weakness — moderate discount
                    buy_price = min(close_price * 0.99, latest_middle * 0.98)
                else:  # Normal or strong — slight discount for better entry + fill
                    buy_price = min(close_price * 0.995, latest_middle * 0.99)

                buy_price = max(buy_price, recent_low * 0.99)  # Don't go below recent support
                buy_price = round(buy_price, 2)

                # [MODIFIED] Regime-dependent entry strategy
                # Bull Market: Aggressive entry — order triggers near yesterday's close price
                #   (market hasn't opened yet; the smart order fires when price >= trigger).
                # Other Markets: Conservative entry (Buy at Limit/Support) to reduce risk.
                regime = regime_data.get('regime', 'normal')

                if regime == 'bull':
                    # In pre-market mode OHLCV for the target date is not available yet.
                    # Smart order trigger: 股价 <= buy_price(触发买入)
                    # Problem: stock may gap up 3-8% at open → price never drops to close_price
                    #          → order never fires.
                    # Solution: set buy_price above close by an ATR-estimated gap, capped well
                    #           below the daily limit-up to avoid chasing parabolic moves.
                    #
                    # ChiNext (300/301) / STAR (688/689): daily limit = ±20%, cap gap at 13%.
                    # 北交所 (±30%) takes the same wide cap. Main board: ±10%, cap gap at 7%.
                    # The band itself comes from the shared table, so 689 cannot be missed.
                    max_gap_pct   = 0.13 if board_band(symbol) >= 0.20 else 0.07
                    min_gap_pct   = 0.02  # at least 2% above close so the trigger always fires

                    # Use 0.5×ATR as the expected single-session gap move.
                    atr_gap = latest_atr * 0.5
                    gap_pct = atr_gap / close_price if close_price > 0 else min_gap_pct
                    gap_pct = max(min_gap_pct, min(gap_pct, max_gap_pct))

                    buy_price = round(close_price * (1 + gap_pct), 2)

                else:
                    # Use the calculated buy_price (RSI/BB/Support based)
                    # Ensure it's not higher than yesterday's close in Bear market
                    if regime == 'bear':
                        buy_price = min(buy_price, close_price * 0.99)
                    
                    # If SSE is strongly bullish (>0.5%) even in normal regime,
                    # apply a mild gap-up so orders still fill. CANSLIM stocks in
                    # a rising market rarely drop to their previous close.
                    sse_change = _get_sse_change_pct(base_date) if base_date else None
                    if sse_change is not None and sse_change > 0.5:
                        max_gap = 0.03 if board_band(symbol) >= 0.20 else 0.02  # mild 2-3% gap
                        buy_price = round(close_price * (1 + max_gap), 2)
                        logger.debug(f"{symbol}: bullish SSE ({sse_change:+.1f}%), "
                                     f"gap-up entry: {buy_price}")

                # Use pre-calculated regime ratios
                # stop_loss_ratio and take_profit_ratio are already set outside the loop
                
                # Calculate sell take-profit price
                sell_take_profit = round(buy_price * (1 + take_profit_ratio), 2)
                
                # Calculate sell stop-loss price
                sell_stop_loss = round(buy_price * (1 - stop_loss_ratio), 2)

                # Calculate position size (buy quantity)
                # Use dynamic rank-weighted portfolio allocation for ts_daily to maximize gains
                position_sizing = strategy_config.get('position_sizing', {})
                position_sizing.get('max_position_pct', 0.15)
                equal_weight = position_sizing.get('equal_weight', True)

                if remaining_slots <= 0 or remaining_cash <= 0:
                    logger.info(f"Skip {symbol}: no remaining cash/slots for new positions.")
                    skipped_buy_orders.append({
                        "symbol": symbol,
                        "name": latest.get('name', ''),
                        "buy_price": buy_price,
                        "remaining_cash": remaining_cash,
                        "skip_reason": "no_remaining_cash_or_slots"
                    })
                    continue

                is_star_chinext = symbol.startswith('3') or symbol.startswith('688')
                min_qty = 200 if is_star_chinext else 100

                position_sizing_enabled = os.getenv('POSITION_SIZING_ALGORITHM', 'true').lower() in ('true', '1', 'yes')

                is_held = False
                if held_symbols:
                    clean_sym = symbol.split('.')[0] if symbol else ''
                    is_held = clean_sym in held_symbols or symbol in held_symbols

                if is_held:
                    # Stock already held — skip BUY (buy_quantity=0). The engine's
                    # smart_orders "adjusted" path (lines ~888-947) will still
                    # boost TP/SL for re-picked holdings. Cash is freed for
                    # non-held picks below.
                    buy_quantity = 0
                    logger.info(f"Symbol {symbol} is already held, assigning 0 buy_quantity to preserve cash.")
                else:
                    if position_sizing_enabled:
                        # Sizing (see _slot_notional): the base is INITIAL capital unless
                        # REVIEW_COMPOUND_SIZING is on, in which case it grows with the cash
                        # actually available; the divisor is the position cap unless
                        # FLOW_SIZE_SLOTS says how many names the run really holds.
                        effective_slot_cash = _slot_notional(initial_cash, sizing_cash_base, max_positions)
                    else:
                        # Disable sizing limits — distribute ALL remaining cash evenly across remaining slots
                        effective_slot_cash = float(remaining_cash) / max(1, remaining_slots)

                    if (effective_slot_cash / buy_price) >= min_qty:
                        buy_quantity = (int(effective_slot_cash / buy_price) // min_qty) * min_qty
                    elif (effective_slot_cash * 2 / buy_price) >= min_qty:
                        buy_quantity = (int(effective_slot_cash * 2 / buy_price) // min_qty) * min_qty
                    elif (remaining_cash / buy_price) >= min_qty:
                        buy_quantity = min_qty
                    else:
                        logger.info(
                            f"Skip {symbol}: remain cash not enough for buy MIN_QUANTITY (qty=0, min={min_qty}) "
                            f"for buy_price={buy_price:.2f}, remaining_cash={remaining_cash:.2f}."
                        )
                        skipped_buy_orders.append({
                            "symbol": symbol,
                            "name": latest.get('name', ''),
                            "buy_price": buy_price,
                            "remaining_cash": remaining_cash,
                            "skip_reason": "insufficient_cash_for_min_qty"
                        })
                        continue
                        
                    if buy_quantity * buy_price > remaining_cash:
                        buy_quantity = (int(remaining_cash / buy_price) // min_qty) * min_qty
                        if buy_quantity < min_qty:
                            logger.info(f"Skip {symbol}: adjusted qty=0 due to remaining_cash={remaining_cash:.2f}")
                            skipped_buy_orders.append({
                                "symbol": symbol,
                                "name": latest.get('name', ''),
                                "buy_price": buy_price,
                                "remaining_cash": remaining_cash,
                                "skip_reason": "adjusted_qty_below_min_due_to_cash"
                            })
                            continue

                    # Liquidity gates (both opt-in, both off by default).
                    #
                    # `latest` is the last row up to base_date — the target_date-1 close, the same
                    # row the picker saw — so a name's turnover here is the PREVIOUS session's and
                    # nothing from the target session leaks into the sizing.
                    #
                    #   FLOW_MIN_ADV=<yuan>      skip a name whose prior-session turnover is below
                    #                            this. A desk trades liquid names, not every name
                    #                            that scores well.
                    #   FLOW_MAX_ADV_PCT=<frac>  cap the ticket at this share of that turnover. A
                    #                            ticket that is 10%+ of a session's turnover cannot
                    #                            fill at the open, whatever the model says.
                    _min_adv = 0.0
                    _max_adv_pct = 0.0
                    try:
                        _min_adv = float(os.getenv('FLOW_MIN_ADV') or 0)
                        _max_adv_pct = float(os.getenv('FLOW_MAX_ADV_PCT') or 0)
                    except ValueError:
                        logger.warning(
                            f"FLOW_MIN_ADV={os.getenv('FLOW_MIN_ADV')!r} / "
                            f"FLOW_MAX_ADV_PCT={os.getenv('FLOW_MAX_ADV_PCT')!r} — not numbers, ignored")
                        _min_adv = _max_adv_pct = 0.0

                    if _min_adv > 0 or _max_adv_pct > 0:
                        _adv = latest.get('amount') if hasattr(latest, 'get') else None
                        if not _adv:
                            try:
                                _adv = float(latest.get('volume', 0) or 0) * float(buy_price)
                            except (TypeError, ValueError):
                                _adv = 0.0
                        _adv = float(_adv or 0.0)

                        if _min_adv > 0 and _adv < _min_adv:
                            logger.info(f"Skip {symbol}: ADV ¥{_adv:,.0f} below FLOW_MIN_ADV ¥{_min_adv:,.0f}")
                            skipped_buy_orders.append({
                                "symbol": symbol,
                                "name": latest.get('name', ''),
                                "buy_price": buy_price,
                                "remaining_cash": remaining_cash,
                                "skip_reason": "below_min_adv",
                                "adv": round(_adv, 2)
                            })
                            continue

                        if _max_adv_pct > 0 and _adv > 0:
                            _cap_qty = (int(_adv * _max_adv_pct / buy_price) // min_qty) * min_qty
                            if _cap_qty < buy_quantity:
                                logger.info(f"Liquidity cap {symbol}: qty {buy_quantity} -> {_cap_qty} "
                                            f"(<= {_max_adv_pct:.0%} of ADV ¥{_adv:,.0f})")
                                buy_quantity = _cap_qty
                                if buy_quantity < min_qty:
                                    logger.info(f"Skip {symbol}: liquidity cap below MIN_QUANTITY "
                                                f"(ADV ¥{_adv:,.0f}, max {_max_adv_pct:.0%})")
                                    skipped_buy_orders.append({
                                        "symbol": symbol,
                                        "name": latest.get('name', ''),
                                        "buy_price": buy_price,
                                        "remaining_cash": remaining_cash,
                                        "skip_reason": "insufficient_liquidity",
                                        "adv": round(_adv, 2)
                                    })
                                    continue

                # Calculate expected metrics
                potential_gain_pct = ((sell_take_profit - buy_price) / buy_price) * 100
                potential_loss_pct = ((sell_stop_loss - buy_price) / buy_price) * 100
                risk_reward_ratio = abs(potential_gain_pct / potential_loss_pct) if potential_loss_pct != 0 else 0

                if not is_held:
                    # Update remaining cash/slots using this order's planned value
                    used_value = buy_price * buy_quantity
                    remaining_cash = max(0.0, remaining_cash - used_value)
                    remaining_slots = max(0, remaining_slots - 1)

                # Create smart order
                smart_order = {
                    'symbol': symbol,
                    'name': latest.get('name', ''),
                    'analysis_date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    'current_price': round(close_price, 2),
                    'buy_price': buy_price,
                    'sell_take_profit_price': sell_take_profit,
                    'sell_stop_loss_price': sell_stop_loss,
                    'buy_quantity': buy_quantity,
                    'position_value': round(buy_price * buy_quantity, 2),
                    'technical_indicators': {
                        'rsi': round(latest_rsi, 2),
                        'bb_position': round((close_price - latest_lower) / (latest_upper - latest_lower) * 100, 2),
                        'atr': round(latest_atr, 2),
                        'recent_high': round(recent_high, 2),
                        'recent_low': round(recent_low, 2)
                    },
                    'risk_metrics': {
                        'potential_gain_pct': round(potential_gain_pct, 2),
                        'potential_loss_pct': round(potential_loss_pct, 2),
                        'risk_reward_ratio': round(risk_reward_ratio, 2),
                        'position_risk_pct': round((buy_quantity * buy_price / initial_cash) * 100, 2)
                    },
                    'market_data': {
                        'turnover_rate': round(float(latest.get('turnover_rate', 0)), 2),
                        'volume_ratio': round(float(latest.get('volume_ratio', 1)), 2),
                        'pe': round(float(latest.get('pe', 0)), 2)
                    }
                }

                smart_orders.append(smart_order)
                _new_entries += 1

                logger.info(
                    f"✓ {symbol}: Buy@{buy_price:.2f} → TP@{sell_take_profit:.2f} / "
                    f"SL@{sell_stop_loss:.2f}, Qty={buy_quantity}, "
                    f"R/R={risk_reward_ratio:.2f}, remaining_cash={remaining_cash:.2f}, "
                    f"remaining_slots={remaining_slots}"
                )

            except Exception as e:
                logger.error(f"Failed to analyze {symbol}: {str(e)}")
                continue

        # Prepare result
        app_available_cash = current_cash if current_cash is not None else initial_cash
        total_new_BUY_orders = len(smart_orders)
        total_new_BUY_orders_cash = sum(order.get('position_value', 0) for order in smart_orders)
        
        # Determine no_use_all_app_available_cash_reason
        if remaining_cash == 0:
            no_use_all_app_available_cash_reason = "Fully allocated available cash."
        else:
            reasons = []
            if remaining_slots <= 0:
                reasons.append("All position slots filled.")
            
            # Check if any stocks were skipped due to cash
            skipped_reasons = set(o['skip_reason'] for o in skipped_buy_orders)
            if 'insufficient_cash_for_min_qty' in skipped_reasons or 'adjusted_qty_below_min_due_to_cash' in skipped_reasons:
                reasons.append(f"Remaining cash (¥{remaining_cash:.2f}) is less than the minimum lot size required for remaining stocks.")
                
            # Check if any stocks were already held
            if any(o.get('buy_quantity', 0) == 0 for o in smart_orders):
                reasons.append("Some target stocks are already held in the portfolio.")
                
            if not reasons:
                reasons.append(f"Remaining cash (¥{remaining_cash:.2f}) is less than the minimum lot size required for remaining stocks.")
                
            no_use_all_app_available_cash_reason = " ".join(reasons)

        result = {
            'analysis_date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'target_trading_date': target_trading_date,
            'market_pattern': market_pattern,
            'base_date': base_date,
            'target_trading_date': target_trading_date,
            'portfolio_config': {
                'initial_cash': initial_cash,
                'current_available_cash': float(app_available_cash - total_new_BUY_orders_cash),
                'max_positions': max_positions,
                'total_allocated': float(total_new_BUY_orders_cash)
            },
            'regime_data': regime_data,
            'app_available_cash': app_available_cash,
            'total_new_BUY_orders': total_new_BUY_orders,
            'total_new_BUY_orders_cash': total_new_BUY_orders_cash,
            'no_use_all_app_available_cash_reason': no_use_all_app_available_cash_reason,
            'skipped_buy_orders': skipped_buy_orders,
            'smart_orders': smart_orders
        }

        if not output_file:
            output_dir = config_manager.get('reporting.output_dir', './backtest_results')
            Path(output_dir).mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            output_file = os.path.join(output_dir, f'smart_orders_{timestamp}.json')
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        logger.info(f"Generated {len(smart_orders)} smart orders, saved to {output_file}")

        # Print summary
        logger.info("Smart Orders Summary:")
        logger.info(f"Market Pattern: {market_pattern}")
        logger.info(f"Total Capital: ¥{initial_cash:,.2f}")
        logger.info(f"Total Allocated: ¥{result['portfolio_config']['total_allocated']:,.2f}")
        logger.info(f"Generated {len(smart_orders)} Smart Orders:")

        for order in smart_orders:
            logger.info(f"{order['symbol']} - {order['name']}")
            logger.info(f"  Current Price: ¥{order['current_price']}")
            logger.info(f"  Buy Price: ¥{order['buy_price']}")
            logger.info(f"  Take Profit: ¥{order['sell_take_profit_price']} (+{order['risk_metrics']['potential_gain_pct']}%)")
            logger.info(f"  Stop Loss: ¥{order['sell_stop_loss_price']} ({order['risk_metrics']['potential_loss_pct']}%)")
            logger.info(f"  Quantity: {order['buy_quantity']} shares (¥{order['position_value']:,.2f})")
            logger.info(f"  Risk/Reward: {order['risk_metrics']['risk_reward_ratio']:.2f}")

        return result

    except IBacktestError:
        raise
    except Exception as e:
        raise IBacktestError(f"Order analysis failed: {str(e)}")


def main():
    """Main CLI entry point."""
    # .env sections are resolved by engine.py for a backtest (and it marks the
    # environment). A standalone/live `python -m backtest.cli` has no such resolution:
    # drop any MAX_POS_* that only exists inside a strategy section, so a strategy's
    # concentrated book size can never leak into real-money sizing.
    try:
        from .utils.strategy_env import scope_out_section_sizing
        _dropped = scope_out_section_sizing()
        if _dropped:
            logger.info(f"Ignoring strategy-section sizing in a standalone run: {', '.join(_dropped)}")
    except Exception as e:  # never let config hygiene stop an order computation
        logger.warning(f"Could not scope .env section sizing: {e}")

    parser = create_parser()
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        return

    try:
        if args.command == 'pick':
            # Pick top 10 stocks for next trading date
            pick_next_trading_date_stocks(
                config_path=args.config if hasattr(args, 'config') else None,
                output_file=args.output if hasattr(args, 'output') else None,
                base_date=args.date if hasattr(args, 'date') else None
            )

        elif args.command == 'analyze':
            # Analyze stocks and generate smart orders
            symbols = args.symbols.split(',') if args.symbols else []
            analyze_stocks_and_generate_orders(
                stocks_file=args.stocks_file if hasattr(args, 'stocks_file') else None,
                symbols=symbols,
                config_path=args.config if hasattr(args, 'config') else None,
                output_file=args.output if hasattr(args, 'output') else None,
                initial_cash=args.initial_cash if hasattr(args, 'initial_cash') else None,
                remaining_slots=args.remaining_slots if hasattr(args, 'remaining_slots') else None,
                base_date=args.date if hasattr(args, 'date') else None,
                held_symbols=args.held_symbols.split(',') if hasattr(args, 'held_symbols') and args.held_symbols else None,
                current_cash=args.current_cash if hasattr(args, 'current_cash') else None
            )

        elif args.command == 'config':
            if args.config_action == 'create':
                create_default_config(args.output)
            elif args.config_action == 'validate':
                validate_config_file(args.config_file)
            else:
                parser.print_help()

        elif args.command == 'version':
            show_version()

        else:
            parser.print_help()

    except IBacktestError as e:
        logger.error(f"Error: {e}")
        raise e
        sys.exit(1)
    except KeyboardInterrupt:
        logger.error("Backtest interrupted by user")
        sys.exit(1)
    except Exception as e:
        logger.error(f"Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == '__main__':
    main()
