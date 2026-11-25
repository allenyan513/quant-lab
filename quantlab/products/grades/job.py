"""给一个版本算一天并发布：每日流水线、命令行 ql grades run 调的就是这里的 plan 和 run_model。

旧的 legends/qc-lab/qclab/grades/job.py 是一个等 QC 回测的状态机（每小时推进一步）。平台自己算评级以后不用等了，
只留下"这一天跑哪些模型"（plan）和"算、查、发布、判重、判冲突"（run_model）。
什么时候跑、失败了要不要重试、同一时刻只有一个流水线在跑，都是流水线（quantlab/jobs/）的事；即使两边同时跑，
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
    """按版本号找模型模块（quantlab.models.get）。测试里换成假模型。"""
    return importlib.import_module("quantlab.models").get(version)


HISTORY_ROLE = "shadow"        # 接口上给"补的历史"的 role：网站存下来，但不当成当前版本（contracts/grades.py 不改）


def plan(conn, product: str, as_of: date, models=None, test: bool = False) -> list[dict]:
    """这一天要跑什么：[{"model_version", "role", "schema_version", "universe"}]。平时就是这一天的当前版本一个。
    models：只跑这几个（必须已经登记在这个策略下；不是测试时还必须是这一天的当前版本）；默认是当前版本。
    test=True：角色都记成 test，版本号加 -test 后缀（不进网站的拉取列表，不占正式版本的位置）。
    测试可以跑任何已登记的版本。补历史不走这里（history_specs）。"""
    if product not in PRODUCTS:
        raise ValueError(f"策略 {product!r} 不对，只能是 {PRODUCTS}")
    current = [a for a in store.on_day(conn, product, as_of) if a["role"] == "primary"]
    if not models:
        chosen = current
    else:
        by_version = {a["model_version"]: a for a in current}
        chosen = []
        for mv in models:
            m = _registered(conn, product, mv)
            if mv not in by_version and not test:
                raise ValueError(f"{mv} 在 {as_of} 不是当前版本：用 --test 跑；要补它的历史用 ql versions release")
            chosen.append(by_version.get(mv) or {**m, "role": "test"})
    return [{"model_version": c["model_version"] + (TEST_SUFFIX if test else ""), "role": "test" if test else c["role"],
             "schema_version": c["schema_version"], "universe": c["universe"]} for c in chosen]


def _registered(conn, product, mv):
    m = store.model(conn, mv)
    if m is None:
        raise ValueError(f"{mv} 还没有登记")
    if m["product"] != product:
        raise ValueError(f"{mv} 属于策略 {m['product']}，不是 {product}")
    return m


def history_specs(conn, product: str, models) -> list[dict]:
    """补历史（发布一个新版本之前）：这几个版本按 HISTORY_ROLE 跑，不管那一天谁是当前版本。"""
    out = []
    for mv in models:
        m = _registered(conn, product, mv)
        out.append({"model_version": mv, "role": HISTORY_ROLE, "schema_version": m["schema_version"],
                    "universe": m["universe"]})
    return out


def previous_body(conn, product: str, model_version: str, as_of: date) -> dict | None:
    """同一个模型在**前一个交易日**已发布的内容；没有就是 None。validate 比换档用。
    只和前一个交易日比：漏发了几天以后再和更早的一天比，换档自然多，检查会一直通不过、一直卡住
    （短期信号一天就换四分之一）。隔了天就不比换档，别的检查照做。"""
    row = conn.execute("select payload::text as payload_text from job_runs where product = %s and model_version = %s "
                       "and as_of = %s and published_seq is not null limit 1",
                       (product, model_version, prev_session(as_of))).fetchone()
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


def backfill(connect, store, product: str, days, models=None, *, code_version: str, execution: str | None = None,
             on_day=None, history: bool = False) -> list[tuple[date, Step]]:
    """回补：给过去的一串评级日补发评级（ql grades backfill）。每一天当场按时点规则算因子表（不写进数据目录），
    再走和每天一样的 run_model（检查、发布、判重）。**按日期从早到晚**：发布序号跟着日期走，换档的检查也和前一天比。

    - 这一天跑哪个版本由那一天的当前版本定（plan）；models 给了就只跑其中的。这一天没有当前版本：跳过。
    - history=True（发布新版本之前补历史，ql versions release）：每一天都跑 models 里的版本，role 记成 HISTORY_ROLE。
    - 已经发布过的日子：跳过（skipped），不会改。
    - 用的是**现在**的数据版本和代码，只是每一天只看当时可知的数据；所以它是"按今天的数据重算的历史"，
      发布时间是现在，不是当时。
    返回 [(评级日, Step)]。on_day(评级日, 这一天的 Step 列表)：每做完一天叫一次（打印进度用）。"""
    from quantlab.data.portal import DataPortal
    from quantlab.factors.api import build_features

    portal = DataPortal(store)
    out = []
    for day in sorted(set(days)):
        with connect() as conn:
            specs = history_specs(conn, product, models) if history else plan(conn, product, day)
        if models and not history:
            specs = [s for s in specs if s["model_version"] in models]
        with connect() as conn:                 # 已经发布过的先挑出来：不用为它们算因子表（换回历史版本时多半都发过了）
            done = [s for s in specs if runs.published(conn, product, day, s["model_version"])]
        steps = [Step(s["model_version"], s["role"], "skipped", "已经发布过") for s in done]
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
    """有一步没有以 published / duplicate / skipped 结束时是 1。"""
    ok = ("published", "duplicate", "skipped")
    return 1 if any(s.state not in ok for s in steps) else 0
