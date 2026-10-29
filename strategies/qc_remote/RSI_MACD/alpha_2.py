from AlgorithmImports import *
from datetime import datetime, timedelta

# ------------------------
# Alpha 模型：RSI + MACD 趋势波段积累
# 优化版 Alpha 模型：RSI + MACD + EMA 趋势过滤 + 动态仓位
# ------------------------
class RSIMACDAlphaModel(AlphaModel):
    def __init__(self, update_interval = 300, high_rsi = 70, low_rsi =30 ):
        self.symbol_indicators = {}

        # 信号持续时间5分钟 高频
        self.insight_duration = timedelta(minutes=43200)
        self.update_interval = update_interval
        self.last_update = datetime.min
        self.high_rsi = high_rsi
        self.low_rsi = low_rsi

    def update(self, algorithm: QCAlgorithm, data: Slice) -> list[Insight]:
        # algorithm.debug(f"update called at {algorithm.time}")
        # 每5分钟更新一次信号
        if (algorithm.time - self.last_update).seconds < self.update_interval:
            return []

        self.last_update = algorithm.time

        insights = []

        for symbol, indicators in self.symbol_indicators.items():
            rsi = indicators["rsi"]
            macd = indicators["macd"]
            ema200 = indicators["ema200"]
            security = algorithm.securities.get(symbol)


            if not (
                rsi.is_ready
                and macd.is_ready
                and ema200.is_ready
                and security is not None
                and security.price is not None
                and security.price > 0
            ):
                algorithm.debug(f"is not ready. security:{security}, security.price:{security.price}")
                algorithm.debug(f"is not ready. rsi:{rsi.is_ready}, macd:{macd.is_ready}, ema200:{ema200.is_ready}")
                continue


            price = security.price
            macd_value = macd.current.value
            macd_signal = macd.signal.current.value
            rsi_value = rsi.current.value
            ema_value = ema200.current.value


            # 买入信号：RSI < 30 且 MACD DIF > 0
            if price > ema_value and rsi_value < self.low_rsi and macd_value > macd_signal:
                if rsi_value <20:
                    magnitude = 0.2
                else:
                    magnitude = 0.1
                insights.append(Insight.price(symbol, self.insight_duration, InsightDirection.UP, magnitude))

            # # 卖出信号：RSI > 70 且 MACD DIF 下行
            elif rsi_value > self.high_rsi and macd_value < macd_signal:
                if rsi_value > 80:
                    magnitude = 0.2
                else:  # 70-80
                    magnitude = 0.1
                insights.append(Insight.price(symbol, self.insight_duration, InsightDirection.DOWN, magnitude))
                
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
