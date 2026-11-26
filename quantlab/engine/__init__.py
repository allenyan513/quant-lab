"""引擎：QC 写法的算法和回测。对外的入口是 run_algorithm 和 AlgorithmImports。

    api.py         run_algorithm、RunResult
    exports.py     AlgorithmImports 导出的全部名字
    algorithm.py   QCAlgorithm
    loop.py        Engine：一天一天往前走
    clock.py       一天之内的时刻表
    context.py     时钟、DataPortal 和缓存（引擎和 QuantBook 共用）
    symbol.py      Symbol、SecurityIdentifier 和枚举
    securities.py  Security、SecurityManager
    brokerage.py   账户、下单、成交、公司行为（portfolio、market_order、set_holdings、liquidate…）
    framework.py   四步框架：Alpha（选股）、组合、风控、执行，各有几个现成的
    statistics.py  组合分析：净值、回撤、夏普、和基准比
    universe.py    add_universe、UniverseSettings、SecurityChanges
    fundamental.py Fundamental、字段对照表 fields.csv、横截面
    schedule.py    ScheduleManager、DateRules、TimeRules
    history.py     history()
    slice.py       Slice、TradeBar
    objectstore.py ObjectStore
    results.py     run.json、log.txt、charts/
    notify.py      notify.web 等：只记日志
    unsupported.py 第二、三层接口的名单
    quantbook.py   QuantBook
    cli.py         ql backtest、ql live
"""
