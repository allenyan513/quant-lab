"""The trial registry: every backtest and every factor study, written down.

    from qf.runs import Registry
    reg = Registry()                       # registry/ (or QF_REGISTRY)
    reg.summary()                          # each family: trials, versions, best Sharpe, dates
    reg.trials("sue_large_caps")           # one row per version, the latest run of each

Why: try twenty versions of a strategy and the best one looks good by luck
alone. P10-P12 kept count by discipline; the registry keeps it for you, and
the report deflates the Sharpe ratio by it (stats.deflated_sharpe).

Each entry is one JSON file, registry/<id>.json, kept in git like the paper
ledger: a committed entry is the evidence that a trial happened, and one file
per entry means two branches never conflict. run_backtest and study() write
an entry by themselves (register=False to skip).

Counting rules:
  family    what the trials compete for: the strategy's name (a Strategy can
            set `family` to group several classes), the scorer's name for a study
  version   one distinct thing tried: the strategy's class and its source
            code, params, fill, costs, universe and period - a rerun of the
            same version on new data or new framework code is not a new trial
"""

from __future__ import annotations

import hashlib
import inspect
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from qf import paths


def source_hash(obj) -> str:
    """Hash of a class's or function's source code ('' if it has none)."""
    try:
        src = inspect.getsource(obj if inspect.isclass(obj) or inspect.isfunction(obj) else type(obj))
    except (OSError, TypeError):
        return ""
    return hashlib.sha1(src.encode()).hexdigest()[:10]


def digest(spec: dict) -> str:
    return hashlib.sha1(json.dumps(spec, sort_keys=True, default=str).encode()).hexdigest()[:10]


class Registry:
    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else paths.REGISTRY

    def record(self, entry: dict) -> dict:
        """Write one entry. Needs id, kind, family and version; adds created."""
        missing = [k for k in ("id", "kind", "family", "version") if k not in entry]
        if missing:
            raise ValueError(f"registry entry without {missing}")
        entry = {"created": datetime.now().isoformat(timespec="seconds"), **entry}
        self.root.mkdir(parents=True, exist_ok=True)
        base, n = entry["id"], 1
        while (self.root / f"{entry['id']}.json").exists():       # the same run twice in one second
            n += 1
            entry["id"] = f"{base}-{n}"
        (self.root / f"{entry['id']}.json").write_text(json.dumps(entry, indent=2, sort_keys=True, default=str))
        return entry

    def entries(self, family: str | None = None, kind: str | None = None) -> list[dict]:
        out = [json.loads(f.read_text()) for f in sorted(self.root.glob("*.json"))] if self.root.exists() else []
        out = [e for e in out if (family is None or e["family"] == family) and (kind is None or e["kind"] == kind)]
        return sorted(out, key=lambda e: e["created"])

    def versions(self, family: str, kind: str = "backtest") -> list[dict]:
        """The latest entry of each version tried in `family`."""
        last = {e["version"]: e for e in self.entries(family, kind)}
        return sorted(last.values(), key=lambda e: e["created"])

    def table(self, family: str | None = None, kind: str | None = None) -> pd.DataFrame:
        """Every entry as a row: the spec, then the results flattened
        ('universe_equal sharpe' = the active return's Sharpe against it)."""
        rows = [{"id": e["id"], "created": e["created"], "kind": e["kind"], "family": e["family"],
                 "version": e["version"], "label": e.get("label", ""), **_flat(e.get("results", {}))}
                for e in self.entries(family, kind)]
        return pd.DataFrame(rows)

    def trials(self, family: str, kind: str = "backtest") -> pd.DataFrame:
        """One row per version tried in `family`: its latest entry, and how
        many times it was run."""
        t = self.table(family, kind)
        if t.empty:
            return t
        runs = t.groupby("version").size().rename("runs")
        return t.drop_duplicates("version", keep="last").set_index("version").join(runs).reset_index()

    def summary(self) -> pd.DataFrame:
        t = self.table()
        if t.empty:
            return t
        g = t.groupby(["kind", "family"])
        out = pd.DataFrame({"versions": g["version"].nunique(), "runs": g.size(),
                            "first": g["created"].min().str[:10], "last": g["created"].max().str[:10]})
        if "sharpe / year" in t:
            out["best Sharpe / year"] = t.drop_duplicates("version", keep="last").groupby(
                ["kind", "family"])["sharpe / year"].max()
        return out


def _flat(d: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in d.items():
        if isinstance(v, dict):
            out.update(_flat(v, "" if k == "active" else f"{prefix}{k} "))
        else:
            out[f"{prefix}{k}"] = v
    return out
