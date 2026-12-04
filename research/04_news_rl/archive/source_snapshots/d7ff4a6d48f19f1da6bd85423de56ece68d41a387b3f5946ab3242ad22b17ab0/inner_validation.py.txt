"""Bounded training-period folds, predeclared selection, and frozen 2015 replay.

See research/04_news_rl/INNER_VALIDATION_PROTOCOL.md. Development evidence only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import traceback
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from quantlab.engine import brokerage, statistics
from . import policy_gradient, public_stocknet, trading_env, trading_experiment, turnover_experiment
from .news_signal import NEWS_FEATURES
from .policy_gradient import Agent, Scaler, allocations, train
from .public_stocknet import PUBLIC_FEATURES, build
from .trading_env import Costs, load_market
from .trading_experiment import _git, _json, evaluate
from .turnover_experiment import TurnoverEnv

FOLDS = (
    {"fold": "A", "training_first": "2014-01-01", "training_last": "2014-06-30",
     "evaluation_first": "2014-07-01", "evaluation_last": "2014-09-30"},
    {"fold": "B", "training_first": "2014-01-01", "training_last": "2014-09-30",
     "evaluation_first": "2014-10-01", "evaluation_last": "2014-12-31"},
)
CANDIDATES = ("cash", "buy_hold", "rl_market_only", "rl_market_plus_news")
CONFIG = {"folds": FOLDS, "candidates": CANDIDATES, "seeds": [42, 43, 44],
          "episodes": 40, "window": 60, "hidden": 16, "learning_rate": .003,
          "gamma": .99, "entropy": .01, "commission_bps": 5, "slippage_bps": 5,
          "rebalance_sessions": 5, "minimum_weight_change": .10,
          "initial_cash": 100000, "max_weight": .45, "max_gross": .9,
          "ensemble": "mean action probabilities; argmax with lowest-index tie break",
          "selection": "positive in both inner quarters; maximum sum net log return; cash fallback",
          "replay_first": "2015-01-01", "replay_last": "2015-09-30"}


def select_candidate(records):
    """A pure selection function that rejects unknown folds and later-period data."""
    expected = {(fold["fold"], candidate) for fold in FOLDS for candidate in CANDIDATES}
    received = {}
    fold_lookup = {fold["fold"]: fold for fold in FOLDS}
    for row in records:
        key = (row["fold"], row["strategy"])
        if key not in expected or key in received or row["phase"] != "inner" or row.get("seed") is not None:
            raise ValueError("Selection accepts exactly the fixed inner candidate portfolios")
        fold = fold_lookup[row["fold"]]
        if (row["first"] != fold["evaluation_first"] or row["last"] != fold["evaluation_last"]
                or not math.isfinite(row["net_return"]) or row["net_return"] <= -1):
            raise ValueError("Invalid selection dates or returns; 2015 may not enter selection")
        received[key] = row
    if set(received) != expected:
        raise ValueError("Incomplete fixed inner candidate matrix")
    scores = []
    for candidate in CANDIDATES:
        returns = [received[(fold["fold"], candidate)]["net_return"] for fold in FOLDS]
        if candidate == "cash" and any(value != 0 for value in returns):
            raise ValueError("The cash reference must return exactly zero")
        total_log = float(np.log1p(returns).sum())
        scores.append({"candidate": candidate, "quarter_returns": returns,
                       "eligible": candidate == "cash" or all(value > 0 for value in returns),
                       "sum_log_return": total_log, "compounded_inner_return": math.expm1(total_log)})
    eligible = [row for row in scores if row["eligible"]]
    winner = max(eligible, key=lambda row: (row["sum_log_return"], -CANDIDATES.index(row["candidate"])))
    return {"selected": winner["candidate"], "scores": scores, "used_2015": False,
            "rule": CONFIG["selection"], "ensemble": CONFIG["ensemble"]}


class Ensemble:
    def __init__(self, artifacts):
        if len(artifacts) != 3:
            raise ValueError("Expected all three fixed seeds; cannot select a best seed")
        first = artifacts[0]
        if any(a["scaler"] != first["scaler"] or a["actions"] != first["actions"] for a in artifacts):
            raise ValueError("Ensemble members need identical scalers and action definitions")
        if sorted(a["seed"] for a in artifacts) != CONFIG["seeds"]:
            raise ValueError("Expected seeds 42,43,44 exactly once")
        self.members = [Agent.from_dict(a["agent"]) for a in artifacts]
        data = first["scaler"]
        self.scaler = Scaler(tuple(data["columns"]), np.asarray(data["mean"]), np.asarray(data["scale"]))
        self.actions = [None if action is None else np.asarray(action) for action in first["actions"]]

    def action(self, observation):
        probabilities = np.mean([agent.probabilities(observation)[0] for agent in self.members], axis=0)
        return self.actions[int(np.argmax(probabilities))]


def run(data: Path, prior: Path, output: Path):
    output.mkdir(parents=True, exist_ok=False)
    root = Path(__file__).resolve().parents[2]
    protocol = root / "research/04_news_rl/INNER_VALIDATION_PROTOCOL.md"
    paths = [Path(__file__), Path(policy_gradient.__file__), Path(public_stocknet.__file__),
             Path(trading_env.__file__), Path(trading_experiment.__file__), Path(turnover_experiment.__file__),
             Path(brokerage.__file__), Path(statistics.__file__), protocol]
    hashes = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    code = {**_git(), "source_sha256": hashes}
    for path in paths:
        snapshot = output / "source_snapshot" / path.relative_to(root)
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        snapshot.write_bytes(path.read_bytes())
    metadata = {"name": "inner_validation_development_003", "status": "running", "registered": False,
                "started_at": datetime.now(UTC).isoformat(), "configuration": CONFIG, "code": code}
    _json(output / "config.json", CONFIG)
    _json(output / "run.json", metadata)
    (output / "protocol.md").write_bytes(protocol.read_bytes())
    try:
        panel, source = build(data)
        market = load_market(data, panel)
        profiles = {"market_only": PUBLIC_FEATURES, "market_plus_news": (*PUBLIC_FEATURES, *NEWS_FEATURES)}
        reports, policy_hashes = [], {}

        def environment(columns, first, last, transform=None):
            return TurnoverEnv(market, columns, first, last, costs=Costs(5, 5), transform=transform)

        def record(strategy, env, choose, *, phase, fold=None, seed=None):
            suffix = strategy + (f"_seed{seed}" if seed is not None else "")
            directory = f"{phase}/{fold or '2015'}/{suffix}"
            stats = evaluate(env, choose, output / directory)
            row = {"phase": phase, "fold": fold, "strategy": strategy, "seed": seed,
                   "first": str(env.dates[0].date()), "last": str(env.dates[-1].date()),
                   "net_return": env.equity / env.initial_cash - 1,
                   "statistics": stats, "fills": len(env.broker.fills),
                   "commissions": sum(fill.fee for fill in env.broker.fills), "artifact_directory": directory}
            reports.append(row)
            return row

        def references(first, last, *, phase, fold=None):
            record("cash", environment(PUBLIC_FEATURES, first, last), lambda e, o: np.zeros(len(e.sids)), phase=phase, fold=fold)
            # The reference trades only on the first and forced-final sessions; controls are immaterial.
            record("buy_hold", environment(PUBLIC_FEATURES, first, last),
                   lambda e, o: np.full(len(e.sids), .9 / len(e.sids)) if e.position == 0 else None,
                   phase=phase, fold=fold)

        def ensemble_record(artifacts, profile, first, last, *, phase, fold=None):
            ensemble = Ensemble(artifacts)
            frozen = [json.dumps(member.to_dict(), sort_keys=True) for member in ensemble.members]
            row = record(f"rl_{profile}", environment(profiles[profile], first, last, ensemble.scaler.transform),
                         lambda e, o: ensemble.action(o) if e.decision_due else None, phase=phase, fold=fold)
            if [json.dumps(member.to_dict(), sort_keys=True) for member in ensemble.members] != frozen:
                raise RuntimeError("An ensemble changed during evaluation")
            return row

        for fold in FOLDS:
            first, last = fold["evaluation_first"], fold["evaluation_last"]
            references(first, last, phase="inner", fold=fold["fold"])
            for profile, columns in profiles.items():
                artifacts = []
                for seed in CONFIG["seeds"]:
                    print(f"Fold {fold['fold']}/{profile}/seed={seed}, fit through {fold['training_last']}", flush=True)
                    agent, scaler, history = train(market, columns, seed=seed, episodes=CONFIG["episodes"],
                        window=CONFIG["window"], hidden=CONFIG["hidden"], learning_rate=CONFIG["learning_rate"],
                        gamma=CONFIG["gamma"], entropy=CONFIG["entropy"], env_type=TurnoverEnv,
                        training_first=fold["training_first"], training_last=fold["training_last"])
                    artifact = {"agent": agent.to_dict(), "scaler": scaler.to_dict(), "seed": seed,
                                "profile": profile, "fold": fold, "configuration": CONFIG,
                                "actions": [None if a is None else a.tolist() for a in allocations(len(market.opens.columns))]}
                    destination = output / "policies" / fold["fold"] / f"{profile}_seed{seed}"
                    destination.mkdir(parents=True)
                    _json(destination / "policy.json", artifact)
                    import pandas as pd
                    pd.DataFrame(history).to_csv(destination / "training.csv", index=False)
                    policy_hashes[str((destination / "policy.json").relative_to(output))] = hashlib.sha256((destination / "policy.json").read_bytes()).hexdigest()
                    artifacts.append(artifact)
                    choices = allocations(len(market.opens.columns))
                    frozen = json.dumps(agent.to_dict(), sort_keys=True)
                    record(f"rl_{profile}", environment(columns, first, last, scaler.transform),
                           lambda e, o, fitted=agent: choices[fitted.action(o)] if e.decision_due else None,
                           phase="inner", fold=fold["fold"], seed=seed)
                    if json.dumps(agent.to_dict(), sort_keys=True) != frozen:
                        raise RuntimeError("Policy changed during inner evaluation")
                ensemble_record(artifacts, profile, first, last, phase="inner", fold=fold["fold"])
        # The selection is made from inner candidates only, before loading full-year policies.
        inner = [row for row in reports if row["seed"] is None]
        _json(output / "inner_results.json", inner)
        selection = {**select_candidate(inner), "locked_at": datetime.now(UTC).isoformat(),
                     "inner_results_sha256": hashlib.sha256((output / "inner_results.json").read_bytes()).hexdigest()}
        _json(output / "selection.json", selection)
        locked_hash = hashlib.sha256((output / "selection.json").read_bytes()).hexdigest()
        print("Locked inner selection: " + selection["selected"], flush=True)
        # Full-year model reuse and 2015 replay begin only after selection.json exists.
        references(CONFIG["replay_first"], CONFIG["replay_last"], phase="replay")
        reused = {}
        for profile in profiles:
            artifacts = []
            for seed in CONFIG["seeds"]:
                path = prior / "policies" / f"controlled_{profile}_seed{seed}" / "policy.json"
                raw = path.read_bytes()
                artifact = json.loads(raw)
                old = artifact["configuration"]
                expected = {"rl_episodes": 40, "rl_episode_sessions": 60, "rl_hidden_units": 16,
                            "rl_learning_rate": .003, "rl_gamma": .99, "rl_entropy": .01,
                            "training_first": "2014-01-01", "training_last": "2014-12-31",
                            "commission_bps": 5, "slippage_bps": 5,
                            "rebalance_sessions": 5, "minimum_weight_change": .10}
                if (any(old.get(k) != v for k, v in expected.items()) or artifact["seed"] != seed
                        or artifact["profile"] != profile or artifact["mode"] != "controlled"
                        or tuple(artifact["scaler"]["columns"]) != tuple(profiles[profile])):
                    raise ValueError("Prior full-2014 policy has incompatible provenance")
                target = output / "full_2014_reused" / path.parent.name / "policy.json"
                target.parent.mkdir(parents=True)
                target.write_bytes(raw)
                reused[str(target.relative_to(output))] = hashlib.sha256(raw).hexdigest()
                artifacts.append(artifact)
            ensemble_record(artifacts, profile, CONFIG["replay_first"], CONFIG["replay_last"], phase="replay")
        if hashlib.sha256((output / "selection.json").read_bytes()).hexdigest() != locked_hash:
            raise RuntimeError("Locked selection changed during replay")
        selected_replay = next(row for row in reports if row["phase"] == "replay" and row["strategy"] == selection["selected"])
        result = {"configuration": CONFIG, "selection": selection, "selection_sha256": locked_hash,
                  "results": reports, "selected_replay": selected_replay, "code": code,
                  "inner_policy_sha256": policy_hashes, "reused_full_year_policy_sha256": reused,
                  "data": {k: v for k, v in source.items() if k != "limitations"},
                  "validation_updates": 0, "intended_recent_year_evaluated": False,
                  "limitations": ["2015 already inspected; candidate family reflects earlier development",
                     "Only two 2014 quarters, overlapping fitting ranges and four retrospectively selected stocks",
                     "Three seeds and limited training; no significance or regime-stability claim",
                     "Arbitrary predeclared positive-quarter hurdle; cash may be selected",
                     "Social creation plus assumed 24h arrival; no semantic/causal event model",
                     "Adjusted synthetic share units and archived price revisions; not live execution"]}
        _json(output / "comparison.json", result)
        metadata.update(status="completed", finished_at=datetime.now(UTC).isoformat(),
                        new_policies=12, evaluations=len(reports), selected=selection["selected"],
                        selection_locked_at=selection["locked_at"])
        _json(output / "run.json", metadata)
        print(json.dumps(selection, indent=2), flush=True)
        return result
    except BaseException:
        metadata.update(status="failed", finished_at=datetime.now(UTC).isoformat())
        _json(output / "run.json", metadata)
        (output / "log.txt").write_text(traceback.format_exc())
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--prior", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.data, args.prior, args.output)


if __name__ == "__main__":
    main()
