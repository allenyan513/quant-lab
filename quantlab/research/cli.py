"""ql study …（契约 K15；M2 文档 6.6 节）。

    ql study factor roic --horizon 12            一个因子上尺子，打印结果并登记
    ql study model v5 --horizon 12               一个模型（quantlab/models/）上尺子，登记为 long_model
    ql study baseline --draws 1000               随机基准：运气能给出多大的主指标
    ql study list [--name single_factor]         查登记（配了数据库查 experiments 表，没配就看本地的运行目录）
    ql lab ablate --add sue --horizon 3          消融：加一列，自动和不加比（quantlab/research/lab/）
    ql study short-train short_v1                训练短期信号的正式模型，写到 <数据目录>/models/short_v1/
    ql study push                                本机的研究记录（runs/*/run.json）登记进配置的库；推到线上：
                                                 QUANTLAB_ENV_FILE=.env.prod uv run ql study push

因子要先在 features 表的月度网格里（ql features build --grid M --from … --to …）。
"""
import json
import sys


def register(subparsers) -> None:
    study = subparsers.add_parser("study", help="研究：尺子、随机基准、实验登记").add_subparsers(
        dest="study_command", required=True)
    f = study.add_parser("factor", help="一个因子上尺子")
    f.add_argument("factor")
    f.add_argument("--horizon", type=int, default=12, help="几个月（默认 12）")
    f.add_argument("--grid", choices=["M", "D"], default="M")
    f.add_argument("--negate", action="store_true", help="分数取负号（越小越好的因子）")
    f.set_defaults(func=_factor)
    m = study.add_parser("model", help="一个模型上尺子")
    m.add_argument("version", help="模型版本，例如 v5")
    m.add_argument("--horizon", type=int, default=12, help="几个月（默认 12）")
    m.add_argument("--grid", choices=["M", "D"], default="M")
    m.set_defaults(func=_model)
    b = study.add_parser("baseline", help="随机基准")
    b.add_argument("--draws", type=int, default=1000)
    b.add_argument("--horizon", type=int, default=12)
    b.add_argument("--grid", choices=["M", "D"], default="M")
    b.add_argument("--seed", type=int, default=0)
    b.set_defaults(func=_baseline)
    ls = study.add_parser("list", help="查登记")
    ls.add_argument("--name")
    ls.add_argument("--limit", type=int, default=30)
    ls.set_defaults(func=_list)
    pu = study.add_parser("push", help="把本机运行目录里的研究记录登记进配置的数据库（后台的研究页读库）")
    pu.set_defaults(func=_push)
    st = study.add_parser("short-train", help="训练短期信号的正式模型文件")
    st.add_argument("version", help="模型版本，例如 short_v1（quantlab/models/ 里要有这个模块）")
    st.set_defaults(func=_short_train)
    from .lab import cli as lab_cli                # ql lab：消融工具（docs/research-ablation.md）
    lab_cli.register(subparsers)


def _factor(args, settings) -> int:
    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store

    from . import experiments
    from .grading import evaluate, summarise, to_evaluation
    from .panel import load_panel

    store = Store(settings.data_root)
    have = DataPortal(store, as_of=None).table("features", where="false").columns
    if args.factor not in have:
        print(f"features 表里没有因子 {args.factor}。先跑 ql features build --grid {args.grid} …", file=sys.stderr)
        return 1
    params = {"factor": args.factor, "horizon": args.horizon, "grid": args.grid, "negate": args.negate}
    with experiments.study("single_factor", params, store=store, settings=settings) as run:
        d = load_panel(store, horizons=(args.horizon,), grid=args.grid, columns=[args.factor])
        if d.empty:
            print("面板是空的：没有评级日有答案", file=sys.stderr)
            raise SystemExit(1)
        score = -d[args.factor] if args.negate else d[args.factor]
        ev = evaluate(d, score, horizon=args.horizon)
        run.save_evaluation(to_evaluation(ev, args.grid))
        r, checks = summarise(ev)
        run.statistics = {"评级日": str(ev["base"].size), "行数": str(len(d))}
    _print_summary(f"{args.factor}（{args.horizon} 个月）", r, checks, run)
    return 0


def _model(args, settings) -> int:
    from quantlab import models
    from quantlab.data.store import Store

    from . import experiments
    from .grading import evaluate, summarise, to_evaluation
    from .panel import load_panel, model_scores

    try:
        m = models.get(args.version)
    except KeyError as e:
        print(f"没有模型 {args.version}：{e}", file=sys.stderr)
        return 1
    store = Store(settings.data_root)
    params = {"model": args.version, "horizon": args.horizon, "grid": args.grid}
    with experiments.study("long_model", params, store=store, settings=settings) as run:
        d = load_panel(store, horizons=(args.horizon,), grid=args.grid, columns=list(m.FEATURES))
        if d.empty:
            print("面板是空的：没有评级日有答案", file=sys.stderr)
            raise SystemExit(1)
        ev = evaluate(d, model_scores(d, args.version), horizon=args.horizon)
        run.save_evaluation(to_evaluation(ev, args.grid))
        r, checks = summarise(ev)
        run.statistics = {"评级日": str(ev["base"].size), "行数": str(len(d))}
    _print_summary(f"模型 {args.version}（{args.horizon} 个月）", r, checks, run)
    return 0


