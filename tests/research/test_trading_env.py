"""Accounting, policy gradients, and chronological RL isolation on invented data."""
import math
import unittest

import numpy as np
import pandas as pd

from quantlab.data import calendar
from quantlab.research.policy_gradient import Agent, allocations, reward_to_go, train
from quantlab.research.trading_env import Costs, Market, TradingEnv


def market(first="2013-12-31", last="2014-01-10", open_price=100.0):
    days = pd.DatetimeIndex(calendar.sessions_between(pd.Timestamp(first).date(), pd.Timestamp(last).date()))
    opens = pd.DataFrame(open_price, index=days, columns=[1, 2])
    closes = pd.DataFrame(100.0, index=days, columns=[1, 2])
    features = pd.MultiIndex.from_product([days, [1, 2]], names=["date", "sid"]).to_frame(index=False)
    features["x"] = np.sin(np.arange(len(features)))
    return Market(opens, closes, features, {1: "FAKE_A", 2: "FAKE_B"})


class TradingEnvironmentTests(unittest.TestCase):
    def test_costs_reduce_flat_market_equity_and_include_exit_costs(self):
        equities = []
        for costs in (Costs(0, 0), Costs(5, 5)):
            env = TradingEnv(market(), ("x",), "2014-01-02", "2014-01-10", costs=costs)
            rewards = []
            while not env.done:
                _, reward, _, _ = env.step([0.45, 0] if env.position == 0 else None)
                rewards.append(reward)
            self.assertEqual(len(env.broker.fills), 2)  # entry and final-open liquidation
            self.assertFalse(env.broker.portfolio.invested)
            self.assertAlmostEqual(sum(rewards), math.log(env.equity / env.initial_cash), places=12)
            equities.append(env.equity)
        self.assertEqual(equities[0], 100_000)
        self.assertLess(equities[1], equities[0])

    def test_execution_clips_unaffordable_buys_without_exposing_open_to_policy(self):
        data = market()
        data.opens.loc[pd.Timestamp("2014-01-02")] = 200
        first = TradingEnv(data, ("x",), "2014-01-02", "2014-01-10")
        normal = TradingEnv(market(), ("x",), "2014-01-02", "2014-01-10")
        np.testing.assert_array_equal(first.observation(), normal.observation())
        first.step([0.45, 0.45])
        self.assertGreaterEqual(first.broker.cash, -1e-7)
        self.assertEqual(len(first.broker.fills), 2)
        self.assertLess(first.broker.fills[1].quantity, first.broker.fills[0].quantity)

    def test_invalid_allocations_cannot_trade(self):
        env = TradingEnv(market(), ("x",), "2014-01-02", "2014-01-10")
        for weights in ([-0.1, 0], [0.6, 0.4], [float("nan"), 0], [0.2]):
            with self.subTest(weights=weights), self.assertRaises(ValueError):
                env.step(weights)
        self.assertEqual(len(env.broker.fills), 0)

    def test_terminal_state_has_no_future_observation_and_no_open_position(self):
        env = TradingEnv(market(), ("x",), "2014-01-02", "2014-01-06")
        while not env.done:
            observation, _, done, info = env.step([0.45, 0.45])
        self.assertTrue(done)
        self.assertTrue(info["forced_exit"])
        self.assertFalse(env.broker.portfolio.invested)
        np.testing.assert_array_equal(observation, np.zeros(env.observation_size))
        with self.assertRaises(RuntimeError):
            env.step(None)

    def test_missing_bars_are_rejected_instead_of_inventing_valuation(self):
        data = market()
        data.opens.iloc[2, 0] = np.nan
        with self.assertRaises(ValueError):
            Market(data.opens, data.closes, data.features, data.symbols)

    def test_action_set_obeys_allocation_limits(self):
        actions = allocations(4)
        self.assertEqual(len(actions), 13)
        self.assertIsNone(actions[1])
        for action in actions:
            if action is not None:
                self.assertTrue((action >= 0).all())
                self.assertLessEqual(action.max(), 0.45)
                self.assertLessEqual(action.sum(), 0.9 + 1e-12)


class PolicyGradientTests(unittest.TestCase):
    def test_reward_to_go_retains_future_credit(self):
        np.testing.assert_allclose(reward_to_go([1, 2, 3], 0.5), [2.75, 3.5, 3])

    def test_analytic_actor_gradient_matches_independent_finite_differences(self):
        agent = Agent(3, 3, seed=1, hidden=2)
        x = np.asarray([[0.1, -0.3, 0.7], [0.2, 0.5, -0.1]])
        actions, advantages = np.asarray([0, 2]), np.asarray([0.4, -0.8])
        _, analytic = agent.actor_loss_gradients(x, actions, advantages)
        for name, value in agent.params.items():
            for index in np.ndindex(value.shape):
                before = value[index]
                value[index] = before + 1e-6
                high, _ = agent.actor_loss_gradients(x, actions, advantages)
                value[index] = before - 1e-6
                low, _ = agent.actor_loss_gradients(x, actions, advantages)
                value[index] = before
                self.assertAlmostEqual((high - low) / 2e-6, analytic[name][index], places=7)

    def test_positive_advantage_increases_probability_of_selected_action(self):
        agent = Agent(3, 3, hidden=2)
        x = np.asarray([[0.1, 0.4, -0.2]])
        before = agent.probabilities(x)[0, 2]
        _, gradients = agent.actor_loss_gradients(x, [2], [1.0], entropy=0)
        for key in agent.params:
            agent.params[key] -= 0.01 * gradients[key]
        self.assertGreater(agent.probabilities(x)[0, 2], before)

    def test_policy_save_reload_preserves_inference(self):
        agent = Agent(3, 3)
        x = np.asarray([0.1, 0.4, -0.2])
        restored = Agent.from_dict(agent.to_dict())
        np.testing.assert_array_equal(agent.probabilities(x), restored.probabilities(x))

    def test_training_is_reproducible_and_unaffected_by_validation_values(self):
        original = market(last="2015-01-15")
        changed = market(last="2015-01-15")
        future = changed.features.date >= pd.Timestamp("2015-01-01")
        changed.features.loc[future, "x"] = 1e9
        changed.opens.loc["2015-01-01":] *= 2
        changed.closes.loc["2015-01-01":] *= 2
        agent, scaler, records = train(original, ("x",), episodes=2, window=4, hidden=2, log=None)
        other, other_scaler, other_records = train(changed, ("x",), episodes=2, window=4, hidden=2, log=None)
        self.assertEqual(agent.to_dict(), other.to_dict())
        self.assertEqual(scaler.to_dict(), other_scaler.to_dict())
        self.assertEqual(records, other_records)
        self.assertTrue(all(row["last"] < "2015-01-01" for row in records))
        self.assertEqual(agent.updates, 2)


if __name__ == "__main__":
    unittest.main()
