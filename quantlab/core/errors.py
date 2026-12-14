"""Error types. The command line prints a QuantLabError as its message and its `fix` (the next step), never a traceback
(quantlab/cli/__init__.py); any other exception is a bug and keeps its traceback."""
from typing import ClassVar


class QuantLabError(Exception):
    """Base class of the errors the platform raises itself. `fix`: what the user does next; a subclass sets a default, a raise
    may pass its own (fix=...). Empty when the message already says it."""

    fix = ""

    def __init__(self, *args, fix: str | None = None):
        super().__init__(*args)
        if fix is not None:
            self.fix = fix


class ConfigError(QuantLabError):
    """A setting is missing or points at nothing (quantlab/core/settings.py)."""

    fix = "cp .env.example .env in the repo root, then fill in QUANTLAB_FMP_API_KEY (your own key from financialmodelingprep.com)"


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


class ModelFileError(QuantLabError):
    """A model file can't be used: missing, replaced (sha256 differs), in another format, or trained on other features (quantlab/models/trained.py)."""


class NotSupported(QuantLabError):
    """A strategy API name that is not implemented yet was called."""

    TIERS: ClassVar[dict[int, str]] = {2: "tier-2 API (orders and portfolio)", 3: "tier-3 API (other assets, intraday frequencies, brokers)"}

    def __init__(self, name: str, tier: int):
        self.name, self.tier = name, tier
        super().__init__(f"{name} is part of the {self.TIERS.get(tier, f'tier-{tier} API')}, not implemented yet")
