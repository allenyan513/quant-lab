"""错误类型。"""


class QuantLabError(Exception):
    """平台自己抛出的错误的基类。"""


class StoreConflict(QuantLabError):
    """提交时 CURRENT 已经被别人改了。什么都没有改动。"""


class StoreReadOnly(QuantLabError):
    """这个数据目录是正本的缓存（quantlab/data/mirror.py），平时只读：要拿着流水线的锁才能写。"""


class SchemaError(QuantLabError):
    """写入的表不符合 TableSpec。"""


class NotVisible(QuantLabError):
    """通过 DataPortal 读了只给评估和模拟用的表。"""


class DataNotReady(QuantLabError):
    """FMP 还没有当天的数据。流水线：下次触发再试。"""


class DataCheckFailed(QuantLabError):
    """阻断级的数据检查没有通过。checks 是全部检查的结果；issues 是这次更新里发现的、要人看的问题
    （和 UpdateReport.issues 一样），数据没提交也要记下来。"""

    def __init__(self, checks, issues=()):
        self.checks = list(checks)
        self.issues = list(issues)
        failed = [c for c in self.checks if getattr(c, "level", "") == "block" and not getattr(c, "ok", True)]
        first = getattr(failed[0], "detail", "") if failed else ""
        super().__init__(f"{len(failed)} blocking check(s) failed" + (f": {first}" if first else ""))


class GradeError(QuantLabError):
    """生成评级时的错误（股票池为空、代码重复等）。"""


TIERS = {2: "tier-2 API (orders and portfolio)", 3: "tier-3 API (other assets, intraday frequencies, brokers)"}


class NotSupported(QuantLabError):
    """调了还没实现的 QC 接口。"""

    def __init__(self, name: str, tier: int):
        self.name, self.tier = name, tier
        super().__init__(f"{name} is part of the {TIERS.get(tier, f'tier-{tier} API')}, not implemented yet")
