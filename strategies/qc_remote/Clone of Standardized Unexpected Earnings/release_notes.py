#region imports
from AlgorithmImports import *
#endregion
# 27/10/2023: - Implement new Scheduled Universe function, and convert to pep8 syntax
#
# 27/10/2023: - Implement new Fundamental Universe Selection Model, merging coarse and fine selections
#
# 08/14/2023: -Reduced warm-up period to 30-days in live mode since the live feed for US fundamentals has a 30-day quota
#             -Reduced the `coarse_size` parameter to 50
#             -Adjusted the algorithm to utilize the ObjectStore to warm-up fundamental data older than 30-days
#             https://www.quantconnect.com/terminal/processCache?request=embedded_backtest_bc50228f65fd60a403e041ad494a58e2.html
#
# 04/15/2024: -Updated to PEP8 style
#             https://www.quantconnect.com/terminal/processCache?request=embedded_backtest_6b6be217580dab839425fc33c1bb181d.html

