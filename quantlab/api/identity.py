"""谁在调后台的接口（Allen 2026-11-25）。账号和 sweetvaluelab.com 共用：Neon Auth（托管的 Better Auth，谷歌登录），
登录在浏览器和 Neon 之间完成，这里只核对它发的 JWT。实验室自己只管一张成员表 lab_members：能不能进、是什么角色。

两种凭证，都放在 `Authorization: Bearer …` 里：

    主令牌 QCLAB_API_TOKEN   机器（网站、定时任务）和应急时的 Allen。当作 admin
    Neon Auth 的 JWT         浏览器登录以后拿到的（15 分钟有效）。用 Neon Auth 的公钥（JWKS）核对签名和 iss，
                             取出用户 id（sub）和邮箱，再查 lab_members：是成员、没停用才放行

本机没配主令牌、也没配 Neon Auth（QCLAB_NEON_AUTH_URL）：不校验（本机开发），当作 admin。

    GET  /api/lab/me                    我是谁：{kind, member, role, email, name}。不是成员也能调（页面据此让填邀请码）
    POST /api/lab/join {invite_code}    JWT 有效、邀请码对：加进 lab_members。邮箱在 QCLAB_ADMIN_EMAILS 里就是 admin

后台的其他接口都要过 guard()；会改数据的接口再加 Depends(require_admin)。
"""
from __future__ import annotations

import hmac
import logging
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit

import jwt
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

log = logging.getLogger(__name__)

ALGORITHMS = ["EdDSA", "ES256", "RS256"]        # Neon Auth 现在用 EdDSA；另外两种是 Better Auth 可选的
SEEN_EVERY = "1 hour"                           # last_seen_at 最多一小时写一次：不让每个读请求都带一次写


@dataclass(frozen=True)
class Caller:
    kind: str                       # local（本机不校验）/ machine（主令牌）/ member（登录的人）
    role: str                       # admin / member
    user_id: str | None = None
    email: str | None = None
    name: str | None = None


LOCAL = Caller("local", "admin")
MACHINE = Caller("machine", "admin")


class NeonVerifier:
    """核对 Neon Auth 发的 JWT。base_url 是 Neon Auth 的地址（带路径 …/neondb/auth）。
    jwks：测试里直接给公钥集合（dict）；不给就从 <base_url>/.well-known/jwks.json 取，取到的公钥缓存一小时。"""

    def __init__(self, base_url: str, jwks: dict | None = None):
        base = base_url.rstrip("/")
        # iss 只是 origin（sweetvaluelab 拿真的令牌核对过：服务在一个路径下，iss 里没有这个路径）
        parts = urlsplit(base)
        self.issuer = f"{parts.scheme}://{parts.netloc}"
        self._set = jwt.PyJWKSet.from_dict(jwks) if jwks is not None else None
        # 地址是"拼上去"的，不能用 urljoin：开头的 / 会把 …/neondb/auth 这段路径丢掉，取到 404
        self._client = None if jwks is not None else jwt.PyJWKClient(f"{base}/.well-known/jwks.json", cache_keys=True,
                                                                      lifespan=3600, timeout=10)

    def _key(self, token: str):
        if self._client is not None:
            return self._client.get_signing_key_from_jwt(token).key
        kid = jwt.get_unverified_header(token).get("kid")
        for k in self._set.keys:
            if kid is None or k.key_id == kid:
                return k.key
        raise jwt.InvalidKeyError(f"no public key with kid={kid}")

    def claims(self, token: str) -> dict | None:
        """签名、iss、过期都对：返回 JWT 里的内容；不对返回 None。"""
        try:
            return jwt.decode(token, self._key(token), algorithms=ALGORITHMS, issuer=self.issuer,
                              options={"verify_aud": False, "require": ["exp"]})
        except jwt.PyJWKClientConnectionError as e:
            # 取不到公钥是我们这边的事：所有人都会被拒，要在日志里看得见
            log.warning("cannot fetch Neon Auth public keys: %s", e)
            return None
        except jwt.PyJWTError as e:          # 过期、被改过、别处发的：正常的请求，不吵
            log.debug("invalid JWT: %s", e)
            return None


def _bearer(authorization: str | None) -> str:
    text = authorization or ""
    return text[7:].strip() if text.startswith("Bearer ") else ""


def _is_jwt(token: str) -> bool:
    return token.count(".") == 2              # 先看样子：一串乱码不值得去核对签名


def _subject(claims: dict) -> str | None:
    """Neon Auth 的 JWT 里用户 id 是 sub；文档里的样例也有 id。两样都认，免得有一样就被当成没人。"""
    sub = claims.get("sub") or claims.get("id")
    return sub if isinstance(sub, str) and sub else None


