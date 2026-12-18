"""The data source interface: what QuantLab asks a data provider for, and the shape every answer must have.

A provider turns one data source (FMP, a free service, another QuantLab data directory) into rows of QuantLab's own
tables (quantlab/data/schemas.py). Everything after it (the loaders, the checks, features, backtests) reads only those
tables and never knows which source filled them.

How a provider is called:
- Securities are named by `symbols`: {the source's code: sid}. QuantLab issues the sids; a provider only puts the
  given sid on each row it returns. Codes use the dash spelling for classes and suffixes (BRK-B, GOOGL); a source that
  spells them otherwise converts in its own code. (The column that stores them is still called symbol_fmp.)
- Answers are DataFrames with the columns COLUMNS names for the method (dates as pandas datetimes). Methods that ask
  per security also return the codes that could not be fetched: a few are logged, many stop the run.
- Point-in-time rules belong to the provider when they come from the source's own fields (when a statement was
  accepted, when a rating was published): it fills known_date. Rules about QuantLab's own tables (statement versions,
  market caps from shares, split checks, delistings from stopped prices) stay in quantlab/data/ingest/ and the loaders.

What a provider offers is `datasets`. REQUIRED ones every provider must answer; an optional one it leaves out answers
empty (the defaults below), and the loaders write nothing for it.

To add a source: subclass Provider in quantlab/data/providers/<name>/, register it in quantlab/data/providers/__init__.py,
and run tests/data/test_providers.py against it (docs/how-it-works/11-data-sources.md).
"""
from collections.abc import Callable, Sequence
from datetime import date

import pandas as pd

from quantlab.core.errors import QuantLabError
from quantlab.data.schemas import TABLES

LISTING = ["symbol", "name", "exchange", "is_etf", "is_fund"]
PROFILE = ["symbol", "name", "exchange", "cik", "is_adr", "is_etf", "is_fund", "ipo_date", "sector", "industry"]
CHANGES = ["date", "old", "new"]
DELISTED = ["symbol", "name", "exchange", "delisted_date"]
ADJUSTED = ["sid", "date", "close"]
CAPS = ["sid", "date", "market_cap"]

COLUMNS: dict[str, list[str]] = {
    "listing": LISTING,                                     # securities trading today (stocks; the ETFs QuantLab keeps are named in ingest)
    "profiles": PROFILE,                                    # one row per code asked for and found
    "symbol_changes": CHANGES,                              # recent code changes, old -> new
    "delisted": DELISTED,                                   # companies delisted from the US exchanges, with the day
    "prices": list(TABLES["prices_daily"].columns),        # raw (unadjusted) daily bars
    "adjusted": ADJUSTED,                                   # closes adjusted for splits and dividends: a cross-check only
    "splits": list(TABLES["splits"].columns),
    "dividends": list(TABLES["dividends"].columns),
    "market_caps": CAPS,
    "statements": list(TABLES["statements"].columns),      # quarterly or annual, version 1, known_date from the filing
    "earnings": list(TABLES["earnings"].columns),
    "ratings": list(TABLES["ratings"].columns),
    "estimates": list(TABLES["estimates"].columns),
    "fx": list(TABLES["fx_daily"].columns),
    "treasury": list(TABLES["treasury_daily"].columns),     # Treasury yields by maturity, trading days only
}
REQUIRED = frozenset({"listing", "profiles", "prices", "splits", "dividends", "statements"})
OPTIONAL = frozenset(COLUMNS) - REQUIRED


def empty(dataset: str) -> pd.DataFrame:
    return pd.DataFrame(columns=COLUMNS[dataset])


def chunks(items: Sequence, size: int) -> list[list]:
    return [list(items[i:i + size]) for i in range(0, len(items), size)]


class SourceError(QuantLabError):
    """The data source failed: an outage, a refused key, too many securities it could not answer."""


Fetched = tuple[pd.DataFrame, list[str]]            # (rows, codes that could not be fetched)


