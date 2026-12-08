"""Training a model inside a strategy, with only the data known at the time (2026-12-02).

    def initialize(self):
        self.train(self.date_rules.year_start(spy), self.time_rules.at(8, 0), self.retrain)    # QC's name
    def retrain(self):
        data = self.training_data(FEATURES, Label.forward_rank(7), grid="D", every=5)       # TrainingData
        model = lightgbm.train(PARAMS, lightgbm.Dataset(data.x, data.y), 300)
        self.models.save("lgbm", model, data)                                                 # kept with this run
    def rank(self):
        model = self.models.latest("lgbm")

What the model may see. A row is one stock on one rating day D of the features table (its features use data up to the
close before D). Its label (the answer) needs the close of D + h trading days, so at a moment when the last visible
close is V, only rows with D + h <= V have a label. `build` gets that for free: it reads prices through the portal of
the moment, so a later close simply is not there, and a row whose answer is not revealed yet is dropped. That is the
"gap" between training data and the day the model is used (walk-forward with an embargo): the same cut as
`walk_forward` in research/02_grades_short/short_signal.py.

Models. `self.models.save(name, model, data)` pickles the model into the run's object store
(`objects/models/<name>/<day>.pkl`, plus `<day>.json` describing what it was trained on) and adds one row to
run.json's "training" list. `latest(name)` is the newest one. The .pkl files stay on the laptop: `mirror.upload` skips
them when it sends the run directory (`LOCAL_ONLY`), only the .json descriptions go up.

Only in backtests: in live mode (daily production) `self.train` raises; a strategy with daily outputs scores with a
frozen model (`strategies/<name>/model_<version>.py`, one per version; a trained one checked by sha256).
Measuring in-sample against out-of-sample after the run: `quantlab.research.evaluate.evaluate_training`.
"""
from __future__ import annotations

import io
import json
import pickle
from dataclasses import asdict, dataclass
from datetime import date

import numpy as np
import pandas as pd

from quantlab.core.errors import QuantLabError

MODELS = "models"                                    # object store prefix of the models
LOCAL_ONLY = ("objects", MODELS)                     # run-directory files under objects/models/ ending in .pkl are not uploaded
CAP = 1.0                                            # forward_return labels and fwd are capped within +-100% (as in research/daily.py)


class TrainingError(QuantLabError):
    """Training inside a strategy was used where it cannot be (live mode, no model trained yet, no data)."""


@dataclass(frozen=True)
class Label:
    """What the model learns to predict for each row (stock, rating day D).

    forward_rank(h)    the rank (0-1) of the stock's return from the close of D to the close h trading days later, within
                       that day's universe: the target of short_7d (only the order matters)
    forward_return(h)  that return itself (capped within +-100%)
    """
    kind: str
    days: int

    @staticmethod
    def forward_rank(days: int) -> Label:
        return Label("forward_rank", _days(days))

    @staticmethod
    def forward_return(days: int) -> Label:
        return Label("forward_return", _days(days))


def _days(days) -> int:
    if int(days) != days or days < 1:
        raise ValueError(f"a label's horizon is a whole number of trading days >= 1, got {days!r}")
    return int(days)


@dataclass
class TrainingData:
    """Rows a model may be trained on at one moment. x and y share the index (date, sid); fwd is the raw forward return."""
    x: pd.DataFrame
    y: pd.Series
    fwd: pd.Series
    features: list[str]
    label: Label
    grid: str
    every: int
    phase: int
    visible_through: date                            # last close visible when the rows were cut
    since: date | None = None                        # the `first` asked for (every / phase count trading days from it)

    @property
    def first(self) -> date | None:
        return None if self.x.empty else self.x.index.get_level_values("date").min().date()

    @property
    def last(self) -> date | None:
        """The last rating day with a revealed answer (at least label.days trading days before visible_through)."""
        return None if self.x.empty else self.x.index.get_level_values("date").max().date()

    def describe(self) -> dict:
        return {"features": list(self.features), "label": asdict(self.label), "grid": self.grid, "every": self.every,
                "phase": self.phase, "since": _iso(self.since), "rows": len(self.y),
                "days": int(self.x.index.get_level_values("date").nunique()) if len(self.x) else 0,
                "first": _iso(self.first), "last": _iso(self.last), "visible_through": _iso(self.visible_through)}


def _iso(d: date | None) -> str | None:
    return None if d is None else d.isoformat()


