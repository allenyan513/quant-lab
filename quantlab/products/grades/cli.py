"""命令行：ql admin（模型登记和角色）、ql grades（手动给一天评级、看状态、对比两次发布）。契约 K15。

    ql admin add-model v5 --product grades --file long_v5 [--schema 2 --universe … --description …]
    ql admin set-primary v5 --from 2026-11-20 [--by allen] [--note "…"]
    ql admin add-shadow v4 --from 2026-11-20
    ql admin end-role v2 --last-day 2026-11-19
    ql admin list [--product grades]

    ql grades run --date 2026-11-24 [--product grades] [--models v4,v5] [--test] [--force] [--dry-run]
    ql grades backfill --from 2025-11-24 --to 2026-11-23 [--product grades] [--models v5]   回补一段日子（按那一天的角色）
    ql grades status [--date …] [--product grades]
    ql grades compare v2@2026-11-19 v4-test@2026-11-19
    ql grades api-diff --old <旧服务地址> --new <新服务地址>     两个服务对同一批 /v1 请求的返回逐个比（只发 GET）

这些命令连的是 QCLAB_DATABASE_URL，**不会自动迁移数据库**（本地的 .env 可能指着线上库）：迁移在服务启动时做。
ql grades run 是 M4 里唯一碰数据仓库的地方，而且只在这一层：通过 DataPortal 读 features 表的那一天；
grade_day、run_model 本身不碰数据仓库。
"""
import getpass
import json
import os
import sys
from contextlib import contextmanager
from datetime import date

from . import PRODUCTS


def _date(text):
    return date.fromisoformat(text) if text else None


def _dump(obj):
    print(json.dumps(obj, default=str, ensure_ascii=False, indent=1))


def register(subparsers) -> None:
    ad = subparsers.add_parser("admin", help="评级模型的登记和角色").add_subparsers(dest="admin_command", required=True)
    m = ad.add_parser("add-model", help="登记一个模型；--schema、--universe、--description 不给就从模型文件里取")
    m.add_argument("model_version")
    m.add_argument("--product", choices=PRODUCTS, default=None, help="默认取模型文件里的 PRODUCT")
    m.add_argument("--file", dest="model_file", default=None, help="quantlab/models/ 下的模块名，例如 long_v5")
    m.add_argument("--schema", type=int, default=None)
    m.add_argument("--universe", default=None)
    m.add_argument("--description", default=None)
    m.set_defaults(func=_admin)
    for name, what in (("set-primary", "从某一天起设为主模型"), ("add-shadow", "从某一天起加为影子")):
        s = ad.add_parser(name, help=what)
        s.add_argument("model_version")
        s.add_argument("--from", dest="first", required=True, type=date.fromisoformat)
        s.add_argument("--by", default=None, help="谁改的（默认 $USER）")
        s.add_argument("--note", default="")
        s.set_defaults(func=_admin)
    e = ad.add_parser("end-role", help="角色保持到某一天（含），之后没有角色")
    e.add_argument("model_version")
    e.add_argument("--last-day", dest="last", required=True, type=date.fromisoformat)
    e.set_defaults(func=_admin)
    ls = ad.add_parser("list", help="列出模型和角色记录")
    ls.add_argument("--product", choices=PRODUCTS, default=None)
    ls.set_defaults(func=_admin)

    g = subparsers.add_parser("grades", help="评级：手动跑一天、看状态、对比").add_subparsers(dest="grades_command",
                                                                                          required=True)
    r = g.add_parser("run", help="手动给一天评级（读数据仓库里那一天的因子表）")
    r.add_argument("--date", required=True, type=date.fromisoformat)
    r.add_argument("--product", choices=PRODUCTS, default="grades")
    r.add_argument("--models", default=None, help="逗号分隔；默认是这一天有角色的全部")
    r.add_argument("--test", action="store_true", help="角色记成 test、版本号加 -test，不进网站的拉取列表")
    r.add_argument("--force", action="store_true", help="已经发布过也再跑一遍（结果只会是 duplicate 或 conflict）")
    r.add_argument("--dry-run", action="store_true", help="只生成内容、跑检查、打印各档数量，不碰数据库")
    r.add_argument("--grid", choices=("D", "M"), default="D", help="读因子表的哪个网格（默认每日）")
    r.set_defaults(func=_run)
    b = g.add_parser("backfill", help="回补：给过去的一段日子补发评级（按那一天的角色；已发布的不改）")
    b.add_argument("--from", dest="first", required=True, type=date.fromisoformat)
    b.add_argument("--to", dest="last", required=True, type=date.fromisoformat)
    b.add_argument("--product", choices=PRODUCTS, default="grades")
    b.add_argument("--models", default=None, help="逗号分隔；默认是每一天有角色的全部")
    b.set_defaults(func=_backfill)
    st = g.add_parser("status", help="某一天各模型的运行情况")
    st.add_argument("--date", type=date.fromisoformat, default=None, help="默认是该评的那一天（K5 的 grading_day）")
    st.add_argument("--product", choices=PRODUCTS, default="grades")
    st.set_defaults(func=_status)
    c = g.add_parser("compare", help="两次发布的对比报告：模型版本@日期")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--json", action="store_true", help="打印 JSON 而不是文字报告")
    c.set_defaults(func=_compare)
    d = g.add_parser("api-diff", help="新旧两个服务对同一批 /v1 请求的返回逐个比（只发 GET；令牌用 QCLAB_API_TOKEN）")
    d.add_argument("--old", required=True, help="旧服务的地址")
    d.add_argument("--new", required=True, help="新服务的地址")
    d.set_defaults(func=_api_diff)


