"""GET /api/factors, /api/factors/{name}; POST /api/factors/{name}/study: the
factors of qf/research/factors.py, the studies of each in the registry, and
a new study run as a job - the same as

    python -m qf study NAME --start D --end D [--universe p6]

(study() with HORIZONS; it registers itself). The job's result is every view
of the study for every size tier (all / large / mid / small), so the page
switches sizes without asking again. universe "p6" (P6's eligible flag and next-month return) reproduces
P10: its Data is loaded the first time it is asked for."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from qf.api.backtests import engine_data
from qf.api.jobs import check_period, check_unchanged
from qf.api.jsonify import record, rows, value
from qf.data.context import Data
from qf.research.factors import FACTORS, HORIZONS
from qf.research.ic import SIZES, Study, study
from qf.runs import Registry

router = APIRouter()


class StudyIn(BaseModel):
    start: str
    end: str
    universe: str = "qf"        # "p6": P6's eligible flag and labels, to reproduce P8-P12


def command(name: str, b: StudyIn) -> str:
    return f"python -m qf study {name} --start {b.start} --end {b.end}" + (" --universe p6" if b.universe == "p6" else "")


def _factor(name: str):
    if name not in FACTORS:
        raise HTTPException(404, f"no factor {name!r} (qf/research/factors.py)")
    return FACTORS[name]


def _brief(f) -> dict:
    return {"name": f.name, "label": f.label, "group": f.group, "what": f.what}


def _entry(e: dict) -> dict:
    return {"id": e["id"], "created": e["created"], "version": e["version"], "config": e.get("config", {}),
            "results": record(e.get("results", {}))}


def data_for(app, universe: str) -> Data:
    if universe == "qf":
        return engine_data(app)
    if getattr(app.state, "p6_data", None) is None:
        app.state.p6_data = Data(app.state.data.store, engine=True, universe="p6")
    return app.state.p6_data


def views(s: Study, sue: Study | None) -> dict:
    """Everything the page shows, for each size tier."""
    out = {"table": rows(s.table(), "universe"), "universes": {}}
    for u in SIZES:
        ic = s.ic(u)
        y = s.by_year(u)
        f = s.fifths(u)
        out["universes"][u] = {
            "ic": {"month": [str(m) for m in ic.index], "ic": [value(v) for v in ic]},
            "by_year": [{"year": k, "ic": value(v)} for k, v in y.drop(["years > 0", "2023+"]).items()],
            "years_positive": y["years > 0"], "since_2023": value(y["2023+"]),
            "fifths": rows(f, "q"), "fifths_t": value(f.attrs["NW t"]), "fifths_months": f.attrs["months"],
            "decay": rows(s.decay(u), "horizon"),
            "sue_corr": None if sue is None else value(s.correlation(sue, u)),
        }
    return out


def run(app, name: str, b: StudyIn) -> dict:
    data = data_for(app, b.universe)
    s = study(FACTORS[name].score, b.start, b.end, universe=b.universe, label=b.universe, horizons=HORIZONS,
              data=data, name=name)
    sue = None
    if name != "sue":
        # SUE on the same months and companies, not registered: only for the correlation.
        key = (b.start, b.end, b.universe)
        if getattr(app.state, "sue_studies", None) is None:
            app.state.sue_studies = {}
        cache = app.state.sue_studies
        if key not in cache:
            cache[key] = study(FACTORS["sue"].score, b.start, b.end, universe=b.universe, label=b.universe,
                               data=data, name="sue", register=False)
        sue = cache[key]
    return {"factor": name, **s.trials, **views(s, sue)}


@router.get("/factors")
def list_factors() -> list[dict]:
    by = {}
    for e in Registry().entries(kind="study"):
        by.setdefault(e["family"], []).append(e)
    out = []
    for f in FACTORS.values():
        es = by.get(f.name, [])
        out.append({**_brief(f), "studies": len(es), "versions": len({e["version"] for e in es}),
                    "last": _entry(es[-1]) if es else None})
    return out


@router.get("/factors/{name}")
def get_factor(name: str) -> dict:
    f = _factor(name)
    es = Registry().entries(name, "study")
    return {**_brief(f), "history": [_entry(e) for e in reversed(es)]}


@router.post("/factors/{name}/study", status_code=202)
def start(name: str, b: StudyIn, request: Request) -> dict:
    app = request.app
    _factor(name)
    check_period(b.start, b.end)
    if b.universe not in ("qf", "p6"):
        raise HTTPException(422, f"universe is qf or p6, not {b.universe!r}")
    check_unchanged(app)
    jobs = app.state.jobs
    params = {"factor": name, **b.model_dump()}
    return jobs.view(jobs.submit("study", params, command(name, b), lambda: run(app, name, b)))
