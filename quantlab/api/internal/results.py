"""Reading the daily result files (quantlab/live/outputs.py) for the console: the overview and the strategy pages share these helpers.

The files are read the way the pipeline wrote them: a day's file through outputs.read (downloaded from the bucket once, it never changes),
index.json through outputs.read_index (re-read from the bucket on every call, it changes daily); the overview reads it through
index_cached, kept in memory for INDEX_TTL seconds. No table reads.
"""
import threading
import time
from datetime import date

from quantlab.live import outputs

INDEX_TTL = 60                      # seconds a results/<id>/index.json is kept in memory for the overview (it changes once a day)
_indexes: dict[tuple[str, str], tuple[float, dict | None]] = {}
_lock = threading.Lock()


def data_root(p):
    """The data directory (results/ lives under it, next to runs/)."""
    return p.runs_root.parent


def with_outputs(p) -> list[outputs.OutputStrategy]:
    """The strategies with outputs on in this site's strategies/ (outputs.enabled in their config.json)."""
    return outputs.output_strategies(p.strategies_root)


def read_day(p, strategy_id: str, day: date) -> dict | None:
    try:
        return outputs.read(data_root(p), strategy_id, day)
    except FileNotFoundError:
        return None


def index(p, strategy_id: str) -> dict | None:
    return outputs.read_index(data_root(p), strategy_id)


def index_cached(p, strategy_id: str, ttl: float = INDEX_TTL, clock=time.monotonic) -> dict | None:
    """index() kept in memory for ttl seconds per data directory and strategy: the overview reads every outputs strategy's index on
    each request, and a fresh read is a bucket download (outputs.read_index). A day written in the last minute shows a minute late."""
    key = (str(data_root(p)), strategy_id)
    with _lock:
        got = _indexes.get(key)
    if got is not None and clock() - got[0] < ttl:
        return got[1]
    value = index(p, strategy_id)
    with _lock:
        _indexes[key] = (clock(), value)
    return value


