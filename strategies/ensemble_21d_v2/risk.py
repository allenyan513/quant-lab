"""Step 3 of ensemble_21d_v2, risk (research_05_risk.ipynb): stops and a sector cap on single stocks, and overlays that
set how much of the equity is invested.

Two kinds, by what they act on:
  - risk management models (StopLoss, SectorCap): the framework's step 3. They see the portfolio's targets every
    day and may sell a stock or shrink a sector. A stock StopLoss sells goes into `stops`, shared with the alpha
    (Ensemble21dSignalAlpha), which drops it from its list and does not buy it again for a while. Otherwise the alpha
    would keep saying "hold" and the portfolio would buy it back the next day. QC's risk models cancel the stock's
    insights for the same reason.
  - exposure overlays (VolTarget, MarketFilter, DrawdownCut): they say what share of the equity to invest (1.0 =
    all). SignalWeighting (portfolio.py) asks them at every close and sizes everything to that share. Scaling the
    targets in step 3 instead would fight the band rule: the portfolio would keep the old size, and step 3 would
    shrink it again every day. Each overlay moves in steps, and SignalWeighting rebalances fully when the share
    changes."""
from AlgorithmImports import PortfolioTarget, RiskManagementModel, math, np


class StopLoss(RiskManagementModel):
    """Sell a holding once it is down `loss` (0.15 = 15%): from its average cost, or, with trailing=True, from its
    highest close since it was bought (a trailing stop). The stock goes into `stops` (stock -> the day), so the alpha
    drops it. QC's MaximumDrawdownPercentPerSecurity and TrailingStopRiskManagementModel, with QC's default of 5%
    widened: these stocks move 2-3% a day, and the forecast is for 21 trading days."""

    def __init__(self, stops: dict, loss: float = 0.15, trailing: bool = False):
        self.stops, self.loss, self.trailing = stops, abs(loss), trailing
        self.peak = {}                                       # stock -> highest close since it was bought (trailing)

    def manage_risk(self, algorithm, targets):
        out = []
        held = {s: h for s, h in algorithm.portfolio.holdings().items() if h.quantity > 0}
        for s in [s for s in self.peak if s not in held]:
            del self.peak[s]                                 # sold: forget its peak
        for s, h in held.items():
            price = h.price
            if not math.isfinite(price) or price <= 0:
                continue
            if self.trailing:
                self.peak[s] = max(self.peak.get(s, price), price)
                drop = price / self.peak[s] - 1
            else:
                drop = h.unrealized_profit_percent
            if drop <= -self.loss:
                out.append(PortfolioTarget(s, 0, tag=f"risk: down {-drop:.0%} from {'its peak' if self.trailing else 'cost'}"))
                self.stops[s] = algorithm.time.date()
        return out


class SectorCap(RiskManagementModel):
    """No sector above `limit` of the equity (0.25 = 25%), as QC's MaximumSectorExposureRiskManagementModel (default
    20%). When a sector's targets add up to more, the buys into it (targets above what is held) are cut first, then all
    of it, in proportion: so a new pick does not make every holding of the sector trade a few shares. The sector is the
    one known at the time (FMP's sector, as Morningstar codes); a stock with none is not capped."""

    def __init__(self, limit: float = 0.25):
        self.limit = limit
        self.sector = {}                                     # stock -> sector code, looked up once

    def manage_risk(self, algorithm, targets):
        if not targets:
            return []
        missing = [t.symbol for t in targets if t.symbol not in self.sector]
        if missing:
            for s, f in zip(missing, algorithm.fundamentals(missing), strict=True):
                code = f.asset_classification.morningstar_sector_code if f is not None else float("nan")
                self.sector[s] = code if math.isfinite(code) else None
        cap = self.limit * algorithm.portfolio.total_portfolio_value
        groups = {}
        for t in targets:
            if self.sector[t.symbol] is not None and t.quantity > 0:
                groups.setdefault(self.sector[t.symbol], []).append(t)
        out = []
        for ts in groups.values():
            price = {t.symbol: algorithm.portfolio[t.symbol].price for t in ts}
            total = sum(t.quantity * price[t.symbol] for t in ts)
            if total <= cap:
                continue
            held = {t.symbol: max(algorithm.portfolio[t.symbol].quantity, 0) for t in ts}
            added = sum(max(t.quantity - held[t.symbol], 0) * price[t.symbol] for t in ts)
            excess = total - cap
            if added >= excess:                              # cutting the buys is enough
                keep = 1 - excess / added
                out += [PortfolioTarget(t.symbol, held[t.symbol] + math.trunc((t.quantity - held[t.symbol]) * keep),
                                        tag="risk: sector cap") for t in ts if t.quantity > held[t.symbol]]
            else:                                            # no buys, or not enough: shrink the whole sector
                keep = cap / total
                out += [PortfolioTarget(t.symbol, math.trunc(t.quantity * keep), tag="risk: sector cap") for t in ts]
        return out


