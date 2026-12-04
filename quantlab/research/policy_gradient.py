"""Small numpy policy-gradient learner with reward-to-go and a value baseline.

Educational first RL implementation, not PPO. A tanh MLP produces categorical
portfolio actions. Updates use newly sampled training trajectories only; no
validation checkpoint selection or early stopping. Gradients have numerical tests.
Reference: https://spinningup.openai.com/en/latest/spinningup/rl_intro3.html
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations

import numpy as np
import pandas as pd

from .trading_env import DEFAULT_COSTS, TradingEnv


def allocations(n: int) -> list[np.ndarray | None]:
    if n < 2:
        raise ValueError("The initial action set needs at least two stocks")
    actions = [np.zeros(n), None]  # cash and keep existing shares
    for count in (1, 2):
        for selected in combinations(range(n), count):
            action = np.zeros(n)
            action[list(selected)] = 0.45
            actions.append(action)
    actions.append(np.full(n, 0.9 / n))
    return actions


@dataclass
class Scaler:
    columns: tuple[str, ...]
    mean: np.ndarray
    scale: np.ndarray

    @classmethod
    def fit(cls, rows, columns):
        values = rows[list(columns)].to_numpy(dtype=float)
        values = np.where(np.isfinite(values), values, np.nan)
        mean = np.nansum(values, axis=0) / np.maximum(np.isfinite(values).sum(axis=0), 1)
        filled = np.where(np.isfinite(values), values, mean)
        scale = filled.std(axis=0)
        return cls(tuple(columns), mean, np.where(scale > 1e-12, scale, 1.0))

    def transform(self, rows):
        values = rows[list(self.columns)].to_numpy(dtype=float)
        filled = np.where(np.isfinite(values), values, self.mean)
        return np.clip((filled - self.mean) / self.scale, -5, 5)

    def to_dict(self):
        return {"columns": list(self.columns), "mean": self.mean.tolist(), "scale": self.scale.tolist()}


def reward_to_go(rewards, gamma=0.99):
    if not 0 <= gamma <= 1:
        raise ValueError("gamma must be in [0, 1]")
    result = np.empty(len(rewards))
    total = 0.0
    for i in reversed(range(len(rewards))):
        total = float(rewards[i]) + gamma * total
        result[i] = total
    return result


class Agent:
    def __init__(self, observations, actions, seed=42, hidden=16):
        rng = np.random.default_rng(seed)
        self.params = {"w1": rng.normal(0, 1 / np.sqrt(observations), (observations, hidden)),
                       "b1": np.zeros(hidden), "w2": rng.normal(0, 0.01, (hidden, actions)), "b2": np.zeros(actions)}
        self.value_weights, self.value_bias = np.zeros(observations), 0.0
        self.m, self.v, self.updates = {}, {}, 0

    def probabilities(self, observations):
        x = np.atleast_2d(observations)
        hidden = np.tanh(x @ self.params["w1"] + self.params["b1"])
        logits = hidden @ self.params["w2"] + self.params["b2"]
        exponents = np.exp(logits - logits.max(axis=1, keepdims=True))
        return exponents / exponents.sum(axis=1, keepdims=True)

    def action(self, observation, rng=None):
        probabilities = self.probabilities(observation)[0]
        return int(np.argmax(probabilities)) if rng is None else int(rng.choice(len(probabilities), p=probabilities))

    def actor_loss_gradients(self, observations, actions, advantages, entropy=0.01):
        x, actions, advantages = np.asarray(observations), np.asarray(actions, dtype=int), np.asarray(advantages)
        hidden = np.tanh(x @ self.params["w1"] + self.params["b1"])
        probabilities = self.probabilities(x)
        logp = np.log(np.maximum(probabilities, 1e-15))
        n = len(x)
        loss = -np.mean(logp[np.arange(n), actions] * advantages) + entropy * np.mean(np.sum(probabilities * logp, axis=1))
        derivatives = probabilities.copy()
        derivatives[np.arange(n), actions] -= 1
        derivatives *= advantages[:, None]
        derivatives += entropy * probabilities * (logp - np.sum(probabilities * logp, axis=1, keepdims=True))
        derivatives /= n
        dh = (derivatives @ self.params["w2"].T) * (1 - hidden ** 2)
        return float(loss), {"w1": x.T @ dh, "b1": dh.sum(axis=0), "w2": hidden.T @ derivatives, "b2": derivatives.sum(axis=0)}

    def update(self, observations, actions, rewards, learn_mask, *, gamma=0.99, learning_rate=0.003, entropy=0.01):
        x, mask = np.asarray(observations), np.asarray(learn_mask, dtype=bool)
        returns = reward_to_go(np.asarray(rewards) * 100, gamma)  # percentages for numerical conditioning
        values = x @ self.value_weights + self.value_bias
        advantages = returns - values
        normalized = (advantages[mask] - advantages[mask].mean()) / max(advantages[mask].std(), 1e-8)
        loss, gradients = self.actor_loss_gradients(x[mask], np.asarray(actions)[mask], normalized, entropy)
        value_error = (values - returns) / len(x)
        gradients["value_weights"], gradients["value_bias"] = x.T @ value_error, np.asarray(value_error.sum())
        parameters = {**self.params, "value_weights": self.value_weights, "value_bias": np.asarray(self.value_bias)}
        norm = float(np.sqrt(sum(np.sum(gradient ** 2) for gradient in gradients.values())))
        self.updates += 1
        for name, gradient in gradients.items():
            gradient = gradient * min(1.0, 5.0 / max(norm, 1e-12))
            self.m[name] = 0.9 * self.m.get(name, np.zeros_like(gradient)) + 0.1 * gradient
            self.v[name] = 0.999 * self.v.get(name, np.zeros_like(gradient)) + 0.001 * gradient ** 2
            step = learning_rate * (self.m[name] / (1 - 0.9 ** self.updates)) / (np.sqrt(self.v[name] / (1 - 0.999 ** self.updates)) + 1e-8)
            parameters[name] = parameters[name] - step
        self.params = {name: parameters[name] for name in self.params}
        self.value_weights, self.value_bias = parameters["value_weights"], float(parameters["value_bias"])
        if not all(np.isfinite(value).all() for value in parameters.values()):
            raise RuntimeError("Nonfinite policy-gradient update")
        return {"actor_loss": loss, "value_mse": float(np.mean((values - returns) ** 2)), "gradient_norm": norm}

    def to_dict(self):
        return {"actor": {name: value.tolist() for name, value in self.params.items()},
                "value_weights": self.value_weights.tolist(), "value_bias": self.value_bias, "updates": self.updates}

    @classmethod
    def from_dict(cls, data):
        actor = {name: np.asarray(value) for name, value in data["actor"].items()}
        model = cls(actor["w1"].shape[0], len(actor["b2"]), hidden=len(actor["b1"]))
        model.params, model.value_weights, model.value_bias = actor, np.asarray(data["value_weights"]), float(data["value_bias"])
        model.updates = int(data["updates"])
        return model


def train(market, columns, *, seed=42, episodes=40, window=60, costs=DEFAULT_COSTS, hidden=16, learning_rate=0.003,
          gamma=0.99, entropy=0.01, log=print, env_type=TradingEnv, env_kwargs=None,
          training_first="2014-01-01", training_last="2014-12-31"):
    """Bounded 2014 training; scaler and every trajectory use only this range.

    Defaults preserve the original full-year trial. Later periods are intentionally
    refused in this public-development learner; inner folds shorten the range.
    """
    first, last = pd.Timestamp(training_first), pd.Timestamp(training_last)
    if (pd.isna(first) or pd.isna(last) or first.tzinfo is not None or last.tzinfo is not None
            or first != first.normalize() or last != last.normalize()
            or not pd.Timestamp("2014-01-01") <= first <= last <= pd.Timestamp("2014-12-31")):
        raise ValueError("Training bounds must be ordered date-only values inside 2014")
    training_days = market.opens.index[(market.opens.index >= first) & (market.opens.index <= last)]
    if not 2 <= window <= len(training_days) or episodes < 1:
        raise ValueError("Invalid episode/window configuration")
    train_rows = market.features[(market.features.date >= training_days[0]) & (market.features.date <= training_days[-1])]
    scaler = Scaler.fit(train_rows, columns)
    actions = allocations(len(market.opens.columns))
    agent = Agent(len(columns) * len(market.opens.columns) + len(market.opens.columns) + 1, len(actions), seed, hidden)
    start_rng, action_rng = np.random.default_rng(seed + 100), np.random.default_rng(seed + 200)
    history = []
    for episode in range(episodes):
        first = int(start_rng.integers(0, len(training_days) - window + 1))
        dates = training_days[first:first + window]
        env = env_type(market, columns, dates[0], dates[-1], transform=scaler.transform, costs=costs,
                       **(env_kwargs or {}))
        observation = env.observation()
        observations, decisions, rewards, mask = [], [], [], []
        while not env.done:
            observations.append(observation)
            forced = env.last_step
            decision = not forced and env.decision_due
            action = 0 if forced else agent.action(observation, action_rng) if decision else 1
            decisions.append(action)
            mask.append(decision)
            observation, reward, _, _ = env.step(actions[action])
            rewards.append(reward)
        diagnostics = agent.update(observations, decisions, rewards, mask, gamma=gamma, learning_rate=learning_rate, entropy=entropy)
        history.append({"episode": episode + 1, "first": str(dates[0].date()), "last": str(dates[-1].date()),
                        "training_return": env.equity / env.initial_cash - 1, **diagnostics})
        if log and (episode + 1) % 10 == 0:
            log(f"Training {episode + 1}/{episodes} episodes completed", flush=True)
    return agent, scaler, history
