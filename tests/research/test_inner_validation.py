"""Training cutoffs, train-only scaling and predeclared ensemble selection."""
import copy
import unittest

import numpy as np
import pandas as pd

from test_trading_env import market
from quantlab.research.inner_validation import CANDIDATES, FOLDS, Ensemble, select_candidate
from quantlab.research.policy_gradient import Agent, Scaler, allocations, train
from quantlab.research.turnover_experiment import TurnoverEnv


def candidate_rows(returns=None):
    returns = returns or {}
    return [{"phase": "inner", "fold": f["fold"], "strategy": name, "seed": None,
             "first": f["evaluation_first"], "last": f["evaluation_last"],
             "net_return": returns.get(name, [0, 0])[i]}
            for i, f in enumerate(FOLDS) for name in CANDIDATES]


class InnerValidationTests(unittest.TestCase):
    def test_cash_is_selected_when_no_candidate_passes_both_quarters(self):
        result = select_candidate(candidate_rows({"buy_hold": [.2, -.01],
            "rl_market_only": [-.1, .5], "rl_market_plus_news": [0, .1]}))
        self.assertEqual(result["selected"], "cash")
        self.assertFalse(result["used_2015"])

    def test_selection_ranks_compounded_returns_and_breaks_ties_by_fixed_order(self):
        result = select_candidate(candidate_rows({"buy_hold": [.01, .02],
            "rl_market_only": [.01, .02], "rl_market_plus_news": [.02, .02]}))
        self.assertEqual(result["selected"], "rl_market_plus_news")
        result = select_candidate(candidate_rows({"buy_hold": [.02, .02], "rl_market_only": [.02, .02]}))
        self.assertEqual(result["selected"], "buy_hold")

    def test_selection_rejects_later_rows_duplicates_missing_and_nonfinite_values(self):
        cases = []
        later = candidate_rows(); later[0]["last"] = "2015-09-30"; cases.append(later)
        cases.append(candidate_rows() + [candidate_rows()[0]])
        cases.append(candidate_rows()[:-1])
        invalid = candidate_rows(); invalid[1]["net_return"] = float("nan"); cases.append(invalid)
        seeded = candidate_rows(); seeded[1]["seed"] = 42; cases.append(seeded)
        for rows in cases:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                select_candidate(rows)

    def test_bounded_training_and_scaler_do_not_see_later_2014_or_2015_values(self):
        a, b = market(last="2015-01-15"), market(last="2015-01-15")
        cutoff = "2014-06-30"
        b.features.loc[b.features.date > pd.Timestamp(cutoff), "x"] = 1e10
        b.opens.loc["2014-07-01":] *= 3
        b.closes.loc["2014-07-01":] *= .5
        args = dict(episodes=2, window=8, hidden=2, log=None, env_type=TurnoverEnv, training_last=cutoff)
        x, sx, hx = train(a, ("x",), **args)
        y, sy, hy = train(b, ("x",), **args)
        self.assertEqual(x.to_dict(), y.to_dict())
        self.assertEqual(sx.to_dict(), sy.to_dict())
        self.assertEqual(hx, hy)
        self.assertTrue(all(row["last"] <= cutoff for row in hx))
        expected = Scaler.fit(a.features[(a.features.date >= pd.Timestamp("2014-01-01")) &
                                        (a.features.date <= pd.Timestamp(cutoff))], ("x",))
        self.assertEqual(sx.to_dict(), expected.to_dict())

    def test_default_training_bounds_preserve_explicit_full_2014_behavior(self):
        data = market(last="2015-01-15")
        a, sa, ha = train(data, ("x",), episodes=2, window=8, hidden=2, log=None)
        b, sb, hb = train(data, ("x",), episodes=2, window=8, hidden=2, log=None,
                          training_first="2014-01-01", training_last="2014-12-31")
        self.assertEqual((a.to_dict(), sa.to_dict(), ha), (b.to_dict(), sb.to_dict(), hb))

    def test_invalid_or_later_training_bounds_are_rejected(self):
        for first, last in [("2014-07-01", "2014-06-30"), ("2014-01-01", "2015-01-01"),
                            ("2014-01-01T12:00:00", "2014-06-30"), ("NaT", "2014-06-30")]:
            with self.subTest(first=first, last=last), self.assertRaises(ValueError):
                train(market(), ("x",), training_first=first, training_last=last, log=None)

    def test_ensemble_averages_probabilities_and_uses_all_three_seeds(self):
        artifacts = []
        for seed, logits in zip([42, 43, 44], [[4, 0, 0, 0, 0, 0], [0, 4, 0, 0, 0, 0], [0, 4, 0, 0, 0, 0]]):
            # Two-stock action set has six actions, including hold at index 1.
            agent = Agent(3, len(allocations(2)), seed=seed, hidden=2)
            for value in agent.params.values():
                value[:] = 0
            agent.params["b2"] = np.asarray(logits, dtype=float)
            artifacts.append({"agent": agent.to_dict(), "scaler": {"columns": ["x"], "mean": [0.], "scale": [1.]},
                              "actions": [None if a is None else a.tolist() for a in allocations(2)], "seed": seed})
        self.assertIsNone(Ensemble(artifacts).action(np.zeros(3)))
        altered = copy.deepcopy(artifacts); altered[0]["scaler"]["mean"] = [1.]
        with self.assertRaises(ValueError): Ensemble(altered)
        with self.assertRaises(ValueError): Ensemble(artifacts[:2])


if __name__ == "__main__":
    unittest.main()
