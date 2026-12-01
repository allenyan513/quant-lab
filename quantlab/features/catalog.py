"""Names and notes of the registered features, for the console's feature library (/api/features).

Reading them from the registry means importing every feature implementation (numpy, pandas, DataPortal), about 1 s on a cold Cloud Run
instance, for a list of names (2026-11-27, issue #268). So the list is written once into catalog.json and the console reads that.
tests/research/test_features.py checks it matches the registry: after adding or changing a feature, regenerate:

    uv run python -m quantlab.features.catalog
"""
import json
from pathlib import Path

CATALOG = Path(__file__).with_name("catalog.json")
FIELDS = ("name", "source", "note", "quarters", "bars")


def load() -> list[dict]:
    """[{name, source, note, quarters, bars}] in registration order."""
    return json.loads(CATALOG.read_text())


def build() -> list[dict]:
    """The same list from the registry itself (imports every feature)."""
    import quantlab.features.api  # noqa: F401  importing registers them
    from quantlab.features.registry import FEATURES
    return [{k: getattr(f, k) for k in FIELDS} for f in FEATURES.values()]


if __name__ == "__main__":
    CATALOG.write_text(json.dumps(build(), ensure_ascii=False, indent=1) + "\n")
    print(f"wrote {CATALOG}")
