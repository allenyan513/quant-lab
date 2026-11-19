"""因子（M2）：股票池规则、因子的登记、因子表的构建（契约 K6）。

    universe.py     股票池 us_top3000_adv1m（PRD 4.1 节）
    registry.py     @factor、Factor、Inputs（取数工具：ttm、quarters、age_days）
    fundamental.py  基本面因子
    price.py        价格因子
    api.py          build_features、write_features、factor_names、month_starts
    cli.py          ql features …

所有读取都通过 DataPortal，评级日 D 内部一律用 portal.at(D)，所以只用到 D−1 收盘为止的数据。
"""
