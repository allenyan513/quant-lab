"""The trading calendar: the days the market was open.

Taken from the data (the days enough stocks traded), not from holiday rules:
a rule would have to know every one-off closing (a national day of mourning,
a hurricane). Every decision in qf happens at the close of one of these
sessions.
"""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np
import pandas as pd


class Calendar:
    def __init__(self, sessions: Iterable) -> None:
        s = pd.DatetimeIndex(pd.to_datetime(list(sessions))).normalize().unique().sort_values()
        if len(s) == 0:
            raise ValueError("a calendar needs at least one session")
        self._s = s
        self._v = s.to_numpy()

    def __len__(self) -> int:
        return len(self._s)

    def __contains__(self, day) -> bool:
        return self.is_session(day)

    @property
    def first(self) -> pd.Timestamp:
        return self._s[0]

    @property
    def last(self) -> pd.Timestamp:
        return self._s[-1]

    def sessions(self, start=None, end=None) -> pd.DatetimeIndex:
        lo = 0 if start is None else np.searchsorted(self._v, np.datetime64(pd.Timestamp(start)), "left")
        hi = len(self._v) if end is None else np.searchsorted(self._v, np.datetime64(pd.Timestamp(end)), "right")
        return self._s[lo:hi]

    def is_session(self, day) -> bool:
        d = np.datetime64(pd.Timestamp(day).normalize())
        i = np.searchsorted(self._v, d)
        return bool(i < len(self._v) and self._v[i] == d)

    def on_or_after(self, day) -> pd.Timestamp:
        """The first session on or after `day` (a Saturday release trades on Monday)."""
        i = np.searchsorted(self._v, np.datetime64(pd.Timestamp(day).normalize()), "left")
        if i >= len(self._v):
            raise KeyError(f"no session on or after {day} (calendar ends {self.last:%Y-%m-%d})")
        return self._s[i]

    def on_or_before(self, day) -> pd.Timestamp:
        i = np.searchsorted(self._v, np.datetime64(pd.Timestamp(day).normalize()), "right") - 1
        if i < 0:
            raise KeyError(f"no session on or before {day} (calendar starts {self.first:%Y-%m-%d})")
        return self._s[i]

    def offset(self, session, n: int) -> pd.Timestamp:
        """The session `n` sessions after `session` (n < 0: before)."""
        i = self._index(session) + n
        if not 0 <= i < len(self._v):
            raise KeyError(f"{n:+d} sessions from {session} is outside the calendar")
        return self._s[i]

    def on_or_after_many(self, days) -> pd.DatetimeIndex:
        """on_or_after() for an array; NaT after the calendar's end."""
        v = pd.DatetimeIndex(pd.to_datetime(days)).normalize().to_numpy()
        i = np.searchsorted(self._v, v, "left")
        out = np.full(len(i), np.datetime64("NaT"), dtype="datetime64[ns]")
        ok = i < len(self._v)
        out[ok] = self._v[i[ok]]
        return pd.DatetimeIndex(out)

    def offset_many(self, sessions, n: int) -> pd.DatetimeIndex:
        """offset() for an array of sessions; NaT where it falls outside."""
        idx = np.searchsorted(self._v, pd.DatetimeIndex(sessions).to_numpy(), "left") + n
        out = np.full(len(idx), np.datetime64("NaT"), dtype="datetime64[ns]")
        ok = (idx >= 0) & (idx < len(self._v))
        out[ok] = self._v[idx[ok]]
        return pd.DatetimeIndex(out)

    def month_ends(self, start=None, end=None) -> pd.DatetimeIndex:
        """The last session of each month, between start and end.

        The calendar's own last month counts only if it reaches that month's
        last weekday: data that stops on Oct 21 does not make Oct 21 a month
        end."""
        last = pd.Series(self._s, index=self._s).groupby(self._s.to_period("M")).max()
        final = last.index[-1]
        if self.last < pd.bdate_range(final.start_time, final.end_time)[-1]:
            last = last.iloc[:-1]
        out = pd.DatetimeIndex(last.to_numpy())
        if start is not None:
            out = out[out >= pd.Timestamp(start)]
        if end is not None:
            out = out[out <= pd.Timestamp(end)]
        return out

    def week_ends(self, start=None, end=None) -> pd.DatetimeIndex:
        """The last session of each week (Friday, or earlier in a holiday week)."""
        s = self.sessions(start, end)
        return pd.DatetimeIndex(pd.Series(s, index=s).groupby(s.to_period("W-FRI")).max().to_numpy())

    def _index(self, session) -> int:
        d = np.datetime64(pd.Timestamp(session).normalize())
        i = np.searchsorted(self._v, d)
        if i >= len(self._v) or self._v[i] != d:
            raise KeyError(f"{session} is not a session")
        return int(i)
