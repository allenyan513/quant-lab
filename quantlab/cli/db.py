"""ql admin db: database migrations (all admin commands: quantlab/cli/__init__.py).

    ql admin db status          which migrations in sql/ the database (QUANTLAB_DATABASE_URL) has not run
    ql admin db migrate         run them. The online database is migrated only this way, by Allen with ~/.config/quantlab/prod.env, before
                                the release that needs it (QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin db migrate); the service never migrates
"""
import sys
from urllib.parse import urlsplit


def register(user, admin) -> None:
    dbp = admin.add_parser("db", help="Database migrations").add_subparsers(dest="db_command", required=True)
    dbp.add_parser("status", help="Migrations not run yet").set_defaults(func=_db_status)
    dbp.add_parser("migrate", help="Run the migrations not run yet").set_defaults(func=_db_migrate)


def _where(url: str) -> str:
    """user@host/database, never the password."""
    u = urlsplit(url)
    return f"{u.username or ''}@{u.hostname or 'local'}{u.path}"


def _db_status(args, settings) -> int:
    from quantlab.core import db  # lazy: loads psycopg
    url = settings.db_url()
    with db.connect(url) as conn:
        missing = db.pending(conn)
    print(f"{_where(url)}: " + (f"not run yet: {missing}" if missing else "all migrations have run"))
    return 0


def _db_migrate(args, settings) -> int:
    import psycopg  # lazy: loads psycopg

    from quantlab.core import db  # lazy: loads psycopg
    url = settings.db_url()
    try:
        applied = db.migrate(url)
    except psycopg.errors.InsufficientPrivilege as e:
        print(f"{_where(url)}: this account can't migrate ({e.diag.message_primary}). The online database needs the owner account: "
              "QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin db migrate", file=sys.stderr)
        return 1
    print(f"{_where(url)}: " + (f"ran {applied}" if applied else "nothing to run"))
    return 0


