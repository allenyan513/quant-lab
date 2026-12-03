"""Command line around a strategy (2026-12-03): ql new, ql list, ql research, ql backtest; and ql admin live, ql admin backtest.

A strategy is a folder strategies/<name>/, and each command finds its file there by name, never by an option:

    main.py          ql backtest <name> runs its one QCAlgorithm subclass
    research.ipynb   ql research <name> runs it from top to bottom and saves the outputs into it (quantlab/research/notebook.py)
    config.json      who wrote it, parameters, outputs and paper trading (quantlab/engine/strategy_config.py)

    ql new                                               ask: name, author, template, description, parameters, paper trading;
                                                         each answer is checked before the next (quantlab/engine/templates.py)
    ql new <name> [--template ml] [--description ...]    the same without questions (--author, --email, --param k=v, --paper-trade)
    ql list                                              every strategy: description, research notebook, last backtest
    ql research <name> [--timeout 600]                   run its research notebook (it trains and saves the model)
    ql backtest <name> [--param k=v ...] [--evaluate 12] backtest it: statistics here, the full report in report.html
    ql admin backtest list [name] [--limit 20]           past backtests, newest first (the database; with none, this laptop's runs)
    ql admin backtest show <run_id>                      one backtest: what was run, its statistics, where its files are
    ql admin live <name> [--date 2026-11-19] [--param k=v ...]  single-day run, not published, results in the run directory

A strategy name that doesn't exist gets the nearest names, and on a terminal a prompt to type it again (strategy_name below).
The backtest window lives only in the strategy's code (set_start_date / set_end_date; no end date = to the last day of data),
so there is one place to read and change it (2026-11-30: --start / --end were dropped, they silently overrode the code).
--evaluate calls evaluate_run of research.evaluate after the run.
"""
from __future__ import annotations

import argparse
import difflib
import sys
from datetime import date
from pathlib import Path

from quantlab.core import console
from quantlab.data import calendar as cal
from quantlab.data.store import Store


