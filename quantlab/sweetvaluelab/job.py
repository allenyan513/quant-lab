"""Compute one day for a version and publish it: the daily pipeline and `ql grades run` call plan and run_model here.

The old legends/qc-lab/qclab/grades/job.py was a state machine waiting on QC backtests (one step per hour). Now that the
platform computes grades itself there is nothing to wait for; what is left is "which models run this day" (plan) and
"compute, check, publish, detect duplicates and conflicts" (run_model).
When to run, whether to retry a failure, and keeping only one pipeline running at a time are the pipeline's job
(quantlab/jobs/); even if two run at once, the unique index blocks a double publish (publish.py).

One run_model, each small step in its own short transaction (connect() opens one each time):

    already published and no force  -> skipped, nothing recorded
    record a running run
    grade_day                   -> raises GradeError: failed / model_error; any other exception: failed / internal
    validate (vs the same model's previous grading day) -> problems: failed / validate_failed, not published
    publish                     -> published / duplicate / conflict

**force** is only for re-running a failed day. A day already published does not change even with force; it only gets
duplicate or conflict.
"""
import importlib
import json
from dataclasses import dataclass
from datetime import date
from typing import Literal

import pandas as pd

from quantlab.contracts.errors import GradeError
from quantlab.core import runs
from quantlab.core.log import log
from quantlab.data.calendar import prev_session

from . import PRODUCTS, TEST_SUFFIX, store
from .daily import MAX_DAILY_CHANGED, MAX_DAILY_CHANGED_BY_PRODUCT, grade_day, validate
from .publish import publish


@dataclass
class Step:
    model_version: str
    role: str
    state: Literal["published", "duplicate", "conflict", "failed", "skipped"]
    detail: str = ""
    seq: int | None = None


def get_model(version: str):
    """Find the model module by version (quantlab.models.get). Tests swap in a fake model."""
    return importlib.import_module("quantlab.models").get(version)


HISTORY_ROLE = "shadow"        # API role for backfilled history: the website stores it but not as the current version
                               # (contracts/grades.py stays unchanged)


def plan(conn, product: str, as_of: date, models=None, test: bool = False) -> list[dict]:
    """What runs this day: [{"model_version", "role", "schema_version", "universe"}]. Normally just this day's
    current version.
    models: run only these (must be registered under this strategy; unless testing, must also be this day's current
    version); default is the current version.
    test=True: every role is recorded as test and the version gets the -test suffix (kept out of the website feed,
    takes no real version's slot). A test can run any registered version. Backfilling history does not go through
    here (history_specs)."""
    if product not in PRODUCTS:
        raise ValueError(f"bad strategy {product!r}, must be one of {PRODUCTS}")
    current = [a for a in store.on_day(conn, product, as_of) if a["role"] == "primary"]
    if not models:
        chosen = current
    else:
        by_version = {a["model_version"]: a for a in current}
        chosen = []
        for mv in models:
            m = _registered(conn, product, mv)
            if mv not in by_version and not test:
                raise ValueError(f"{mv} is not the current version on {as_of}: run it with --test; "
                                 "to backfill its history use ql versions release")
            chosen.append(by_version.get(mv) or {**m, "role": "test"})
    return [{"model_version": c["model_version"] + (TEST_SUFFIX if test else ""), "role": "test" if test else c["role"],
             "schema_version": c["schema_version"], "universe": c["universe"]} for c in chosen]


def _registered(conn, product, mv):
    m = store.model(conn, mv)
    if m is None:
        raise ValueError(f"{mv} is not registered")
    if m["product"] != product:
        raise ValueError(f"{mv} belongs to strategy {m['product']}, not {product}")
    return m


def history_specs(conn, product: str, models) -> list[dict]:
    """Backfill history (before releasing a new version): run these versions as HISTORY_ROLE, whatever the current
    version is that day."""
    out = []
    for mv in models:
        m = _registered(conn, product, mv)
        out.append({"model_version": mv, "role": HISTORY_ROLE, "schema_version": m["schema_version"],
                    "universe": m["universe"]})
    return out


def previous_body(conn, product: str, model_version: str, as_of: date) -> dict | None:
    """The same model's published content on the **previous trading day**; None if there is none. Used by validate to
    compare grade changes. Only the previous trading day: after a few missed days, comparing with an older day shows
    many changes naturally, so the check would keep failing and stay stuck (the short signal changes a quarter in a
    day). With a gap, grade changes are not compared; the other checks still run."""
    row = conn.execute("select payload::text as payload_text from job_runs where product = %s and model_version = %s "
                       "and as_of = %s and published_seq is not null limit 1",
                       (product, model_version, prev_session(as_of))).fetchone()
    return None if row is None else json.loads(row["payload_text"])


