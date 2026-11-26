"""Registry of trading strategies (products): the console, pipeline, deadline check and pre-publish checks all read
this one place (Allen 2026-11-22).

One "strategy" = one product: its own model versions, daily published grades, research and backtests. Datasets and the
feature library are shared by all strategies and are not here.
**To add a strategy**: add an entry to PRODUCTS and set PRODUCT in the model module (quantlab/models/) to its key; no
new database tables (grades, roles and runs are all split by the product column). The console list and navigation
gain an entry on their own.

Every strategy today has the form "five grades S to D". Add fields to Product when another form comes along (direct
positions, buy/sell signals).
"""
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Product:
    key: str                              # product in the database and APIs
    title: str                            # name shown in the console
    horizon: str                          # this strategy's horizon, one phrase
    summary: str                          # one sentence on what it grades
    needs_primary: bool                   # True = live: a current version must publish on time every day
                                          # (else an alert and the pipeline fails)
    max_daily_changed: float              # pre-publish check: cap on the share of grade changes vs the previous day
    v1_prefix: str | None = None          # where the website API is mounted; None = not public yet
    studies: tuple[str, ...] = ()         # registered studies whose names start with these belong to this strategy
    algorithms: tuple[str, ...] = ()      # algorithms under strategies/ that belong to this strategy (for backtests)
    # version scores (quantlab/sweetvaluelab/scores.py): horizons to check answers, in trading days; the first is the
    # official one, the rest are early references before the answer is known
    score_horizons: tuple[int, ...] = (7,)
    # main metric: beat = share of S beating SPY minus that of all (the long grades' promise to the website);
    # spread = mean return of S minus D
    main_metric: str = "spread"


PRODUCTS: dict[str, Product] = {p.key: p for p in (
    Product("grades", "Long-term grades", "12 months", "Grades S/A/B/C/D by how likely a stock is to beat SPY over the next 12 months", needs_primary=True,
            max_daily_changed=0.4, v1_prefix="/v1",
            studies=("single_factor", "long_model", "baseline", "ml_lgbm_", "lab_"),
            algorithms=("long_12m",), score_horizons=(252, 21, 63), main_metric="beat"),
    # short grades change fast: on real data over the last year the daily change median is 26%, max 45% (measured
    # 2026-11-22), so the cap is 60%.
    # public since 2026-11-25: the website pulls /v1/short; must publish on time daily, the deadline check reports it
    Product("grades_short", "Short-term signal", "7 trading days", "Five buckets by where a stock's return over the next 7 trading days ranks among all stocks",
            needs_primary=True, max_daily_changed=0.6, v1_prefix="/v1/short", studies=("short_",), algorithms=("short_7d",),
            score_horizons=(7,), main_metric="spread"),
)}


def get(key: str) -> Product:
    try:
        return PRODUCTS[key]
    except KeyError:
        raise KeyError(f"No strategy {key!r}; known: {list(PRODUCTS)}") from None


def keys() -> tuple[str, ...]:
    return tuple(PRODUCTS)


def describe() -> list[dict]:
    """List for the console: one entry per strategy (fields as in Product)."""
    return [{**asdict(p), "studies": list(p.studies), "algorithms": list(p.algorithms),
             "score_horizons": list(p.score_horizons)} for p in PRODUCTS.values()]


def of_study(name: str) -> str | None:
    """Which strategy a study (by registered name) belongs to; None if none match (a shared study)."""
    for p in PRODUCTS.values():
        if any(name.startswith(prefix) for prefix in p.studies):
            return p.key
    return None
