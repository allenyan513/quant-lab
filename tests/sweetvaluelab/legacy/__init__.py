"""Golden sample compared byte for byte with the old service (api-quant-lab in legends/qc-lab).

    make_seed.py   builds an "old database" (schema up to migration 004): seed.sql. Covers switching the primary model,
                   shadow, test, failures, retries, duplicates, conflicts, still running, market holidays, another
                   product, tickers with a dot
    requests.py    the same set of requests, and the comparison rules (the new service may only add the agreed fields)
    capture.py     records the old service's responses: responses.json (run only locally, with legends/; see file header)

test_legacy_golden.py loads seed.sql into a database migrated only to 004, migrates it to the latest (as when the
production database was taken over), starts the new service and compares each request with responses.json.
"""
