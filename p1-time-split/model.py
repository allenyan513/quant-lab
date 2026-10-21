"""
model.py  (P1)
==============
The model from v4 (2026-10-20-finance-v4), unchanged, so that P1 changes ONE
thing only: how the data is split into training and test sets.

    inputs  : the core 20 ratios + Sector
    features: v4's engineering (4 yes/no flags + a revenue size band)
    pipeline: median fill -> QuantileTransformer, missing flags, one-hot
    model   : RandomForest with v4's tuned settings
"""

from __future__ import annotations

import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import MissingIndicator, SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import (
    FunctionTransformer,
    OneHotEncoder,
    QuantileTransformer,
)
from stock_data import CORE_FEATURES, SECTOR

RANDOM_STATE = 100
INPUT_COLUMNS = CORE_FEATURES + [SECTOR]

FLAG_FEATURES = ["HasRnD", "HasInventory", "PaysDividend", "IsProfitable"]
CATEGORICAL_FEATURES = ["SizeBand", SECTOR]
SIZE_BANDS = [(100e6, "Small"), (1e9, "Mid"), (10e9, "Large")]


def revenue_band(value: float) -> str:
    if pd.isna(value):
        return "Unknown"
    if value <= 0:
        return "NoRevenue"
    for upper, name in SIZE_BANDS:
        if value < upper:
            return name
    return "Mega"


def positive_flag(values: pd.Series) -> pd.Series:
    """1.0 if > 0, 0.0 if not, NaN if unknown (v1's rule)."""
    return (values > 0).astype(float).where(values.notna())


def engineer_features(df: pd.DataFrame) -> pd.DataFrame:
    """v4's feature engineering. Stateless: each row is handled on its own."""
    out = df[CORE_FEATURES].apply(pd.to_numeric, errors="coerce").astype(float)
    out["HasRnD"] = positive_flag(out["R&D to Revenue"])
    out["HasInventory"] = positive_flag(out["Inventory Turnover"])
    out["PaysDividend"] = positive_flag(out["Dividend Yield"])
    out["IsProfitable"] = positive_flag(out["netProfitMargin"])
    out["SizeBand"] = out["Revenue"].map(revenue_band).astype(object)
    out[SECTOR] = df[SECTOR].astype(object)
    return out


def build_model() -> Pipeline:
    """v4's pipeline + v4's tuned RandomForest (CV ROC-AUC 0.756 in v4)."""
    preprocess = ColumnTransformer(
        [
            (
                "ratios",
                Pipeline(
                    [
                        ("impute", SimpleImputer(strategy="median")),
                        (
                            "scale",
                            QuantileTransformer(
                                output_distribution="normal", random_state=RANDOM_STATE
                            ),
                        ),
                    ]
                ),
                CORE_FEATURES,
            ),
            ("missing", MissingIndicator(error_on_new=False), CORE_FEATURES),
            ("flags", SimpleImputer(strategy="most_frequent"), FLAG_FEATURES),
            (
                "categorical",
                Pipeline(
                    [
                        ("impute", SimpleImputer(strategy="most_frequent")),
                        (
                            "encode",
                            OneHotEncoder(handle_unknown="ignore", sparse_output=False),
                        ),
                    ]
                ),
                CATEGORICAL_FEATURES,
            ),
        ]
    )
    forest = RandomForestClassifier(
        n_estimators=300,
        max_depth=None,
        max_features="sqrt",
        min_samples_leaf=5,
        n_jobs=-1,
        random_state=RANDOM_STATE,
    )
    return Pipeline(
        [
            ("features", FunctionTransformer(engineer_features, validate=False)),
            ("preprocess", preprocess),
            ("model", forest),
        ]
    )
