"""Grades for sweetvaluelab.com: the long-term grades and the short-term grades_short share one code path,
told apart by product.

**This whole directory is to be handed over to quant-trading (the sweetvaluelab project)** (Allen 2026-11-26):
quant-lab is a general quant platform and only puts out each strategy's daily results (quantlab/outputs.py,
results/<strategy ID>/<date>.json in the bucket); the five grades, publishing, /v1 and the "published never changes"
promise are the website's own business. Until the handover this keeps running as before; the platform touches it only at
a few wiring points (WIRING in tests/test_boundary.py), and after the handover it is deleted together with them.
Handover steps and what the website must change: HANDOFF.md.

    products.py  registry of grade products (long, short; grade-change caps, where /v1 is mounted, score horizon)
    contracts/   the contract with the website: output format grades.py (copied verbatim from the old project, never
                 changed by a byte), content hash payload.py

    daily.py     grade_day, validate: one day of the feature table -> the content to publish (pure functions)
    publish.py   publish: write to the database, detect duplicates and conflicts
    job.py       plan, run_model: compute one day for a version and publish it (what the daily pipeline calls)
    admin.py     versions: register, release (switch the current version)
    store.py     the grades_* tables
    compare.py   comparison report of two publications (used when taking over production)
    cli.py       ql grades, ql versions
    v1.py        /v1, /v1/short: the API the website reads grades from
    scores.py    version scores: check published grades once the answer is known (version_scores)
    watchdog.py  deadline check: alert when the current version has not published in time
    console/     console APIs for grades, versions and scores
    testing.py   fake grade content and DB records (for tests and local development)
"""
from quantlab.core import NY

from . import products as registry

PRODUCTS = registry.keys()          # the grade product registry lives in products.py
TEST_SUFFIX = "-test"            # version suffix for test runs: kept out of the website feed, takes no real version's slot

__all__ = ["NY", "PRODUCTS", "TEST_SUFFIX"]
