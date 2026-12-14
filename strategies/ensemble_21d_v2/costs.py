"""Trading costs for research_06_costs.ipynb: what the trades of a finished backtest would cost under other slippage.

The engine charges every fill 5 bps (0.05%) of the open price, whatever the stock. A stock that trades a few million
dollars a day costs more to buy at the open than one that trades billions: its bid-ask spread is wider. The engine
cannot charge this strategy a slippage of its own yet (its stocks come from the features, not from added securities,
so the broker uses its default), so the research charges the difference after the fact: equity_at_cost."""
from quantlab.strategy import np, pd

ENGINE_BPS = 5.0                                       # what the backtest already paid on every fill


def liquidity_bps(adv: pd.Series) -> pd.Series:
    """Half a guessed bid-ask spread, in bps: 5 for a stock that trades $100M a day, growing as 1 / the square root of
    its dollar volume ($25M -> 10, $4M -> 25), never under 2 or over 50; 50 where the dollar volume is unknown. A rough
    usual rule, not measured: spreads widen as trading thins."""
    v = adv.where(adv > 0)
    return (5.0 * np.sqrt(1e8 / v)).clip(2.0, 50.0).fillna(50.0)


def equity_at_cost(equity: pd.Series, fills: pd.DataFrame, bps: pd.Series) -> pd.Series:
    """The equity curve had each fill paid `bps` (one per fill, aligned with `fills`) instead of the engine's 5 bps.
    The extra cost of each day's fills is taken from that day's equity and compounds from there; the sizes the
    strategy chose are kept (a second-order difference: with less money it would have bought slightly less)."""
    extra = (fills["quantity"] * fills["price"]).abs() * (bps - ENGINE_BPS) / 10_000
    per_day = extra.groupby(pd.to_datetime(fills["day"])).sum().reindex(equity.index, fill_value=0.0)
    return equity * (1 - per_day / equity).cumprod()
