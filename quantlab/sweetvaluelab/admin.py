"""Versions: each strategy has a chain of versions, with exactly one current version per day (Allen 2026-11-25: no
more "model, primary model, shadow, retired" concepts).

- **Version** = one row of grades_models (strategy + version number; code in quantlab/models/, one module per version).
- **Release** = switch to this version from a given day: the previous current version ends the day before. Like git
  pointing HEAD at a new commit; who was current over which period can always be looked up (the role = primary records
  in grades_role_assignments are the release records).
- A version that is not current is a past version; it needs no other name.
- Old role = shadow records in the role table (shadows from before 2026-11-25) stay as history and are no longer
  added: sql/036 ended the ones still open.

The database also enforces "one current version per strategy per day" (an exclusion constraint, sql/010). The CLI
(ql versions ...) and the console call the same functions.
"""
from datetime import timedelta

from . import PRODUCTS, TEST_SUFFIX, store


class AdminError(Exception):
    pass


def add_model(conn, model_version, product, schema_version, universe, description, model_file):
    """Register a version. Version numbers are globally unique (not repeated across strategies either: grades_rows
    tells them apart only by version)."""
    if product not in PRODUCTS:
        raise AdminError(f"bad strategy {product!r}, must be one of {PRODUCTS}")
    if model_version.endswith(TEST_SUFFIX):
        raise AdminError(f"{model_version}: the {TEST_SUFFIX} suffix is reserved for test runs, not for version numbers")
    existing = store.model(conn, model_version)
    if existing:
        raise AdminError(f"{model_version} is already registered (strategy {existing['product']})")
    store.add_model(conn, model_version, product, schema_version, universe, description, model_file)


def _require_model(conn, model_version):
    m = store.model(conn, model_version)
    if not m:
        raise AdminError(f"{model_version} is not registered (ql versions release registers it automatically)")
    return m


def release(conn, model_version, effective_from, set_by, note=""):
    """model_version is its strategy's current version from effective_from on. The previous current version and any
    old shadow records still open end the day before.

    Switching back to a past version is also one release like this (a version can be current for several periods).
    If the previous current version starts on or after effective_from, it cannot be ended this way (that would rewrite
    a release not yet in effect): rejected."""
    product = _require_model(conn, model_version)["product"]
    current = store.open_assignment(conn, product, role="primary")
    if current and current["model_version"] == model_version:
        raise AdminError(f"{model_version} is already the current version (since {current['effective_from']})")
    # to end the day before: records still open, plus this version's own old shadow records that reach past
    # effective_from (sql/036 ended them on the migration day)
    ending = {a["id"]: a for a in store.open_assignments(conn, product)}
    ending |= {a["id"]: a for a in store.assignments(conn, model_version)
               if a["role"] == "shadow" and (a["effective_to"] is None or a["effective_to"] >= effective_from)}
    for a in ending.values():
        if a["effective_from"] >= effective_from:
            raise AdminError(f"{a['model_version']} is {a['role']} since {a['effective_from']}, "
                             f"cannot end before {effective_from}")
    for a in ending.values():
        store.close_assignment(conn, a["id"], effective_from - timedelta(days=1))
    store.add_assignment(conn, product, "primary", model_version, effective_from, set_by, note)


ASSIGNMENT_FIELDS = ("role", "effective_from", "effective_to", "set_at", "set_by", "note")


def describe(conn, product=None):
    """[{the version's columns..., assignments: [...]}], for the CLI and /v1/models. product None: all strategies.
    assignments are the periods this version was current (old data also has shadow periods)."""
    out = []
    for m in store.models(conn, product):
        out.append({**m, "assignments": [{k: a[k] for k in ASSIGNMENT_FIELDS}
                                         for a in store.assignments(conn, m["model_version"])]})
    return out


def on_day(conn, product, as_of):
    """This day's current version: [{model_version, role, schema_version, universe}], empty if none."""
    return [{k: r[k] for k in ("model_version", "role", "schema_version", "universe")}
            for r in store.on_day(conn, product, as_of) if r["role"] == "primary"]
