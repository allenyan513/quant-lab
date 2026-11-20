"""模型登记和角色（契约 K8）。

从 legends/qc-lab/qclab/grades/admin.py 搬来，加了 product：每个模型属于一个产品，"当前的主模型"按产品找。
一个模型从某一天起有一个角色；什么都不改写，所以谁在哪段时间是主模型永远查得到。
"每个产品每天只有一个主模型""每个模型每天只有一个角色"数据库也会挡（排他约束，sql/010）。
命令行（ql admin ...）和控制台调的是同一组函数。
"""
from datetime import timedelta

from . import PRODUCTS, TEST_SUFFIX, store


class AdminError(Exception):
    pass


def add_model(conn, model_version, product, schema_version, universe, description, model_file):
    """登记一个模型。版本号全局唯一（两个产品之间也不能重复：grades_rows 只按版本号区分）。"""
    if product not in PRODUCTS:
        raise AdminError(f"产品 {product!r} 不对，只能是 {PRODUCTS}")
    if model_version.endswith(TEST_SUFFIX):
        raise AdminError(f"{model_version}：{TEST_SUFFIX} 后缀留给测试运行，不能用作版本号")
    existing = store.model(conn, model_version)
    if existing:
        raise AdminError(f"{model_version} 已经登记过了（产品 {existing['product']}）")
    store.add_model(conn, model_version, product, schema_version, universe, description, model_file)


def _require_model(conn, model_version):
    m = store.model(conn, model_version)
    if not m:
        raise AdminError(f"{model_version} 还没有登记（先 ql admin add-model）")
    return m


def _end_before(conn, assignment, day):
    """让一条还在生效的角色记录在 day 的前一天结束。一条从 day 当天或之后才开始的记录不能这样结束
    （那等于改写一个还没生效的决定：用更晚的日子结束它，或者手工修）。"""
    if assignment["effective_from"] >= day:
        raise AdminError(f"{assignment['model_version']} 从 {assignment['effective_from']} 起是 {assignment['role']}，"
                         f"不能在 {day} 之前结束")
    store.close_assignment(conn, assignment["id"], day - timedelta(days=1))


def set_primary(conn, model_version, effective_from, set_by, note=""):
    """model_version 从 effective_from 起是它所在产品的主模型。原来的主模型在前一天结束（之后没有角色：
    想继续跑它就再加成影子）；新主模型自己原来的影子角色也在前一天结束。"""
    product = _require_model(conn, model_version)["product"]
    current = store.open_assignment(conn, product, role="primary")
    if current and current["model_version"] == model_version:
        raise AdminError(f"{model_version} 已经是主模型了（从 {current['effective_from']} 起）")
    if current:
        _end_before(conn, current, effective_from)
    own = store.open_assignment(conn, product, model_version=model_version)
    if own:
        _end_before(conn, own, effective_from)
    store.add_assignment(conn, product, "primary", model_version, effective_from, set_by, note)


def add_shadow(conn, model_version, effective_from, set_by, note=""):
    product = _require_model(conn, model_version)["product"]
    own = store.open_assignment(conn, product, model_version=model_version)
    if own:
        raise AdminError(f"{model_version} 从 {own['effective_from']} 起已经是 {own['role']} 了")
    store.add_assignment(conn, product, "shadow", model_version, effective_from, set_by, note)


def end_role(conn, model_version, last_day):
    """model_version 的角色保持到 last_day（含），之后没有角色。"""
    product = _require_model(conn, model_version)["product"]
    own = store.open_assignment(conn, product, model_version=model_version)
    if not own:
        raise AdminError(f"{model_version} 现在没有生效的角色")
    if last_day < own["effective_from"]:
        raise AdminError(f"{model_version} 从 {own['effective_from']} 起才是 {own['role']}")
    store.close_assignment(conn, own["id"], last_day)


ASSIGNMENT_FIELDS = ("role", "effective_from", "effective_to", "set_at", "set_by", "note")


def describe(conn, product=None):
    """[{模型的各列..., assignments: [...]}]，命令行和 /v1/models 用。product 为 None 时是全部产品。"""
    out = []
    for m in store.models(conn, product):
        out.append({**m, "assignments": [{k: a[k] for k in ASSIGNMENT_FIELDS}
                                         for a in store.assignments(conn, m["model_version"])]})
    return out


def on_day(conn, product, as_of):
    """这一天有角色的模型，主模型在前：[{model_version, role, schema_version, universe}]（契约 K8）。"""
    return [{k: r[k] for k in ("model_version", "role", "schema_version", "universe")}
            for r in store.on_day(conn, product, as_of)]