def register(user, admin) -> None:
    n = user.add_parser("new", help="create a strategy: with no name it asks each step (name, author, template, description, "
                                    "parameters) and checks every answer",
                        epilog="examples:\n  uv run ql new                      # asks, one question at a time\n"
                               "  uv run ql new rsi_dip --description \"Large caps that dipped hardest this week\"\n"
                               "  uv run ql new my_short --template short_7d --param top=20",
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    n.add_argument("name", nargs="?", metavar="<name>", help="lowercase letters, digits and underscores, starting with a letter, "
                                                             "e.g. news_sentiment; leave it out to be asked")
    n.add_argument("--template", default="ml", help="ml (the default: a model trained in research.ipynb) or any strategy's name, "
                                                    "to copy it")
    n.add_argument("--description", default="", help="one sentence: how does this strategy make money?")
    n.add_argument("--author", help="defaults to git's user.name")
    n.add_argument("--email", help="defaults to git's user.email")
    n.add_argument("--param", action="append", default=[], metavar="k=v", help="a parameter's default in config.json; "
                                                                                "may be given more than once")
    n.add_argument("--paper-trade", action="store_true", help="paper trade it every night (paper_trade.enabled in config.json)")
    n.set_defaults(func=_new)

    user.add_parser("list", help="every strategy: what it does, its research notebook, its last backtest").set_defaults(func=_list_strategies)

    r = user.add_parser("research", help="run a strategy's research.ipynb from top to bottom and save its outputs (the template trains "
                                         "and saves the model there)",
                        epilog="example:\n  uv run ql research rsi_dip", formatter_class=argparse.RawDescriptionHelpFormatter)
    r.add_argument("name", metavar="<name>", help="a strategy under strategies/ with a research.ipynb")
    r.add_argument("--timeout", type=int, default=600, metavar="SECONDS", help="the longest one cell may run (default 600)")
    r.set_defaults(func=_research)

    b = user.add_parser("backtest", help="backtest a strategy over the dates in its main.py: statistics here, the full report in report.html",
                        epilog="examples:\n  uv run ql backtest momentum_top20\n  uv run ql backtest momentum_top20 --param top=30",
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    b.add_argument("project", metavar="<name>", help="a strategy under strategies/ (or a folder with a main.py)")
    for gone in ("--start", "--end"):                 # dropped 2026-11-30: caught only to say where the dates went
        b.add_argument(gone, help=argparse.SUPPRESS)
    _common(b)
    b.add_argument("--evaluate", type=int, metavar="MONTHS", help="afterwards, evaluate the insights over this horizon in months (e.g. 12)")
    b.set_defaults(func=_backtest)

    bt = admin.add_parser("backtest", help="past backtests: list them, show one").add_subparsers(dest="backtest_command", required=True)
    ls = bt.add_parser("list", help="past backtests, newest first (everyone's, from the database; with none, this laptop's)")
    ls.add_argument("strategy", nargs="?", help="only this strategy's")
    ls.add_argument("--limit", type=int, default=20)
    ls.set_defaults(func=_list)
    sh = bt.add_parser("show", help="one backtest: what was run, its statistics, where its files are")
    sh.add_argument("run_id", help="the run id, as ql admin backtest list prints it")
    sh.set_defaults(func=_show)

    v = admin.add_parser("live", help="run a single day (the daily production day) without publishing; results stay in the run directory")
    v.add_argument("project", help="strategy: a name under strategies/, or a folder with a main.py")
    v.add_argument("--date", type=date.fromisoformat, help="the day to run (YYYY-MM-DD); defaults to the next trading day that is due")
    _common(v)
    v.set_defaults(func=_live)


def strategy_name(value: str, need: str = "main.py", ask=input) -> str:
    """The strategy the user meant (P3 of the course: bad input gets a clear message and a re-prompt, never a crash).
    A name under strategies/ whose folder has `need`, or (for main.py) a folder path that has one. Otherwise: the nearest names,
    then on a terminal a prompt to type it again (an empty line or Ctrl-C stops); off a terminal, exit 2 with the message."""
    from quantlab.engine import registry
    while True:
        if (registry.STRATEGIES / value / need).is_file() or (need == "main.py" and (Path(value) / need).is_file()):
            return value
        names = sorted(p.parent.name for p in registry.STRATEGIES.glob(f"*/{need}"))
        near = difflib.get_close_matches(value, names, n=3)
        if (registry.STRATEGIES / value).is_dir():
            why = f"strategies/{value}/ has no {need}"
        else:
            why = f"no strategy {value!r}" + (f": did you mean {', '.join(near)}?" if near else "")
        print(f"✗ {why}", file=sys.stderr)
        print(f"  Strategies with a {need}: {', '.join(names) or '(none yet: uv run ql new <name>)'}", file=sys.stderr)
        if not sys.stdin.isatty():
            raise SystemExit(2)
        try:
            value = ask("Strategy name (empty to stop): ").strip()
        except (EOFError, KeyboardInterrupt):
            value = ""
        if not value:
            raise SystemExit(2)


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--param", action="append", default=[], metavar="k=v", help="algorithm parameter; may be given more than once")
    p.add_argument("--run-dir", type=Path, help="run directory; defaults to <data dir>/runs/<run_id>/")
    p.add_argument("--objects-dir", type=Path, help="shared object_store directory; defaults to <data dir>/objects/<strategy>/")
    p.add_argument("--data", type=Path, help="data directory; defaults to QUANTLAB_DATA")


def _params(items: list[str]) -> dict[str, str]:
    out = {}
    for it in items:
        if "=" not in it:
            raise SystemExit(f"--param must look like k=v: {it!r}")
        k, v = it.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _report(result, kind: str, link: str | None = None) -> int:
    """Status line, the statistics, on failure the error and the last lines of the log, and last where to find the run
    (quantlab/core/console.py: where things are always comes last, right above the prompt)."""
    ok = result.status == "completed"
    console.status(ok, f"{kind} {result.status}", result.run_id)
    console.fields(list(result.statistics.items()), right=True)
    if result.error:
        console.fields([("Error", result.error)])
        log = Path(result.run_dir) / "log.txt"
        if log.is_file():
            console.lines("Last lines of the log", log.read_text(encoding="utf-8").splitlines()[-15:])
    html = Path(result.run_dir) / "report.html"
    console.fields([("Folder", console.rel(result.run_dir, folder=True)),
                    ("Report", console.rel(html) if html.is_file() else None, "(open it in a browser: no server needed)"),
                    ("Dashboard", link, "(needs ./scripts/dev.sh running)")])
    return 0 if ok else 1


def _new(args, settings) -> int:
    """With a name: build it from the options. Without one, on a terminal: ask (_ask_spec). Either way every value goes through
    the checks in quantlab/engine/templates.py, and nothing is written until all of them pass."""
    from quantlab.engine import templates as tpl
    try:
        if args.name is not None:
            spec = _spec_from_options(args, tpl)
        elif sys.stdin.isatty():
            spec = _ask_spec(tpl)
            if spec is None:
                print("Not created: nothing was written.")
                return 1
        else:
            print("✗ ql new can't ask questions here (not a terminal): give the name, e.g. uv run ql new rsi_dip "
                  "--template ml --description \"...\"", file=sys.stderr)
            return 2
    except ValueError as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        print("\nStopped: nothing was written.")
        return 130
    d = tpl.create(spec)
    console.status(True, f"Created strategy {spec.name}", f"from {spec.template}")
    files = "  ".join(sorted(p.name for p in d.iterdir() if p.is_file()))
    console.fields([("Files", files), ("Author", spec.author)])
    what = "Train the model:" if spec.template == tpl.BUILTIN else "Study its features:"
    next_steps = [(what, f"uv run ql research {spec.name}      (runs research.ipynb)")] if (d / "research.ipynb").is_file() else []
    console.steps(next_steps + [("Backtest it:", f"uv run ql backtest {spec.name}"),
                                ("Make it yours in", console.rel(d / "main.py") + ("  and research.ipynb" if next_steps else ""))])
    console.fields([("Folder", console.rel(d, folder=True)),                      # where things are: last
                    ("Dashboard", f"{settings.dashboard_url}/strategy/{spec.name}", "(needs ./scripts/dev.sh running)")])
    return 0


def _git_author() -> tuple[str | None, str | None]:
    from quantlab.core.errors import QuantLabError
    from quantlab.engine import registry
    try:
        return registry.git_author()
    except QuantLabError:
        return None, None


def _spec_from_options(args, tpl):
    """ql new <name> [options]: the same checks as the questions; the first value that fails stops it (exit 2)."""
    name = tpl.check_name(args.name)
    found = {t.name: t for t in tpl.templates()}
    if args.template not in found:
        raise ValueError(f"no template {args.template!r}: one of {', '.join(found)}")
    template = found[args.template]
    git_name, git_email = _git_author()
    author = tpl.check_author(args.author if args.author is not None else git_name or "")
    email = tpl.check_email(args.email if args.email is not None else git_email or "")
    description = tpl.check_description(args.description)
    params = dict(template.parameters)
    for k, v in _params(args.param).items():
        params[k] = tpl.check_param(k, template.parameters.get(k, ""), v)
    return tpl.Spec(name, template.name, author, email, description, params, args.paper_trade)


def ask(question: str, check, default: str | None = None, read=None):
    """Ask until check() accepts the answer (it returns the clean value or raises ValueError with the reason, printed before
    asking again). Enter alone takes the default, shown in [brackets]. Ctrl-C or end of input stops (KeyboardInterrupt / EOFError)."""
    read = read or input                      # looked up now, so a test can replace input()
    while True:
        raw = read(f"{question}{f' [{default}]' if default else ''}: ")
        if not raw.strip() and default is not None:
            raw = default
        try:
            return check(raw)
        except ValueError as e:
            print(f"  ✗ {e}", file=sys.stderr)


def _ask_spec(tpl, read=None):
    """The questions of ql new, in order; each answer is checked before the next question. None when the summary is refused."""
    print("New strategy. Enter alone takes the [default]; Ctrl-C stops, and nothing is written.\n")
    name = ask("1/6 Name (lowercase letters, digits and underscores, e.g. rsi_dip)", tpl.check_name, read=read)
    git_name, git_email = _git_author()
    author = ask("2/6 Author", tpl.check_author, git_name, read=read)
    email = ask("    Email (optional)", tpl.check_email, git_email or "", read=read)
    choices = tpl.templates()
    print("3/6 Template:")
    width = max(len(t.name) for t in choices)
    for i, t in enumerate(choices, 1):
        print(f"    {i:>2}  {t.name:<{width}}  {_short(t.description)}")

    def pick(raw):
        raw = raw.strip()
        for i, t in enumerate(choices, 1):
            if raw in (str(i), t.name):
                return t
        raise ValueError(f"type a number from 1 to {len(choices)}, or a template's name")
    template = ask("    Template", pick, "1", read=read)
    description = ask("4/6 Description (optional: one sentence, how does it make money?)", tpl.check_description, "", read=read)
    params = {}
    if template.parameters:
        print("5/6 Parameters (main.py reads them with get_parameter; Enter keeps each default):")
        for k, v in template.parameters.items():
            params[k] = ask(f"    {k}", lambda raw, k=k, v=v: tpl.check_param(k, v, raw), v, read=read)
    else:
        print("5/6 Parameters: this template has none")
    paper = ask("6/6 Paper trade it every night on simulated money? (y/n)", _yes_no, "n", read=read)
    print()
    console.fields([("Name", name), ("Author", author + (f" <{email}>" if email else "")), ("Template", template.name),
                    ("Description", description or "(none)"), ("Parameters", "  ".join(f"{k}={v}" for k, v in params.items()) or "none"),
                    ("Paper trade", "yes" if paper else "no")])
    if not ask("Create it? (y/n)", _yes_no, "y", read=read):
        return None
    return tpl.Spec(name, template.name, author, email, description, params, paper)


def _yes_no(raw: str) -> bool:
    answer = raw.strip().lower()
    if answer in ("y", "yes"):
        return True
    if answer in ("n", "no"):
        return False
    raise ValueError("type y or n")


def _short(text: str, width: int = 90) -> str:
    return text if len(text) <= width else text[:width - 1] + "…"


def _backtest(args, settings) -> int:
    """Run and write the local run directory with report.html (quantlab/engine/backtest.py). Sharing (register in the database, upload
    the run directory, the dashboard link) is off for now: backtest.SHARE. With it on, --run-dir still keeps a run local."""
    from quantlab.engine import backtest
    from quantlab.engine.registry import git_author

    if args.start or args.end:
        console.status(False, "--start and --end are gone: the dates live in the strategy's code")
        console.fields([("Change", "set_start_date(...) / set_end_date(...) in initialize() of main.py"),
                        ("Then run", f"uv run ql backtest {args.project}")])
        return 2
    args.project = strategy_name(args.project)
    store = Store(args.data or settings.data_root)
    try:
        name, email = git_author()
        who = email or name                          # the site shows who ran it ("Started by me" matches the sign-in email)
    except Exception:  # noqa: BLE001 -- no git name: the run just has no author
        who = None
    bar = console.Progress("Backtest")              # on stderr, only on a terminal; cleared before any other line

    def report(message: str) -> None:
        bar.clear()
        print(message)

    try:
        share = backtest.SHARE and args.run_dir is None    # off for now: local only (backtest.SHARE)
        result, code = backtest.run_and_record(settings, args.project, store=store, start=None, end=None,
                                               params=_params(args.param), register=share, run_dir=args.run_dir,
                                               objects_dir=args.objects_dir, evaluate=args.evaluate, requested_by=who,
                                               report=report, on_day=bar)
    finally:
        bar.clear()
    registered = share and settings.database_url is not None     # the same test as run_and_record: only those reach the site
    link = f"{settings.dashboard_url}/strategy/{Path(args.project).name}/backtests/{result.run_id}" if registered else None
    return max(code, _report(result, "Backtest", link))


def _research(args, settings) -> int:
    from quantlab.engine import registry
    from quantlab.research.notebook import NotebookError, run
    if args.timeout <= 0:
        console.status(False, f"--timeout must be a positive number of seconds, not {args.timeout}")
        return 2
    name = strategy_name(args.name, need="research.ipynb")
    path = registry.STRATEGIES / name / "research.ipynb"
    bar = console.Progress("Research")

    def each(i, total, cell, printed):
        if printed is None:
            bar(i - 1, total, f"cell {i}")
        elif printed:
            bar.clear()
            print(printed.rstrip("\n"))

    print(f"Running {console.rel(path)} ...")
    try:
        ran = run(path, timeout=args.timeout, on_cell=each)
    except NotebookError as e:
        bar.clear()
        console.status(False, "Could not run the notebook", str(e))
        return 1
    finally:
        bar.clear()
    print()
    console.status(ran.ok, f"Research {'done' if ran.ok else 'stopped'}", f"{ran.cells} of {ran.total} code cells, {ran.seconds:.0f} s")
    if ran.error:
        console.fields([("Error", ran.error), ("Fix it in", console.rel(path))])
    console.fields([("Outputs saved in", console.rel(path))])
    if ran.ok:
        console.steps([("Backtest it:", f"uv run ql backtest {name}")])
    return 0 if ran.ok else 1


def _list_strategies(args, settings) -> int:
    """ql list: one row per strategy folder, with its last backtest on this laptop or in the database (quantlab/engine/registry.py)."""
    from quantlab.engine import registry
    from quantlab.engine.backtest import SHARE, recorded
    found = registry.all_strategies()
    if not found:
        console.status(True, "No strategies yet")
        console.steps([("Create one:", "uv run ql new <name>")])
        return 0
    rows, _ = recorded(settings, limit=500, local=not SHARE)
    last = {}
    for r in rows:                                       # newest first: keep the first finished one per strategy
        if r.get("status") == "completed":
            last.setdefault(r["name"], r)
    table = []
    for s in found:
        r = last.get(s["name"])
        stats = ((r or {}).get("summary") or {}).get("statistics") or (r or {}).get("statistics") or {}
        when = str((r or {}).get("started_at") or "")[:10] or "-"
        notebook = "yes" if (registry.STRATEGIES / s["name"] / "research.ipynb").is_file() else "-"
        about = (s["config_error"] and f"(config.json: {s['config_error']})") or s["description"] or "-"
        table.append([s["name"], notebook, when, stats.get("Annual Return", "-"), stats.get("Sharpe Ratio", "-"),
                      _paper_cell(settings, s["name"]), about])
    console.table([("NAME", "<"), ("NOTEBOOK", "<"), ("LAST BACKTEST", "<"), ("ANNUAL", ">"), ("SHARPE", ">"),
                   ("PAPER", "<"), ("DESCRIPTION", "<")], table)
    console.steps([("Research one:", "uv run ql research <name>"), ("Backtest one:", "uv run ql backtest <name>")])
    return 0


def _paper_cell(settings, name: str) -> str:
    """ql list's PAPER column: the paper account's return since it opened and its node's state, e.g. "+1.23% running"."""
    from quantlab.live import node, paper
    state = node.status(settings, name)
    if state == node.NEVER:
        return "-"
    acct = paper.running(paper.read_accounts(settings.data_root, name))
    index = paper.read_days(settings.data_root, name, acct["id"]) if acct else None
    total = ((index or {}).get("statistics") or {}).get("Total Return")
    return f"{total} {state}" if total else state


def _list(args, settings) -> int:
    from quantlab.engine.backtest import SHARE, recorded
    rows, where = recorded(settings, args.strategy, args.limit, local=not SHARE)
    if not rows:
        console.status(True, "No backtests yet", f"({where})")
        console.steps([("Run one:", "uv run ql backtest <name>")])
        return 0
    print(f"Backtests, newest first ({where})")
    for r in rows:
        stats = (r.get("summary") or {}).get("statistics") or r.get("statistics") or {}
        started = str(r.get("started_at") or "")[:16].replace("T", " ")
        print(f"  {r['run_id']}  {r['name']:<20} {r['status']:<9} {started:<16}  "
              f"annual {stats.get('Annual Return', '-'):>8}  sharpe {stats.get('Sharpe Ratio', '-'):>6}  {r.get('requested_by') or ''}")
    console.steps([("Details of one:", "uv run ql admin backtest show <run_id>")])
    return 0


def _show(args, settings) -> int:
    from quantlab.engine.backtest import one
    r = one(settings, args.run_id)
    if r is None:
        console.status(False, f"No backtest {args.run_id}", "(not in the database, nor in this laptop's runs directory)")
        return 1
    ok = r.get("status") == "completed"
    console.status(ok, f"Backtest {r.get('name')} {r.get('status')}", r["run_id"])
    window = f"{r['start']} .. {r['end']}" if r.get("start") else None
    params = r.get("params") or {}
    params = params.get("params", params) if isinstance(params.get("params"), dict) else params   # the database keeps them nested
    console.fields([("Started", str(r.get("started_at") or "")[:19].replace("T", " ")), ("By", r.get("requested_by")),
                    ("Window", window), ("Parameters", ", ".join(f"{k}={v}" for k, v in params.items())),
                    ("Code", r.get("code_version")), ("Data", r.get("data_version"))])
    console.fields(list((r.get("statistics") or {}).items()), right=True)
    if r.get("error"):
        console.fields([("Error", r["error"])])
    link = f"{settings.dashboard_url}/strategy/{r.get('name')}/backtests/{r['run_id']}" if r["in_database"] else None
    console.fields([("Folder", console.rel(r["run_dir"], folder=True) if r.get("run_dir") else None),
                    ("Dashboard", link, "(needs ./scripts/dev.sh running)")])
    return 0


def _live(args, settings) -> int:
    from quantlab.engine.api import run_algorithm

    day = args.date or cal.grading_day()
    if not cal.is_session(day):
        console.status(False, f"{day} is not a trading day")
        return 1
    store = Store(args.data or settings.data_root)
    result = run_algorithm(args.project, store=store, start=day, end=day, params=_params(args.param), live_mode=True,
                           run_dir=args.run_dir, objects_dir=args.objects_dir)
    return _report(result, "Live day")
