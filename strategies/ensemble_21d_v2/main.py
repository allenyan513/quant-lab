# region imports
import pickle

from AlgorithmImports import *
from alpha import Ensemble21dAlpha, Ensemble21dSignalAlpha
from ensemble import EVERY, FEATURES, FIRST, H, saved_key, train
from portfolio import BandedEqualWeighting, SignalWeighting, SlotPortfolio
from risk import DrawdownCut, MarketFilter, SectorCap, StopLoss, VolTarget

# endregion


class Ensemble21dV2(QCAlgorithm):
    """Ensemble 21d v2 (copied from ensemble_21d): rank the universe by an ensemble of LightGBM and logistic regression
    forecasts of the next 21 trading days; buy a stock when it enters the top 1%, hold it at least 30 days, and sell it
    once it is out of the top 10%. Size every holding by 1 / its 60-day volatility; trade daily; never borrow. Once the
    equity is 15% below its highest close, sell everything and stay out 21 trading days.
    This default is research_03's candidate H with research_05's drawdown cut R6 (research.ipynb has the index of the
    research, research_01 to _05).

    From the research in research.ipynb (this folder, step 6c): the 7-day signal is eaten by costs, 21 days balances
    signal and turnover best, and the ensemble is steadier than LightGBM alone.

    The files of this folder:
      main.py           this class: wires the four steps and trains the yearly model
      alpha.py          1. Alpha                    construction=signals (default): Ensemble21dSignalAlpha, buy / hold /
                                                    sell insights from its own list; otherwise Ensemble21dAlpha: daily
                                                    UP insights for the top share, lasting hold_days
      portfolio.py      2. Portfolio construction   construction=expiry: BandedEqualWeighting, every stock with a live
                                                    insight gets the same weight (a pick is held hold_days, then sold);
                                                    construction=slots: SlotPortfolio, a fixed number of slots, buy
                                                    the best-ranked, sell when out of the top `keep`;
                                                    construction=signals: SignalWeighting, size what the alpha holds
      risk.py           3. Risk management          MaximumSecurityWeight(max_weight) (engine); DrawdownCut (on by
                                                    default, drawdown_cut=0.15), an exposure overlay SignalWeighting
                                                    sizes to; and, off by default (research_05): StopLoss, SectorCap,
                                                    VolTarget, MarketFilter
      (engine)          4. Execution                ImmediateExecutionModel: orders fill at the next open
      costs.py          research_06: slippage that depends on a stock's dollar volume, charged after the fact
      ensemble.py       the model (LightGBM + logistic regression), its settings and its training (train)
      research.ipynb    the index of the research; its step 0 trains every year's model ahead and saves it, so backtests load it

    Every January (and on the first day) it trains a new model inside the backtest (retrain, ensemble.py), on rows whose
    21-day answer was already known, so every score is out of sample; or loads that same model if research.ipynb saved it. Needs the dev dependencies (lightgbm, scikit-learn).
    Run it:  uv run ql backtest ensemble_21d_v2
    Parameters (defaults in config.json; override with --param top=0.05):
      top          share of the universe a stock must enter to be bought (0.01 = top 1%)
      hold_days    how long each insight lasts, in calendar days (30 = about 21 trading days)
      max_weight   the largest weight one stock may have
      band         leave a holding alone while it is within this share of its target (0.5)
      start        optional first day (default 2012-01-03); research starts on the first trading day of a year, e.g.
                   2020-01-02, the day a saved model is keyed by
      end          optional last day for a shorter test run, e.g. 2012-12-31
      construction signals (default; research_03: Ensemble21dSignalAlpha says buy / hold / sell, SignalWeighting
                   only sizes; hold_days is not used), expiry (until 2026-12-09: each pick held hold_days, equal
                   weight) or slots (SlotPortfolio; research_02; top and hold_days are not used)
      slots, keep, rebalance, weighting, min_hold
                   for construction=slots: number of slots (50), the rank share a holding must stay in (0.05),
                   daily or weekly, equal or inverse_vol, calendar days a new holding is kept whatever its score (0);
                   construction=signals uses keep, rebalance, weighting and min_hold the same way
      max_names    for construction=signals: the most stocks on the alpha's list (0 = no limit)
      no_borrow    for construction=expiry: 1 = never size above 100% of equity (0, the old behaviour, can borrow up
                   to ~30% when the number of picks grows; research_03). construction=signals never borrows
      top_up       for construction=signals, or expiry with no_borrow=1: once more than this share of the equity would
                   sit idle, top up the holdings furthest below their target (0 = off; research_04)
      stop_loss, trailing_stop, sector_cap, vol_target, market_filter, drawdown_cut, cooldown
                   risk for construction=signals (research_05; 0 = off): sell a stock down this much from cost /
                   from its peak; cap a sector at this share; invest vol_target / the strategy's volatility; invest
                   this share while SPY is below its 200-day average; sell everything at this drawdown and wait 21
                   trading days. A stopped stock is not bought again for `cooldown` calendar days (30)
      min_adv      for construction=signals: buy only stocks trading at least this many dollars a day (60-day
                   median; 0 = any; research_06)
    """

    def initialize(self):
        start = self.get_parameter("start", "2012-01-03")                         # e.g. --param start=2020-01-02
        self.set_start_date(*(int(x) for x in start.split("-")))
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
        top_up = float(self.get_parameter("top_up", 0.0))
        self.train(self.date_rules.year_start(spy), self.time_rules.at(9, 0), self.retrain)   # every January
        construction = self.get_parameter("construction", "signals")
        if construction == "expiry":
            self.set_alpha(Ensemble21dAlpha(top, hold_days))                     # 1. alpha
            no_borrow = self.get_parameter("no_borrow", "0") == "1"
            self.set_portfolio_construction(BandedEqualWeighting(band, no_borrow, top_up))   # 2. portfolio construction
        elif construction == "slots":
            keep = float(self.get_parameter("keep", 0.05))
            self.set_alpha(Ensemble21dAlpha(keep, 5, ranked=True))               # 1. alpha: today's top `keep`, ranked
            self.set_portfolio_construction(SlotPortfolio(                       # 2. portfolio construction
                slots=int(self.get_parameter("slots", 50)), keep=keep,
                rebalance=self.get_parameter("rebalance", "daily"), weighting=self.get_parameter("weighting", "equal"),
                band=band, min_hold=int(self.get_parameter("min_hold", 0))))
        elif construction == "signals":
            stops = {}                                                           # stocks risk management sold (risk.py)
            self.set_alpha(Ensemble21dSignalAlpha(                               # 1. alpha: buy, hold and sell signals
                top, keep=float(self.get_parameter("keep", 0.05)), min_hold=int(self.get_parameter("min_hold", 0)),
                max_names=int(self.get_parameter("max_names", 0)), stops=stops,
                cooldown=int(self.get_parameter("cooldown", 30)), min_adv=float(self.get_parameter("min_adv", 0.0))))
            risk = {k: float(self.get_parameter(k, 0.0)) for k in
                    ("stop_loss", "trailing_stop", "sector_cap", "vol_target", "market_filter", "drawdown_cut")}
            overlays = [o for o, on in ((VolTarget(risk["vol_target"]), risk["vol_target"]),
                                        (MarketFilter(spy, risk["market_filter"]), risk["market_filter"]),
                                        (DrawdownCut(risk["drawdown_cut"]), risk["drawdown_cut"])) if on]
            self.set_portfolio_construction(SignalWeighting(                     # 2. portfolio construction: how much
                weighting=self.get_parameter("weighting", "equal"), rebalance=self.get_parameter("rebalance", "daily"),
                band=band, top_up=top_up, exposure=overlays))
            if risk["stop_loss"]:                                                # 3. risk management (research_05)
                self.add_risk_management(StopLoss(stops, risk["stop_loss"]))
            if risk["trailing_stop"]:
                self.add_risk_management(StopLoss(stops, risk["trailing_stop"], trailing=True))
            if risk["sector_cap"]:
                self.add_risk_management(SectorCap(risk["sector_cap"]))
        else:
            raise ValueError(f"unknown construction {construction!r}: expiry, slots or signals")
        self.add_risk_management(MaximumSecurityWeight(max_weight))              # 3. risk management
        self.set_execution(ImmediateExecutionModel())                            # 4. execution

    def retrain(self):
        """A new yearly model: for each phase, the rows whose 21-day answer is already known (training_data leaves out
        the newest 21 rating days), one rating day in five.

        If research.ipynb (step 0) saved this day's model, it is loaded instead of trained again: train() made it from
        the same rows at the same moment (09:00 on this day, the close before it the last one visible), so it is the
        model this backtest would train, and nothing later than this day is in it."""
        day = self.time.date()
        key = saved_key(self.data_version, day)
        if self.object_store.contains_key(key + ".pkl"):
            model = pickle.loads(self.object_store.read_bytes(key + ".pkl"))
            info = self.object_store.read_json(key + ".json")
            saved = self.models.save("ensemble", model, **info)
            self.log(f"{day}: loaded {saved} from {key} ({info['phases']} phases), rating days to {info['last']}")
            return
        model, described = train(lambda phase: self.training_data(FEATURES, Label.forward_rank(H), grid="D",
                                                                  first=FIRST, every=EVERY, phase=phase))
        if model is None:
            return
        saved = self.models.save("ensemble", model, described, phases=len(model.lgbm))
        self.log(f"{day}: trained {saved} ({len(model.lgbm)} phases), rating days to {described.last}")
