"""ql web：本地起服务（相当于旧项目的 scripts/dev.sh）。契约 K15。

    ql web [--port 8000] [--reload] [--migrate]

连的是 QCLAB_DATABASE_URL（.env 里的那个）。**如果它不是本机的库，启动时打印一行醒目的提示**，而且默认不迁移：
本地起服务不该顺手改线上库的表结构。要迁移就加 --migrate（本机的库总是迁移）。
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


def register(subparsers) -> None:
    w = subparsers.add_parser("web", help="本地起服务：/v1 和控制台")
    w.add_argument("--port", type=int, default=8000)
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--reload", action="store_true")
    w.add_argument("--migrate", action="store_true", help="启动时迁移数据库（不是本机的库时默认不迁移）")
    w.set_defaults(func=_web)


def _web(args, settings) -> int:
    import uvicorn

    from .app import create_app
    url = settings.db_url()
    local = is_local(url)
    if not local:
        print("!" * 72 + "\n注意：QCLAB_DATABASE_URL 不是本机的数据库，可能是线上库。控制台是只读的，"
              "但请确认这是你想要的。\n" + ("启动时会迁移它（--migrate）。" if args.migrate else "启动时不迁移它。")
              + "\n" + "!" * 72, file=sys.stderr)
    migrate = local or args.migrate
    if args.reload:
        # --reload 要用导入路径，那条路径上的 app 启动时总会迁移：只给本机的库（或明确 --migrate）用
        if not migrate:
            print("--reload 会在启动时迁移数据库；不是本机的库时要同时给 --migrate", file=sys.stderr)
            return 2
        uvicorn.run("quantlab.api.app:app", host=args.host, port=args.port, reload=True)
    else:
        uvicorn.run(create_app(settings, migrate=migrate), host=args.host, port=args.port)
    return 0
