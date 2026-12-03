# region imports
from AlgorithmImports import *

# endregion

SCORES = "ensemble_21d_scores"         # data/mine/ensemble_21d_scores.parquet, made by build_scores.py


class Ensemble21dAlpha(AlphaModel):
    """Step 1, alpha: every trading day, take the newest day of ensemble scores in data/mine/ensemble_21d_scores
    (out-of-sample LightGBM + logistic regression ranks of the next 21 trading days, see build_scores.py) and emit an UP
    insight for each stock in the top `top` share. Each insight lasts `hold_days` calendar days (about 21 trading days),
    so a pick is held for about four weeks unless it is picked again, which extends it.

    The scores of a day are known after that day's close (no known_date in the table), so they are read the next time
    the framework runs and orders fill at the following open: nothing from the future is used."""

    def __init__(self, top: float = 0.10, hold_days: int = 30):
        self.top = top
        self.hold = timedelta(days=hold_days)
        self.last = None

    def update(self, algorithm, data):
        # algorithm.mine() attaches a Symbol to every row it returns, and this table returns all past days (millions of
        # rows), which made a 15-year backtest take hours. So read through the same point-in-time portal without
        # Symbols, keep only the newest day's picks, and turn just those ~240 sids into Symbols.
        s = algorithm._ctx.portal.mine(SCORES, ["rank_pct"])
        if s.empty:
            return []
        day = s["date"].max()
        if day == self.last:
            return []                                  # no new score day yet (weekend, holiday or end of the table)
        self.last = day
        sids = s.loc[(s["date"] == day) & (s["rank_pct"] > 1 - self.top), "sid"]
        symbols = [algorithm._ctx.symbol_of(int(sid)) for sid in sids]
        return [Insight.price(sym, self.hold, InsightDirection.UP) for sym in symbols if sym is not None]


FREE_CASH = 0.0025          # same margin as PortfolioTarget.percent (FREE_PORTFOLIO_VALUE_PERCENTAGE in the engine)


class BandedEqualWeighting(PortfolioConstructionModel):
    """Step 2, portfolio construction: equal weight like EqualWeightingPortfolioConstructionModel, but a stock already
    held is left alone while its share count is within `band` of its new target (0.5 = between half and one and a
    half times the target). Without this, every day's small change in the number of picks re-sized all ~600 holdings,
    about 290 orders a day, and the minimum fee of $1 per order cost about 4-5% a year.

    Targets are worked out here instead of through EqualWeightingPortfolioConstructionModel: that one calls
    PortfolioTarget.percent for each stock, which values the whole portfolio again every time (600 targets x 600
    holdings a day, and each price lookup scans every stock ever traded), so a 15-year backtest slowed down year by
    year. Here the portfolio is valued once per call. Nothing fills between the targets, so the shares are the same."""

    def __init__(self, band: float = 0.5):
        self.band = band

    def create_targets(self, algorithm, insights):
        latest = {}
        for i in insights:                                   # newest insight per stock, as the engine's model does
            cur = latest.get(i.symbol)
            if cur is None or (i.generated_time_utc or datetime.min) >= (cur.generated_time_utc or datetime.min):
                latest[i.symbol] = i
        up = [s for s, i in latest.items() if i.direction == InsightDirection.UP]
        out = []
        if up:
            each = algorithm.portfolio.total_portfolio_value * (1 - FREE_CASH) / len(up)   # valued once
            for s in up:
                price = algorithm.portfolio[s].price
                if not math.isfinite(price) or price <= 0:
                    continue                                 # no price: no target, like PortfolioTarget.percent
                want = math.trunc(each / price)
                have = algorithm.portfolio[s].quantity
                if want > 0 and have > 0 and abs(want - have) <= self.band * want:
                    want = have                              # close enough: keep what we hold, no order
                out.append(PortfolioTarget(s, want))
        keep = set(up)
        out += [PortfolioTarget(s, 0) for s in algorithm.portfolio.holdings() if s not in keep]   # no view: sell
        return out


class Ensemble21d(QCAlgorithm):
    """Ensemble 21d: buy the top 10% of the universe by an ensemble of LightGBM and logistic regression rankings of the
    next 21 trading days, and hold each pick about four weeks.

    From the topic 3 research (my_work steps 1-8): the 7-day signal is eaten by costs, 21 days balances signal and
    turnover best, and the ensemble is steadier than LightGBM alone.

    The four steps (quantlab/engine/framework.py):
      1. Alpha                    Ensemble21dAlpha (above): daily UP insights for the top share, lasting hold_days
      2. Portfolio construction   BandedEqualWeighting (above): every stock with a live insight gets the same weight
                                  (the union of the last ~21 trading days' picks); a holding within `band` of its
                                  target is not traded, to avoid hundreds of tiny orders a day
      3. Risk management          MaximumSecurityWeight(max_weight); no stop loss (the research had none)
      4. Execution                ImmediateExecutionModel: orders fill at the next open

    Before a backtest, build the scores once (about 20 minutes):
      uv run --with scikit-learn python strategies/ensemble_21d/build_scores.py
    Run it:  uv run ql backtest ensemble_21d
    Parameters (defaults in config.json; override with --param top=0.05):
      top          share of the universe to buy each day (0.10 = top 10%)
      hold_days    how long each insight lasts, in calendar days (30 = about 21 trading days)
      max_weight   the largest weight one stock may have
      band         leave a holding alone while it is within this share of its target (0.5)
      end          optional last day for a shorter test run, e.g. 2012-12-31
    """

    def initialize(self):
        self.set_start_date(2012, 1, 3)
        end = self.get_parameter("end", "")                                      # e.g. --param end=2012-12-31
        if end:
            self.set_end_date(*(int(x) for x in end.split("-")))
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        self.add_equity("SPY")
        top = float(self.get_parameter("top", 0.10))
        hold_days = int(self.get_parameter("hold_days", 30))
        max_weight = float(self.get_parameter("max_weight", 0.1))
        band = float(self.get_parameter("band", 0.5))
        self.set_alpha(Ensemble21dAlpha(top, hold_days))                         # 1. alpha
        self.set_portfolio_construction(BandedEqualWeighting(band))             # 2. portfolio construction
        self.add_risk_management(MaximumSecurityWeight(max_weight))              # 3. risk management
        self.set_execution(ImmediateExecutionModel())                            # 4. execution
