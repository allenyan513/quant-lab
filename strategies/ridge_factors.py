"""P9's arena as a strategy: a ridge regression on the 18 factors (each
ranked within its sector), retrained every month end on the labels known by
then; hold the best fifth of each sector, equal weight.

P9 found it ties simple IC weighting and its edge sits in small companies:
at $10B+ the IC is about zero. Kept as the template for model-based
scoring - change make_model() or features() (qf/strategy/model.py).
"""

from qf.strategy.model import ModelScore, Ridge


class RidgeFactors(ModelScore):
    name = "ridge_factors"
    params = {**ModelScore.params, "min_mcap": 300e6}

    def make_model(self):
        return Ridge(alpha=1.0)
