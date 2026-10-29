#region imports
from AlgorithmImports import *
#endregion


class TopStandardizedUnexpectedEarningsUniverseSelectionModel(FundamentalUniverseSelectionModel):
        
    _month = -1
    _hours = None
    _eps_by_symbol = {}   # Contains RollingWindow objects for all stocks
    _new_fine = []        # Contains new symbols selected at Coarse Selection
    
    def __init__(self, algorithm, universe_settings: UniverseSettings = None, coarse_size: int = 50, 
                top_percent: float = 0.05, months_eps_change: int = 12, months_count: int = 36, warm_up_for_live_mode: int = 1) -> None:
        def select(fundamental):
            # If it's a backtest and warm-up is over, save historical fundamental data into the ObjectStore so that you can use it in live mode
            if not algorithm.live_mode and not algorithm.is_warming_up and warm_up_for_live_mode:
                algorithm.object_store.save(self.OBJECT_STORE_MONTH_KEY, str(self._month))
                str_eps_by_symbol = {str(symbol): list(rolling_window)[::-1] for symbol, rolling_window in self._eps_by_symbol.items()}
                save_successful = algorithm.object_store.save(self.OBJECT_STORE_EPS_KEY, json.dumps(str_eps_by_symbol))
                algorithm.quit(f"Done warming up fundamentals. Save was successful: {save_successful}")
                return []
            
            if not self._hours or algorithm.live_mode:
                self._hours = algorithm.market_hours_database.get_entry(Market.USA, "SPY", SecurityType.EQUITY).exchange_hours
            
            selected = [ x for x in fundamental if x.has_fundamental_data and x.price > 5]
            sorted_by_dollar_volume = sorted(selected, key=lambda c: c.dollar_volume, reverse=True)
            self._new_fine = [c.symbol for c in sorted_by_dollar_volume[:coarse_size]]
            # Return all symbols that have appeared in Coarse Selection
            symbols = list( set(self._new_fine).union( set(self._eps_by_symbol.keys()) ) )

            sue_by_symbol = dict()
            
            for stock in fundamental:
                if stock.symbol not in symbols:
                    continue

                ### Save (symbol, rolling window of EPS) pair in dictionary
                if not stock.symbol in self._eps_by_symbol:
                    self._eps_by_symbol[stock.symbol] = RollingWindow[float](months_count)
                # update rolling window for each stock
                self._eps_by_symbol[stock.symbol].add(stock.earning_reports.basic_eps.three_months)
            
                ### Calculate SUE
            
                if stock.symbol in self._new_fine and self._eps_by_symbol[stock.symbol].is_ready:
            
                    # Calculate the EPS change from four quarters ago
                    rw = self._eps_by_symbol[stock.symbol]
                    eps_change = rw[0] - rw[months_eps_change]
                    
                    # Calculate the st dev of EPS change for the prior eight quarters
                    eps_list = list(rw)[::-1]
                    new_eps_list = eps_list[:months_count - months_eps_change:3]
                    old_eps_list = eps_list[months_eps_change::3]
                    eps_std = np.std( [ new_eps - old_eps for new_eps, old_eps in 
                                        zip( new_eps_list, old_eps_list )
                                    ] )
                    
                    # Get Standardized Unexpected Earnings (SUE)
                    sue_by_symbol[stock.symbol] = eps_change / eps_std
            
            # Sort and return the top quantile
            sorted_dict = sorted(sue_by_symbol.items(), key = lambda x: x[1], reverse = True)
            symbols = [ x[0] for x in sorted_dict[:math.ceil( top_percent * len(sorted_dict) )] ]
            return symbols

        super().__init__(select, universe_settings)

        # If it's live mode, load the historical fundamental data from the ObjectStore
        self.OBJECT_STORE_EPS_KEY = f"{algorithm.project_id}/fundamentals-warm-up"
        self.OBJECT_STORE_MONTH_KEY = f"{algorithm.project_id}/month"
        if algorithm.live_mode:
            if not algorithm.object_store.contains_key(self.OBJECT_STORE_EPS_KEY):
                algorithm.quit("No fundamental data in the ObjectStore. Run a backtest before deploying live.")
                return
            self._eps_by_symbol = {}
            for security_id, eps_list in json.loads(algorithm.object_store.read(self.OBJECT_STORE_EPS_KEY)).items():
                window = RollingWindow[float](months_count)
                for x in eps_list:
                    window.add(x)
                self._eps_by_symbol[algorithm.symbol(security_id)] = window
            self._month = int(algorithm.object_store.read(self.OBJECT_STORE_MONTH_KEY))



