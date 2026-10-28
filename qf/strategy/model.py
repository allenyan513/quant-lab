"""ModelScore: a strategy whose scores come from a model it trains itself,
at every decision, on what was known then.

    class RidgeLargeCaps(ModelScore):
        name = "ridge_large_caps"
        params = {**ModelScore.params, "min_mcap": 10e9}

        def make_model(self):                  # anything with fit(X, y) / predict(X)
            return Ridge(alpha=10.0)

    run_backtest(RidgeLargeCaps(), "2023-01-01", "2026-08-31")

At each decision (session as_of, month M) the strategy:
  1. builds one example per (month end m, eligible company) since
     `history_start`: features as known at m (a Context at m, so nothing
     later can get in), cached across decisions;
  2. labels each example with the company's return over months m+1..m+h,
     compounded from the daily returns its own Context shows - so a label
     exists only once those months have closed by as_of;
  3. keeps the examples whose label was known with `embargo` months to
     spare (P9's purge: m + h + embargo <= the last month closed by as_of,
     which for a month-end decision is research.walk_forward's rule);
  4. fits the model (every `refit_every` decisions; expanding window, or the
     last `train_months` months), and scores today's universe.

The default is P9's arena: the 18 factors ranked within sector (-0.5 ..
+0.5, missing = 0), the label ranked within (month, sector) minus 0.5, a
ridge regression, at least 24 months to learn from; then, as P10.5, the
best fifth of each sector, equal weight.

The labels come from prices only: a company that delisted has no
delisting return in them (a strategy cannot see delistings; the
backtest still applies them to the holdings).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qf.data.context import Context
from qf.research.ic import rank_within
from qf.strategy import construct as C
from qf.strategy import signals as S
from qf.strategy.base import Schedule, Strategy

# P8 / P9's 18 factors (monthly columns).
FACTORS = ["return_on_capital", "roa", "gross_profitability", "fcf_margin", "profitable", "earnings_yield",
           "book_to_market", "sales_to_price", "dividend_yield", "share_issuance", "asset_growth", "altman_z",
           "leverage", "size", "momentum_12_1", "reversal_1m", "volatility_12m", "max_day_1m"]


class Ridge:
    """Least squares with an L2 penalty on the slopes (not the intercept)."""

    def __init__(self, alpha: float = 1.0) -> None:
        self.alpha = alpha

    def fit(self, X, y) -> "Ridge":
        X, y = np.asarray(X, dtype=float), np.asarray(y, dtype=float)
        mx, my = X.mean(axis=0), y.mean()
        Xc = X - mx
        self.coef_ = np.linalg.solve(Xc.T @ Xc + self.alpha * np.eye(X.shape[1]), Xc.T @ (y - my))
        self.intercept_ = my - mx @ self.coef_
        return self

    def predict(self, X) -> np.ndarray:
        return np.asarray(X, dtype=float) @ self.coef_ + self.intercept_


class ModelScore(Strategy):
    name = "model_score"
    schedule = Schedule.month_end()
    params = {"features": FACTORS, "horizon": 1, "embargo": 0, "min_train_months": 24, "train_months": None,
              "refit_every": 1, "target": "rank", "min_group": 30, "history_start": "2016-01-01",
              "min_mcap": None, "top": 0.2, "pick_min_group": 10}

    def __init__(self, **params) -> None:
        super().__init__(**params)
        self._data = None
        self._examples: dict[pd.Timestamp, pd.DataFrame] = {}
        self._monthly: dict[pd.Period, pd.Series] = {}
        self.model = None
        self.fits: list[dict] = []           # one row per fit: when, how many months / examples
        self._since_fit = 0

    # -- what to override -----------------------------------------------------
    def make_model(self):
        return Ridge(alpha=1.0)

    def features(self, ctx: Context, sids: pd.Index) -> pd.DataFrame:
        """sids x features as known at ctx.as_of. Default (P9): each factor
        ranked within its sector across the eligible universe, centered,
        missing = the middle."""
        everyone = ctx.universe()
        x = ctx.monthly(list(self.params["features"]), everyone)
        sector = ctx.sector(everyone)
        out = pd.DataFrame({f: S.centered(S.sector_rank(x[f], sector, self.params["min_group"]))
                            for f in x.columns})
        return out.reindex(sids).fillna(0.0)

    def fit(self, X: pd.DataFrame, y: pd.Series):
        return self.make_model().fit(X, y)

    def predict(self, model, X: pd.DataFrame) -> np.ndarray:
        return model.predict(X)

    # -- the strategy ---------------------------------------------------------
    def select(self, ctx: Context) -> pd.Index:
        return ctx.universe(min_mcap=self.params["min_mcap"])

    def update(self, ctx: Context, sids: pd.Index) -> pd.Series:
        if ctx.data is not self._data:                       # a new backtest on other data: start over
            self.__init__(**self.params)
            self._data = ctx.data
        if self.model is None or self._since_fit >= self.params["refit_every"]:
            X, y, months = self.training_set(ctx)
            if len(months) < self.params["min_train_months"]:
                return pd.Series(np.nan, index=sids)          # not enough history yet: no view
            self.model = self.fit(X, y)
            self.fits.append({"as_of": ctx.as_of, "months": len(months), "first": months[0], "last": months[-1],
                              "examples": len(y)})
            self._since_fit = 0
        self._since_fit += 1
        X = self.features(ctx, sids)
        return pd.Series(self.predict(self.model, X), index=X.index)

    def create_targets(self, ctx: Context, scores: pd.Series) -> pd.Series | None:
        if scores.isna().all():
            return None                                       # keep whatever is held (cash at the start)
        picks = C.top_fraction(scores, self.params["top"], within=ctx.sector(scores.index),
                               min_group=self.params["pick_min_group"])
        return C.equal_weight(picks)

    # -- the training set -----------------------------------------------------
    def training_set(self, ctx: Context) -> tuple[pd.DataFrame, pd.Series, pd.PeriodIndex]:
        """Examples whose label was known at ctx.as_of, purged and embargoed,
        and the months they come from."""
        h, emb = self.params["horizon"], self.params["embargo"]
        ends = ctx.data.calendar.month_ends(self.params["history_start"], ctx.as_of)
        none = pd.DataFrame(), pd.Series(dtype=float), pd.PeriodIndex([], freq="M")
        if not len(ends):
            return none
        closed = ends[-1].to_period("M")                     # the last month whose returns are all in
        rets = self.month_returns(ctx, ends)
        frames = []
        for end in ends:
            m = end.to_period("M")
            if m + h + emb > closed:
                continue
            if self.params["train_months"] and m <= closed - h - emb - self.params["train_months"]:
                continue
            ex = self.example(ctx, end)
            fwd =pd.concat([rets.get(m + k, pd.Series(dtype=float)).reindex(ex.index) for k in range(1, h + 1)],
                            axis=1)
            label = (1 + fwd).prod(axis=1, min_count=h) - 1
            frames.append(ex.assign(fwd=label.where(fwd.notna().all(axis=1)), month=m))
        if not frames:
            return none
        panel = pd.concat(frames).dropna(subset=["fwd"]).reset_index(drop=True)
        if self.params["target"] == "rank":
            y = rank_within(panel, "fwd", self.params["min_group"]) - 0.5
        else:
            y = panel["fwd"]
        ok = y.notna()
        cols = [c for c in panel.columns if c not in ("fwd", "month", "sector")]
        return panel.loc[ok, cols], y[ok], pd.PeriodIndex(sorted(panel.loc[ok, "month"].unique()), freq="M")

    def example(self, ctx: Context, end: pd.Timestamp) -> pd.DataFrame:
        """Features and sector of every eligible company at month end `end`
        (a Context at `end`: only what was known then)."""
        if end not in self._examples:
            past = Context(ctx.data, end)
            sids = past.universe()
            self._examples[end] = self.features(past, sids).assign(sector=past.sector(sids))
        return self._examples[end]

    def month_returns(self, ctx: Context, ends: pd.DatetimeIndex) -> dict[pd.Period, pd.Series]:
        """Each closed month's return per company, compounded from the daily
        returns ctx can see (a month with no return at all = NaN)."""
        need = [e for e in ends if e.to_period("M") not in self._monthly]
        if need:
            daily = ctx.returns(lookback=None)
            month = daily.index.to_period("M")
            for e in need:
                m = e.to_period("M")
                rows = daily[month == m]
                self._monthly[m] = np.expm1(np.log1p(rows.fillna(0.0)).sum()).where(rows.notna().any())
        return self._monthly
