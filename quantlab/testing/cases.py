"""假数据里特意安排的情况（契约 K17）。每个常量是一只证券的 sid，在 make_store 生成的任何数据里都固定。

写测试时直接用：from quantlab.testing import cases; cases.SPLIT_4_FOR_1。
tests/m0_core/test_fixtures.py 逐个断言这些情况确实在数据里。
"""
from datetime import date

# —— 基准 ETF ——
SPY = 1                 # 有分红
RSP = 2
IWM = 3
QQQ = 4

# —— 公司 ——
SPLIT_4_FOR_1 = 5       # 2022-06-01 一拆四
REVERSE_SPLIT = 6       # 2021-03-01 十合一；合股前股价低于 $1
DIVIDEND_PAYER = 7      # 每季度分红
DELISTED = 8            # 2023-06-30 之后没有价格（被收购）
RENAMED = 9             # 2021-06-01 起代码从 OLDN 改成 NEWN
CLASS_A = 10            # 和 CLASS_B 是同一家公司；A 成交少
CLASS_B = 11            # 成交多；代码带点（对外 XYZ.B，FMP XYZ-B）
ADR = 12
PENNY = 13              # 股价一直低于 $1；没有 CIK
ILLIQUID = 14           # 市值大，但每天成交不到 $100 万
LATE_FILER = 15         # 2022 年四季度的财报到 2023-04-05 盘后才公布
RESTATED = 16           # 2021 年二季度的财报在 2022-03-15 有了版本 2（净利润改成原来的 80%）
PLACEHOLDER = 17        # 2020 年三季度财报的接收时间是占位值，known_date 是推算的
NEGATIVE_CAPITAL = 18   # 债务 + 权益 < 0
NO_STATEMENTS = 19      # 有价格，没有财报
IPO = 20                # 2023-09-01 才上市
FOREIGN = 21            # 财报一直用加元（CAD）报告；价格和市值照常是美元
CURRENCY_SWITCH = 22    # 财报 2021 年底以前用欧元（EUR），2022 年一季度起改用美元

FIRST_ORDINARY = 23     # 从这个 sid 起是没有特殊安排的普通公司

SPLIT_DATE = date(2022, 6, 1)
REVERSE_SPLIT_DATE = date(2021, 3, 1)
DELIST_DATE = date(2023, 6, 30)             # 最后一个交易日
RENAME_DATE = date(2021, 6, 1)              # 新代码生效的第一天
IPO_DATE = date(2023, 9, 1)
LATE_PERIOD = date(2022, 12, 31)            # LATE_FILER 晚报的那一期
LATE_KNOWN = date(2023, 4, 6)               # 那一期可知的日子（4 月 5 日盘后接收，顺延一天）
RESTATED_PERIOD = date(2021, 6, 30)
RESTATED_KNOWN = date(2022, 3, 15)          # 版本 2 可知的日子
PLACEHOLDER_PERIOD = date(2020, 9, 30)
SWITCH_PERIOD = date(2022, 3, 31)           # CURRENCY_SWITCH 第一期用美元报告的财报
FX_CURRENCIES = ("CAD", "EUR")              # fx_daily 里有的货币

SYMBOLS = {             # 固定的代码（对外的写法）
    SPY: "SPY", RSP: "RSP", IWM: "IWM", QQQ: "QQQ",
    RENAMED: "NEWN", CLASS_A: "XYZ.A", CLASS_B: "XYZ.B",
}
OLD_SYMBOL = "OLDN"     # RENAMED 改名之前的代码
