"""Authentication: one shared token (QCLAB_API_TOKEN). The website (/v1) and the GitHub schedule (/tasks) use it.
The console (/api) accepts it plus signed-in people (Neon Auth JWT + the lab member table): see identity.py. With no token configured (local) there is no check.

The comparison is unchanged (hmac.compare_digest on the whole "Bearer <token>").

The read-only data entry point /files (files.py) has its own read-only token QCLAB_READ_TOKEN: given to teammates, it can only download data and cannot call other endpoints.
"""
import hmac

from fastapi import Header, HTTPException


def require_token(settings):
    """FastAPI dependency: the request header Authorization must be "Bearer <QCLAB_API_TOKEN>", otherwise 401."""
    return _require(settings.api_token)


def require_reader(settings):
    """Dependency of the read-only data entry point: either QCLAB_READ_TOKEN or QCLAB_API_TOKEN works. With neither configured (local) there is no check."""
    return _require(settings.read_token, settings.api_token)


def _require(*tokens: str | None):
    wants = [f"Bearer {t}".encode() for t in tokens if t]

    def token(authorization: str | None = Header(None)):
        if not wants:                           # local only: with no token configured there is no check
            return
        got = (authorization or "").encode()
        if not any(hmac.compare_digest(got, want) for want in wants):
            raise HTTPException(401, "missing or wrong token")

    return token
