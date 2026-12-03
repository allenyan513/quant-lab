"""ql study ...

        ql study feature roic --horizon 12           run one feature through the ruler, print the result and register it (single_feature)
        ql admin study model v5 --horizon 12         run one model (quantlab/models/) through the ruler, registered as long_model
        ql admin study baseline --draws 1000         random baseline: how large a main metric luck can give
        ql admin study list [--name single_feature]  look up registrations (queries the experiments table if a database is configured, otherwise the local run directories)
        ql admin lab ablate --add sue --horizon 3    ablation: add a column and automatically compare with not adding it (quantlab/research/lab/)
        ql study short-train short_v1                train the official model of the short-term signal, written to <data directory>/models/short_v1/

The feature must already be in the features table (ql admin features build --grid D --from ... --to ...; the monthly grid comes with it).
"""
import json
import sys

_YES_NO = {"是": "yes", "否": "no"}            # values from grading.summarise (notebooks use them, unchanged) -> for display
_GUARD = {"正常": "ok", "破了": "broken"}


def register(user, admin) -> None:
    study = user.add_parser("study", help="Research: evaluate a feature, train the short-term model").add_subparsers(
        dest="study_command", required=True)
    extra = admin.add_parser("study", help="More research: evaluate a model, random baseline, experiment registry").add_subparsers(
        dest="study_command", required=True)
    f = study.add_parser("feature", help="Evaluate one feature")
    f.add_argument("feature")
    f.add_argument("--horizon", type=int, default=12, help="Horizon in months (default 12)")
    f.add_argument("--grid", choices=["M", "D"], default="M")
    f.add_argument("--negate", action="store_true", help="Negate the score (for features where smaller is better)")
    f.set_defaults(func=_feature)
    m = extra.add_parser("model", help="Evaluate one model")
    m.add_argument("version", help="Model version, e.g. v5")
    m.add_argument("--horizon", type=int, default=12, help="Horizon in months (default 12)")
    m.add_argument("--grid", choices=["M", "D"], default="M")
    m.set_defaults(func=_model)
    b = extra.add_parser("baseline", help="Random baseline")
    b.add_argument("--draws", type=int, default=1000)
    b.add_argument("--horizon", type=int, default=12)
    b.add_argument("--grid", choices=["M", "D"], default="M")
    b.add_argument("--seed", type=int, default=0)
    b.set_defaults(func=_baseline)
    ls = extra.add_parser("list", help="List registered studies")
    ls.add_argument("--name")
    ls.add_argument("--limit", type=int, default=30)
    ls.set_defaults(func=_list)
    st = study.add_parser("short-train", help="Train the production model file of the short-term signal")
    st.add_argument("version", help="Model version, e.g. short_v1 (the module must exist in quantlab/models/)")
    st.set_defaults(func=_short_train)


def _feature(args, settings) -> int:
    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store
    from quantlab.research import experiments
    from quantlab.research.grading import evaluate, summarise, to_evaluation
    from quantlab.research.panel import load_panel

    store = Store(settings.data_root)
    have = DataPortal(store, as_of=None).table("features", where="false").columns
    if args.feature not in have:
        print(f"Feature {args.feature} is not in the features table. Run ql admin features build --grid D … first", file=sys.stderr)
        return 1
    params = {"feature": args.feature, "horizon": args.horizon, "grid": args.grid, "negate": args.negate}
    with experiments.study("single_feature", params, store=store, settings=settings) as run:
        d = load_panel(store, horizons=(args.horizon,), grid=args.grid, columns=[args.feature])
        if d.empty:
            print("The panel is empty: no grading day has an answer yet", file=sys.stderr)
            raise SystemExit(1)
        score = -d[args.feature] if args.negate else d[args.feature]
        ev = evaluate(d, score, horizon=args.horizon)
        run.save_evaluation(to_evaluation(ev, args.grid))
        r, checks = summarise(ev)
        run.statistics = {"Grading Days": str(ev["base"].size), "Rows": str(len(d))}
    _print_summary(f"{args.feature} ({args.horizon} months)", r, checks, run)
    return 0


def _model(args, settings) -> int:
    from quantlab import models
    from quantlab.data.store import Store
    from quantlab.research import experiments
    from quantlab.research.grading import evaluate, summarise, to_evaluation
    from quantlab.research.panel import load_panel, model_scores

    try:
        m = models.get(args.version)
    except KeyError as e:
        print(f"No model {args.version}: {e}", file=sys.stderr)
        return 1
    store = Store(settings.data_root)
    params = {"model": args.version, "horizon": args.horizon, "grid": args.grid}
    with experiments.study("long_model", params, store=store, settings=settings) as run:
        d = load_panel(store, horizons=(args.horizon,), grid=args.grid, columns=list(m.FEATURES))
        if d.empty:
            print("The panel is empty: no grading day has an answer yet", file=sys.stderr)
            raise SystemExit(1)
        ev = evaluate(d, model_scores(d, args.version), horizon=args.horizon)
        run.save_evaluation(to_evaluation(ev, args.grid))
        r, checks = summarise(ev)
        run.statistics = {"Grading Days": str(ev["base"].size), "Rows": str(len(d))}
    _print_summary(f"Model {args.version} ({args.horizon} months)", r, checks, run)
    return 0


