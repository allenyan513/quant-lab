"""ql web：本地起服务（相当于旧项目的 scripts/dev.sh）。

    ql web [--port 8000] [--reload] [--migrate]

连的是 QCLAB_DATABASE_URL（默认是 .env.dev 里线上库的队员账号 qclab_member）。本机的库启动时总是迁移。
**线上库**默认不迁移：本地起服务不该顺手改线上库的表结构（队员账号也改不了）；要迁移就加 --migrate（要最高权限的账号）。
用队员账号时页面能看，写操作（复核数据）会被库拒绝，页面上说清楚。
"""
import sys
from urllib.parse import urlsplit

LOCAL_HOSTS = ("", "localhost", "127.0.0.1", "::1")


def is_local(url: str) -> bool:
    """数据库地址指的是不是本机（含 Unix 套接字：host 是一个路径）。只看主机名，不打印地址。"""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if "host=/" in (parts.query or ""):
        return True
    return host in LOCAL_HOSTS


def member(url: str) -> bool:
    """连的是不是队员账号（qclab_member：能读，只能写研究和回测结果）。"""
    return urlsplit(url).username == "qclab_member"


def register(subparsers) -> None:
    w = subparsers.add_parser("web", help="Run the local server: /v1 and the console")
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
        # --reload 要用导入路径，那条路径上的 app 启动时总会迁移：只给本机的库（或明确 --migrate）用
        if not migrate:
            print("--reload migrates the database on start; with a non-local database also pass --migrate", file=sys.stderr)
            return 2
        uvicorn.run("quantlab.api.app:app", host=args.host, port=args.port, reload=True)
    else:
        uvicorn.run(create_app(settings, migrate=migrate), host=args.host, port=args.port)
    return 0
