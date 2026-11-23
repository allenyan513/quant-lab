"""鉴权：一把共享的令牌（QCLAB_API_TOKEN）。网站（/v1）、GitHub 定时（/tasks）、后台（/api）都用它，
后台的页面第一次打开时填一次，存在浏览器里。没配令牌（本机）时不校验。

比较方式照旧（hmac.compare_digest 比整个 "Bearer <令牌>"）。
"""
import hmac

from fastapi import Header, HTTPException


def require_token(settings):
    """FastAPI 的依赖：请求头 Authorization 必须是 "Bearer <QCLAB_API_TOKEN>"，否则 401。"""

    def token(authorization: str | None = Header(None)):
        if settings.api_token is None:          # 只有本地：没配令牌就不校验
            return
        want = f"Bearer {settings.api_token}"
        if authorization is None or not hmac.compare_digest(authorization.encode(), want.encode()):
            raise HTTPException(401, "missing or wrong token")

    return token
