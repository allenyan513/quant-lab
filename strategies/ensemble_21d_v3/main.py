# region imports
import pickle

from AlgorithmImports import *
from alpha import Ensemble21dAlpha
from ensemble import EVERY, FEATURES, FIRST, H, saved_key, train
from portfolio import InverseVolWeighting
from risk import DrawdownCut

# endregion


class Ensemble21dV3(QCAlgorithm):
    """Ensemble 21d v3: the stock picking of ensemble_21d, held the way the research in ensemble_21d_v2 found best.

    Every day it ranks the universe by an ensemble of LightGBM and logistic regression forecasts of the next 21 trading
    days. It buys a stock when it enters the top 1% (if it trades at least $10M a day), holds it at least 30 days, and
    sells it once it is out of the top 10%. Every holding is sized by 1 / its 60-day volatility; it trades daily and
    never borrows. If the whole portfolio falls 15% below its high, it sells everything and waits 21 trading days.

    The files of this folder (the four steps of the QC framework):
      alpha.py          1. Alpha                    Ensemble21dAlpha: buy / hold / sell insights from its own list
      portfolio.py      2. Portfolio construction   InverseVolWeighting: how much of each, never borrowing
      risk.py           3. Risk management          DrawdownCut: out of the market after a 15% fall
      (engine)          4. Execution                ImmediateExecutionModel: orders placed at the close fill at the next open
      ensemble.py       the model (LightGBM + logistic regression) and its training; a byte-for-byte copy of
                        ensemble_21d_v2's, so the yearly models that research saved are found and not trained again
      research.ipynb    the comparison: from ensemble_21d's rules to these, step by step, 2020-2025 and 2012-2019

    Every January (and on the first day) it trains a new model inside the backtest (retrain), on rows whose 21-day answer
    was already known, so every score is out of sample; or loads that same model if it was saved ahead. Needs the dev
    dependencies (lightgbm, scikit-learn).
    Run it:  uv run ql backtest ensemble_21d_v3
    Parameters (config.json; override with --param top=0.02):
      top           share of the universe a stock must enter to be bought (0.01 = top 1%)
      keep          share it must stay in to be kept (0.10 = top 10%)
      min_hold      calendar days a new holding is kept whatever its rank (30)
      min_adv       buy only stocks trading at least this many dollars a day, 60-day median (10000000)
      drawdown_cut  sell everything at this drawdown and wait 21 trading days (0.15; 0 = off)
      start, end    optional first and last day (default 2012-01-03 to the latest data)
    """

    def initialize(self):
        start = self.get_parameter("start", "2012-01-03")                         # e.g. --param start=2020-01-02
        self.set_start_date(*(int(x) for x in start.split("-")))
        end = self.get_parameter("end", "")                                      # e.g. --param end=2025-12-31
        if end:
            self.set_end_date(*(int(x) for x in end.split("-")))
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        spy = self.add_equity("SPY").symbol
        self.train(self.date_rules.year_start(spy), self.time_rules.at(9, 0), self.retrain)   # every January
        self.set_alpha(Ensemble21dAlpha(                                         # 1. alpha
            top=float(self.get_parameter("top", 0.01)), keep=float(self.get_parameter("keep", 0.10)),
            min_hold=int(self.get_parameter("min_hold", 30)), min_adv=float(self.get_parameter("min_adv", 1e7))))
        cut = float(self.get_parameter("drawdown_cut", 0.15))
        self.set_portfolio_construction(InverseVolWeighting(DrawdownCut(cut) if cut else None))   # 2. portfolio, 3. risk
        self.set_execution(ImmediateExecutionModel())                            # 4. execution

    def retrain(self):
        """A new yearly model: for each phase, the rows whose 21-day answer is already known (training_data leaves out
        the newest 21 rating days), one rating day in five. If this day's model was saved ahead (research.ipynb, step 0),
        it is loaded instead: it was made from the same rows at the same moment."""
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
