"""Names and notes of the registered factors, for the console's factor library (/api/factors).

Reading them from the registry means importing every factor implementation (numpy, pandas, DataPortal), about 1 s on a cold Cloud Run
instance, for a list of names (2026-11-27, issue #268). So the list is written once into catalog.json and the console reads that.
tests/research/test_factors.py checks it matches the registry: after adding or changing a factor, regenerate:

    uv run python -m quantlab.factors.catalog
"""
import json
from pathlib import Path

CATALOG = Path(__file__).with_name("catalog.json")
FIELDS = ("name", "source", "note", "quarters", "bars")


def load() -> list[dict]:
    """[{name, source, note, quarters, bars}] in registration order."""
    return json.loads(CATALOG.read_text())


def build() -> list[dict]:
    """The same list from the registry itself (imports every factor)."""
    import quantlab.factors.api  # noqa: F401  importing registers them
    from quantlab.factors.registry import FACTORS
    return [{k: getattr(f, k) for k in FIELDS} for f in FACTORS.values()]


if __name__ == "__main__":
    CATALOG.write_text(json.dumps(build(), ensure_ascii=False, indent=1) + "\n")
    print(f"wrote {CATALOG}")
