from AlgorithmImports import *

class SentimentAlphaModel(AlphaModel):
    def __init__(self, algorithm, num_etf):
        self.algorithm = algorithm
        self.num_etf = num_etf
        self.month = -1
        self.score_by_sector = {}

    def update(self, algorithm, slice):
        # Rebalance?
        if algorithm.time.month == self.month: return []
        self.month = algorithm.time.month

        # Calculate sector sentiment
        for etf_symbol, etf_constituents_data in self.algorithm.etf_constituents_by_symbol.items():
            sector_symbols = set(data.symbol for data in etf_constituents_data)
            etf_weight_by_symbol = {}
            for symbol in sector_symbols:
                data = next((data for data in etf_constituents_data if data.symbol == symbol and data.weight), None)
                etf_weight_by_symbol[symbol] = data.weight if data else 0

            self.score_by_sector[etf_symbol] = sum([data.sentiment_30_days * etf_weight_by_symbol[data.symbol] 
                                                    for data in self.algorithm.brain_universe_data if data.symbol in sector_symbols])
                
        # Select target ETFs
        target_symbols = [score[0] for score in sorted(self.score_by_sector.items(), key=lambda x: x[1], reverse=True)[:self.num_etf]]

        # Rebalance targeted ETFs
        return [
            Insight.price(symbol, Expiry.END_OF_MONTH, InsightDirection.UP) for symbol in target_symbols
        ]

