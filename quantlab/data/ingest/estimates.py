"""Analyst consensus estimates (estimates table): one snapshot saved every day.

The source has no history dimension (FMP's analyst-estimates): each report period has only one row of the "current" consensus, and past
periods give
their final value. So the history is not stored, and starting from the go-live day we save the one we see each day: date
= the day fetched, known_date = the same day.
Only what is saved this way is point-in-time correct, and later we can study "how estimates get revised".

Call volume: one call per security, one each for quarterly and annual. Fetching the whole market every day is too much,
so it rotates: each trading day fetches 1/GROUPS of the securities,
one full pass every GROUPS trading days. DataPortal.estimates(on=D) gives the latest snapshot visible on day D.
Only periods whose period end is later than 120 days before the fetch day are stored (the one that just ended and future
ones); earlier periods hold "final values", not estimates.
"""


from quantlab.data.schemas import TABLES

COLUMNS = list(TABLES["estimates"].columns)
GROUPS = 10                      # each security is fetched once every two weeks


def due(sids: list[int], turn: int) -> list[int]:
    """Which securities are up today: sid % GROUPS == turn % GROUPS."""
    return [s for s in sids if s % GROUPS == turn % GROUPS]
