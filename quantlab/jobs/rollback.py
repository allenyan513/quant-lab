"""Point the data's CURRENT back to an old version, holding the pipeline lock: no rollback while the pipeline is running.
Used by ql admin job rollback (quantlab/cli/job.py) and the service's POST /tasks/rollback (quantlab/cloud/tasks.py).
When there is a source of truth (the bucket), its CURRENT is changed (quantlab/data/mirror.py)."""
from quantlab.core.errors import QuantLabError
from quantlab.data import lock, mirror
from quantlab.data.store import Store


def rollback(settings, version: str) -> str | None:
    """None when done, else why not (the pipeline holds the lock, or the version does not exist)."""
    if mirror.enabled(settings):
        try:
            mirror.rollback(settings, version)
        except QuantLabError as e:
            return str(e)
        return None
    with lock.held(settings) as got:
        if not got:
            return "The pipeline is running (lock held); roll back after it finishes"
        Store.rollback(settings.data_root, version)
    return None
