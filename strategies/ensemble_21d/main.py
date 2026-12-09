# region imports
from AlgorithmImports import *
from ensemble import FEATURES, Ensemble

# endregion

H = 21                          # horizon: the label is the rank of the return over the next 21 trading days
FIRST = "2008-01-02"            # earliest rating day trained on (the daily features grid starts here)
EVERY = 5                       # one rating day in five (neighbouring days' answers overlap); phases 0..4 averaged


class Ensemble21dAlpha(AlphaModel):
    """Step 1, alpha: every trading day, score the day's universe with the newest yearly model (ensemble.py: LightGBM +
    logistic regression, trained inside this backtest on answers already known) and emit an UP insight for each stock
    in the top `top` share. Each insight lasts `hold_days` calendar days (about 21 trading days), so a pick is held
    for about four weeks unless it is picked again, which extends it.

    algorithm.features() gives only the newest rating day visible now, and orders fill at the next open: nothing from
    the future is used."""

    def __init__(self, top: float = 0.10, hold_days: int = 30):
        self.top = top
        self.hold = timedelta(days=hold_days)
        self.last = None

    def update(self, algorithm, data):
        if "ensemble" not in algorithm.models:         # a backtest that starts after January: train on its first day
            algorithm.retrain()
            if "ensemble" not in algorithm.models:
                return []                              # no answers known yet to learn from
        x = algorithm.features(names=FEATURES, grid="D")
        if x.empty:
            return []
        day = x["date"].iloc[0]
        if day == self.last:
            return []                                  # no new rating day yet
        self.last = day
        key = algorithm.models.latest_info("ensemble")["key"]
        score = pd.Series(algorithm.models.latest("ensemble").predict(x), index=x.index)
        picks = score[score.rank(pct=True) > 1 - self.top]
        return [Insight.price(s, self.hold, InsightDirection.UP, magnitude=float(v), source_model=key)
                for s, v in picks.items()]


FREE_CASH = 0.0025          # same margin as PortfolioTarget.percent (FREE_PORTFOLIO_VALUE_PERCENTAGE in the engine)
# No new target below $1, the universe's own price floor. A bad close in the data (KS at $0.0045 on 2018-11-06, VVC at
# $0.03 on 2019-02-04, around their mergers) otherwise sized a slot into ~1 million shares, which the engine then valued
# at the last good close: the book showed millions that were never there, and the next day's targets were sized on it.
MIN_PRICE = 1.0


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
                if not math.isfinite(price) or price < MIN_PRICE:
                    continue                                 # no (sane) price: no target, like PortfolioTarget.percent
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

    From the research in research.ipynb (this folder, step 6c): the 7-day signal is eaten by costs, 21 days balances
    signal and turnover best, and the ensemble is steadier than LightGBM alone.

    The four steps (quantlab/engine/framework.py):
      1. Alpha                    Ensemble21dAlpha (above): daily UP insights for the top share, lasting hold_days
      2. Portfolio construction   BandedEqualWeighting (above): every stock with a live insight gets the same weight
                                  (the union of the last ~21 trading days' picks); a holding within `band` of its
                                  target is not traded, to avoid hundreds of tiny orders a day
      3. Risk management          MaximumSecurityWeight(max_weight); no stop loss (the research had none)
      4. Execution                ImmediateExecutionModel: orders fill at the next open

    Every January (and on the first day) it trains a new model inside the backtest (retrain, ensemble.py), on rows whose
    21-day answer was already known, so every score is out of sample. Needs the dev dependencies (lightgbm, scikit-learn).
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
        spy = self.add_equity("SPY").symbol
        top = float(self.get_parameter("top", 0.10))
        hold_days = int(self.get_parameter("hold_days", 30))
        max_weight = float(self.get_parameter("max_weight", 0.1))
        band = float(self.get_parameter("band", 0.5))
        self.train(self.date_rules.year_start(spy), self.time_rules.at(9, 0), self.retrain)   # every January
        self.set_alpha(Ensemble21dAlpha(top, hold_days))                         # 1. alpha
        self.set_portfolio_construction(BandedEqualWeighting(band))             # 2. portfolio construction
        self.add_risk_management(MaximumSecurityWeight(max_weight))              # 3. risk management
        self.set_execution(ImmediateExecutionModel())                            # 4. execution

    def retrain(self):
        """A new yearly model: for each phase, the rows whose 21-day answer is already known (training_data leaves out
        the newest 21 rating days), one rating day in five; the same cut as research's walk_forward."""
        model, described = Ensemble(), None
        for phase in range(EVERY):
            data = self.training_data(FEATURES, Label.forward_rank(H), grid="D", first=FIRST, every=EVERY, phase=phase)
            if len(data.y) == 0:
                continue
            model.fit_phase(data.x, data.y)
            if described is None:
                described = data                       # the json describes phase 0 (the others differ only in phase)
        if described is None:
            return
        key = self.models.save("ensemble", model, described, phases=len(model.lgbm))
        self.log(f"{self.time.date()}: trained {key} ({len(model.lgbm)} phases), rating days to {described.last}")
