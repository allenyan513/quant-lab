"""版本（products.grades.admin）。

    GET  /api/models?product=
    POST /api/models/{version}/release   {effective_from, note, confirm}：confirm 必须等于版本号（防手滑）

后台的发布只换版本，不补历史（补历史要在本机算，ql versions release）。所以每个版本带上 history_days：
发布日之前一年里发布过几天，后台在它不够时提醒"网站个股页的一年走势会断"。
设置人记成 console。规则都在 admin 里，这里不重复；它拒绝（AdminError）时返回 400。
"""
from datetime import date, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from quantlab.products.grades import admin, store

SET_BY = "console"


class Release(BaseModel):
    effective_from: date
    note: str = ""
    confirm: str = ""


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
                out.append({**m, "role": current_role(m, today), "upcoming": upcoming,
                            "history_days": store.published_count(conn, m["model_version"], today - timedelta(days=365))})
        return {"today": today, "models": out}

    @router.post("/models/{version}/release")
    def release(version: str, body: Release):
        if body.confirm.strip() != version:
            raise HTTPException(400, f"确认的版本号不对：要手打一遍 {version}")
        with connect() as conn:
            if store.model(conn, version) is None:
                raise HTTPException(404, f"没有登记过 {version}")
            admin.release(conn, version, body.effective_from, SET_BY, body.note)
        return {"ok": True}

    return router
