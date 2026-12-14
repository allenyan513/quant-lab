"""Command line around a strategy's folder (2026-12-03): ql new, ql list. Running one is in research.py, backtest.py and paper.py.

A strategy is a folder strategies/<name>/, and each command finds its file there by name, never by an option:

    main.py          ql backtest <name> runs its one QCAlgorithm subclass (quantlab/cli/backtest.py)
    research.ipynb   ql research <name> runs it from top to bottom and saves the outputs into it (quantlab/cli/research.py)
    config.json      who wrote it, parameters, outputs (quantlab/engine/strategy_config.py)

    ql new                                               ask: name, author, description; each answer is checked before
                                                         the next (quantlab/engine/templates.py)
    ql new <name> [--description ...]                    the same without questions (--author, --email, --param k=v,
                                                         --template to start from something else than 70/30 SPY and IEF)
    ql list                                              every strategy: description, research notebook, last backtest
"""
from __future__ import annotations

import argparse
import json
import sys

from quantlab.cli import console
from quantlab.cli.common import parse_params
from quantlab.core.errors import QuantLabError
from quantlab.engine import registry
from quantlab.engine import templates as tpl
from quantlab.engine.backtest import recorded
from quantlab.live import node, paper


def register(user, admin) -> None:
    n = user.add_parser("new", help="create a strategy that runs as it is (70%% SPY, 30%% IEF): with no name it asks each "
                                    "step (name, author, description) and checks every answer",
                        epilog="examples:\n  uv run ql new                      # asks, one question at a time\n"
                               "  uv run ql new rsi_dip --description \"Large caps that dipped hardest this week\"\n"
                               "  uv run ql new my_short --template short_7d --param top=20",
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    n.add_argument("name", nargs="?", metavar="<name>", help="lowercase letters, digits and underscores, starting with a letter, "
                                                             "e.g. news_sentiment; leave it out to be asked")
    n.add_argument("--template", default=tpl.DEFAULT, help=f"what to start from: {tpl.DEFAULT} (the default), any other strategy's "
                                                           "name, or ml (a model trained in research.ipynb)")
    n.add_argument("--description", default="", help="one sentence: how does this strategy make money?")
    n.add_argument("--author", help="defaults to git's user.name")
    n.add_argument("--email", help="defaults to git's user.email")
    n.add_argument("--param", action="append", default=[], metavar="k=v", help="a parameter's default in config.json; "
                                                                                "may be given more than once")
    n.set_defaults(func=_new)

    user.add_parser("list", help="every strategy: what it does, its research notebook, its last backtest").set_defaults(func=_list_strategies)


def _new(args, settings) -> int:
    """With a name: build it from the options. Without one, on a terminal: ask (_ask_spec). Either way every value goes through
    the checks in quantlab/engine/templates.py, and nothing is written until all of them pass."""
    try:
        template, params = _template(args)
        if args.name is not None:
            spec = _spec_from_options(args, template, params)
        elif sys.stdin.isatty():
            spec = _ask_spec(template, params)
            if spec is None:
                print("Not created: nothing was written.")
                return 1
        else:
            print("✗ ql new can't ask questions here (not a terminal): give the name, e.g. uv run ql new rsi_dip "
                  "--description \"...\"", file=sys.stderr)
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
    next_steps = [(what, f"uv run ql research {spec.name}      (runs research.ipynb)")] if _has_cells(d / "research.ipynb") else []
    console.steps(next_steps + [("Backtest it:", f"uv run ql backtest {spec.name}"),
                                ("Make it yours in", console.rel(d / "main.py") + ("  and research.ipynb" if next_steps else ""))])
    console.fields([("Folder", console.rel(d, folder=True))])                     # where things are: last
    return 0


def _has_cells(notebook) -> bool:
    """Whether a research.ipynb has anything to run: the default template's is empty."""
    return bool(json.loads(notebook.read_text(encoding="utf-8")).get("cells"))


def _git_author() -> tuple[str | None, str | None]:
    try:
        return registry.git_author()
    except QuantLabError:
        return None, None


def _template(args) -> tuple[tpl.Template, dict]:
    """What the new strategy starts from, and its parameters with --param on top. Never asked (Allen 2026-12-11)."""
    template = tpl.template(args.template)
    params = dict(template.parameters)
    for k, v in parse_params(args.param).items():
        params[k] = tpl.check_param(k, template.parameters.get(k, ""), v)
    return template, params


def _spec_from_options(args, template, params):
    """ql new <name> [options]: the same checks as the questions; the first value that fails stops it (exit 2)."""
    name = tpl.check_name(args.name)
    git_name, git_email = _git_author()
    author = tpl.check_author(args.author if args.author is not None else git_name or "")
    email = tpl.check_email(args.email if args.email is not None else git_email or "")
    description = tpl.check_description(args.description)
    return tpl.Spec(name, template.name, author, email, description, params)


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


def _ask_spec(template, params, read=None):
    """The questions of ql new, in order; each answer is checked before the next question. None when the summary is refused."""
    print("New strategy. Enter alone takes the [default]; Ctrl-C stops, and nothing is written.\n")
    name = ask("1/3 Name (lowercase letters, digits and underscores, e.g. rsi_dip)", tpl.check_name, read=read)
    git_name, git_email = _git_author()
    author = ask("2/3 Author", tpl.check_author, git_name, read=read)
    email = ask("    Email (optional)", tpl.check_email, git_email or "", read=read)
    description = ask("3/3 Description (optional: one sentence, how does it make money?)", tpl.check_description, "", read=read)
    print()
    console.fields([("Name", name), ("Author", author + (f" <{email}>" if email else "")), ("Template", template.name),
                    ("Description", description or "(none)"), ("Parameters", "  ".join(f"{k}={v}" for k, v in params.items()) or "none")])
    if not ask("Create it? (y/n)", _yes_no, "y", read=read):
        return None
    return tpl.Spec(name, template.name, author, email, description, params)


def _yes_no(raw: str) -> bool:
    answer = raw.strip().lower()
    if answer in ("y", "yes"):
        return True
    if answer in ("n", "no"):
        return False
    raise ValueError("type y or n")


def _list_strategies(args, settings) -> int:
    """ql list: one row per strategy folder, with its last backtest on this laptop (quantlab/engine/registry.py)."""
    found = registry.all_strategies()
    if not found:
        console.status(True, "No strategies yet")
        console.steps([("Create one:", "uv run ql new <name>")])
        return 0
    rows = recorded(settings, limit=500)
    last = {}
    for r in rows:                                       # newest first: keep the first finished one per strategy
        if r.get("status") == "completed":
            last.setdefault(r["name"], r)
    table = []
    for s in found:
        r = last.get(s["name"])
        stats = (r or {}).get("statistics") or {}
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
    state = node.status(settings, name)
    if state == node.NEVER:
        return "-"
    acct = paper.running(paper.read_accounts(settings.data_root, name))
    index = paper.read_days(settings.data_root, name, acct["id"]) if acct else None
    total = ((index or {}).get("statistics") or {}).get("Total Return")
    return f"{total} {state}" if total else state