def build(portal, names, label: Label, grid: str = "D", first: date | str | None = None, every: int = 1,
          phase: int = 0, cache: dict | None = None) -> TrainingData:
    """Rows of the features table (in the universe, grid D or M) whose label the portal can already compute.
    portal: the point-in-time portal of the moment (in research, DataPortal(store) to rebuild the same rows afterwards).
    first: the earliest rating day (default: all). every / phase: keep one rating day out of `every` (the phase-th),
    since the answers of neighbouring days overlap (research uses every=5).
    cache: a dict that lives only while the portal's moment stays the same (the engine passes its per-day cache), so the
    phases of one retrain read and adjust the closes once instead of once per phase."""
    names = list(names)
    since = None if first is None else pd.Timestamp(first).date()
    if not names:
        raise ValueError("training_data needs at least one feature name")
    if grid not in ("D", "M"):
        raise ValueError(f"grid must be D or M, got {grid!r}")
    if every < 1 or not 0 <= phase < every:
        raise ValueError(f"need every >= 1 and 0 <= phase < every, got every={every}, phase={phase}")
    have = set(portal.table("features", where="false").columns)
    missing = [n for n in names if n not in have]
    if missing:
        raise KeyError(f"the features table has no columns {missing}")
    where, params = "grid = ? and in_universe", [grid]
    if first is not None:
        where += " and date >= ?"
        params.append(since)
    vt = portal.visible_through
    empty = _empty(names, label, grid, every, phase, vt, since)
    rating = portal.table("features", ["date"], where=where, params=params)["date"]       # one column: cheap
    if rating.empty:
        return empty
    start = pd.Timestamp(rating.min()).date()                  # trading days are counted from here
    last = pd.Timestamp(rating.max()).date()
    del rating
    # only the kept rating days, one year at a time: the whole daily grid since 2008 is ~10M rows x the features, and
    # one query over it peaked at ~4 GB inside DuckDB (2026-12-02: a retrain peaked at 10 GB before)
    keep = portal.sessions(first=start)[phase::every]
    parts = []
    for year in range(start.year, last.year + 1):
        days = [d for d in keep if d.year == year]
        if not days:
            continue
        part = portal.table("features", ["date", "sid", *names], where=f"{where} and date in ({', '.join('?' * len(days))})",
                            params=[*params, *days])
        if not part.empty:
            part[names] = part[names].astype("float32")
            parts.append(part)
    if not parts:
        return empty
    f = pd.concat(parts, ignore_index=True)
    del parts
    f["date"] = pd.to_datetime(f["date"])
    px = _filled_closes(portal, start, cache)          # after delisting keep the last price; rows = closes visible now only
    if px.empty:
        return empty
    pos = pd.Series(np.arange(len(px)), index=px.index)
    dn = f["date"].map(pos)
    f = f[dn.notna()].copy()                          # a rating day that is not a visible close (e.g. today) has no answer
    f["dn"] = dn[dn.notna()].astype("int64")
    cols = px.columns.get_indexer(f["sid"])
    f, cols = f[cols >= 0], cols[cols >= 0]
    # each row's return from its close to the close label.days rows later; empty where that close is not visible yet
    # (the same numbers as px.shift(-h) / px - 1, without two more full price tables)
    a, start_row = px.to_numpy(), f["dn"].to_numpy()
    end_row = start_row + label.days
    seen = end_row < len(a)
    fwd = np.full(len(f), np.nan)
    fwd[seen] = a[end_row[seen], cols[seen]] / a[start_row[seen], cols[seen]] - 1
    del a, px
    f["fwd"] = fwd
    f = f[np.isfinite(f["fwd"])]
    if f.empty:
        return empty
    if label.kind == "forward_rank":
        f["y"] = f.groupby("date")["fwd"].rank(pct=True)     # ranked before capping, as short_signal.dataset does
    elif label.kind == "forward_return":
        f["y"] = f["fwd"].clip(-CAP, CAP)
    else:
        raise ValueError(f"unknown label kind {label.kind!r}")
    f["fwd"] = f["fwd"].clip(-CAP, CAP)
    # one day out of `every`, counted in trading days from the first rating day: with the same `first`, the same days
    # as research's walk_forward (dn % train_every == phase). The read above already kept only those; this checks it.
    f = f[f["dn"] % every == phase].sort_values(["date", "sid"])
    f = f.set_index(["date", "sid"])
    return TrainingData(f[names].astype("float32"), f["y"].astype("float32").rename("y"),
                        f["fwd"].astype("float32").rename("fwd"), names, label, grid, every, phase, vt, since)


