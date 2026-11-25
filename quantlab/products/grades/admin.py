"""版本：一个策略一串版本，同一天只有一个当前版本（Allen 2026-11-25：不要"模型、主模型、影子、停用"这几个概念）。

- **版本** = grades_models 的一行（策略 + 版本号，代码在 quantlab/models/ 下一个版本一个模块）。
- **发布**（release）= 从某一天起换成这个版本：原来的当前版本在前一天结束。像 git 把 HEAD 指到一个新提交上，
  谁在哪段时间是当前版本永远查得到（grades_role_assignments 里 role = primary 的记录就是发布记录）。
- 不是当前版本的就是历史版本，不用另外起名字。
- 角色表里 role = shadow 的老记录（2026-11-25 以前的影子）留着当历史，不再新加：sql/036 把还开着的结束了。

"每个策略每天只有一个当前版本"数据库也会挡（排他约束，sql/010）。命令行（ql versions ...）和后台调的是同一组函数。
"""
from datetime import timedelta

from . import PRODUCTS, TEST_SUFFIX, store


class AdminError(Exception):
    pass


def add_model(conn, model_version, product, schema_version, universe, description, model_file):
    """登记一个版本。版本号全局唯一（两个策略之间也不能重复：grades_rows 只按版本号区分）。"""
    if product not in PRODUCTS:
        raise AdminError(f"策略 {product!r} 不对，只能是 {PRODUCTS}")
    if model_version.endswith(TEST_SUFFIX):
        raise AdminError(f"{model_version}：{TEST_SUFFIX} 后缀留给测试运行，不能用作版本号")
    existing = store.model(conn, model_version)
    if existing:
        raise AdminError(f"{model_version} 已经登记过了（策略 {existing['product']}）")
    store.add_model(conn, model_version, product, schema_version, universe, description, model_file)


def _require_model(conn, model_version):
    m = store.model(conn, model_version)
    if not m:
        raise AdminError(f"{model_version} 还没有登记（ql versions release 会自动登记）")
    return m


def release(conn, model_version, effective_from, set_by, note=""):
    """model_version 从 effective_from 起是它所在策略的当前版本。原来的当前版本、还开着的老影子记录都在前一天结束。

    换回一个历史版本也是这样发布一次（一个版本可以有好几段"当前"）。
    原来的当前版本从 effective_from 当天或之后才开始的，不能这样结束（那等于改写一个还没生效的发布）：拒绝。"""
    product = _require_model(conn, model_version)["product"]
    current = store.open_assignment(conn, product, role="primary")
    if current and current["model_version"] == model_version:
        raise AdminError(f"{model_version} 已经是当前版本了（从 {current['effective_from']} 起）")
    # 要在前一天结束的：还开着的记录，加上这个版本自己盖过 effective_from 的老影子记录（sql/036 结束在迁移那天的）
    ending = {a["id"]: a for a in store.open_assignments(conn, product)}
    ending |= {a["id"]: a for a in store.assignments(conn, model_version)
               if a["role"] == "shadow" and (a["effective_to"] is None or a["effective_to"] >= effective_from)}
    for a in ending.values():
        if a["effective_from"] >= effective_from:
            raise AdminError(f"{a['model_version']} 从 {a['effective_from']} 起是 {a['role']}，"
                             f"不能在 {effective_from} 之前结束")
    for a in ending.values():
        store.close_assignment(conn, a["id"], effective_from - timedelta(days=1))
    store.add_assignment(conn, product, "primary", model_version, effective_from, set_by, note)


ASSIGNMENT_FIELDS = ("role", "effective_from", "effective_to", "set_at", "set_by", "note")


def describe(conn, product=None):
    """[{版本的各列..., assignments: [...]}]，命令行和 /v1/models 用。product 为 None 时是全部策略。
    assignments 是这个版本做过当前版本的时间段（老数据里还有 shadow 的段）。"""
    out = []
    for m in store.models(conn, product):
        out.append({**m, "assignments": [{k: a[k] for k in ASSIGNMENT_FIELDS}
                                         for a in store.assignments(conn, m["model_version"])]})
    return out


def on_day(conn, product, as_of):
    """这一天的当前版本：[{model_version, role, schema_version, universe}]，没有就是空表。"""
    return [{k: r[k] for k in ("model_version", "role", "schema_version", "universe")}
            for r in store.on_day(conn, product, as_of) if r["role"] == "primary"]
