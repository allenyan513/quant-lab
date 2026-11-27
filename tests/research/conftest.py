"""Fixtures shared by the factor, model and research tests."""
from datetime import date

import pandas as pd
import pytest

from quantlab.data.portal import DataPortal
from quantlab.factors.api import build_features, month_starts


@pytest.fixture(scope="session")
def monthly(store) -> pd.DataFrame:
    """Monthly factor table built on the fake data with the factor rules (the first trading day of each month from 2020,
    plus the next trading day after the data)."""
    p = DataPortal(store)
    return build_features(p, month_starts(p, date(2020, 1, 1), date(2025, 1, 31)), grid="M")