def _filled_closes(portal, start: date, cache: dict | None) -> pd.DataFrame:
    """_closes, forward-filled (a delisted stock keeps its last price), kept in `cache` for the same moment and start:
    a retrain of five phases read and adjusted every close since 2008 five times (2026-12-08). Read only, never changed."""
    key = ("filled_closes", portal.visible_through, start)
    if cache is not None and key in cache:
        return cache[key]
    px = _closes(portal, start).ffill()
    if cache is not None:
        cache[key] = px
    return px


def _closes(portal, start: date) -> pd.DataFrame:
    """Fully adjusted closes from start to the last visible close (rows = days, columns = sid), read one year at a time:
    all prices since 2008 in one read peak at ~5 GB while they are adjusted, the table itself is ~300 MB (2026-12-02).
    A row's adjustment depends only on its date and visible_through, so the years join exactly."""
    vt = portal.visible_through
    parts = [portal.price_matrix("close", first=max(start, date(y, 1, 1)), last=date(y, 12, 31), adjust="total")
             for y in range(start.year, vt.year + 1)]
    parts = [p for p in parts if not p.empty]
    if not parts:
        return pd.DataFrame()
    return pd.concat(parts).sort_index()


def _empty(names, label, grid, every, phase, vt, since) -> TrainingData:
    idx = pd.MultiIndex.from_arrays([pd.DatetimeIndex([]), pd.Index([], dtype="int32")], names=["date", "sid"])
    return TrainingData(pd.DataFrame(index=idx, columns=names, dtype="float32"), pd.Series(index=idx, dtype="float32", name="y"),
                        pd.Series(index=idx, dtype="float32", name="fwd"), list(names), label, grid, every, phase, vt, since)


class ModelStore:
    """self.models: the models a strategy trained during this run.

    save(name, model, data)   pickle it to objects/models/<name>/<day>.pkl, describe it in <day>.json and in run.json
    latest(name)              the newest model saved under that name (TrainingError if none yet; `name in self.models` asks)
    latest_info(name)         its description (dict)
    load(key)                 a model by its key (models/<name>/<day>), also one saved by an earlier live run
    """

    def __init__(self, objects, ctx):
        self._objects, self._ctx = objects, ctx
        self._latest: dict[str, tuple[object, dict]] = {}

    def save(self, name: str, model, data: TrainingData | None = None, **info) -> str:
        if not isinstance(name, str) or not name.strip() or "/" in name:
            raise ValueError(f"a model name is a non-empty word without '/', got {name!r}")
        day = self._ctx.algo_time.date()
        key = f"{MODELS}/{name}/{day.isoformat()}"
        meta = {"name": name, "key": key, "trained_on": day.isoformat(),
                "data_version": getattr(getattr(self._ctx, "store", None), "version", None),
                **(data.describe() if data is not None else {}), **_jsonable(info)}
        buf = io.BytesIO()
        pickle.dump(model, buf, protocol=pickle.HIGHEST_PROTOCOL)
        self._objects.save_bytes(key + ".pkl", buf.getvalue())
        self._objects.save_string(key + ".json", json.dumps(meta, ensure_ascii=False, indent=1))
        self._latest[name] = (model, meta)
        record = getattr(self._ctx, "record_training", None)
        if record is not None:
            record(meta)
        return key

    def __contains__(self, name: str) -> bool:
        """`"lgbm" in self.models`: a model of that name was trained in this run."""
        return name in self._latest

    def latest(self, name: str):
        return self._get(name)[0]

    def latest_info(self, name: str) -> dict:
        return dict(self._get(name)[1])

    def _get(self, name: str) -> tuple[object, dict]:
        if name not in self._latest:
            raise TrainingError(f"no model {name!r} trained yet in this run: train before it is used "
                                "(self.train(...) runs before the day's other events)")
        return self._latest[name]

    def load(self, key: str):
        return pickle.loads(self._objects.read_bytes(key if key.endswith(".pkl") else key + ".pkl"))


def _jsonable(info: dict) -> dict:
    return json.loads(json.dumps(info, default=str))


def is_local_only(rel_parts: tuple[str, ...]) -> bool:
    """A run-directory file that stays on the laptop: runs/<id>/objects/models/**/*.pkl (rel_parts from the data root)."""
    return len(rel_parts) > 4 and rel_parts[0] == "runs" and rel_parts[2:4] == LOCAL_ONLY and rel_parts[-1].endswith(".pkl")
