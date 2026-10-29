#region imports
from AlgorithmImports import *
#endregion
# 05/24/2023: -Updated universe selection timing to run at the start of each month.
#             -Added warm-up.
#             -Removed the risk management model so the algorithm could warm-up properly.
#             -Added OnWarmupFinished to liquidate existing holdings that aren't backed by active insights.
#             https://www.quantconnect.com/terminal/processCache?request=embedded_backtest_210cae3651bd5aa87f79cd88b5f8109b.html
#
# 05/24/2023: -Updated universe selection timing so that the first trading day of each month always has the latest universe already selected.
#              Before this change, if the first trading day of the month was a Monday, the universe selection would run on Tuesday morning, 
#              cancelling some of the month's insights during warm-up. 
#             https://www.quantconnect.com/terminal/processCache?request=embedded_backtest_3806b7739d53f7b3687a948d0613cb25.html
#
# 05/26/2023: -Updated IsRebalanceDue function in the portfolio construction model to avoid MOO orders when deploying outside of regular trading hours
#             https://www.quantconnect.com/terminal/processCache?request=embedded_backtest_d15053c45241cf1803495ca83f5452c5.html
#
# 07/13/2023: -Fixed warm-up logic to liquidate undesired portfolio holdings on re-deployment
#             -Set the MinimumOrderMarginPortfolioPercentage to 0
#             https://www.quantconnect.com/terminal/processCache?request=embedded_backtest_ac226bd3f017d0d0812d3b41fc25772a.html
#
# 10/27/2023: - Implement new Fundamental Universe Selection Model, merging coarse and fine selections
#
# 04/15/2023: -Updated to PEP8 style
#             -Added nan filter to universe selection
#             https://www.quantconnect.com/terminal/processCache?request=embedded_backtest_69e07892dfd0829a67f228ab5c7d7bdd.html

