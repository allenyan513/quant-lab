"""模型和角色（products.grades.admin）。

    GET  /api/models?product=
    POST /api/models/{version}/primary   {effective_from, note, confirm}：confirm 必须等于版本号（防手滑）
    POST /api/models/{version}/shadow    {effective_from, note}
    POST /api/models/{version}/end       {last_day}

设置人记成 console。规则（原来的主模型在前一天结束等）都在 admin 里，这里不重复；它拒绝（AdminError）时返回 400。
"""
from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from quantlab.products.grades import admin

SET_BY = "console"


class Primary(BaseModel):
    effective_from: date
    note: str = ""
    confirm: str = ""


class Shadow(BaseModel):
    effective_from: date
    note: str = ""


class End(BaseModel):
    last_day: date


def current_role(model, today):
    """今天生效的角色；没有就是 None。"""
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

    def _known(conn, version):
        if not any(m["model_version"] == version for m in admin.describe(conn, None)):
            raise HTTPException(404, f"没有登记过 {version}")

    @router.post("/models/{version}/primary")
    def primary(version: str, body: Primary):
        if body.confirm.strip() != version:
            raise HTTPException(400, f"确认的版本号不对：要手打一遍 {version}")
        with connect() as conn:
            _known(conn, version)
            admin.set_primary(conn, version, body.effective_from, SET_BY, body.note)
        return {"ok": True}

    @router.post("/models/{version}/shadow")
    def shadow(version: str, body: Shadow):
        with connect() as conn:
            _known(conn, version)
            admin.add_shadow(conn, version, body.effective_from, SET_BY, body.note)
        return {"ok": True}

    @router.post("/models/{version}/end")
    def end(version: str, body: End):
        with connect() as conn:
            _known(conn, version)
            admin.end_role(conn, version, body.last_day)
        return {"ok": True}

    return router
