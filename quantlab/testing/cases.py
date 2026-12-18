"""Cases deliberately arranged in the fake data. Each constant is the sid of one security, fixed in any data generated
by make_store.

Use them directly when writing tests: from quantlab.testing import cases; cases.SPLIT_4_FOR_1.
tests/core/test_fixtures.py asserts one by one that these cases really are in the data.
"""
from datetime import date

# -- Benchmark ETF --
SPY = 1                 # has dividends
RSP = 2
IWM = 3
QQQ = 4

# -- Companies --
SPLIT_4_FOR_1 = 5       # 2022-06-01 4-for-1 split
REVERSE_SPLIT = 6       # 2021-03-01 1-for-10 reverse split; before the reverse split the price is below $1
DIVIDEND_PAYER = 7      # pays a dividend every quarter
DELISTED = 8            # no prices after 2023-06-30 (acquired)
RENAMED = 9             # code changed from OLDN to NEWN starting 2021-06-01
CLASS_A = 10            # the same company as CLASS_B; A trades little
CLASS_B = 11            # trades a lot; the code has a dot (XYZ.B publicly, XYZ-B at FMP)
ADR = 12
PENNY = 13              # price always below $1; no CIK
ILLIQUID = 14           # large market cap, but under $1 million traded per day
LATE_FILER = 15         # the Q4 2022 statements were not published until after the close on 2023-04-05
RESTATED = 16           # the Q2 2021 statements got version 2 on 2022-03-15 (net income changed to 80% of the original)
PLACEHOLDER = 17        # the receipt time of the Q3 2020 statements is a placeholder, known_date is imputed
NEGATIVE_CAPITAL = 18   # debt + equity < 0
NO_STATEMENTS = 19      # has prices, no statements
IPO = 20                # only listed on 2023-09-01
FOREIGN = 21            # statements always reported in CAD (Canadian dollars); prices and market cap are USD as usual
CURRENCY_SWITCH = 22    # statements in EUR (euros) until the end of 2021, in USD from Q1 2022

FIRST_ORDINARY = 23     # ordinary companies with no special arrangement start from this sid

SPLIT_DATE = date(2022, 6, 1)
REVERSE_SPLIT_DATE = date(2021, 3, 1)
DELIST_DATE = date(2023, 6, 30)             # last trading day
RENAME_DATE = date(2021, 6, 1)              # first day the new code is in effect
IPO_DATE = date(2023, 9, 1)
LATE_PERIOD = date(2022, 12, 31)            # the period LATE_FILER reported late
# the day that period became knowable (received after the close on April 5, rolled forward one day)
LATE_KNOWN = date(2023, 4, 6)
RESTATED_PERIOD = date(2021, 6, 30)
RESTATED_KNOWN = date(2022, 3, 15)          # the day version 2 became knowable
PLACEHOLDER_PERIOD = date(2020, 9, 30)
SWITCH_PERIOD = date(2022, 3, 31)           # the first period CURRENCY_SWITCH reported statements in USD
FX_CURRENCIES = ("CAD", "EUR")              # currencies in fx_daily
# treasury_daily: the 1-month yield from each date on, roughly the real path (cuts in March 2020, hikes from March 2022)
TREASURY_MONTH1 = {date(2019, 1, 2): 0.024, date(2019, 8, 1): 0.020, date(2020, 3, 16): 0.0005, date(2022, 3, 17): 0.004,
                   date(2022, 6, 16): 0.015, date(2022, 9, 22): 0.030, date(2022, 11, 3): 0.040, date(2023, 3, 23): 0.047,
                   date(2023, 7, 27): 0.054, date(2024, 9, 19): 0.049, date(2024, 11, 8): 0.046}

SYMBOLS = {             # fixed codes (public spelling)
    SPY: "SPY", RSP: "RSP", IWM: "IWM", QQQ: "QQQ",
    RENAMED: "NEWN", CLASS_A: "XYZ.A", CLASS_B: "XYZ.B",
}
OLD_SYMBOL = "OLDN"     # code before RENAMED was renamed
