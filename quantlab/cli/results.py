"""ql admin results: the daily result files of strategies with outputs on (the core is quantlab/live/outputs.py).

    ql admin results list                             strategies with outputs on and their current versions
    ql admin results try <name> [--date D] [--param k=v ...]
                                                      run one day the way the daily pipeline does, publishing nothing: the result
                                                      stays in the run folder (was ql admin live until 2026-12-04: "live" now
                                                      means trading through a broker)
    ql admin results produce <ID> [--date D]          produce one day's result (what the daily pipeline does; skipped if it exists)
    ql admin results history <ID> --version V --from D --to D
                                                      before a version change: backfill this version's results over a past period
"""
from datetime import date

from quantlab.cli import console
from quantlab.cli.common import parse_params, report_run, run_options
from quantlab.live.outputs import OutputStrategy, output_strategies, produce, produce_history


def register(user, admin) -> None:
    r = admin.add_parser("results", help="daily results: which strategies have them, fill in a day, backfill history before a version change"
                         ).add_subparsers(dest="results_command", required=True)
    r.add_parser("list", help="strategies with outputs on (outputs.enabled in config.json) and their current versions").set_defaults(func=_list)
    p = r.add_parser("produce", help="produce one day's result (what the daily pipeline does; skipped if it already exists)")
    p.add_argument("strategy", help="strategy ID, e.g. long_12m")
    p.add_argument("--date", type=date.fromisoformat, help="the day (YYYY-MM-DD); defaults to the next trading day that is due a result")
    p.set_defaults(func=_produce)
    h = r.add_parser("history", help="before a version change: backfill this version's results over a past period (results/<ID>/history/<version>/)")
    h.add_argument("strategy", help="strategy ID, e.g. long_12m")
    h.add_argument("--version", required=True, help="model version, e.g. v6")
    h.add_argument("--from", dest="first", type=date.fromisoformat, required=True, help="first day (inclusive)")
    h.add_argument("--to", dest="last", type=date.fromisoformat, required=True, help="last day (inclusive), usually the day before the switch")
    h.set_defaults(func=_history)
    tr = r.add_parser("try", help="run one day the way the daily pipeline does, publishing nothing; the result stays in the run folder")
    tr.add_argument("project", help="strategy: a name under strategies/, or a folder with a main.py")
    tr.add_argument("--date", type=date.fromisoformat, help="the day to run (YYYY-MM-DD); defaults to the next trading day that is due")
    run_options(tr)
    tr.set_defaults(func=_try)


def _strategy(strategy_id: str) -> OutputStrategy:
    found = {s.id: s for s in output_strategies()}
    if strategy_id not in found:
        raise SystemExit(f"{strategy_id} has no daily outputs (strategies/<ID>/config.json needs \"outputs\": {{\"enabled\": true, ...}}). "
                         f"Strategies with outputs: {sorted(found)}")
    return found[strategy_id]


def _list(args, settings) -> int:
    for s in output_strategies():
        print(f"{s.id}  version {s.version}  {s.horizon}  {s.description}")
    return 0


def _produce(args, settings) -> int:
    from quantlab.data import calendar as cal
    from quantlab.data.store import Store
    day = args.date or cal.grading_day()
    if not cal.is_session(day):
        print(f"{day} is not a trading day")
        return 1
    state, detail = produce(settings, Store(settings.data_root), _strategy(args.strategy), day)
    print(f"{state}: {detail}")
    return 0


def _history(args, settings) -> int:
    from quantlab.data.store import Store
    s = _strategy(args.strategy)
    print(f"Backfilling {s.id} {args.version} results for {args.first}..{args.last} (one engine backtest on the daily grid)...")
    rep = produce_history(settings, Store(settings.data_root), s, args.version, args.first, args.last)
    print(f"Wrote {len(rep.written)} days; {len(rep.skipped)} days already existed")
    if rep.missing:
        shown = ", ".join(str(d) for d in rep.missing[:10]) + ("..." if len(rep.missing) > 10 else "")
        print(f"No insights on {len(rep.missing)} days: {shown}. Most likely the daily grid of the features table lacks them: "
              "backfill with ql admin features build --grid D first")
        return 1
    return 0


def _try(args, settings) -> int:
    """One live-mode day of the engine (quantlab/engine/api.py), as the pipeline runs it before wrapping insights/<D>.json into the
    strategy's result file; here nothing is wrapped or published. Works for any strategy, outputs on or not."""
    from quantlab.data import calendar as cal
    from quantlab.data.store import Store
    from quantlab.engine.api import run_algorithm
    day = args.date or cal.grading_day()
    if not cal.is_session(day):
        console.status(False, f"{day} is not a trading day")
        return 1
    store = Store(args.data or settings.data_root)
    result = run_algorithm(args.project, store=store, start=day, end=day, params=parse_params(args.param), live_mode=True,
                           run_dir=args.run_dir, objects_dir=args.objects_dir)
    return report_run(result, "Live day")
