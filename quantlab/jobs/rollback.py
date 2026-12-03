"""Point the data's CURRENT back to an old version, holding the pipeline lock: no rollback while the pipeline is running.
Used by ql admin job rollback (quantlab/cli/jobs.py) and the service's POST /tasks/rollback (quantlab/jobs/http.py).
When there is a source of truth (the bucket), its CURRENT is changed (quantlab/data/mirror.py)."""
from functools import partial

from quantlab.contracts.errors import QuantLabError
from quantlab.core import db
from quantlab.data import mirror
from quantlab.data.store import Store

from .daily import PIPELINE_LOCK


def rollback(settings, version: str, connect=None) -> str | None:
    """None when done, else why not (the pipeline holds the lock, or the version does not exist)."""
    connect = connect or partial(db.connect, settings.db_url())
    if mirror.enabled(settings):
        try:
            mirror.rollback(settings, version, connect)
        except QuantLabError as e:
            return str(e)
        return None
    with connect() as conn, db.advisory_lock(conn, PIPELINE_LOCK) as got:
        if not got:
            return "The pipeline is running (lock held); roll back after it finishes"
        Store.rollback(settings.data_root, version)
    return None