class Identity:
    """按 settings 认人。verifier：测试里传自己的（不用连 Neon）。"""

    def __init__(self, settings, connect, verifier: NeonVerifier | None = None):
        self.settings, self.connect = settings, connect
        self.verifier = verifier or (NeonVerifier(settings.neon_auth_url) if settings.neon_auth_url else None)

    @property
    def open(self) -> bool:
        """本机开发：没配主令牌也没配 Neon Auth，不校验。"""
        return not self.settings.api_token and self.verifier is None

    def machine(self, token: str) -> bool:
        want = self.settings.api_token
        return bool(want) and hmac.compare_digest(token.encode(), want.encode())

    def person(self, token: str) -> dict | None:
        """JWT 对：{user_id, email, name}；不对 None。"""
        if self.verifier is None or not _is_jwt(token):
            return None
        claims = self.verifier.claims(token)
        user_id = _subject(claims) if claims else None
        if user_id is None:
            return None
        email = claims.get("email")
        name = claims.get("name")
        return {"user_id": user_id, "email": email if isinstance(email, str) else None,
                "name": name if isinstance(name, str) and name else None}

    def member(self, user_id: str) -> dict | None:
        with self.connect() as conn:
            return conn.execute("select user_id, email, name, role, disabled from lab_members where user_id = %s",
                                (user_id,)).fetchone()

    def seen(self, user_id: str) -> None:
        with self.connect() as conn:
            conn.execute(f"update lab_members set last_seen_at = now() where user_id = %s "
                         f"and (last_seen_at is null or last_seen_at < now() - interval '{SEEN_EVERY}')", (user_id,))

    def caller(self, authorization: str | None) -> Caller:
        """后台接口的门：主令牌、或者登录了而且是成员。否则 401 / 403。"""
        if self.open:
            return LOCAL
        token = _bearer(authorization)
        if self.machine(token):
            return MACHINE
        who = self.person(token)
        if who is None:
            raise HTTPException(401, "Not signed in, or the session expired")
        m = self.member(who["user_id"])
        if m is None:
            raise HTTPException(403, "Not a lab member yet: enter an invite code to join")
        if m["disabled"]:
            raise HTTPException(403, "This account is disabled in the lab")
        self.seen(who["user_id"])
        return Caller("member", m["role"], who["user_id"], m["email"] or who["email"], m["name"] or who["name"])

    def join(self, authorization: str | None, invite_code: str) -> dict:
        """加入实验室。已经是成员：照旧返回（邀请码换了也不影响老成员）。"""
        who = self.person(_bearer(authorization))
        if who is None:
            raise HTTPException(401, "Sign in with Google first")
        m = self.member(who["user_id"])
        if m is not None:
            if m["disabled"]:
                raise HTTPException(403, "This account is disabled in the lab")
            return dict(m)
        want = self.settings.invite_code
        if not want or not hmac.compare_digest(invite_code.strip().encode(), want.encode()):
            raise HTTPException(403, "Wrong invite code")
        email = (who["email"] or "").lower()
        role = "admin" if email and email in self.settings.admin_emails else "member"
        with self.connect() as conn:
            conn.execute("insert into lab_members (user_id, email, name, role, last_seen_at) values (%s, %s, %s, %s, now()) "
                         "on conflict (user_id) do nothing", (who["user_id"], who["email"], who["name"], role))
        log.info("new lab member: %s (%s)", who["email"] or who["user_id"], role)
        return dict(self.member(who["user_id"]))


def guard(identity: Identity):
    """FastAPI 的依赖：放在后台所有接口上。认出来的人放在 request.state.caller，require_admin 看它。"""

    def dependency(request: Request, authorization: str | None = Header(None)) -> Caller:
        c = identity.caller(authorization)
        request.state.caller = c
        return c

    return dependency


def require_admin(request: Request) -> None:
    """会改数据的接口再加这一道：只有 admin（本机、主令牌、成员表里是 admin 的人）。要排在 guard 后面。"""
    c = getattr(request.state, "caller", None)
    if c is None or c.role != "admin":
        raise HTTPException(403, "Admins only")


class JoinBody(BaseModel):
    invite_code: str


def router(identity: Identity) -> APIRouter:
    r = APIRouter(prefix="/api/lab")

    @r.get("/me")
    def me(authorization: str | None = Header(None)):
        """我是谁。没登录 401；登录了但不是成员：member=false（页面据此让填邀请码）。"""
        if identity.open:
            return {**asdict(LOCAL), "member": True, "disabled": False}
        token = _bearer(authorization)
        if identity.machine(token):
            return {**asdict(MACHINE), "member": True, "disabled": False}
        who = identity.person(token)
        if who is None:
            raise HTTPException(401, "Not signed in, or the session expired")
        m = identity.member(who["user_id"])
        ok = m is not None and not m["disabled"]
        # 三种情况的键都一样（tests/web/shapes/lab_me.json 只有一份样例）
        return {"kind": "member", "member": ok, "disabled": bool(m and m["disabled"]), "role": m["role"] if ok else None,
                "user_id": who["user_id"], "email": (m and m["email"]) or who["email"],
                "name": (m and m["name"]) or who["name"]}

    @r.post("/join")
    def join(body: JoinBody, authorization: str | None = Header(None)):
        m = identity.join(authorization, body.invite_code)
        return {"member": True, "role": m["role"], "email": m["email"], "name": m["name"]}

    return r


__all__ = ["Caller", "Identity", "NeonVerifier", "guard", "require_admin", "router"]
