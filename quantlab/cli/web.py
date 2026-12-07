"""ql admin web: start the service locally (./scripts/dev.sh runs it together with the site; nobody types it by hand).

    ql admin web [--port 8000] [--reload] [--migrate]

It connects to QUANTLAB_DATABASE_URL (by default the member account qclab_member of the online database, in .env). A local database is migrated before starting.
The **online database** is not: its migrations are run by hand with `ql admin db migrate` (needs ~/.config/quantlab/prod.env). --migrate migrates whatever database it is first.
With the member account the pages can be viewed, and write operations (data review) are refused by the database, which the page says clearly.
"""
import sys

from quantlab.core.db import is_local, member


def register(user, admin) -> None:
    w = admin.add_parser("web", help="Run the local server: /tasks, /files and the console")
    w.add_argument("--port", type=int, default=8000)
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--reload", action="store_true")
    w.add_argument("--migrate", action="store_true", help="Migrate the database on start (off by default unless the database is local)")
    w.set_defaults(func=_web)


def _web(args, settings) -> int:
    import uvicorn

    from quantlab.api.app import create_app
    url = settings.db_url()
    local = is_local(url)
    if member(url):
        print("Database: the online database as a member (qclab_member). All pages work; writes such as data reviews are refused", file=sys.stderr)
    elif not local:
        print("!" * 72 + "\nWarning: connected to the online database with full rights. Writes in the console (review verdicts) change production directly.\n"
              + ("It will be migrated first (--migrate)." if args.migrate else "It will not be migrated.") + "\n" + "!" * 72, file=sys.stderr)
    if local or args.migrate:
        from quantlab.core import db
        db.migrate(url)
    if args.reload:
        uvicorn.run("quantlab.api.app:app", host=args.host, port=args.port, reload=True)
    else:
        uvicorn.run(create_app(settings), host=args.host, port=args.port)
    return 0
