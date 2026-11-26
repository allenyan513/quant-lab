"""版本和成绩。

    GET  /api/models?product=            版本和发布记录（products.grades.admin）
    GET  /api/scores?product=            每个版本一行简要的成绩（默认期限、全部算数的日子和最近 60 天）
    GET  /api/scores/{version}?horizon=&segment=   一个版本的成绩：关键数、累计 IC、各档收益（research.live.summary）

后台只看不改：换版本只在本机用 ql versions release（要先补一年历史，后台做不了），Allen 2026-11-25。
"""

from fastapi import APIRouter, HTTPException

from quantlab.sweetvaluelab import admin, store
from quantlab.sweetvaluelab import products as registry
from quantlab.sweetvaluelab import scores as live

ENOUGH_DAYS = 20      # 默认看哪个期限：第一个有这么多算数日子的（长期的 12 个月答案没揭晓时，先看 1 个月）
RECENT_DAYS = 60


def current_role(model, today):
    """今天生效的角色（primary = 当前版本）；没有就是 None。"""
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
        """这个策略的每个期限各有几个算数的日子（上线以后 / 补的历史），和默认看哪个。"""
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
