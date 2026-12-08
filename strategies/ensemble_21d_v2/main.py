# region imports
import pickle

from AlgorithmImports import *
from alpha import Ensemble21dAlpha
from ensemble import EVERY, FEATURES, FIRST, H, saved_key, train
from portfolio import BandedEqualWeighting

# endregion


class Ensemble21dV2(QCAlgorithm):
    """Ensemble 21d v2 (copied from ensemble_21d): buy the top 10% of the universe by an ensemble of LightGBM and
    logistic regression rankings of the next 21 trading days, and hold each pick about four weeks.

    From the research in research.ipynb (this folder, step 6c): the 7-day signal is eaten by costs, 21 days balances
    signal and turnover best, and the ensemble is steadier than LightGBM alone.

    The files of this folder:
      main.py           this class: wires the four steps and trains the yearly model
      alpha.py          1. Alpha                    Ensemble21dAlpha: daily UP insights for the top share, lasting hold_days
      portfolio.py      2. Portfolio construction   BandedEqualWeighting: every stock with a live insight gets the same
                                                    weight; a holding within `band` of its target is not traded
      (engine)          3. Risk management          MaximumSecurityWeight(max_weight); no stop loss (the research had none)
      (engine)          4. Execution                ImmediateExecutionModel: orders fill at the next open
      ensemble.py       the model (LightGBM + logistic regression), its settings and its training (train)
      research.ipynb    the index of the research; its step 0 trains every year's model ahead and saves it, so backtests load it

    Every January (and on the first day) it trains a new model inside the backtest (retrain, ensemble.py), on rows whose
    21-day answer was already known, so every score is out of sample; or loads that same model if research.ipynb saved it. Needs the dev dependencies (lightgbm, scikit-learn).
    Run it:  uv run ql backtest ensemble_21d_v2
    Parameters (defaults in config.json; override with --param top=0.05):
      top          share of the universe to buy each day (0.10 = top 10%)
      hold_days    how long each insight lasts, in calendar days (30 = about 21 trading days)
      max_weight   the largest weight one stock may have
      band         leave a holding alone while it is within this share of its target (0.5)
      start        optional first day (default 2012-01-03); research starts on the first trading day of a year, e.g.
                   2020-01-02, the day a saved model is keyed by
      end          optional last day for a shorter test run, e.g. 2012-12-31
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
        self.train(self.date_rules.year_start(spy), self.time_rules.at(9, 0), self.retrain)   # every January
        self.set_alpha(Ensemble21dAlpha(top, hold_days))                         # 1. alpha
        self.set_portfolio_construction(BandedEqualWeighting(band))             # 2. portfolio construction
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
