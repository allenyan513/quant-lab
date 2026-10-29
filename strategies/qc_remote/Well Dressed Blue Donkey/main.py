from AlgorithmImports import *


class MultiAssetModelingAlgorithm(QCAlgorithm):

    _threshold = 0.005

    def initialize(self) -> None:
        self.set_start_date(2024, 9, 1)
        self.set_end_date(2024, 12, 31)
        # Seed the last price to set the initial price of the BTCUSDT holdings.
        self.set_security_initializer(
            BrokerageModelSecurityInitializer(
                self.brokerage_model, 
                FuncSecuritySeeder(self.get_last_known_prices)
            )
        )

        # Simulate a cash Bybit account.
        self.set_brokerage_model(BrokerageName.BYBIT, AccountType.CASH)
        self.set_account_currency("USDT", 0)
        spot_balance = 2  # BTC
        self.set_cash('BTC', spot_balance)

        # Request BTCUSD spot and future data to trade their price discrepancies.
        self._spot = self.add_crypto("BTCUSDT", market=Market.BYBIT)
        self._future = self.add_crypto_future("BTCUSDT", market=Market.BYBIT)

        # Simulate the portfolio is holding BTC cash initially via BTCUSDT position.
        # Note that the performance will also be affected by the BTC performance in the default account currency.
        self._spot.holdings.set_holdings(average_price=self._spot.price, quantity=spot_balance)
        self._trade_quantity = spot_balance/2

    def on_data(self, slice: Slice) -> None:
        # Wait for the Slice to contain QuoteBar objects for both assets.
        if not(self._spot.symbol in slice.quote_bars and self._future.symbol in slice.quote_bars):
            return
        # If the spot price is higher than the future price more than the threshold,
        # Do arbitration by selling the spot BTC and buying the future.
        if self._spot.price >= self._future.price * (1 + self._threshold) and not self._future.holdings.is_long:
            self.sell(self._spot.symbol, self._trade_quantity)
        # If the future price is higher than the spot price more than the threshold,
        # Do arbitration by buying the spot BTC and selling the future.
        if self._future.price >= self._spot.price * (1 + self._threshold) and self._future.holdings.is_long:
            self.sell(self._future.symbol, self._trade_quantity)

    def on_order_event(self, order_event: OrderEvent) -> None:
        # Order the buy-side of the arb only when the BTC is sold and USDT is obtained.
        if not(order_event.quantity < 0 and order_event.status == OrderStatus.FILLED):
            return
        security = self._future if order_event.symbol == self._spot.symbol else self._spot
        # Calculate the initial margin needed, we need to sell the same amount of BTC to obtain sufficient USDT for trade.
        margin = security.buying_power_model.get_initial_margin_requirement(
            InitialMarginParameters(security, self._trade_quantity)
        ).value
        # Check if USDT cash is sufficient to open the position.
        if self.portfolio.cash_book["USDT"].amount >= margin:
            self.buy(security.symbol, self._trade_quantity)
