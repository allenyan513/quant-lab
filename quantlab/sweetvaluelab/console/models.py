"""Versions and scores.

    GET  /api/models?product=            versions and release records (admin.py)
    GET  /api/scores?product=            one short score line per version (default horizon, all counted days and the
                                         last 60 days)
    GET  /api/scores/{version}?horizon=&segment=   one version's scores: key numbers, cumulative IC, returns per grade
                                                   (scores.summary)

The console only reads: switching versions is done locally with ql versions release only (it must backfill a year of
history first, which the console can't do), Allen 2026-11-25.
"""

from fastapi import APIRouter, HTTPException

from quantlab.sweetvaluelab import admin, store
from quantlab.sweetvaluelab import products as registry
from quantlab.sweetvaluelab import scores as live

ENOUGH_DAYS = 20      # default horizon: the first with this many counted days (while the long 12-month answers are
                      # not known yet, show 1 month first)
RECENT_DAYS = 60


def current_role(model, today):
    """The role in effect today (primary = current version); None if none."""
    for a in reversed(model["assignments"]):
        if a["effective_from"] <= today and (a["effective_to"] is None or a["effective_to"] >= today):
            return a["role"]
    return None


def build(connect, settings, p):
    router = APIRouter()

    @router.get("/models")
    def models(product: str | None = None):
        today = p.today()
        with connect() as conn:
            rows = admin.describe(conn, product)
            out = []
            for m in rows:
                m = {k: v for k, v in m.items() if k != "qc_model"}
                upcoming = [a for a in m["assignments"] if a["effective_from"] > today]
                out.append({**m, "role": current_role(m, today), "upcoming": upcoming})
        return {"today": today, "models": out}

    def _horizons(product, rows):
        """How many counted days each of this strategy's horizons has (since going live / backfilled history), and
        which one to show by default."""
        out = []
        for h in registry.get(product).score_horizons:
            mine = [r for r in rows if r["horizon"] == h and not r["in_sample"] and r["rank_ic"] is not None]
            out.append({"horizon": h, "days": len(mine), "live_days": sum(r["live"] for r in mine)})
        pick = next((h["horizon"] for h in out if h["days"] >= ENOUGH_DAYS), None) or \
            next((h["horizon"] for h in out if h["days"]), out[0]["horizon"])
        return out, pick

    @router.get("/scores")
    def scores(product: str):
        if product not in registry.keys():
            raise HTTPException(404, f"No strategy {product}")
        with connect() as conn:
            rows = live.load(conn, product)
        by = {}
        for r in rows:
            by.setdefault(r["model_version"], []).append(r)
        out = {}
        for v, mine in by.items():
            horizons, h = _horizons(product, mine)
            full, recent = live.summary(mine, h), live.summary(mine, h, recent=RECENT_DAYS)
            out[v] = {"horizon": h, **{k: full[k] for k in ("days", "ic_mean", "ic_t", "spread", "beat")},
                      "recent": {k: recent[k] for k in ("days", "ic_mean", "ic_t")}}
        return {"product": product, "main_metric": registry.get(product).main_metric, "by_version": out}

    @router.get("/scores/{version}")
    def version_scores(version: str, horizon: int | None = None, segment: str = "all"):
        if segment not in live.SEGMENTS:
            raise HTTPException(400, f"segment must be one of {live.SEGMENTS}")
        with connect() as conn:
            m = store.model(conn, version)
            if m is None:
                raise HTTPException(404, f"Version {version} is not registered")
            rows = live.load(conn, m["product"], version)
        horizons, pick = _horizons(m["product"], rows)
        if horizon is not None and horizon not in [h["horizon"] for h in horizons]:
            raise HTTPException(400, f"horizon must be one of {[h['horizon'] for h in horizons]}")
        h = horizon or pick
        return {"model_version": version, "product": m["product"], "main_metric": registry.get(m["product"]).main_metric,
                "horizons": horizons, "trained_through": live.trained_through(version),
                **live.summary(rows, h, segment)}

    return router
