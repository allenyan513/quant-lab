"""登录、cookie、写操作的防护。

后台只有 Allen 一个人用（2026-11-22 定）：一个邮箱加一个密码，写在配置里
（QUANTLAB_ADMIN_EMAIL、QUANTLAB_ADMIN_PASSWORD；本机在 .env，云上在服务的环境变量）。没有注册、没有找回密码。

- POST /api/login {email, password}：对了就种 cookie（HttpOnly、SameSite=Strict、30 天；https 下 Secure）。
  cookie 的值是由密码和邮箱派生的 HMAC，密码本身不落在浏览器里；改了密码，旧的登录全部失效。
- 同一个来源连着输错 MAX_FAILURES 次：LOCK_SECONDS 之内这个来源不能再试（429）。计数在进程的内存里。
- /api/* 接受这个 cookie，也接受 `Authorization: Bearer <QCLAB_API_TOKEN>`（命令行调试用），但**令牌只能读**：
  它和网站、GitHub 共用，写操作（换主模型、改复核结论）只认页面登录。
- 配了 QUANTLAB_EDGE_SECRET：/api 和 /console 只认带 x-edge-secret 的请求（Cloudflare 的 Worker 转发时带上），
  Cloud Run 的 run.app 地址不再是第二个入口（mount 里的中间件）。
- 所有 POST 还要请求头 `X-QuantLab: 1`：浏览器的跨站表单发不出自定义头，加上 SameSite=Strict，足够防跨站请求。
- 密码和令牌都没配（本机）：不校验登录；X-QuantLab 头照样要。
  只配了令牌、没配密码（云上忘了配）：页面登录不了，接口只认令牌。不会因为漏配而变成谁都能看。
"""
import hmac
import time

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

COOKIE = "quantlab_session"
MAX_AGE = 30 * 86400
WRITE_HEADER = "x-quantlab"
MAX_FAILURES = 5
LOCK_SECONDS = 15 * 60


def cookie_value(email: str, password: str) -> str:
    return hmac.new(password.encode(), b"quantlab-console:" + email.strip().lower().encode(), "sha256").hexdigest()


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def has_password(settings) -> bool:
    return bool(settings.admin_email and settings.admin_password)


def auth_on(settings) -> bool:
    """要不要校验登录：配了密码或者令牌就要。"""
    return has_password(settings) or settings.api_token is not None


def _how(settings, request: Request) -> str | None:
    """怎么登录的："open"（本机没配，不校验）、"cookie"（页面登录）、"token"（接口令牌）；没登录是 None。"""
    if not auth_on(settings):
        return "open"
    if has_password(settings) and _same(request.cookies.get(COOKIE, ""),
                                        cookie_value(settings.admin_email, settings.admin_password)):
        return "cookie"
    if settings.api_token is not None and _same(request.headers.get("authorization", ""), f"Bearer {settings.api_token}"):
        return "token"
    return None


def signed_in(settings, request: Request) -> bool:
    return _how(settings, request) is not None


def require_session(settings):
    """FastAPI 的依赖：没登录 401；POST 没有 X-QuantLab: 1 是 403。"""

    def guard(request: Request):
        how = _how(settings, request)
        if how is None:
            raise HTTPException(401, "没有登录")
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            if request.headers.get(WRITE_HEADER) != "1":
                raise HTTPException(403, "写操作要带请求头 X-QuantLab: 1")
            if how == "token":     # 接口令牌和网站、GitHub 共用：拿到它的只能读，不能换主模型、改复核结论
                raise HTTPException(403, "接口令牌只能读。写操作要在页面上登录")

    return guard


class Login(BaseModel):
    email: str
    password: str


def _source(request: Request) -> str:
    """请求从哪来：Cloudflare 的 Worker 转发时带 x-forwarded-for（真实的来源在第一个）；直连就用连接的地址。"""
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() or (request.client.host if request.client else "?")


def _https(request: Request) -> bool:
    # Cloud Run 在前面终止 TLS，服务看到的是 http；看转发头
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def build(settings) -> APIRouter:
    router = APIRouter()
    failures: dict[str, list[float]] = {}          # 每个来源最近几次输错的时刻（这个进程里）

    @router.post("/login")
    def login(body: Login, request: Request, response: Response):
        if request.headers.get(WRITE_HEADER) != "1":
            raise HTTPException(403, "写操作要带请求头 X-QuantLab: 1")
        if not auth_on(settings):
            return {"ok": True, "auth": False}
        if not has_password(settings):
            raise HTTPException(401, "服务还没有配置登录的邮箱和密码（QUANTLAB_ADMIN_EMAIL、QUANTLAB_ADMIN_PASSWORD）")
        now = time.monotonic()
        who = _source(request)                     # 按来源计数：别人乱试不会把 Allen 锁在外面
        mine = failures[who] = [t for t in failures.get(who, []) if now - t < LOCK_SECONDS]
        if len(mine) >= MAX_FAILURES:
            wait = int((LOCK_SECONDS - (now - mine[0])) // 60) + 1
            raise HTTPException(429, f"输错太多次了，{wait} 分钟后再试")
        ok_email = _same(body.email.strip().lower(), settings.admin_email.strip().lower())
        ok_password = _same(body.password, settings.admin_password)        # 两个都比完再判断，不让耗时泄露哪个错了
        if not (ok_email and ok_password):
            mine.append(now)
            if len(failures) > 10_000:             # 来源太多（有人换着地址试）：清掉旧的，免得占内存
                failures.clear()
            raise HTTPException(401, "邮箱或密码不对")
        failures.pop(who, None)
        response.set_cookie(COOKIE, cookie_value(settings.admin_email, settings.admin_password), max_age=MAX_AGE,
                            path="/", httponly=True, secure=_https(request), samesite="strict")
        return {"ok": True, "auth": True}

    @router.post("/logout")
    def logout(response: Response):
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @router.get("/me")
    def me(request: Request):
        return {"signed_in": signed_in(settings, request), "auth": auth_on(settings)}

    return router
