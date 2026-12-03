"""Error types."""


class QuantLabError(Exception):
    """Base class of the errors the platform raises itself."""


class StoreConflict(QuantLabError):
    """CURRENT was already changed by someone else at commit time. Nothing was changed."""


class StoreReadOnly(QuantLabError):
    """This data directory is a cache of the source of truth (quantlab/data/mirror.py) and is read-only normally: writing needs the pipeline lock."""


class SchemaError(QuantLabError):
    """The table being written does not match its TableSpec."""


class NotVisible(QuantLabError):
    """A table meant only for evaluation and simulation was read through DataPortal."""


class DataNotReady(QuantLabError):
    """FMP does not have that day's data yet. Pipeline: retry on the next trigger."""


class DataCheckFailed(QuantLabError):
    """A blocking data check did not pass. checks is the result of all checks; issues are the problems found in this update that need a human to look
    (same as UpdateReport.issues), recorded even when the data was not committed."""

    def __init__(self, checks, issues=()):
        self.checks = list(checks)
        self.issues = list(issues)
        failed = [c for c in self.checks if getattr(c, "level", "") == "block" and not getattr(c, "ok", True)]
        first = getattr(failed[0], "detail", "") if failed else ""
        super().__init__(f"{len(failed)} blocking check(s) failed" + (f": {first}" if first else ""))


class GradeError(QuantLabError):
    """Error producing scores: a model file missing, replaced (sha256) or in another format (quantlab/models/trained.py)."""


TIERS = {2: "tier-2 API (orders and portfolio)", 3: "tier-3 API (other assets, intraday frequencies, brokers)"}


class NotSupported(QuantLabError):
    """A QC interface that is not implemented yet was called."""

    def __init__(self, name: str, tier: int):
        self.name, self.tier = name, tier
        super().__init__(f"{name} is part of the {TIERS.get(tier, f'tier-{tier} API')}, not implemented yet")
