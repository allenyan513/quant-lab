"""Factors: stock pool rules, factor registration, building the factor table.

        universe.py     the stock pool us_top3000_adv1m
        registry.py     @factor, Factor, Inputs (data-access helpers: ttm, quarters, age_days)
        fundamental.py  fundamental factors
        price.py        price factors
        api.py          build_features, write_features, factor_names, month_starts
    cli.py          ql features …

All reads go through DataPortal; for rating date D, portal.at(D) is always used internally, so only data up to the D-1
close is used.
"""
