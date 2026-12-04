"""Fixed-cost strategy and first RL trial on the older public development data.

python -m quantlab.research.trading_experiment --data data/mine/public_stocknet_v1 \
  --supervised data/runs/stocknet_development_001_verified --output data/runs/trading_development_001

No hyperparameter search, validation training, live orders, or final-year option.
This numpy/pandas local draft reuses the existing Broker and portfolio statistics.
It is not registered/uploaded to the shared database while application dependencies
are unavailable. run.json is retained for local experiment discovery.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import traceback
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.engine import brokerage, statistics

from . import policy_gradient, trading_env
from .news_baseline import Ridge
from .news_cli import _git
from .news_signal import NEWS_FEATURES
from .policy_gradient import allocations, train
from .public_stocknet import PUBLIC_FEATURES, REVISION, build
from .trading_env import Costs, TradingEnv, load_market

CONFIG = {"supervised_horizon": 3, "rebalance_every": 3, "top": 2, "minimum_prediction": 0.002,
          "max_weight": 0.45, "max_gross": 0.9, "initial_cash": 100_000,
          "commission_bps": 5.0, "slippage_bps": 5.0,
          "rl_seed": 42, "rl_episodes": 40, "rl_episode_sessions": 60,
          "rl_hidden_units": 16, "rl_learning_rate": 0.003, "rl_gamma": 0.99, "rl_entropy": 0.01,
          "training_first": "2014-01-01", "training_last": "2014-12-31",
          "validation_first": "2015-01-01", "validation_last": "2015-09-30"}


def _json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, allow_nan=False, default=str) + "\n")


def _ridge(artifact):
    return Ridge(tuple(artifact["columns"]), np.asarray(artifact["mean"]), np.asarray(artifact["scale"]),
                 np.asarray(artifact["coefficients"]), float(artifact["intercept"]))


def rule_weights(scores: pd.Series, *, minimum=0.002, top=2, cap=0.45):
    if not np.isfinite(scores).all() or not scores.index.is_unique:
        raise ValueError("Predictions must be finite and have unique security identifiers")
    best = scores[scores > minimum].sort_values(ascending=False, kind="stable").head(top)
    result = pd.Series(0.0, index=scores.index)
    result.loc[best.index] = cap
    return result.to_numpy()


def evaluate(env: TradingEnv, choose, destination: Path):
    observation = env.reset()
    while not env.done:
        targets = np.zeros(len(env.sids)) if env.last_step else choose(env, observation)
        observation, _, _, _ = env.step(targets)
    destination.mkdir(parents=True, exist_ok=False)
    pd.DataFrame([vars(day) for day in env.broker.days]).to_csv(destination / "equity.csv", index=False)
    pd.DataFrame([vars(fill) for fill in env.broker.fills],
                 columns=["day", "order_id", "symbol", "sid", "quantity", "price", "fee", "tag"]).to_csv(destination / "trades.csv", index=False)
    _json(destination / "actions.json", env.actions)
    summary, charts = env.results()
    _json(destination / "statistics.json", summary)
    _json(destination / "charts.json", charts)
    return summary


def run(data: Path, supervised: Path, output: Path):
    # Write the fixed trial definition before observing any strategy/RL results.
    output.mkdir(parents=True, exist_ok=False)
    paths = [Path(__file__), Path(policy_gradient.__file__), Path(trading_env.__file__),
             Path(brokerage.__file__), Path(statistics.__file__)]
    code = {**_git(), "trading_source_sha256": {str(path.relative_to(Path(__file__).resolve().parents[2])):
            hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}}
    metadata = {"run_id": output.name, "kind": "study", "name": "short_public_trading_rl", "status": "running",
                "started_at": datetime.now(UTC).isoformat(), "where": "local", "registered": False,
                "params": CONFIG, "code_version": code["commit"], "code": code, "data_version": REVISION}
    _json(output / "run.json", metadata)
    _json(output / "config.json", CONFIG)
    try:
        original = json.loads((supervised / "manifest.json").read_text())
        if original.get("synthetic") or original.get("source_commit") != REVISION or original.get("split") != {
            "validation_start": "2015-01-01", "test_start": "2015-10-01"}:
            raise ValueError("Expected the frozen StockNet supervised development models trained before 2015")
        model_bytes = (supervised / "models.json").read_bytes()
        models = json.loads(model_bytes)
        panel, source = build(data)
        market = load_market(data, panel)
        costs = Costs(CONFIG["commission_bps"], CONFIG["slippage_bps"])
        profiles = {"market_only": PUBLIC_FEATURES, "market_plus_news": (*PUBLIC_FEATURES, *NEWS_FEATURES)}
        reports = {}

        def environment(columns=PUBLIC_FEATURES, transform=None):
            return TradingEnv(market, columns, CONFIG["validation_first"], CONFIG["validation_last"],
                              costs=costs, transform=transform)

        reports["cash"] = evaluate(environment(), lambda env, obs: np.zeros(len(env.sids)), output / "cash")
        reports["equal_weight_buy_hold"] = evaluate(environment(), lambda env, obs:
            np.full(len(env.sids), 0.9 / len(env.sids)) if env.position == 0 else None, output / "equal_weight_buy_hold")
        indexed = panel.set_index(["date", "sid"])
        for name, columns in profiles.items():
            model = _ridge(models[f"{name}_3d"])

            def choose(env, observation, fitted=model):
                if env.position % CONFIG["rebalance_every"]:
                    return None
                rows = indexed.loc[env.day].reindex(env.sids)
                predictions = pd.Series(fitted.predict(rows), index=env.sids)
                return rule_weights(predictions, minimum=CONFIG["minimum_prediction"], top=CONFIG["top"], cap=CONFIG["max_weight"])

            reports[f"rule_{name}"] = evaluate(environment(columns), choose, output / f"rule_{name}")
        for name, columns in profiles.items():
            print(f"Training RL profile: {name} (2014 only)", flush=True)
            agent, scaler, history = train(market, columns, seed=CONFIG["rl_seed"], episodes=CONFIG["rl_episodes"],
                                           window=CONFIG["rl_episode_sessions"], costs=costs, hidden=CONFIG["rl_hidden_units"],
                                           learning_rate=CONFIG["rl_learning_rate"], gamma=CONFIG["rl_gamma"], entropy=CONFIG["rl_entropy"])
            actions = allocations(len(market.opens.columns))
            frozen = json.dumps(agent.to_dict(), sort_keys=True)
            reports[f"rl_{name}"] = evaluate(environment(columns, scaler.transform),
                lambda env, observation, fitted=agent, choices=actions: choices[fitted.action(observation)], output / f"rl_{name}")
            if json.dumps(agent.to_dict(), sort_keys=True) != frozen:
                raise RuntimeError("Policy parameters changed during validation")
            _json(output / f"rl_{name}" / "policy.json", {"agent": agent.to_dict(), "scaler": scaler.to_dict(),
                  "actions": [None if action is None else action.tolist() for action in actions], "configuration": CONFIG})
            pd.DataFrame(history).to_csv(output / f"rl_{name}" / "training.csv", index=False)
        result = {"configuration": CONFIG, "strategies": reports, "data": source,
                  "supervised_model_sha256": hashlib.sha256(model_bytes).hexdigest(), "code": code,
                  "intended_recent_year_evaluated": False, "validation_updates": 0,
                  "execution": "Existing QuantLab Broker; open fills, proportional commission/slippage, close marks; final open reserved for liquidation",
                  "cash_guard": "Research subclass clips buys to affordable whole units at execution; no margin",
                  "limitations": ["Exploratory four-stock 2014/2015 public sample; previously inspected validation period",
                                  "Assumed post arrival time; no causal/semantic event model",
                                  "Dividend-adjusted synthetic share units, not a raw corporate-action ledger",
                                  "5 bps commission plus 5 bps slippage per side is a scenario, not a calibrated broker quote",
                                  "Single RL seed; no statistical evidence of an edge or current-market result"]}
        _json(output / "comparison.json", result)
        metadata.update(status="completed", finished_at=datetime.now(UTC).isoformat(), summary=reports)
        _json(output / "run.json", metadata)
        print(json.dumps(reports, indent=2), flush=True)
        return result
    except BaseException:
        metadata.update(status="failed", finished_at=datetime.now(UTC).isoformat())
        _json(output / "run.json", metadata)
        (output / "log.txt").write_text(traceback.format_exc())
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--supervised", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    run(args.data, args.supervised, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
