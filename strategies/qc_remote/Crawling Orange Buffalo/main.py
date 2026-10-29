# QuantConnect (Lean) algorithm: S&P500 Daily Scanner (snake_case version)
# - Scans up to 500 large-cap equities daily after market close
# - Computes EMA, MACD, RSI, Bollinger Bands, ATR, CCI
# - Applies simple multi-indicator rules to detect Buy / Sell signals
# - Aggregates results and sends a single summary email each day
# - DOES NOT PLACE TRADES

from AlgorithmImports import *

class SP500DailyScanner(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2025, 10, 1)
        self.set_cash(100000)

        # Use daily resolution for scanning
        # self.universe_settings.resolution = Resolution.Daily
        # self.set_universe_selection
        # self.add_universe_selection(universe_selection=)

        # Coarse selection: choose top 500 by dollar volume and non-zero price
        self.add_universe(self.coarse_selection_function)

        # storage for symbol -> indicators
        self.indicators = {}
        self.symbols = []

        # store previous macd diff to detect crosses
        self.prev_macd_diff = {}

        # email recipient - change to your email or configure via project settings
        self.email_to = "your@email.com"

        # schedule daily scan 10 minutes after market close (NYSE)
        self.schedule.on(self.date_rules.every_day(), self.time_rules.after_market_close("SPY", 10), self.daily_scan)

        # logging control
        self.last_sent_date = None

    # === Universe selection ===
    def coarse_selection_function(self, fundamental: list[Fundamental]) -> List[Symbol]:
        sorted_by_dollar_volume = sorted(fundamental, key=lambda x: x.dollar_volume, reverse=True)
        return [c.symbol for c in sorted_by_dollar_volume[:100]]
        

    def on_securities_changed(self, changes:SecurityChanges) -> None:
        # Add indicators for newly added symbols
        for added in changes.added_securities:
            sym = added.symbol
            if sym in self.indicators:
                continue

            # Attach daily consolidator/indicators
            resolution = Resolution.DAILY

            # EMA short & long
            ema_short = self.ema(sym, 5, resolution)
            ema_long = self.ema(sym, 20, resolution)

            # MACD (fast=12, slow=26, signal=9)
            macd = self.macd(sym, 12, 26, 9, MovingAverageType.EXPONENTIAL, resolution)

            # RSI
            rsi = self.rsi(sym, 14, MovingAverageType.WILDERS, resolution)

            # Bollinger Bands (period=20, k=2)
            bb = self.bb(sym, 20, 2, MovingAverageType.SIMPLE, resolution)

            # ATR
            atr = self.atr(sym, 14, MovingAverageType.WILDERS, resolution)

            # CCI
            cci = self.cci(sym, 20, MovingAverageType.SIMPLE, resolution)

            
            self.warm_up_indicator(sym, ema_short)
            self.warm_up_indicator(sym, ema_long)
            self.warm_up_indicator(sym, macd)
            self.warm_up_indicator(sym, rsi)
            self.warm_up_indicator(sym, bb)
            self.warm_up_indicator(sym, atr)
            self.warm_up_indicator(sym, cci)

            self.indicators[sym] = {
                'ema_short': ema_short,
                'ema_long': ema_long,
                'macd': macd,
                'rsi': rsi,
                'bb': bb,
                'atr': atr,
                'cci': cci,
            }
            self.prev_macd_diff[sym] = None

        # Remove symbols that left the universe
        for removed in changes.removed_securities:
            sym = removed.symbol
            if sym in self.indicators:
                del self.indicators[sym]
            if sym in self.prev_macd_diff:
                del self.prev_macd_diff[sym]

    # Helper to ensure indicators are ready
    def indicators_ready(self, sym):
        ind = self.indicators.get(sym)
        if not ind:
            return False
        for k, v in ind.items():
            if v is None or not v.is_ready:
                return False
        return True

    # Main daily scan
    def daily_scan(self):
        # Avoid sending more than once per day
        if self.last_sent_date == self.time.date():
            return

        signals = []

        # iterate over tracked symbols
        for sym, inds in list(self.indicators.items()):
            try:
                if not self.indicators_ready(sym):
                    continue

                price = self.securities[sym].close

                if price <= 0:
                    continue

                ema_s = inds['ema_short'].current.value
                ema_l = inds['ema_long'].current.value
                macd_val = inds['macd'].current.value
                macd_signal = inds['macd'].signal.current.value
                macd_diff = macd_val - macd_signal
                rsi = inds['rsi'].current.value
                bb_upper = inds['bb'].upper_band.current.value
                bb_lower = inds['bb'].lower_band.current.value
                bb_mid = inds['bb'].middle_band.current.value
                atr = inds['atr'].current.value
                cci = inds['cci'].current.value

                prev_diff = self.prev_macd_diff.get(sym)

                # Define rules (examples)
                buy_reasons = []
                sell_reasons = []

                # Rule 1: MACD bullish cross
                if prev_diff is not None and prev_diff <= 0 and macd_diff > 0:
                    buy_reasons.append('MACD_goldencross')

                # Rule 2: EMA trend confirmation
                if ema_s > ema_l:
                    pass  # trending up
                else:
                    pass  # trending down

                # Rule 3: Mean-reversion buy: price below lower BB and RSI < 35
                if price < bb_lower and rsi < 20:
                    buy_reasons.append('BB_lower_and_RSI_oversold')

                # Rule 4: Breakout sell: price above upper BB and RSI > 70
                if price > bb_upper and rsi > 80:
                    sell_reasons.append('BB_upper_and_RSI_overbought')

                # Rule 5: MACD bearish cross
                if prev_diff is not None and prev_diff >= 0 and macd_diff < 0:
                    sell_reasons.append('MACD_deathcross')

                # Rule 6: CCI extremes
                # if cci < -100:
                #     buy_reasons.append('CCI_below_-100')
                # if cci > 100:
                #     sell_reasons.append('CCI_above_100')

                # ATR filter example (optional): ignore signals if ATR very low (thin/noisy)
                if atr is not None and atr / price < 0.005:
                    if buy_reasons:
                        buy_reasons = [r + '(lowVol)' for r in buy_reasons]
                    if sell_reasons:
                        sell_reasons = [r + '(lowVol)' for r in sell_reasons]

                # Aggregate
                if buy_reasons and not sell_reasons:
                    signals.append({
                        'symbol': sym.value,
                        'type': 'BUY',
                        'price': price,
                        'reasons': buy_reasons,
                        'rsi': round(rsi,2),
                        'macd_diff': round(macd_diff,4),
                        'cci': round(cci,2),
                        'atr': round(atr,4) if atr else None,
                    })
                elif sell_reasons and not buy_reasons:
                    signals.append({
                        'symbol': sym.value,
                        'type': 'SELL',
                        'price': price,
                        'reasons': sell_reasons,
                        'rsi': round(rsi,2),
                        'macd_diff': round(macd_diff,4),
                        'cci': round(cci,2),
                        'atr': round(atr,4) if atr else None,
                    })

                # update prev diff
                self.prev_macd_diff[sym] = macd_diff

            except Exception as e:
                self.debug(f"Error processing {sym}: {e}")

        # self.send_email(signals)
        self.save_json(signals)

    # Optional: OnEndOfAlgorithm to dump some state
    def on_end_of_algorithm(self):
        self.debug("Algorithm finished")


    def send_email(self, signals):
        # Build and send email if any signals
        if signals:
            signals = sorted(signals, key=lambda x: (x['type'], x['symbol']))

            body_lines = []
            body_lines.append(f"Date: {self.time.date()}")
            body_lines.append(f"Total signals: {len(signals)}")
            body_lines.append("")
            body_lines.append("Symbol | Type | Price | RSI | MACDdiff | CCI | ATR | Reasons")
            body_lines.append("---")
            for s in signals:
                body_lines.append(f"{s['symbol']} | {s['type']} | {s['price']} | {s['rsi']} | {s['macd_diff']} | {s['cci']} | {s['atr']} | {', '.join(s['reasons'])}")

            body = "\n".join(body_lines)
            subject = f"Daily Scanner Signals - {self.time.date()} - {len(signals)} signals"


            # Send email
            try:
                # self.notify.email(self.email_to, subject, body)
                self.last_sent_date = self.time.date()
                self.debug(f"Sent email: subject:{subject} body:{body}")
            except Exception as e:
                self.error(f"Failed to send email: {e}")
        else:
            self.debug("No signals today")

    def save_json(self, signals):
        # 构建保存内容
        signals = sorted(signals, key=lambda x: (x['type'], x['symbol']))
        data_to_save = {
            'date': str(self.time.date()),
            'total_signals': len(signals),
            'signals': signals
        }

        # 转为JSON字符串
        json_str = json.dumps(data_to_save, indent=4)

        # 文件名（例如 "signals/2025-10-19.json"）
        file_name = f"signals/{self.time.date()}.json"

        # 保存到 Object Store
        try:
            # self.object_store.save(file_name, json_str)
            # self.log(f"Saved signals to Object Store: {file_name}")
            self.log(json_str)
        except Exception as e:
            self.error(f"Failed to save signals: {e}")