def run_model(connect, product: str, spec: dict, as_of: date, features: pd.DataFrame, data_through: date, *,
              code_version: str, data_version: str, execution: str | None = None, force: bool = False) -> Step:
    """Record the run -> grade_day -> validate -> publish. Any error in generating or publishing is recorded in the
    run and returns failed without raising (one model's error does not affect the next). Raises only when the
    database is unreachable and not even the run can be recorded."""
    version, role = spec["model_version"], spec["role"]
    with connect() as conn:
        if not force and runs.published(conn, product, as_of, version):
            return Step(version, role, "skipped", "already published")
        run_id, attempt = runs.start(conn, product, as_of, version, role, code_version=code_version,
                                     data_version=data_version, execution=execution)
    log("grades.run.start", product=product, as_of=as_of, model_version=version, role=role, attempt=attempt)
    try:
        model = get_model(version.removesuffix(TEST_SUFFIX))
        if getattr(model, "PRODUCT", product) != product:
            raise GradeError(f"模型 {model.VERSION} 属于产品 {model.PRODUCT}，不是 {product}")
        body = grade_day(features, model, as_of, data_through, role=role)
        if version.endswith(TEST_SUFFIX):
            body["model_version"] = version
        with connect() as conn:
            problems = validate(body, previous_body(conn, product, version, as_of),
                                max_changed=MAX_DAILY_CHANGED_BY_PRODUCT.get(product, MAX_DAILY_CHANGED))
        if problems:
            detail = "；".join(problems)
            with connect() as conn:
                runs.note(conn, run_id, universe_name=body["universe"]["name"],
                          universe_size=body["universe"]["size"], counts=body["counts"])
                runs.finish(conn, run_id, "failed", "validate_failed", detail)
            log("grades.run.failed", severity="ERROR", product=product, as_of=as_of, model_version=version,
                error_kind="validate_failed", error=detail)
            return Step(version, role, "failed", f"validate_failed: {detail}")
        with connect() as conn:
            done = publish(conn, product, body, run_id)
        detail = "" if done.state == "published" else ("same as the published content" if done.state == "duplicate"
                                                       else "differs from the published content, not published")
        return Step(version, role, done.state, detail, done.seq)
    except (GradeError, KeyError) as e:          # KeyError: models.get cannot find this version
        kind, err = "model_error", f"{type(e).__name__}: {e}"
    except Exception as e:  # noqa: BLE001 -- any error in the model or content generation: record it, don't affect the next model
        kind, err = "internal", f"{type(e).__name__}: {e}"
    with connect() as conn:
        runs.finish(conn, run_id, "failed", kind, err)
    log("grades.run.failed", severity="ERROR", product=product, as_of=as_of, model_version=version,
        error_kind=kind, error=err)
    return Step(version, role, "failed", f"{kind}: {err}")


def backfill(connect, store, product: str, days, models=None, *, code_version: str, execution: str | None = None,
             on_day=None, history: bool = False) -> list[tuple[date, Step]]:
    """Backfill: publish grades for a series of past grading days (ql grades backfill). Each day builds the feature
    table on the spot under point-in-time rules (not written to the data directory), then goes through the same
    run_model as every day (check, publish, dedupe). **Oldest date first**: sequence numbers follow the dates, and the
    grade-change check compares with the day before.

    - Which version runs on a day is that day's current version (plan); if models is given, only those. No current
      version that day: skip.
    - history=True (backfill history before releasing a new version, ql versions release): every day runs the
      versions in models, with role HISTORY_ROLE.
    - Days already published: skipped, never changed.
    - It uses **today's** data version and code, only seeing what was knowable each day; so it is "history recomputed
      on today's data", published now, not back then.
    Returns [(grading day, Step)]. on_day(grading day, that day's Step list): called after each day (for progress)."""
    from quantlab.data.portal import DataPortal
    from quantlab.factors.api import build_features

    portal = DataPortal(store)
    out = []
    for day in sorted(set(days)):
        with connect() as conn:
            specs = history_specs(conn, product, models) if history else plan(conn, product, day)
        if models and not history:
            specs = [s for s in specs if s["model_version"] in models]
        with connect() as conn:                 # pick out what's already published: no feature table needed for it
                                                # (switching back to an old version, most days are already out)
            done = [s for s in specs if runs.published(conn, product, day, s["model_version"])]
        steps = [Step(s["model_version"], s["role"], "skipped", "already published") for s in done]
        todo = [s for s in specs if s not in done]
        if todo:
            names = list(dict.fromkeys(f for s in todo for f in get_model(s["model_version"]).FEATURES))
            features = build_features(portal, [day], grid="D", names=names).set_index("sid")
            through = features["known_date"].iloc[0].date()
            steps += [run_model(connect, product, s, day, features, through, code_version=code_version,
                                data_version=store.version, execution=execution) for s in todo]
        out += [(day, s) for s in steps]
        if on_day:
            on_day(day, steps)
    return out


def exit_code(steps: list[Step]) -> int:
    """1 when any step did not end as published / duplicate / skipped."""
    ok = ("published", "duplicate", "skipped")
    return 1 if any(s.state not in ok for s in steps) else 0
