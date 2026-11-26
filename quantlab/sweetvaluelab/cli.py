"""命令行：ql versions（策略的版本：发布、列出）、ql grades（手动给一天评级、看状态、对比两次发布）。

    ql versions list [--product grades]
    ql versions score [--product grades]     版本的成绩：把答案已经揭晓、还没算过的都算好存进库（一次性补齐用；平时流水线会算）
    ql versions release v6 --from 2026-12-01 [--history-from 2025-12-01 | --no-history] [--by allen] [--note "…"]
        发布 = 从某一天起换成这个版本（没登记的从 quantlab/models/ 的模块里取信息自动登记）。
        换之前先补它的历史（默认一年，按 HISTORY_ROLE 发布：网站存下来但不显示），网站个股页的一年走势才不会断。
        补历史有失败或冲突就不换。

    ql grades run --date 2026-11-24 [--product grades] [--models v4,v5] [--test] [--force] [--dry-run]
    ql grades backfill --from 2025-11-24 --to 2026-11-23 [--product grades]   回补一段日子（按那一天的当前版本）
    ql grades status [--date …] [--product grades]
    ql grades compare v2@2026-11-19 v4-test@2026-11-19

这些命令连的是 QCLAB_DATABASE_URL，**不会自动迁移数据库**（本地的 .env 可能指着线上库）：迁移在服务启动时做。
ql grades run 是评级这一层里唯一碰数据仓库的地方，而且只在这一层：通过 DataPortal 读 features 表的那一天；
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
    vs = subparsers.add_parser("versions", help="strategy versions: release, list").add_subparsers(dest="versions_command",
                                                                                     required=True)
    rel = vs.add_parser("release", help="switch to this version from a given day (backfills a year of history first)")
    rel.add_argument("model_version")
    rel.add_argument("--from", dest="first", required=True, type=date.fromisoformat, help="the first grading day on which it is the current version")
    rel.add_argument("--history-from", dest="history_from", type=date.fromisoformat, default=None,
                     help="where the history backfill starts (default: one year before --from)")
    rel.add_argument("--no-history", action="store_true", help="skip the history backfill (first version of a new strategy, or history already exists)")
    rel.add_argument("--by", default=None, help="who released it (default: $USER)")
    rel.add_argument("--note", default="")
    rel.add_argument("--product", choices=PRODUCTS, default=None, help="required when the version is neither registered nor has a model file")
    rel.add_argument("--schema", type=int, default=None)
    rel.add_argument("--universe", default=None)
    rel.add_argument("--description", default=None)
    rel.set_defaults(func=_release, model_file=None)
    ls = vs.add_parser("list", help="list versions and releases")
    ls.add_argument("--product", choices=PRODUCTS, default=None)
    ls.set_defaults(func=_list)
    sc = vs.add_parser("score", help="version scores: compute every revealed answer and save it to the DB (reads the local data directory)")
    sc.add_argument("--product", choices=PRODUCTS, default=None)
    sc.set_defaults(func=_score)

    g = subparsers.add_parser("grades", help="grades: run a day by hand, status, compare").add_subparsers(dest="grades_command",
                                                                                          required=True)
    r = g.add_parser("run", help="grade one day by hand (reads that day's features table)")
    r.add_argument("--date", required=True, type=date.fromisoformat)
    r.add_argument("--product", choices=PRODUCTS, default="grades")
    r.add_argument("--models", default=None, help="comma-separated; default: the current version on that day (other versions need --test)")
    r.add_argument("--test", action="store_true", help="record the role as test and suffix the version with -test; not served to the website")
    r.add_argument("--force", action="store_true", help="run again even if already published (the result can only be duplicate or conflict)")
    r.add_argument("--dry-run", action="store_true", help="build the grades, run the checks and print bucket counts without touching the DB")
    r.add_argument("--grid", choices=("D", "M"), default="D", help="which features grid to read (default: daily)")
    r.set_defaults(func=_run)
    b = g.add_parser("backfill", help="backfill: publish grades for a past range (current version of each day; published days are kept)")
    b.add_argument("--from", dest="first", required=True, type=date.fromisoformat)
    b.add_argument("--to", dest="last", required=True, type=date.fromisoformat)
    b.add_argument("--product", choices=PRODUCTS, default="grades")
    b.set_defaults(func=_backfill, models=None)
    st = g.add_parser("status", help="run status of the current version on a day")
    st.add_argument("--date", type=date.fromisoformat, default=None, help="default: the day due for grading (calendar.grading_day)")
    st.add_argument("--product", choices=PRODUCTS, default="grades")
    st.set_defaults(func=_status)
    c = g.add_parser("compare", help="compare two releases: version@date")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--json", action="store_true", help="print JSON instead of a text report")
    c.set_defaults(func=_compare)


def _connect(settings):
    from quantlab.core import db
    return db.connect(settings.db_url())


def _list(a, settings) -> int:
    from . import admin
    with _connect(settings) as conn:
        _dump(admin.describe(conn, a.product))
    return 0


def _score(a, settings) -> int:
    from quantlab.data.store import Store
    from quantlab.sweetvaluelab import scores as live
    with _connect(settings) as conn:
        n = live.precompute(conn, Store(settings.data_root), [a.product] if a.product else None)
    print(f"版本的成绩：新算了 {n} 行")
    return 0


def _release(a, settings) -> int:
    """登记（没登记过的）→ 补历史 → 换成当前版本。补历史有失败或冲突就停在换之前。"""
    from datetime import timedelta
    from functools import partial

    from quantlab.core import db

    from . import admin, store
    connect = partial(db.connect, settings.db_url())
    try:
        with connect() as conn:
            m = store.model(conn, a.model_version)
            if m is None:
                info = _model_info(a)
                admin.add_model(conn, a.model_version, info["product"], info["schema"], info["universe"],
                                info["description"], info["model_file"])
                print(f"登记了 {a.model_version}（{info['product']}）")
            product = (m or store.model(conn, a.model_version))["product"]
        if not a.no_history:
            first = a.history_from or a.first - timedelta(days=365)
            if not _history(a, settings, connect, product, first):
                return 1
        by = a.by or os.environ.get("USER") or getpass.getuser()
        with connect() as conn:
            admin.release(conn, a.model_version, a.first, by, a.note)
            _dump(admin.describe(conn, product))
    except admin.AdminError as e:
        print(f"versions：{e}", file=sys.stderr)
        return 2
    print(f"{product} 从 {a.first} 起是 {a.model_version}")
    return 0


def _history(a, settings, connect, product, first) -> bool:
    """补 a.model_version 在 [first, --from 的前一个评级日] 的历史。返回能不能接着换版本。"""
    from collections import Counter

    from quantlab.data import calendar as cal
    from quantlab.data.store import Store

    from . import job
    store = Store(settings.data_root)
    days = _days(store, first, cal.prev_session(a.first))
    print(f"补 {a.model_version} 的历史：{days[0] if days else first} 到 {days[-1] if days else '—'}，{len(days)} 个评级日；"
          f"数据版本 {store.version}")
    if not days:
        return True
    with publishing(settings, connect):
        done = job.backfill(connect, store, product, days, [a.model_version], code_version=settings.code_version,
                            execution=settings.execution, on_day=_show, history=True)
    counts = Counter(s.state for _, s in done)
    print("合计：" + "，".join(f"{k} {v}" for k, v in sorted(counts.items())))
    if counts.get("failed") or counts.get("conflict"):
        print("补历史有失败或冲突，没有换版本。查清楚再跑一遍（发过的日子会跳过）", file=sys.stderr)
        return False
    return True


def _days(store, first, last):
    """first 到 last 之间、数据够得着的评级日。"""
    from quantlab.data import calendar as cal
    from quantlab.data.portal import DataPortal
    last_data = DataPortal(store).at(None).visible_through
    return [d for d in cal.sessions_between(first, last) if d <= cal.next_session(last_data)]


def _show(day, steps):
    print(f"  {day}  " + ("  ".join(f"{s.model_version}({s.role}) {s.state}{' ' + s.detail if s.state == 'failed' else ''}"
                                     for s in steps) or "这一天没有当前版本，跳过"), flush=True)


def _model_info(a) -> dict:
    """登记一个版本要的各项：命令行给了就用命令行的，没给的从模型文件（quantlab.models.get）里取。"""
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
            print(f"{a.date} 没有要跑的（{a.product} 这一天没有当前版本；或者用 --models 和 --test）", file=sys.stderr)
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
    from quantlab.data.store import Store

    from . import job
    store = Store(settings.data_root)
    days = _days(store, a.first, a.last)
    if not days:
        print(f"{a.first} 到 {a.last} 之间没有能算的评级日", file=sys.stderr)
        return 1
    print(f"回补 {a.product}：{days[0]} 到 {days[-1]}，{len(days)} 个评级日；数据版本 {store.version}")
    connect = partial(db.connect, settings.db_url())
    with publishing(settings, connect):
        done = job.backfill(connect, store, a.product, days, code_version=settings.code_version,
                            execution=settings.execution, on_day=_show)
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
        for m in [m for m in store.on_day(conn, a.product, day) if m["role"] == "primary"]:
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