def _connect(settings):
    from quantlab.core import db
    return db.connect(settings.db_url())


def _admin(a, settings) -> int:
    from . import admin
    try:
        with _connect(settings) as conn:
            cmd = a.admin_command
            if cmd == "add-model":
                info = _model_info(a)
                admin.add_model(conn, a.model_version, info["product"], info["schema"], info["universe"],
                                info["description"], info["model_file"])
            elif cmd in ("set-primary", "add-shadow"):
                by = a.by or os.environ.get("USER") or getpass.getuser()
                fn = admin.set_primary if cmd == "set-primary" else admin.add_shadow
                fn(conn, a.model_version, a.first, by, a.note)
            elif cmd == "end-role":
                admin.end_role(conn, a.model_version, a.last)
            _dump(admin.describe(conn, getattr(a, "product", None) if cmd == "list" else None))
    except admin.AdminError as e:
        print(f"admin：{e}", file=sys.stderr)
        return 2
    return 0


def _model_info(a) -> dict:
    """add-model 的各项：命令行给了就用命令行的，没给的从模型文件（quantlab.models.get）里取。"""
    from .job import get_model
    module = None
    try:
        module = get_model(a.model_version)
    except (KeyError, ModuleNotFoundError):
        pass
    info = {"product": a.product or getattr(module, "PRODUCT", None),
            "schema": a.schema or getattr(module, "SCHEMA", None),
            "universe": a.universe or getattr(module, "UNIVERSE", None),
            "description": a.description or getattr(module, "DESCRIPTION", None),
            "model_file": a.model_file or (module.__name__.rsplit(".", 1)[-1] if module else None)}
    missing = [k for k in ("product", "schema", "universe", "description") if not info[k]]
    if missing:
        from .admin import AdminError
        raise AdminError(f"找不到模型文件 {a.model_version}，要手填：{', '.join('--' + k for k in missing)}")
    return info


def load_features(settings, as_of: date, grid: str = "D"):
    """数据仓库里 as_of 这一天的因子表（全部行，含不在股票池里的），和它用到的数据截至哪天。
    通过 DataPortal 读：as_of 当天 00:00 的视角，只看得到 D−1 收盘为止的数据。"""
    import pandas as pd

    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store
    store = Store(settings.data_root)
    features = DataPortal(store, as_of=as_of).features(on=as_of, grid=grid, only_universe=False)
    if features.empty:
        raise SystemExit(f"因子表里没有 {as_of}（grid={grid}）：先 ql features build")
    data_through = pd.Timestamp(features["known_date"].max()).date()
    return features, data_through, store.version


def _run(a, settings) -> int:
    from functools import partial

    from quantlab.core import db

    from . import job
    from .daily import grade_day, validate
    features, data_through, data_version = load_features(settings, a.date, a.grid)
    wanted = [m.strip() for m in (a.models or "").split(",") if m.strip()] or None
    if a.dry_run:
        versions = wanted or [v for v in _all_versions(a.product)]
        out = []
        for v in versions:
            body = grade_day(features, job.get_model(v), a.date, data_through, role="test" if a.test else None)
            out.append({"model_version": v, "as_of": body["as_of"], "data_through": body["data_through"],
                        "universe": body["universe"], "counts": body["counts"], "problems": validate(body)})
        _dump(out)
        return 0
    connect = partial(db.connect, settings.db_url())
    with publishing(settings, connect, test=a.test):
        with connect() as conn:
            specs = job.plan(conn, a.product, a.date, wanted, a.test)
        if not specs:
            print(f"{a.date} 没有要跑的模型（{a.product} 这一天没有角色；或者用 --models 和 --test）", file=sys.stderr)
            return 1
        steps = [job.run_model(connect, a.product, s, a.date, features, data_through, code_version=settings.code_version,
                               data_version=data_version, execution=settings.execution, force=a.force) for s in specs]
    _dump([s.__dict__ for s in steps])
    return job.exit_code(steps)