def _baseline(args, settings) -> int:
    from quantlab.data.store import Store
    from quantlab.research import experiments
    from quantlab.research.grading import random_grading
    from quantlab.research.panel import load_panel

    store = Store(settings.data_root)
    params = {"draws": args.draws, "horizon": args.horizon, "grid": args.grid, "seed": args.seed}
    with experiments.study("baseline", params, store=store, settings=settings) as run:
        d = load_panel(store, horizons=(args.horizon,), grid=args.grid, columns=[])
        rand, grades = random_grading(d, draws=args.draws, seed=args.seed, horizon=args.horizon)
        lo, hi = rand["main"].quantile([0.025, 0.975])
        lucky = ((rand["main"] > 0) & (rand["main_t"] >= 2) & (rand["08-20"] > 0) & (rand["21+"] > 0)).mean()
        run.summary = {"main_lo": round(float(lo), 2), "main_hi": round(float(hi), 2),
                       "main_mean": round(float(rand["main"].mean()), 3), "lucky_pass": round(float(lucky) * 100, 1),
                       "base": round(float(grades.mean().mean()), 2)}
        (run.run_dir / "random.json").write_text(json.dumps(
            {"main": rand["main"].round(4).tolist(), "main_t": rand["main_t"].round(3).tolist()}))
    s = run.summary
    print(f"Random baseline: {args.draws} draws, {args.horizon} months")
    print(f"  95% range of the main metric {s['main_lo']:+.2f} .. {s['main_hi']:+.2f} pp (mean {s['main_mean']:+.3f})")
    print(f"  Share passing by luck {s['lucky_pass']:.1f}%")
    print(f"  Registered as {run.run_id}")
    return 0


def _list(args, settings) -> int:
    from quantlab.research import experiments
    if settings.database_url:
        from quantlab.core import db
        with db.connect(settings.database_url) as conn:
            rows = experiments.find(conn, kind="study", name=args.name, limit=args.limit)
    else:
        rows = experiments.local_runs(settings.data_root, name=args.name, kind="study")[:args.limit]
        print("(No database configured: these are the records in the local runs directory)")
    if not rows:
        print("Nothing registered")
        return 0
    for r in rows:
        summary = r.get("summary") or _local_summary(settings, r["run_id"]) or {}
        main = summary.get("main")
        main_t = summary.get("main_t")
        nums = f"main {main:+.2f} t {main_t:+.2f}" if main is not None and main_t is not None else ""
        print(f"{r['run_id']}  {r['name']:<14} {r['status']:<9} {json.dumps(r.get('params') or {}, ensure_ascii=False)}  "
              f"{nums}")
    return 0


def _local_summary(settings, run_id):
    path = settings.data_root / "runs" / run_id / "evaluation.json"
    try:
        return json.loads(path.read_text())["summary"]
    except (OSError, ValueError, KeyError):
        return None


def _print_summary(title, r, checks, run) -> None:
    print(title)
    print(f"  Main metric {r['main']:+.2f} pp, t {r['main_t']:+.2f}; 2008–2020 {r['08-20']:+.2f}, 2021 onward {r['21+']:+.2f}")
    print("  Share beating SPY by grade " + "  ".join(f"{g} {r[g]:.1f}" for g in "SABCD") + f"  universe {r['base']:.1f}")
    print(f"  S minus D {r['S-D']:+.2f}; grade changes {r['changed']:.1f}%; coverage {r['coverage']:.1f}%")
    print("  Checks " + "  ".join(f"{k} {'✓' if v else '✗'}" for k, v in checks.items()))
    print(f"  Passes: {_YES_NO.get(r['过线'], r['过线'])}; guardrails: {_GUARD.get(r['护栏'], r['护栏'])}")
    trial = f", parameter set #{run.trial}" if run.trial else ""
    print(f"  Registered as {run.run_id}{trial}")


def _short_train(args, settings) -> int:
    from quantlab import models
    from quantlab.data.store import Store
    from quantlab.research import experiments, short_train
    from quantlab.research import short_signal as SS

    model = models.get(args.version)
    store = Store(settings.data_root)
    params = {"version": args.version, "features": model.FEATURES, "horizon_days": model.HORIZON_DAYS,
              "trees": SS.TREES, "rounds": SS.ROUNDS, "train_every": SS.TRAIN_EVERY, "phases": list(short_train.PHASES)}
    with experiments.study("short_train", params, store=store, settings=settings) as run:
        data = SS.dataset(store, horizon=model.HORIZON_DAYS, features=model.FEATURES)   # official features table: the same numbers as live scoring
        d = data.d
        content = short_train.train(d, model.FEATURES, args.version,
                                    {"data_version": store.version, "code_version": settings.code_version,
                                     "horizon_days": model.HORIZON_DAYS, "run_id": run.run_id})
        file, sha = short_train.save(store.root, args.version, content)
        from quantlab.data import mirror
        mirror.upload(settings, file.parent)       # when this machine holds a copy of the bucket, the model file goes straight into the master copy (live scoring reads it from the bucket)
        run.summary = {"sha256": sha, "rows": content["meta"]["rows"], "last_date": content["meta"]["last_date"]}
    print(f"Model file: {file}\nsha256: {sha}\nTrained through {content['meta']['last_date']}, {content['meta']['rows']:,} rows")
    if sha != getattr(model, "MODEL_SHA256", None):
        print(f"Set MODEL_SHA256 in quantlab/models/{model.__name__.rsplit('.', 1)[-1]}.py to the value above", file=sys.stderr)
    return 0
