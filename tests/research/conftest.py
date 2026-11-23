"""因子、模型、研究的测试共用的夹具。"""
from datetime import date

import pandas as pd
import pytest

from quantlab.data.portal import DataPortal
from quantlab.factors.api import build_features, month_starts


@pytest.fixture(scope="session")
def monthly(store) -> pd.DataFrame:
    """在假数据上用因子的规则建的月度因子表（2020 年起每月第一个交易日，加上数据之后的下一个交易日）。"""
    p = DataPortal(store)
    return build_features(p, month_starts(p, date(2020, 1, 1), date(2025, 1, 31)), grid="M")
