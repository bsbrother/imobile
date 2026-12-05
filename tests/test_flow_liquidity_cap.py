"""The liquidity cap: an order may not exceed a fixed share of the name's daily turnover.

Source-level assertions (the repo's convention for knobs that live inside the sizing loop):
the cap has to read FLOW_MAX_ADV_PCT, apply to the ticket rather than the slot, and use the row
the picker already saw — never the target session's turnover.
"""
import pathlib

CLI = (pathlib.Path(__file__).resolve().parents[1] / 'backtest' / 'cli.py').read_text()


def test_cap_is_off_by_default():
    assert "os.getenv('FLOW_MAX_ADV_PCT')" in CLI
    # default 0 => the gate does nothing unless the run asks for it
    assert "float(os.getenv('FLOW_MAX_ADV_PCT') or 0)" in CLI


def test_cap_applies_to_quantity_not_to_the_slot():
    assert "_cap_qty = (int(_adv * _max_adv_pct / buy_price) // min_qty) * min_qty" in CLI
    assert 'buy_quantity = _cap_qty' in CLI


def test_cap_uses_the_picker_row_not_the_target_session():
    # `latest` is stock_data.iloc[-1] with base_date = target_date - 1, so its turnover is the
    # previous session's. The gate must not fetch the target date's own row.
    assert 'latest.get(\'amount\')' in CLI
    assert 'get_stock_data(symbol, start_date, base_date)' in CLI


def test_cap_skips_rather_than_buys_a_too_small_size():
    assert '"skip_reason": "insufficient_liquidity"' in CLI
    assert 'Liquidity cap' in CLI

def test_min_adv_skips_illiquid_names():
    assert "os.getenv('FLOW_MIN_ADV')" in CLI
    assert '"skip_reason": "below_min_adv"' in CLI
