"""登录、cookie、写操作的防护（M6 文档 3.4 节）。

- POST /api/login {token}：和 QCLAB_API_TOKEN 相同就种 cookie（HttpOnly、SameSite=Strict、30 天；https 下 Secure）。
  cookie 的值是由令牌派生的 HMAC，令牌本身不落在浏览器里。派生的算法和旧控制台一样
  （quantlab/api/console/routes.py 的 cookie_value）。
- /api/* 接受这个 cookie，也接受 `Authorization: Bearer <令牌>`（命令行调试用）。
- 所有 POST 还要请求头 `X-QuantLab: 1`：浏览器的跨站表单发不出自定义头，加上 SameSite=Strict，足够防跨站请求。
- 本地没配令牌时不校验登录（和 /v1 一样）；X-QuantLab 头照样要。
"""
import hmac

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

COOKIE = "quantlab_session"
MAX_AGE = 30 * 86400
WRITE_HEADER = "x-quantlab"


def cookie_value(token: str) -> str:
    return hmac.new(token.encode(), b"qclab-console", "sha256").hexdigest()


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def signed_in(settings, request: Request) -> bool:
    if settings.api_token is None:
        return True
    if _same(request.cookies.get(COOKIE, ""), cookie_value(settings.api_token)):
        return True
    return _same(request.headers.get("authorization", ""), f"Bearer {settings.api_token}")


def require_session(settings):
    """FastAPI 的依赖：没登录 401；POST 没有 X-QuantLab: 1 是 403。"""

    def guard(request: Request):
        if not signed_in(settings, request):
            raise HTTPException(401, "没有登录")
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(WRITE_HEADER) != "1":
            raise HTTPException(403, "写操作要带请求头 X-QuantLab: 1")

    return guard


class Login(BaseModel):
    token: str


def _https(request: Request) -> bool:
    # Cloud Run 在前面终止 TLS，服务看到的是 http；看转发头
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def build(settings) -> APIRouter:
    router = APIRouter()

    @router.post("/login")
    def login(body: Login, request: Request, response: Response):
        if request.headers.get(WRITE_HEADER) != "1":
            raise HTTPException(403, "写操作要带请求头 X-QuantLab: 1")
        if settings.api_token is None:
            return {"ok": True, "auth": False}
        if not _same(body.token.strip(), settings.api_token):
            raise HTTPException(401, "令牌不对")
        response.set_cookie(COOKIE, cookie_value(settings.api_token), max_age=MAX_AGE, path="/", httponly=True,
                            secure=_https(request), samesite="strict")
        return {"ok": True, "auth": True}

    @router.post("/logout")
    def logout(response: Response):
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @router.get("/me")
    def me(request: Request):
        return {"signed_in": signed_in(settings, request), "auth": settings.api_token is not None}

    return router