@contextmanager
def publishing(settings, connect, test: bool = False):
    """手动发布正式评级（ql grades run、ql grades backfill）之前的两道关：
    - 代码有没提交的改动（代码版本带 -dirty）不发布正式评级：发布了就撤不回，得说得清是哪版代码算的。测试角色不管。
    - 拿每日流水线的那把锁：和定时同时发布时，发布序号的先后可能和提交的先后相反，网站按序号拉会漏一条。
      拿不到（流水线正在跑）就报错退出。"""
    from quantlab.core.db import advisory_lock
    from quantlab.jobs.daily import PIPELINE_LOCK
    if not test and settings.code_version.endswith("-dirty"):
        raise SystemExit(f"代码有没提交的改动（{settings.code_version}），不能发布正式评级。先提交，或者用 --test")
    with connect() as conn, advisory_lock(conn, PIPELINE_LOCK) as got:
        if not got:
            raise SystemExit("每日流水线（或另一个发布任务）正在跑，拿不到锁。等它跑完再试")
        yield


def _backfill(a, settings) -> int:
    from collections import Counter
    from functools import partial

    from quantlab.core import db
    from quantlab.data import calendar as cal
    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store

    from . import job
    store = Store(settings.data_root)
    last_data = DataPortal(store).at(None).visible_through
    days = [d for d in cal.sessions_between(a.first, a.last) if d <= cal.next_session(last_data)]
    if not days:
        print(f"{a.first} 到 {a.last} 之间没有能算的评级日（数据到 {last_data}）", file=sys.stderr)
        return 1
    wanted = [m.strip() for m in (a.models or "").split(",") if m.strip()] or None
    print(f"回补 {a.product}：{days[0]} 到 {days[-1]}，{len(days)} 个评级日；数据版本 {store.version}")

    def show(day, steps):
        print(f"  {day}  " + ("  ".join(f"{s.model_version}({s.role}) {s.state}{' ' + s.detail if s.state == 'failed' else ''}"
                                         for s in steps) or "这一天没有模型有角色，跳过"), flush=True)

    connect = partial(db.connect, settings.db_url())
    with publishing(settings, connect):
        done = job.backfill(connect, store, a.product, days, wanted,
                            code_version=settings.code_version, execution=settings.execution, on_day=show)
    counts = Counter(s.state for _, s in done)
    print("合计：" + "，".join(f"{k} {v}" for k, v in sorted(counts.items())))
    return 1 if counts.get("failed") or counts.get("conflict") else 0


def _all_versions(product):
    import importlib
    return importlib.import_module("quantlab.models").all_versions(product)


def _status(a, settings) -> int:
    from quantlab.core import runs
    from quantlab.data import calendar

    from . import store
    day = a.date or calendar.grading_day()
    out = {"as_of": day, "product": a.product, "models": []}
    with _connect(settings) as conn:
        for m in store.on_day(conn, a.product, day):
            done = runs.published(conn, a.product, day, m["model_version"])
            last = runs.last_run(conn, a.product, day, m["model_version"])
            out["models"].append({"model_version": m["model_version"], "role": m["role"],
                                  "published_seq": done["published_seq"] if done else None,
                                  "last_status": last and last["status"], "error_kind": last and last["error_kind"],
                                  "error": last and last["error"]})
    _dump(out)
    return 0


def _compare(a, settings) -> int:
    from . import compare
    with _connect(settings) as conn:
        report = compare.compare(conn, compare.parse_key(a.a), compare.parse_key(a.b))
    if a.json:
        _dump({**report, "crosstab": [{"a": ga, "b": gb, "n": n} for (ga, gb), n in report["crosstab"].items()]})
    else:
        print(compare.render(report), end="")
    return 0


def _api_diff(a, settings) -> int:
    from . import apidiff
    result = apidiff.run(a.old, a.new, settings.api_token)
    for path, diff in result["differences"].items():
        print(path)
        for line in diff:
            print("  " + line)
    print(f"比了 {result['checked']} 个请求，{len(result['differences'])} 个有差别")
    return 1 if result["differences"] else 0
