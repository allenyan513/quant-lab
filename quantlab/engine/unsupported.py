"""第二、三层接口的名单（PRD 6.2 节）。策略调到这些名字时抛 NotSupported，说清楚是哪个接口、属于哪一层。

QCAlgorithm.__getattr__ 查这张表：名字在表里就抛 NotSupported，不在就是普通的 AttributeError。
加一个名字就是在下面加一行。
"""
from quantlab.contracts.errors import NotSupported

_TIER2 = """
set_holdings market_order limit_order stop_market_order stop_limit_order limit_if_touched_order market_on_open_order
market_on_close_order trailing_stop_order combo_market_order combo_limit_order order submit_order_request liquidate
portfolio transactions brokerage set_brokerage_model set_security_initializer set_warm_up warm_up
on_order_event on_assignment_order_event on_margin_call on_margin_call_warning on_splits on_dividends on_delistings
on_symbol_changed_events on_brokerage_message on_brokerage_disconnect on_brokerage_reconnect
sma ema rsi macd bb atr adx aroon cci mfi obv roc std vwap kama tema dema wma lwma hma alma trix willr stoch
momp mom logr apo ppo ichimoku keltner_channels donchian_channel max min sum variance beta alpha sharpe_ratio
indicator_history register_indicator warm_up_indicator consolidate resolve_consolidator subscription_manager
add_alpha set_alpha insight_manager insights emit_insights set_portfolio_construction set_execution add_risk_management
set_risk_management set_universe_selection add_universe_selection framework_universe
set_benchmark_model set_fee_model set_slippage_model set_fill_model set_buying_power_model set_margin_model
set_settlement_model set_risk_free_interest_rate_model risk_free_interest_rate_model
train schedule_train download
"""

_TIER3 = """
add_option add_option_contract add_future add_future_contract add_future_option add_future_option_contract
add_index add_index_option add_index_option_contract add_forex add_crypto add_crypto_future add_cfd add_data
add_security option_chain option_chain_provider future_chain_provider add_universe_options
set_account_currency account_currency
"""

TIER: dict[str, int] = {**{n: 2 for n in _TIER2.split()}, **{n: 3 for n in _TIER3.split()}}


def check(name: str) -> None:
    """名字在名单里就抛 NotSupported。"""
    tier = TIER.get(name)
    if tier:
        raise NotSupported(name, tier)
