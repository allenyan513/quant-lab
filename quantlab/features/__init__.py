"""Features: the platform's shared feature library. Every strategy reads the same features table (self.features): stock pool
rules, feature registration, building the table. No strategy's own code lives here.

        universe.py     the stock pool us_top3000_adv1m
        registry.py     @feature, Feature, Inputs (data-access helpers: ttm, quarters, age_days)
        fundamental.py  fundamental features
        price.py        price features
        technical.py    technical features (RSI, moving averages, volume, ...)
        api.py          build_features, write_features, feature_names, month_starts
        catalog.py      catalog.json: name, source, note of every feature, read without importing the implementations
        coverage.py     feature coverage (feature_coverage table), read by the dashboard's Features page
    The command line (ql features …) is quantlab/cli/features.py.

All reads go through DataPortal; for rating date D, portal.at(D) is always used internally, so only data up to the D-1
close is used.
"""
