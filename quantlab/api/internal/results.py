"""Reading the daily result files (quantlab/outputs.py) for the console: the overview and the strategy pages share these helpers.

The files are read the way the pipeline wrote them: a day's file through outputs.read (downloaded from the bucket once, it never changes),
index.json through outputs.read_index (re-read from the bucket on every call, it changes daily). No table reads.
"""
from datetime import date

from quantlab import outputs


def data_root(p):
    """The data directory (results/ lives under it, next to runs/)."""
    return p.runs_root.parent


def with_outputs(p) -> list[outputs.OutputStrategy]:
    """The strategies with outputs on in this site's strategies/ (outputs.enabled in their config.json)."""
    return outputs.output_strategies(p.strategies_root)


def counts(body: dict) -> dict:
    """{as_of, generated_at, insights, up} of one result file."""
    return {"as_of": body["as_of"], "generated_at": body.get("generated_at"), "insights": len(body["insights"]),
            "up": sum(i["direction"] == "up" for i in body["insights"])}


def read_day(p, strategy_id: str, day: date) -> dict | None:
    try:
        return outputs.read(data_root(p), strategy_id, day)
    except FileNotFoundError:
        return None


def index(p, strategy_id: str) -> dict | None:
    return outputs.read_index(data_root(p), strategy_id)


def latest(p, strategy_id: str) -> dict | None:
    """counts() of the latest result file of a strategy; None if it has none."""
    got = index(p, strategy_id)
    if not got or not got.get("latest"):
        return None
    body = read_day(p, strategy_id, date.fromisoformat(got["latest"]))
    return None if body is None else counts(body)