class Provider:
    """Subclass it; implement the REQUIRED methods and any optional ones listed in `datasets`."""

    name = "base"                        # what --source takes; also the folder under raw/ its responses are archived in
    title = "the data source"            # how messages name it
    datasets: frozenset[str] = REQUIRED

    # what a run used, for progress lines and reports; a source with no such count leaves them 0
    calls = 0
    bytes = 0
    rate = 0                             # requests a minute now (0: no limit)

    @classmethod
    def from_settings(cls, settings, budget: bool = True) -> "Provider":
        """Set up from QuantLab's settings (quantlab/core/settings.py): the source's key, its rate. budget=False: no
        daily traffic limit (a first load). Raises QuantLabError with what to do when a setting it needs is missing."""
        raise NotImplementedError

    # -- Running --

    def probe(self, first: date) -> None:
        """A few cheap requests before a long load: the key works, every dataset is there, the history reaches first.
        Raises QuantLabError with what to do. Default: nothing to check."""

    def estimate_calls(self, securities: int, delisted: int, first: date, last: date) -> int:
        """Requests a first load of this many securities over first..last makes, for the estimate shown before it
        starts."""
        return 0

    def set_recorder(self, recorder: Callable[[str, dict, object], None] | None) -> None:
        """Where raw responses go to be archived beside the data (raw/<name>/): called with (endpoint, params, content).
        Default: nothing is archived."""

    def set_progress(self, progress: Callable[[str], None] | None) -> None:
        """Where a long fetch reports how far it is (called with one line of text). Default: it says nothing."""

    def set_answers(self, answers) -> None:
        """Keep the answers of this update and answer a rerun from them (quantlab/data/providers/answers.py). Default:
        nothing is kept."""

    def close(self) -> None:
        pass

    # -- Securities --

    def listing(self) -> pd.DataFrame:
        """The stocks trading today on the US exchanges (no ETFs or funds needed: QuantLab names the ETFs it keeps)."""
        raise NotImplementedError

    def profiles(self, codes: list[str]) -> pd.DataFrame:
        raise NotImplementedError

    def symbol_changes(self) -> pd.DataFrame:
        return empty("symbol_changes")

    def delisted(self) -> pd.DataFrame:
        return empty("delisted")

    # -- Prices --

    def prices(self, symbols: dict[str, int], first: date, last: date) -> Fetched:
        """Raw daily bars first..last, only trading days, a positive close."""
        raise NotImplementedError

    def adjusted(self, symbols: dict[str, int], first: date, last: date) -> pd.DataFrame:
        return empty("adjusted")

    def quotes(self, symbols: dict[str, int]) -> pd.DataFrame | None:
        """Today's market cap of many securities in few calls (columns sid, market_cap), only to spot a small stock that
        has grown (the daily update watches the smaller ones this way instead of fetching them in full). None: the
        source can't, and the update fetches every security in full."""
        return None

    def actions(self, symbols: dict[str, int], first: date, last: date) -> tuple[pd.DataFrame, pd.DataFrame]:
        """(splits, dividends) of these securities first..last. A split's ratio is shares after / shares before; a day
        that is not a trading day rolls to the next one."""
        raise NotImplementedError

    def recent_actions(self, symbols: dict[str, int], first: date, last: date) -> tuple[pd.DataFrame, pd.DataFrame]:
        """The same for the daily update's few days. Default: actions(); a source with a market-wide calendar is cheaper."""
        return self.actions(symbols, first, last)

    def market_caps(self, symbols: dict[str, int], first: date, last: date) -> pd.DataFrame:
        return empty("market_caps")

    # -- Fundamentals and events --

    def statements(self, symbols: dict[str, int], freq: str = "Q", limit: int = 16) -> Fetched:
        """The last `limit` periods (freq Q or A), all version 1, known_date the first close after the filing."""
        raise NotImplementedError

    def earnings(self, symbols: dict[str, int]) -> Fetched:
        return empty("earnings"), []

    def earnings_between(self, symbols: dict[str, int], first: date, last: date) -> pd.DataFrame:
        """Announcements first..last (the daily update). Default: the history of each, cut to the range."""
        if "earnings" not in self.datasets:
            return empty("earnings")
        rows, _ = self.earnings(symbols)
        return rows[(rows["announce_date"] >= pd.Timestamp(first)) & (rows["announce_date"] <= pd.Timestamp(last))]

    def ratings(self, symbols: dict[str, int]) -> Fetched:
        return empty("ratings"), []

    def ratings_since(self, symbols: dict[str, int], since: date) -> pd.DataFrame:
        """Rating changes from since on (the daily update). Default: the history of each, cut."""
        if "ratings" not in self.datasets:
            return empty("ratings")
        rows, _ = self.ratings(symbols)
        return rows[rows["date"] >= pd.Timestamp(since)]

    def estimates(self, symbols: dict[str, int], day: date) -> Fetched:
        """Today's consensus snapshot (date and known_date = day)."""
        return empty("estimates"), []

    def fx(self, currencies: list[str], first: date, last: date) -> Fetched:
        """USD per unit of each currency, trading days only."""
        return empty("fx"), []

    def treasury(self, first: date, last: date) -> Fetched:
        """Treasury yields by maturity (fractions a year) for first..last, trading days only; failed: the windows that
        could not be fetched ("first..last")."""
        return empty("treasury"), []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
