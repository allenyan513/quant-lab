"""Preregistered local turnover-control, seed and frozen-policy cost diagnostics.

See research/04_news_rl/TURNOVER_PROTOCOL.md. No selection or final-year option.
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

from . import policy_gradient, trading_env, trading_experiment
from .news_signal import NEWS_FEATURES
from .policy_gradient import allocations, train
from .public_stocknet import PUBLIC_FEATURES, REVISION, build
from .trading_env import Costs, TradingEnv, load_market
from .trading_experiment import CONFIG as FIRST_CONFIG, _json, _ridge, evaluate, rule_weights

CONFIG = {**FIRST_CONFIG, "seeds": [42, 43, 44], "rebalance_sessions": 5,
          "minimum_weight_change": 0.10, "cost_scenarios_bps_each": [0, 5, 10],
          "selection": "none; report all variants and seeds"}


class TurnoverEnv(TradingEnv):
    """Scheduled basket changes with a previous-close weight deadband."""

    def __init__(self, *args, rebalance_sessions=5, minimum_weight_change=0.10, **kwargs):
        if isinstance(rebalance_sessions, bool) or not isinstance(rebalance_sessions, int) or rebalance_sessions < 1:
            raise ValueError("Rebalance interval must be a positive integer")
        if not np.isfinite(minimum_weight_change) or not 0 <= minimum_weight_change <= 1:
            raise ValueError("Weight deadband must be between zero and one")
        self.rebalance_sessions = rebalance_sessions
        self.minimum_weight_change = minimum_weight_change
        super().__init__(*args, **kwargs)

    @property
    def decision_due(self):
        return not self.last_step and self.position % self.rebalance_sessions == 0

    def step(self, weights):
        if self.done:
            return super().step(weights)
        # Validate even on blocked days: constraints cannot silently admit invalid orders.
        if weights is not None:
            candidate = np.asarray(weights, dtype=float)
            if (candidate.shape != (len(self.sids),) or not np.isfinite(candidate).all()
                    or (candidate < 0).any() or (candidate > self.max_weight + 1e-12).any()
                    or candidate.sum() > self.max_gross + 1e-12):
                raise ValueError("Invalid constrained allocation")
        else:
            candidate = None
        forced = self.last_step
        reason = "forced_exit" if forced else "keep_shares"
        requested = None if candidate is None else candidate.tolist()
        due = self.decision_due
        if not forced and not due:
            weights, reason = None, "schedule"
        elif not forced and candidate is not None:
            current = self.observation()[-len(self.sids)-1:-1]
            if np.max(np.abs(candidate - current)) + 1e-12 < self.minimum_weight_change:
                weights, reason = None, "deadband"
            else:
                reason = "rebalance"
        result = super().step(weights)
        self.actions[-1].update(requested_targets=requested, decision_due=due, control_reason=reason)
        return result


def run(data: Path, supervised: Path, output: Path):
    output.mkdir(parents=True, exist_ok=False)
    root = Path(__file__).resolve().parents[2]
    protocol = root / "research/04_news_rl/TURNOVER_PROTOCOL.md"
    paths = [Path(__file__), Path(policy_gradient.__file__), Path(trading_env.__file__),
             Path(trading_experiment.__file__), protocol]
    code = {**trading_experiment._git(), "source_sha256": {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}}
    metadata = {"name": "turnover_development_002", "status": "running", "registered": False,
                "started_at": datetime.now(UTC).isoformat(), "configuration": CONFIG, "code": code}
    _json(output / "config.json", CONFIG)
    _json(output / "run.json", metadata)
    (output / "protocol.md").write_bytes(protocol.read_bytes())
    try:
        original = json.loads((supervised / "manifest.json").read_text())
        if original.get("synthetic") or original.get("source_commit") != REVISION or original.get("split") != {
                "validation_start": "2015-01-01", "test_start": "2015-10-01"}:
            raise ValueError("Expected frozen 2014-trained public development models")
        model_bytes = (supervised / "models.json").read_bytes()
        models = json.loads(model_bytes)
        panel, source = build(data)
        market = load_market(data, panel)
        indexed = panel.set_index(["date", "sid"])
        profiles = {"market_only": PUBLIC_FEATURES, "market_plus_news": (*PUBLIC_FEATURES, *NEWS_FEATURES)}
        reports = []

        def env(columns=PUBLIC_FEATURES, transform=None, *, bps=5, controlled=False):
            cls = TurnoverEnv if controlled else TradingEnv
            return cls(market, columns, CONFIG["validation_first"], CONFIG["validation_last"],
                       costs=Costs(bps, bps), transform=transform)

        def record(name, environment, choose, *, bps, seed=None, mode="reference", profile=None):
            folder = f"cost_{bps}/{name}"
            stats = evaluate(environment, choose, output / folder)
            reports.append({"strategy": name, "mode": mode, "profile": profile, "seed": seed,
                            "bps_each": bps, "statistics": stats,
                            "net_return": environment.equity / environment.initial_cash - 1,
                            "fills": len(environment.broker.fills),
                            "commissions": sum(fill.fee for fill in environment.broker.fills),
                            "artifact_directory": folder})

        for bps in CONFIG["cost_scenarios_bps_each"]:
            record("cash", env(bps=bps), lambda e, o: np.zeros(len(e.sids)), bps=bps)
            record("buy_hold", env(bps=bps), lambda e, o: np.full(len(e.sids), .9 / len(e.sids))
                   if e.position == 0 else None, bps=bps)
            for name, columns in profiles.items():
                fitted = _ridge(models[f"{name}_3d"])

                def choose(e, observation, model=fitted):
                    if e.position % CONFIG["rebalance_every"]:
                        return None
                    scores = pd.Series(model.predict(indexed.loc[e.day].reindex(e.sids)), index=e.sids)
                    return rule_weights(scores, minimum=CONFIG["minimum_prediction"],
                                        top=CONFIG["top"], cap=CONFIG["max_weight"])

                record(f"rule_{name}", env(columns, bps=bps), choose, bps=bps, profile=name)

        for mode in ("daily", "controlled"):
            for name, columns in profiles.items():
                for seed in CONFIG["seeds"]:
                    print(f"Training {mode}/{name}/seed={seed}: 2014 only", flush=True)
                    agent, scaler, history = train(market, columns, seed=seed, episodes=CONFIG["rl_episodes"],
                        window=CONFIG["rl_episode_sessions"], costs=Costs(5, 5),
                        hidden=CONFIG["rl_hidden_units"], learning_rate=CONFIG["rl_learning_rate"],
                        gamma=CONFIG["rl_gamma"], entropy=CONFIG["rl_entropy"],
                        env_type=TurnoverEnv if mode == "controlled" else TradingEnv)
                    artifact = {"agent": agent.to_dict(), "scaler": scaler.to_dict(),
                                "configuration": CONFIG, "mode": mode, "profile": name, "seed": seed,
                                "actions": [None if a is None else a.tolist() for a in allocations(4)]}
                    policy_dir = output / "policies" / f"{mode}_{name}_seed{seed}"
                    policy_dir.mkdir(parents=True)
                    _json(policy_dir / "policy.json", artifact)
                    pd.DataFrame(history).to_csv(policy_dir / "training.csv", index=False)
                    frozen = json.dumps(agent.to_dict(), sort_keys=True)
                    actions = allocations(len(market.opens.columns))
                    for bps in CONFIG["cost_scenarios_bps_each"]:
                        def choose(e, observation, fitted=agent):
                            return actions[fitted.action(observation)] if e.decision_due else None
                        record(f"rl_{mode}_{name}_seed{seed}",
                               env(columns, scaler.transform, bps=bps, controlled=mode == "controlled"),
                               choose, bps=bps, seed=seed, mode=mode, profile=name)
                    if json.dumps(agent.to_dict(), sort_keys=True) != frozen:
                        raise RuntimeError("Policy changed during evaluation")
        aggregates = []
        for mode in ("daily", "controlled"):
            for profile in profiles:
                for bps in CONFIG["cost_scenarios_bps_each"]:
                    rows = [r for r in reports if r["mode"] == mode and r["profile"] == profile and r["bps_each"] == bps]
                    values = [r["net_return"] for r in rows]
                    aggregates.append({"mode": mode, "profile": profile, "bps_each": bps,
                        "mean_return": float(np.mean(values)), "min_return": min(values), "max_return": max(values),
                        "mean_fills": float(np.mean([r["fills"] for r in rows])),
                        "mean_commissions": float(np.mean([r["commissions"] for r in rows]))})
        result = {"configuration": CONFIG, "results": reports, "aggregates": aggregates,
                  "data": {key: value for key, value in source.items() if key != "limitations"}, "code": code,
                  "supervised_model_sha256": hashlib.sha256(model_bytes).hexdigest(),
                  "validation_updates": 0, "intended_recent_year_evaluated": False,
                  "limitations": ["Previously inspected four-stock 2015 development period, not a pristine test",
                     "Social creation + assumed 24h arrival delay; no semantic/causal event model",
                     "Archived adjusted synthetic share units; historical revisions and selection bias remain",
                     "Three seeds only; no statistical significance or model selection",
                     "Controls reduce decision opportunities within the same daily-step budget",
                     "Frozen-policy cost scenarios can change subsequent actions through account feedback"]}
        _json(output / "comparison.json", result)
        pd.DataFrame([{k: v for k, v in r.items() if k != "statistics"} for r in reports]).to_csv(output / "summary.csv", index=False)
        metadata.update(status="completed", finished_at=datetime.now(UTC).isoformat(), evaluations=len(reports))
        _json(output / "run.json", metadata)
        print(json.dumps(aggregates, indent=2), flush=True)
        return result
    except BaseException:
        metadata.update(status="failed", finished_at=datetime.now(UTC).isoformat())
        _json(output / "run.json", metadata)
        (output / "log.txt").write_text(traceback.format_exc())
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--supervised", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.data, args.supervised, args.output)


if __name__ == "__main__":
    main()
