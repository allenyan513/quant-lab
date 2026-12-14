"""Engine: algorithms and backtests. The entry points are run_algorithm and quantlab.strategy.

    api.py         run_algorithm, RunResult
    exports.py     all the names quantlab.strategy exports
    algorithm.py   Algorithm
    loop.py        Engine: walks forward one day at a time
    clock.py       the timetable within a day
    context.py     clock, DataPortal and caches (shared by the engine and ResearchBook)
    symbol.py      Symbol, SecurityIdentifier and enums
    securities.py  Security, SecurityManager
    brokerage.py   account, orders, fills, corporate actions (portfolio, market_order, set_holdings, liquidate...)
    framework.py   four-step framework: Alpha (stock picking), portfolio, risk, execution, each with a few ready-made ones
    statistics.py  portfolio analysis: equity, drawdown, Sharpe, comparison with the benchmark
    universe.py    add_universe, UniverseSettings, SecurityChanges
    fundamental.py Fundamental, the field mapping table fields.csv, cross-section
    schedule.py    ScheduleManager, DateRules, TimeRules
    history.py     history()
    slice.py       Slice, TradeBar
    objectstore.py ObjectStore
    training.py    training a model inside a strategy: self.train, self.training_data, self.models (backtests only)
    results.py     run.json, log.txt, charts/
    notify.py      notify.web etc.: only write to the log
    unsupported.py list of the layer 2/3 interfaces
    research_book.py   ResearchBook
"""
