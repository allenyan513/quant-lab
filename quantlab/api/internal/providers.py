"""接口里会被测试和本地开发（dev.py）换掉的几样：数据目录、"现在"、运行目录和算法目录。
别的模块（评级查询、模型管理、数据复核、实验登记、因子库）接口文件直接 import。

    open_store       () -> 数据目录的当前版本；数据目录还没有建时给 None
    runs_root        运行目录：<data_root>/runs
    strategies_root  算法文件：strategies/
    now              () -> 现在（美东）。本地开发把它定在假数据的最后一天

测试和本地开发用 dataclasses.replace 换掉其中几样。
"""
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from quantlab.core import NY
from quantlab.core.settings import REPO


class Unavailable(Exception):
    """要的东西还没有（比如数据目录还没有建）。接口返回 503 和一句中文说明。"""


@dataclass
class Providers:
    open_store: Callable[[], Any]
    runs_root: Path
    strategies_root: Path = REPO / "strategies"
    now: Callable[[], datetime] = field(default=lambda: datetime.now(NY))

    def today(self) -> date:
        return self.now().astimezone(NY).date()


def real_providers(settings, connect) -> Providers:
    def open_store():
        from quantlab.data import mirror
        from quantlab.data.store import Store
        mirror.ensure_fresh(settings)              # 有正本：一分钟内没看过就看一眼它的 CURRENT（数据文件用到才下载）
        if not (settings.data_root / "CURRENT").exists():
            return None
        return Store(settings.data_root)

    return Providers(open_store=open_store, runs_root=settings.data_root / "runs")
