"""GET /api/strategies, /api/strategies/{name}: what each file in strategies/
does - its description, parameters and the code of each step, in the order
the engine calls them (select -> update -> create_targets, or decide)."""

from __future__ import annotations

import inspect
import sys
import textwrap

from fastapi import APIRouter, HTTPException, Request

from qf.api import runs as R
from qf.strategy.base import Strategy

router = APIRouter()

# The steps a strategy can define, in the order they run. A ModelScore
# strategy also has features / labels / make_model (qf/strategy/model.py).
STEPS = [
    ("select", "选股池：这个决策日能买哪些公司"),
    ("features", "特征：模型用的输入"),
    ("labels", "标签：模型要预测的东西"),
    ("make_model", "模型"),
    ("update", "打分（Alpha）：给股票池里每家公司一个分数"),
    ("create_targets", "组合构建：按分数选股、定目标权重"),
    ("decide", "决定：整个决策一步完成（覆盖上面三步）"),
]


def found() -> dict[str, type]:
    from qf.__main__ import strategies
    return strategies()


def _description(cls: type) -> str:
    mod = sys.modules.get(cls.__module__)
    return inspect.cleandoc(cls.__doc__ or (mod.__doc__ if mod else "") or "")


def steps(cls: type) -> list[dict]:
    """Each step the strategy (or a base class of its own, not Strategy)
    defines: the code, and which class it comes from."""
    out = []
    for name, what in STEPS:
        owner = next((k for k in cls.__mro__ if name in vars(k)), None)
        if owner is None or owner is Strategy or owner is object:
            continue
        try:
            src = textwrap.dedent(inspect.getsource(vars(owner)[name]))
        except (OSError, TypeError):
            src = ""
        out.append({"step": name, "what": what, "defined_in": f"{owner.__module__}.{owner.__qualname__}",
                    "source": src})
    return out


def brief(cls: type, runs: list[dict]) -> dict:
    s = cls()
    mine = [r for r in runs if r["strategy"] == s.name]
    return {"name": s.name, "class": f"{cls.__module__}.{cls.__qualname__}",
            "summary": (_description(cls).split("\n\n")[0]).replace("\n", " "),
            "family": s.family or s.name, "schedule": repr(s.schedule), "fill": s.fill,
            "runs": len(mine), "latest_run": mine[0]["id"] if mine else None}


@router.get("/strategies")
def list_strategies(request: Request) -> list[dict]:
    runs = R.listing(request.app.state.runs)
    return [brief(cls, runs) for _, cls in sorted(found().items())]


@router.get("/strategies/{name}")
def get_strategy(name: str, request: Request) -> dict:
    cls = found().get(name)
    if cls is None:
        raise HTTPException(404, f"no strategy named {name!r} in strategies/")
    runs = R.listing(request.app.state.runs)
    s = cls()
    return {**brief(cls, runs), "description": _description(cls), "params": s.params,
            "file": inspect.getsourcefile(cls), "steps": steps(cls),
            "run_list": [r for r in runs if r["strategy"] == s.name]}
