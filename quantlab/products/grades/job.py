"""给一个模型算一天并发布（契约 K8）：每日流水线（M5）、命令行 ql grades run 调的就是这里的 plan 和 run_model。

旧的 legends/qc-lab/qclab/grades/job.py 是一个等 QC 回测的状态机（每小时推进一步）。平台自己算评级以后不用等了，
只留下"这一天跑哪些模型"（plan）和"算、查、发布、判重、判冲突"（run_model）。
什么时候跑、失败了要不要重试、同一时刻只有一个流水线在跑，都是 M5 的事；即使两边同时跑，
唯一索引也挡得住重复发布（publish.py）。

一次 run_model 的过程，每一小步一个短事务（connect() 每次开一个）：

    已经发布过且没有 force        -> skipped，什么都不记
    记一条 running 的运行记录
    grade_day                   -> 抛 GradeError：failed / model_error；别的异常：failed / internal
    validate（和同一模型上一个评级日比） -> 有问题：failed / validate_failed，不发布
    publish                     -> published / duplicate / conflict

**force** 只用来重跑一个失败的日子。已经发布过的日子即使 force 也不会改，只会得到 duplicate 或 conflict。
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
    """按版本号找模型模块（M2 的 quantlab.models.get）。测试里换成假模型。"""
    return importlib.import_module("quantlab.models").get(version)


def plan(conn, product: str, as_of: date, models=None, test: bool = False) -> list[dict]:
    """这一天要跑哪些模型，主模型在前：[{"model_version", "role", "schema_version", "universe"}]。
    models：只跑这几个（必须已经登记在这个产品下；不是测试时还必须这一天有角色）；默认是这一天有角色的全部。
    test=True：角色都记成 test，版本号加 -test 后缀（不进网站的拉取列表，不占正式版本的位置）。
    测试可以跑任何已登记的模型，不需要角色。"""
    if product not in PRODUCTS:
        raise ValueError(f"产品 {product!r} 不对，只能是 {PRODUCTS}")
    assigned = store.on_day(conn, product, as_of)
    if not models:
        chosen = assigned
    else:
        by_version = {a["model_version"]: a for a in assigned}
        chosen = []
        for mv in models:
            m = store.model(conn, mv)
            if m is None:
                raise ValueError(f"{mv} 还没有登记")
            if m["product"] != product:
                raise ValueError(f"{mv} 属于产品 {m['product']}，不是 {product}")
            if mv not in by_version and not test:
                raise ValueError(f"{mv} 在 {as_of} 没有角色：用 --test 跑，或者先给它一个角色（ql admin add-shadow）")
            chosen.append(by_version.get(mv) or {**m, "role": "test"})
    out = [{"model_version": c["model_version"] + (TEST_SUFFIX if test else ""), "role": "test" if test else c["role"],
            "schema_version": c["schema_version"], "universe": c["universe"]} for c in chosen]
    return sorted(out, key=lambda s: s["role"] != "primary")


def previous_body(conn, product: str, model_version: str, as_of: date) -> dict | None:
    """同一个模型在 as_of 之前最近一次已发布的内容；没有就是 None。validate 比换档用。"""
    row = conn.execute("select payload::text as payload_text from job_runs where product = %s and model_version = %s "
                       "and as_of < %s and published_seq is not null order by as_of desc limit 1",
                       (product, model_version, as_of)).fetchone()
    return None if row is None else json.loads(row["payload_text"])


def run_model(connect, product: str, spec: dict, as_of: date, features: pd.DataFrame, data_through: date, *,
              code_version: str, data_version: str, execution: str | None = None, force: bool = False) -> Step:
    """记运行记录 → grade_day → validate → publish。生成和发布里的任何错误都记进运行记录并返回 failed，不抛出
    （一个模型出错不影响下一个）。连不上数据库、连运行记录都记不了的时候才会抛出。"""
    version, role = spec["model_version"], spec["role"]
    with connect() as conn:
        if not force and runs.published(conn, product, as_of, version):
            return Step(version, role, "skipped", "已经发布过")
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
        detail = "" if done.state == "published" else ("和已发布的内容相同" if done.state == "duplicate"
                                                       else "和已发布的内容不同，没有发布")
        return Step(version, role, done.state, detail, done.seq)
    except (GradeError, KeyError) as e:          # KeyError：models.get 找不到这个版本
        kind, err = "model_error", f"{type(e).__name__}: {e}"
    except Exception as e:  # noqa: BLE001 —— 模型或内容生成里的任何错误：记下来，不影响下一个模型
        kind, err = "internal", f"{type(e).__name__}: {e}"
    with connect() as conn:
        runs.finish(conn, run_id, "failed", kind, err)
    log("grades.run.failed", severity="ERROR", product=product, as_of=as_of, model_version=version,
        error_kind=kind, error=err)
    return Step(version, role, "failed", f"{kind}: {err}")


def exit_code(steps: list[Step]) -> int:
    """主模型（或测试）没有以 published / duplicate / skipped 结束时是 1。影子失败不算（旧 job.exit_code 的规则）。"""
    ok = ("published", "duplicate", "skipped")
    return 1 if any(s.state not in ok and s.role != "shadow" for s in steps) else 0
