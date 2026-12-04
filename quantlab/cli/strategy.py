"""Command line around a strategy's folder (2026-12-03): ql new, ql list. Running one is in research.py, backtest.py and paper.py.

A strategy is a folder strategies/<name>/, and each command finds its file there by name, never by an option:

    main.py          ql backtest <name> runs its one QCAlgorithm subclass (quantlab/cli/backtest.py)
    research.ipynb   ql research <name> runs it from top to bottom and saves the outputs into it (quantlab/cli/research.py)
    config.json      who wrote it, parameters, outputs and paper trading (quantlab/engine/strategy_config.py)

    ql new                                               ask: name, author, template, description, parameters, paper trading;
                                                         each answer is checked before the next (quantlab/engine/templates.py)
    ql new <name> [--template ml] [--description ...]    the same without questions (--author, --email, --param k=v, --paper-trade)
    ql list                                              every strategy: description, research notebook, last backtest
"""
from __future__ import annotations

import argparse
import sys

from quantlab.cli import console
from quantlab.cli.common import parse_params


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
    for k, v in parse_params(args.param).items():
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