class VolTarget:
    """Invest `target` / the strategy's own volatility (annualized, over the last `window` days), at most all of the
    equity: a calm market keeps everything invested, a wild one invests less (volatility-managed portfolios; Barroso
    and Santa-Clara 2015 on momentum crashes, Moreira and Muir 2017). The volatility is of the fully invested strategy:
    each day's return divided by the share invested the day before, so cutting the exposure does not feed back into it.
    The share moves in steps of `step` (0.1) and never goes below `floor`."""

    def __init__(self, target: float = 0.20, window: int = 60, step: float = 0.1, floor: float = 0.2):
        self.target, self.window, self.step, self.floor = target, window, step, floor
        self.returns = []
        self.last = None                                     # (equity, share invested) at the previous close

    def level(self, algorithm) -> float:
        equity = algorithm.portfolio.total_portfolio_value
        invested = algorithm.portfolio.total_holdings_value / equity if equity > 0 else 0.0
        if self.last and self.last[1] > 0.2:                 # mostly invested yesterday: today's return tells the volatility
            self.returns.append((equity / self.last[0] - 1) / self.last[1])
        self.last = (equity, invested)
        if len(self.returns) < self.window:
            return 1.0
        vol = float(np.std(self.returns[-self.window:])) * math.sqrt(252)
        share = min(1.0, self.target / vol) if vol > 0 else 1.0
        return max(self.floor, round(share / self.step) * self.step)


class MarketFilter:
    """Invest `low` (0.5) of the equity while SPY closes below its `days`-day average, all of it otherwise: a plain
    trend rule on the market."""

    def __init__(self, spy, low: float = 0.5, days: int = 200):
        self.spy, self.low, self.days = spy, low, days

    def level(self, algorithm) -> float:
        bars = algorithm.history(self.spy, self.days)
        if len(bars) < self.days:
            return 1.0
        close = bars["close"].to_numpy()
        return self.low if close[-1] < close.mean() else 1.0


class DrawdownCut:
    """Sell everything once the equity is `limit` (0.15) below its highest close, stay out `out_days` trading days (21),
    then go back in and count the highest close again from there. QC's MaximumDrawdownPercentPortfolio(is_trailing=True)
    goes back in at once (its insights are cancelled, and the alpha's next ones buy again); waiting is the usual
    human version."""

    def __init__(self, limit: float = 0.15, out_days: int = 21):
        self.limit, self.out_days = limit, out_days
        self.peak = None
        self.waiting = 0                                     # trading days left out of the market

    def level(self, algorithm) -> float:
        equity = algorithm.portfolio.total_portfolio_value
        if self.waiting:
            self.waiting -= 1
            if not self.waiting:
                self.peak = equity                           # back in: count from here
            return 0.0 if self.waiting else 1.0
        self.peak = max(self.peak or equity, equity)
        if equity / self.peak - 1 <= -self.limit:
            self.waiting = self.out_days
            return 0.0
        return 1.0
