from AlgorithmImports import *
from Selection.FundamentalUniverseSelectionModel import FundamentalUniverseSelectionModel

class LowPBRatioUniverseSelectionModel(FundamentalUniverseSelectionModel):

    
    def __init__(self, universe_settings: UniverseSettings = None, coarse_size: int = 500, fine_size: int = 5) -> None:
        super().__init__(universe_settings)
        self.coarse_size = coarse_size
        self.fine_size = fine_size

    # 重写 select_coarse
    def select_coarse(self, algorithm: QCAlgorithm, coarse: Iterable[CoarseFundamental]) -> Iterable[Symbol]:
        # 先按成交额筛选
        sorted_by_dollar_volume = sorted(coarse, key=lambda c: c.DollarVolume)[-self.coarse_size:]
        return [c.Symbol for c in sorted_by_dollar_volume]

    # 重写 select_fine
    def select_fine(self, algorithm: QCAlgorithm, fine: Iterable[FineFundamental]) -> Iterable[Symbol]:
        # 过滤掉 PB=0 的
        fine = [f for f in fine if f.ValuationRatios.PBRatio != 0]
        # 按 PB 排序，取前 N 个
        sorted_by_pb = sorted(fine, key=lambda f: f.ValuationRatios.PBRatio)[:self.fine_size]
        return [f.Symbol for f in sorted_by_pb]


