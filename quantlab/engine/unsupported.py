"""List of interfaces in layers 2 and 3 not yet implemented (the account and market orders and the four-step framework were implemented on 2026-11-26: brokerage.py, framework.py). A strategy that calls one of these names gets NotSupported, saying which interface it is and which layer it belongs to.

QCAlgorithm.__getattr__ looks up this table: a name in the table raises NotSupported, a name not in it is an ordinary AttributeError.
To add a name, add a line below.
"""
from quantlab.contracts.errors import NotSupported

_TIER2 = """
limit_order stop_market_order stop_limit_order limit_if_touched_order market_on_close_order trailing_stop_order
combo_market_order combo_limit_order submit_order_request brokerage set_brokerage_model set_warm_up warm_up
on_assignment_order_event on_margin_call on_margin_call_warning on_splits on_dividends on_delistings
on_symbol_changed_events on_brokerage_message on_brokerage_disconnect on_brokerage_reconnect sma ema rsi macd bb
atr adx aroon cci mfi obv roc std vwap kama tema dema wma lwma hma alma trix willr stoch momp mom logr apo ppo
ichimoku keltner_channels donchian_channel max min sum variance beta alpha sharpe_ratio indicator_history
register_indicator warm_up_indicator consolidate resolve_consolidator subscription_manager insight_manager
insights framework_universe set_benchmark_model set_fee_model set_slippage_model set_fill_model
set_buying_power_model set_margin_model set_settlement_model set_risk_free_interest_rate_model
risk_free_interest_rate_model train schedule_train download
"""

_TIER3 = """
add_option add_option_contract add_future add_future_contract add_future_option add_future_option_contract
add_index add_index_option add_index_option_contract add_forex add_crypto add_crypto_future add_cfd add_data
add_security option_chain option_chain_provider future_chain_provider add_universe_options
set_account_currency account_currency
"""

TIER: dict[str, int] = {**{n: 2 for n in _TIER2.split()}, **{n: 3 for n in _TIER3.split()}}


def check(name: str) -> None:
    """Raise NotSupported if the name is in the list."""
    tier = TIER.get(name)
    if tier:
        raise NotSupported(name, tier)
