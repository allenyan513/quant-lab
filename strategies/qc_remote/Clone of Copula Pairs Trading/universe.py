#region imports
from AlgorithmImports import *

from scipy.stats import kendalltau
#endregion


class MaximumKendallTauUniverseSelectionModel(ScheduledUniverseSelectionModel):
    
    _tickers = [  
        "QQQ", "XLK",
        "XME", "EWG", 
        "TNA", "TLT",
        "FAS", "FAZ",
        "XLF", "XLU",
        "EWC", "EWA",
        "QLD", "QID"
    ]

    def __init__(self, algorithm, lookback_days: int = 250) -> None:
        super().__init__(algorithm.date_rules.month_start(), algorithm.time_rules.midnight, self._select_universe)
        self._algorithm = algorithm
        self._lookback_days = lookback_days
        self._symbols = [Symbol.create(ticker, SecurityType.EQUITY, Market.USA) for ticker in self._tickers]

    def _select_universe(self,  date_time: datetime) -> List[Symbol]:
        history = self._algorithm.history(self._symbols, self._lookback_days, Resolution.DAILY, data_normalization_mode=DataNormalizationMode.SCALED_RAW)
        if history.empty:
            return Universe.UNCHANGED
        history = history.close.unstack(level=0)
        log_returns = (np.log(history) - np.log(history.shift(1))).dropna()
        
        tau = 0
        for i in range(0, len(self._symbols), 2):
            
            x = log_returns[self._symbols[i]]
            y = log_returns[self._symbols[i+1]]
            
            # Estimate Kendall rank correlation for each pair
            tau_ = kendalltau(x, y)[0]
            
            if tau > tau_:
                continue

            tau = tau_
            pair = self._symbols[i:i+2]
        
        return pair


