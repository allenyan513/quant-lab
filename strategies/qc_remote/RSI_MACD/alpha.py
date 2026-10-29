# region imports
from AlgorithmImports import *
from datetime import datetime, timedelta
# endregion

# ------------------------
# Alpha 模型：RSI + MACD 趋势波段积累
# ------------------------
class RSIMACDAlphaModel(AlphaModel):
    def __init__(self):
        self.symbol_indicators = {}

        # 信号持续时间5分钟 高频
        self.insight_duration = timedelta(minutes=30)

        self.last_update = datetime.min
        self.high_rsi = 70
        self.low_rsi = 30

    def update(self, algorithm: QCAlgorithm, data: Slice) -> list[Insight]:
        # algorithm.debug(f"update called at {algorithm.time}")
        # 每5分钟更新一次信号
        # if (algorithm.time - self.last_update).seconds < 60:
        #     return []

        self.last_update = algorithm.time

        insights = []

        for symbol, indicators in self.symbol_indicators.items():
            rsi = indicators["rsi"]
            macd = indicators["macd"]
            ema200 = indicators["ema200"]
            security = algorithm.securities.get(symbol)

            # if not (rsi.is_ready and macd.is_ready and ema200.is_ready and security and security.price):
            #     algorithm.debug("is not ready")
            #     continue

            if not (
                rsi.is_ready
                and macd.is_ready
                and ema200.is_ready
            ):
                algorithm.debug(f"is not ready. rsi:{rsi.is_ready}, macd:{macd.is_ready}, ema200:{ema200.is_ready}")
                continue

            if not (
                security is not None
                and security.price is not None
                and security.price > 0
            ):
                algorithm.debug(f"is not ready. security:{security}, security.price:{security.price}")
                continue

            price = security.price
            macd_value = macd.current.value
            macd_signal = macd.signal.current.value
            rsi_value = rsi.current.value
            ema_value = ema200.current.value

            # if price < ema_value:
            #     algorithm.debug(f"price:{price} < ema_value:{ema_value}.")
            #     continue

            # 买入信号：RSI < 30 且 MACD DIF > 0
            # if rsi_value < self.low_rsi and macd_value > macd_signal:
            #     insights.append(Insight.price(symbol, self.insight_duration, InsightDirection.UP))

            # # 卖出信号：RSI > 70 且 MACD DIF 下行
            # elif rsi_value > self.high_rsi and macd_value < macd_signal:
            #     insights.append(Insight.price(symbol, self.insight_duration, InsightDirection.DOWN))


            # 买入信号
            if rsi_value < self.low_rsi and macd_value > macd_signal:
                if rsi_value < 20:
                    magnitude = 0.2   # 买入20%
                elif rsi_value < 30:
                    magnitude = 0.1   # 买入10%
                else:
                    magnitude = 0.0   # 不操作
    
                if magnitude > 0:
                    insights.append(
                        Insight.price(symbol, self.insight_duration, InsightDirection.UP, magnitude)
                    )   

            # 卖出信号
            elif rsi_value > self.high_rsi and macd_value < macd_signal:
                if rsi_value > 80:
                    magnitude = 0.2   # 卖出20%
                elif rsi_value > 70:
                    magnitude = 0.1   # 卖出10%
                else:
                    magnitude = 0.0   # 不操作
    
                if magnitude > 0:
                    insights.append(
                        Insight.price(symbol, self.insight_duration, InsightDirection.DOWN, magnitude)
                    )

        # algorithm.debug(f"insights:{insights}")
        return insights


    def on_securities_changed(self, algorithm: QCAlgorithm, changes: SecurityChanges) -> None:
        # 添加新证券时，注册指标
        for security in changes.added_securities:
            symbol = security.symbol
            if symbol not in self.symbol_indicators:
                rsi = algorithm.rsi(symbol, 14, MovingAverageType.WILDERS, Resolution.MINUTE)
                macd = algorithm.macd(symbol, 12, 26, 9, MovingAverageType.EXPONENTIAL, Resolution.MINUTE)
                ema200 = algorithm.ema(symbol, 200, Resolution.MINUTE)

                # history = algorithm.history(symbol, 200, Resolution.MINUTE)
                algorithm.warm_up_indicator(symbol,rsi)
                algorithm.warm_up_indicator(symbol,macd)
                algorithm.warm_up_indicator(symbol, ema200)

                self.symbol_indicators[symbol] = {"rsi": rsi, "macd": macd, "ema200": ema200}
                algorithm.debug(f"changes.added_securities: symbol:{symbol}")

        # 移除证券时，删除指标引用
        for security in changes.removed_securities:
            symbol = security.symbol
            if symbol in self.symbol_indicators:
                del self.symbol_indicators[symbol]                
                algorithm.debug(f"changes.removed_securites:symbol:{symbol}")

