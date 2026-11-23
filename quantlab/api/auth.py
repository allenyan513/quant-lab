"""鉴权：接口用一个共享的令牌（QCLAB_API_TOKEN），网站、命令行、Web 界面共用。

从 legends/qc-lab/qclab/api.py 里单拿出来，比较方式不变（hmac.compare_digest 比整个 "Bearer <令牌>"）。
内部接口（quantlab/api/internal/）复用 require_token。没配令牌（本地）时不校验。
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
