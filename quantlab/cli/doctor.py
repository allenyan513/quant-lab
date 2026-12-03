"""ql doctor: is this laptop ready? One line per check (quantlab/core/doctor.py), and the command that fixes each problem.

    ql doctor        exit 0 when nothing fails (warnings are fine), 1 otherwise
"""
from quantlab.core import console


def register(user, admin) -> None:
    user.add_parser("doctor", help="is this laptop ready: settings, data, strategies, the notebook runner; and how to fix what isn't"
                    ).set_defaults(func=_doctor)


def _doctor(args, settings) -> int:
    from quantlab.core.doctor import FAIL, OK, WARN, checks
    found = checks(settings)
    mark = {OK: "✓", WARN: "!", FAIL: "✗"}
    width = max(len(c.name) for c in found)
    for c in found:
        print(f"{mark[c.level]} {c.name:<{width}}  {c.detail}")
        if c.fix:
            print(f"  {'':<{width}}  → {c.fix}")
    fails = [c for c in found if c.level == FAIL]
    warns = [c for c in found if c.level == WARN]
    print()
    if fails:
        console.status(False, f"{len(fails)} problem(s) to fix first", "(the → lines say how)")
        return 1
    console.status(True, "Ready" + (f", with {len(warns)} warning(s)" if warns else ""))
    console.steps([("Create a strategy:", "uv run ql new      (it asks each step)"), ("Or list them:", "uv run ql list")])
    return 0
