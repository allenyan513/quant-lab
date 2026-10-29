 # region imports
from AlgorithmImports import *
from alpha import SentimentAlphaModel
# endregion

class VirtualBlueAlbatross(QCAlgorithm):

    def initialize(self):
        self.set_end_date(datetime.now())
        self.set_start_date(self.end_date - timedelta(5*365))
        self.set_cash(100000)  # Set Strategy Cash

        num_etf = self.get_parameter("num_etf", 3)

        self.brain_universe_data = []
        self.etf_constituents_by_symbol = {}
        
        self.add_universe(
            BrainSentimentIndicatorUniverse, "BrainSentimentIndicatorUniverse", Resolution.DAILY, self.sentiment_universe_selection)

        # Sector ETFs from https:#www.cnbc.com/sector-etfs/
        tickers = [
            "XLE", # Energy Select Sector SPDR Fund
            "XLF", # Financial Select Sector SPDR Fund
            "XLU", # Utilities Select Sector SPDR Fund
            "XLI", # Industrial Select Sector SPDR Fund
            "GDX", # VanEck Gold Miners ETF
            "XLK", # Technology Select Sector SPDR Fund
            "XLV", # Health Care Select Sector SPDR Fund
            "XLY", # Consumer Discretionary Select Sector SPDR Fund
            "XLP", # Consumer Staples Select Sector SPDR Fund
            "XLB", # Materials Select Sector SPDR Fund
            "XOP", # Spdr S&P Oil & Gas Exploration & Production Etf
            "IYR", # iShares U.S. Real Estate ETF
            "XHB", # Spdr S&P Homebuilders Etf
            "ITB", # iShares U.S. Home Construction ETF
            "VNQ", # Vanguard Real Estate Index Fund ETF Shares
            "GDXJ",# VanEck Junior Gold Miners ETF
            "IYE", # iShares U.S. Energy ETF
            "OIH", # VanEck Oil Services ETF
            "XME", # SPDR S&P Metals & Mining ETF
            "XRT", # Spdr S&P Retail Etf
            "SMH", # VanEck Semiconductor ETF
            "IBB", # iShares Biotechnology ETF
            "KBE", # SPDR S&P Bank ETF
            "KRE", # SPDR S&P Regional Banking ETF
            "XTL"  # SPDR S&P Telecom ETF
        ]

        for ticker in tickers:
            etf_symbol = self.add_equity(ticker, Resolution.MINUTE).symbol
            self.add_universe(
                self.universe.etf(etf_symbol, Market.USA, self.universe_settings,
                    lambda constituents, symbol=etf_symbol: [] if self.etf_constituents_by_symbol.update({symbol: constituents}) else []))

        self.add_alpha(SentimentAlphaModel(self, num_etf))
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel(Expiry.END_OF_MONTH))
        
        self.set_warm_up(31, Resolution.DAILY)

    def sentiment_universe_selection(self, alt_coarse):
        self.brain_universe_data = alt_coarse
        return []

