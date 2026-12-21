"""ql autostart: the nodes come back by themselves after this laptop restarts (quantlab/live/autostart.py).

    ql autostart             is it on, and which nodes it would bring back
    ql autostart on          at login, and every 10 minutes after, start again every node that went away without being asked
    ql autostart off         stop doing that; running nodes go on

One switch for the laptop, for paper and live nodes alike. A node you stopped, or whose strategy failed, stays stopped. A live
node started with --send sends again after it comes back: it was told to when it was started.
"""
from quantlab.cli import console
from quantlab.live import autostart, node, paper, trade


def register(user, admin) -> None:
    p = user.add_parser("autostart", help="bring the paper and live nodes back by themselves after this laptop restarts",
                        description="Bring the nodes back by themselves: at login, and every 10 minutes after, every paper or live "
                                    "node that went away without being asked (the laptop restarted, it was killed) is started again "
                                    "as it was started. A node you stopped, or whose strategy failed, stays stopped.")
    p.add_argument("switch", nargs="?", choices=["on", "off"], metavar="on|off", help="with neither: is it on, and which nodes it covers")
    p.set_defaults(func=_autostart)


def _autostart(args, settings) -> int:
    if args.switch == "on":
        target = autostart.on(settings)           # AutostartError on another system: main prints it, and what to schedule
        console.status(True, "Autostart on", "at login, and every 10 minutes: a node that went away is started again")
        console.fields([("Agent", str(target)), ("Log", console.rel(autostart.log_path(settings)))])
        _covered(settings)
        console.lines("It needs", ["this user logged in (on a machine left alone: turn on automatic login)",
                                   "a laptop that is awake: a sleeping one runs nothing, and the nodes catch up when it wakes",
                                   "for a live node, IB Gateway running: until it is, the node waits and tries again"])
        return 0
    if args.switch == "off":
        was = autostart.off()
        console.status(True, "Autostart off" if was else "Autostart was not on", "running nodes go on; nothing restarts them")
        return 0
    state = autostart.status()
    if state == autostart.UNLOADED:
        console.status(False, "Autostart is set up but not loaded", str(autostart.path()))
        console.steps([("Switch it on again:", "uv run ql autostart on")])
        return 1
    console.status(True, f"Autostart is {state}", "" if state == autostart.ON else "nothing restarts a node that goes away")
    _covered(settings)
    if state == autostart.OFF:
        console.steps([("Turn it on:", "uv run ql autostart on")])
    return 0


def _covered(settings) -> None:
    """The nodes autostart brings back: the ones not stopped (running now, or gone without being asked)."""
    rows = []
    for kind in (paper.PREFIX, trade.KIND):
        for name in node.nodes(settings, kind):
            state = node.status(settings, name, kind=kind)
            if state in (node.RUNNING, node.CRASHED):
                rows.append((name, kind, state, "yes" if node.read_state(settings, name, kind).get("send") else "-"))
    if not rows:
        console.lines("Nodes it covers", ["none: no node is started (uv run ql paper start <name>)"])
        return
    print()
    console.table([("NAME", "<"), ("KIND", "<"), ("NODE", "<"), ("SENDS ORDERS", "<")], rows)
