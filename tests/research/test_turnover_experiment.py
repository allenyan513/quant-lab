"""Turnover constraints use prior-known weights and cannot suppress terminal exits."""
import unittest

import numpy as np
import pandas as pd

from test_trading_env import market
from quantlab.research.policy_gradient import train
from quantlab.research.trading_env import Costs
from quantlab.research.turnover_experiment import TurnoverEnv


class TurnoverTests(unittest.TestCase):
    def test_schedule_blocks_switches_and_final_exit_overrides_it(self):
        env = TurnoverEnv(market(), ("x",), "2014-01-02", "2014-01-10", costs=Costs(0, 0))
        env.step([.45, 0])
        self.assertFalse(env.decision_due)
        env.step([0, .45])
        self.assertEqual(len(env.broker.fills), 1)
        self.assertEqual(env.actions[-1]["control_reason"], "schedule")
        while not env.done:
            env.step(None)
        self.assertEqual(len(env.broker.fills), 2)
        self.assertFalse(env.broker.portfolio.invested)
        self.assertEqual(env.actions[-1]["control_reason"], "forced_exit")

    def test_deadband_suppresses_small_drift_but_exact_threshold_executes(self):
        env = TurnoverEnv(market(), ("x",), "2014-01-02", "2014-01-10",
                          costs=Costs(0, 0), rebalance_sessions=1)
        env.step([.45, 0])
        env.step([.40, 0])
        self.assertEqual(len(env.broker.fills), 1)
        self.assertEqual(env.actions[-1]["control_reason"], "deadband")
        current_weight = env.observation()[-3]
        env.step([current_weight - .10, 0])
        self.assertEqual(len(env.broker.fills), 2)

    def test_current_open_cannot_change_deadband_decision(self):
        normal, changed = market(), market()
        changed.opens.loc[pd.Timestamp("2014-01-03")] = 300
        environments = [TurnoverEnv(m, ("x",), "2014-01-02", "2014-01-10",
                                   rebalance_sessions=1) for m in (normal, changed)]
        for env in environments:
            env.step([.45, 0])
        np.testing.assert_array_equal(environments[0].observation(), environments[1].observation())
        for env in environments:
            env.step([.40, 0])
            self.assertEqual(env.actions[-1]["control_reason"], "deadband")

    def test_invalid_controls_and_allocations_are_rejected(self):
        for kwargs in ({"rebalance_sessions": 0}, {"rebalance_sessions": 1.5},
                       {"minimum_weight_change": float("nan")}, {"minimum_weight_change": -1}):
            with self.assertRaises(ValueError):
                TurnoverEnv(market(), ("x",), "2014-01-02", "2014-01-10", **kwargs)
        env = TurnoverEnv(market(), ("x",), "2014-01-02", "2014-01-10")
        env.step([.45, 0])
        with self.assertRaises(ValueError):
            env.step([.8, .8])

    def test_controlled_training_is_isolated_from_validation(self):
        original, changed = market(last="2015-01-15"), market(last="2015-01-15")
        changed.features.loc[changed.features.date >= pd.Timestamp("2015-01-01"), "x"] = 1e9
        changed.opens.loc["2015-01-01":] *= 3
        a, sa, ha = train(original, ("x",), episodes=2, window=8, hidden=2, log=None, env_type=TurnoverEnv)
        b, sb, hb = train(changed, ("x",), episodes=2, window=8, hidden=2, log=None, env_type=TurnoverEnv)
        self.assertEqual(a.to_dict(), b.to_dict())
        self.assertEqual(sa.to_dict(), sb.to_dict())
        self.assertEqual(ha, hb)
        self.assertEqual(a.updates, 2)


if __name__ == "__main__":
    unittest.main()