def _baseline(args, settings) -> int:
    from quantlab.data.store import Store

    from . import experiments
    from .grading import random_grading
    from .panel import load_panel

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
    print(f"随机基准：{args.draws} 次，{args.horizon} 个月")
    print(f"  主指标的 95% 范围 {s['main_lo']:+.2f} .. {s['main_hi']:+.2f} 个百分点（平均 {s['main_mean']:+.3f}）")
    print(f"  靠运气过线的比例 {s['lucky_pass']:.1f}%")
    print(f"  登记为 {run.run_id}")
    return 0


def _list(args, settings) -> int:
    from . import experiments
    if settings.database_url:
        from quantlab.core import db
        with db.connect(settings.database_url) as conn:
            rows = experiments.find(conn, kind="study", name=args.name, limit=args.limit)
    else:
        rows = experiments.local_runs(settings.data_root, name=args.name, kind="study")[:args.limit]
        print("（没有配置数据库，下面是本地运行目录里的记录）")
    if not rows:
        print("没有登记")
        return 0
    for r in rows:
        summary = r.get("summary") or _local_summary(settings, r["run_id"]) or {}
        main = summary.get("main")
        main_t = summary.get("main_t")
        nums = f"主指标 {main:+.2f} t {main_t:+.2f}" if main is not None and main_t is not None else ""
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
    print(f"  主指标 {r['main']:+.2f} 个百分点，t {r['main_t']:+.2f}；2008–2020 {r['08-20']:+.2f}，2021 起 {r['21+']:+.2f}")
    print("  各档跑赢 SPY 的比例 " + "  ".join(f"{g} {r[g]:.1f}" for g in "SABCD") + f"  股票池 {r['base']:.1f}")
    print(f"  S 减 D {r['S-D']:+.2f}；换档 {r['changed']:.1f}%；覆盖 {r['coverage']:.1f}%")
    print("  检查 " + "  ".join(f"{k} {'✓' if v else '✗'}" for k, v in checks.items()))
    print(f"  过线：{r['过线']}；护栏：{r['护栏']}")
    trial = f"，这是第 {run.trial} 组参数" if run.trial else ""
    print(f"  登记为 {run.run_id}{trial}")


def _short_train(args, settings) -> int:
    from quantlab import models
    from quantlab.data.store import Store

    from . import experiments, short_train
    from . import short_signal as SS

    model = models.get(args.version)
    store = Store(settings.data_root)
    params = {"version": args.version, "features": model.FEATURES, "horizon_days": model.HORIZON_DAYS,
              "trees": SS.TREES, "rounds": SS.ROUNDS, "train_every": SS.TRAIN_EVERY, "phases": list(short_train.PHASES)}
    with experiments.study("short_train", params, store=store, settings=settings) as run:
        data = SS.build_dataset(store, horizon=model.HORIZON_DAYS)
        d = short_train.to_production(data.d)
        content = short_train.train(d, model.FEATURES, args.version,
                                    {"data_version": store.version, "code_version": settings.code_version,
                                     "horizon_days": model.HORIZON_DAYS, "run_id": run.run_id})
        file, sha = short_train.save(store.root, args.version, content)
        run.summary = {"sha256": sha, "rows": content["meta"]["rows"], "last_date": content["meta"]["last_date"]}
    print(f"模型文件：{file}\nsha256：{sha}\n训练用到 {content['meta']['last_date']}，{content['meta']['rows']:,} 行")
    if sha != getattr(model, "MODEL_SHA256", None):
        print(f"把 quantlab/models/{model.__name__.rsplit('.', 1)[-1]}.py 里的 MODEL_SHA256 改成上面这个值", file=sys.stderr)
    return 0


def _push(args, settings) -> int:
    from quantlab.core import db

    from . import experiments
    if not settings.database_url:
        print("没有配置数据库（QCLAB_DATABASE_URL）。推到线上：QUANTLAB_ENV_FILE=.env.prod uv run ql study push", file=sys.stderr)
        return 1
    with db.connect(settings.database_url) as conn:
        out = experiments.push(conn, settings.data_root)
    print(f"推了 {out['pushed']} 条研究记录（其中 {out['no_summary']} 条没有主要数字），跳过 {out['skipped']} 条")
    print("研究的详情页还要运行目录里的文件：gcloud storage rsync -r <数据目录>/runs gs://<桶>/runs")
    return 0
