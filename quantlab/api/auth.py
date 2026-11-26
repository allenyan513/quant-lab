"""鉴权：一把共享的令牌（QCLAB_API_TOKEN）。网站（/v1）、GitHub 定时（/tasks）用它。
后台（/api）除了它，还认登录的人（Neon Auth 的 JWT + 实验室成员表）：见 identity.py。没配令牌（本机）时不校验。

比较方式照旧（hmac.compare_digest 比整个 "Bearer <令牌>"）。

只读数据入口 /files（files.py）另有一把只读令牌 QCLAB_READ_TOKEN：发给队员，只能下载数据，不能调别的接口。
"""
import hmac

from fastapi import Header, HTTPException


def require_token(settings):
    """FastAPI 的依赖：请求头 Authorization 必须是 "Bearer <QCLAB_API_TOKEN>"，否则 401。"""
    return _require(settings.api_token)


def require_reader(settings):
    """只读数据入口的依赖：QCLAB_READ_TOKEN 或 QCLAB_API_TOKEN 都行。两样都没配（本机）时不校验。"""
    return _require(settings.read_token, settings.api_token)


def _require(*tokens: str | None):
    wants = [f"Bearer {t}".encode() for t in tokens if t]

    def token(authorization: str | None = Header(None)):
        if not wants:                           # 只有本地：没配令牌就不校验
            return
        got = (authorization or "").encode()
        if not any(hmac.compare_digest(got, want) for want in wants):
            raise HTTPException(401, "missing or wrong token")

    return token
