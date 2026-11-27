"""ql web: start the service locally (equivalent to scripts/dev.sh of the old project).

    ql web [--port 8000] [--reload] [--migrate]

It connects to QCLAB_DATABASE_URL (by default the member account qclab_member of the online database in .env.dev). A local database is always migrated at startup.
The **online database** is not migrated by default: starting a service locally should not change the online table structure (the member account cannot anyway); to migrate add --migrate (needs the highest-privilege account).
With the member account the pages can be viewed, and write operations (data review) are refused by the database, which the page says clearly.
"""
import sys
from urllib.parse import urlsplit

LOCAL_HOSTS = ("", "localhost", "127.0.0.1", "::1")


def is_local(url: str) -> bool:
    """Whether the database address points to this machine (including Unix sockets: host is a path). Only the host name is looked at, the address is not printed."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if "host=/" in (parts.query or ""):
        return True
    return host in LOCAL_HOSTS


def member(url: str) -> bool:
    """Whether it is connected as the member account (qclab_member: can read, can only write research and backtest results)."""
    return urlsplit(url).username == "qclab_member"


def register(subparsers) -> None:
    w = subparsers.add_parser("web", help="Run the local server: /tasks, /files and the console")
    w.add_argument("--port", type=int, default=8000)
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--reload", action="store_true")
    w.add_argument("--migrate", action="store_true", help="Migrate the database on start (off by default unless the database is local)")
    w.set_defaults(func=_web)


def _web(args, settings) -> int:
    import uvicorn

    from .app import create_app
    url = settings.db_url()
    local = is_local(url)
    if member(url):
        print("Database: the online database as a member (qclab_member). All pages work; writes such as data reviews are refused", file=sys.stderr)
    elif not local:
        print("!" * 72 + "\nWarning: connected to the online database with full rights. Writes in the console (review verdicts) change production directly.\n"
              + ("It will be migrated on start (--migrate)." if args.migrate else "It will not be migrated on start.") + "\n" + "!" * 72, file=sys.stderr)
    migrate = local or args.migrate
    if args.reload:
        # --reload needs an import path, and the app on that path always migrates at startup: only for a local database (or an explicit --migrate)
        if not migrate:
            print("--reload migrates the database on start; with a non-local database also pass --migrate", file=sys.stderr)
            return 2
        uvicorn.run("quantlab.api.app:app", host=args.host, port=args.port, reload=True)
    else:
        uvicorn.run(create_app(settings, migrate=migrate), host=args.host, port=args.port)
    return 0
