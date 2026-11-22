"""登录、cookie、写操作的防护（M6 文档 3.4 节）。

后台只有 Allen 一个人用（2026-11-22 定）：一个邮箱加一个密码，写在配置里
（QUANTLAB_ADMIN_EMAIL、QUANTLAB_ADMIN_PASSWORD；本机在 .env，云上在服务的环境变量）。没有注册、没有找回密码。

- POST /api/login {email, password}：对了就种 cookie（HttpOnly、SameSite=Strict、30 天；https 下 Secure）。
  cookie 的值是由密码和邮箱派生的 HMAC，密码本身不落在浏览器里；改了密码，旧的登录全部失效。
- 连着输错 MAX_FAILURES 次：LOCK_SECONDS 之内谁都不能再试（429）。计数在进程的内存里，够挡住乱试密码。
- /api/* 接受这个 cookie，也接受 `Authorization: Bearer <QCLAB_API_TOKEN>`（命令行调试用）。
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


def signed_in(settings, request: Request) -> bool:
    if not auth_on(settings):
        return True
    if has_password(settings) and _same(request.cookies.get(COOKIE, ""),
                                        cookie_value(settings.admin_email, settings.admin_password)):
        return True
    return settings.api_token is not None and _same(request.headers.get("authorization", ""),
                                                     f"Bearer {settings.api_token}")


def require_session(settings):
    """FastAPI 的依赖：没登录 401；POST 没有 X-QuantLab: 1 是 403。"""

    def guard(request: Request):
        if not signed_in(settings, request):
            raise HTTPException(401, "没有登录")
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(WRITE_HEADER) != "1":
            raise HTTPException(403, "写操作要带请求头 X-QuantLab: 1")

    return guard


class Login(BaseModel):
    email: str
    password: str


def _https(request: Request) -> bool:
    # Cloud Run 在前面终止 TLS，服务看到的是 http；看转发头
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def build(settings) -> APIRouter:
    router = APIRouter()
    failures: list[float] = []                     # 最近几次输错的时刻（这个进程里）

    @router.post("/login")
    def login(body: Login, request: Request, response: Response):
        if request.headers.get(WRITE_HEADER) != "1":
            raise HTTPException(403, "写操作要带请求头 X-QuantLab: 1")
        if not auth_on(settings):
            return {"ok": True, "auth": False}
        if not has_password(settings):
            raise HTTPException(401, "服务还没有配置登录的邮箱和密码（QUANTLAB_ADMIN_EMAIL、QUANTLAB_ADMIN_PASSWORD）")
        now = time.monotonic()
        failures[:] = [t for t in failures if now - t < LOCK_SECONDS]
        if len(failures) >= MAX_FAILURES:
            wait = int((LOCK_SECONDS - (now - failures[0])) // 60) + 1
            raise HTTPException(429, f"输错太多次了，{wait} 分钟后再试")
        ok_email = _same(body.email.strip().lower(), settings.admin_email.strip().lower())
        ok_password = _same(body.password, settings.admin_password)        # 两个都比完再判断，不让耗时泄露哪个错了
        if not (ok_email and ok_password):
            failures.append(now)
            raise HTTPException(401, "邮箱或密码不对")
        failures.clear()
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
