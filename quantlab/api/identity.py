"""Who is calling the console API (Allen 2026-11-25). Accounts are shared with sweetvaluelab.com: Neon Auth (managed Better Auth, Google sign-in),
sign-in happens between the browser and Neon; here we only verify the JWT it issues. The lab itself keeps one member table, lab_members: who may enter and what role they have.

Two kinds of credentials, both sent in `Authorization: Bearer ...`:

    master token QCLAB_API_TOKEN   machines (the website, scheduled jobs) and Allen in an emergency. Treated as admin
    Neon Auth JWT                  obtained after browser sign-in (valid 15 minutes). Verify the signature and iss with Neon Auth's public keys (JWKS),
                                   take the user id (sub) and email, then look up lab_members: let through only if a member and not disabled

No master token and no Neon Auth (QCLAB_NEON_AUTH_URL) configured locally: no check (local development), treated as admin.

    GET  /api/lab/me                    who am I: {kind, member, role, email, name}. Callable by non-members too (the page uses it to ask for the invite code)
    POST /api/lab/join {invite_code}    JWT valid and invite code right: add to lab_members. An email in QCLAB_ADMIN_EMAILS becomes admin

Every other console endpoint goes through guard(); endpoints that change data add Depends(require_admin).
"""
from __future__ import annotations

import hmac
import logging
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

log = logging.getLogger(__name__)

ALGORITHMS = ["EdDSA", "ES256", "RS256"]        # Neon Auth uses EdDSA now; the other two are options in Better Auth
SEEN_EVERY = "1 hour"                           # last_seen_at is written at most once an hour: so not every read request carries a write


@dataclass(frozen=True)
class Caller:
    kind: str                       # local (no check locally) / machine (master token) / member (a signed-in person)
    role: str                       # admin / member
    user_id: str | None = None
    email: str | None = None
    name: str | None = None


LOCAL = Caller("local", "admin")
MACHINE = Caller("machine", "admin")


class NeonVerifier:
    """Verify a JWT issued by Neon Auth. base_url is the Neon Auth address (with the path .../neondb/auth).
    jwks: in tests pass the public key set (dict) directly; if not given, fetch it from <base_url>/.well-known/jwks.json and cache the keys for an hour."""

    def __init__(self, base_url: str, jwks: dict | None = None):
        base = base_url.rstrip("/")
        # iss is only the origin (sweetvaluelab checked this against a real token: the service sits under a path, and iss does not include that path)
        parts = urlsplit(base)
        self.issuer = f"{parts.scheme}://{parts.netloc}"
        # jwt (and cryptography under it) is imported on the first JWT, not at startup: requests with the master token never need it (issue #268)
        self._jwks, self._url, self._set, self._client = jwks, f"{base}/.well-known/jwks.json", None, None

    def _ready(self):
        import jwt
        if self._set is None and self._client is None:
            if self._jwks is not None:
                self._set = jwt.PyJWKSet.from_dict(self._jwks)
            else:
                # the address is "joined on", urljoin must not be used: the leading / would drop the .../neondb/auth part of the path and give a 404
                self._client = jwt.PyJWKClient(self._url, cache_keys=True, lifespan=3600, timeout=10)
        return jwt

    def _key(self, token: str):
        jwt = self._ready()
        if self._client is not None:
            return self._client.get_signing_key_from_jwt(token).key
        kid = jwt.get_unverified_header(token).get("kid")
        for k in self._set.keys:
            if kid is None or k.key_id == kid:
                return k.key
        raise jwt.InvalidKeyError(f"no public key with kid={kid}")

    def claims(self, token: str) -> dict | None:
        """Signature, iss and expiry are all right: return the JWT's content; otherwise None."""
        jwt = self._ready()
        try:
            return jwt.decode(token, self._key(token), algorithms=ALGORITHMS, issuer=self.issuer,
                              options={"verify_aud": False, "require": ["exp"]})
        except jwt.PyJWKClientConnectionError as e:
            # failing to get the keys is our problem: everyone would be rejected, so it must be visible in the log
            log.warning("cannot fetch Neon Auth public keys: %s", e)
            return None
        except jwt.PyJWTError as e:          # expired, tampered with, issued elsewhere: normal requests, no noise
            log.debug("invalid JWT: %s", e)
            return None


def _bearer(authorization: str | None) -> str:
    text = authorization or ""
    return text[7:].strip() if text.startswith("Bearer ") else ""


def _is_jwt(token: str) -> bool:
    return token.count(".") == 2              # check the shape first: a string of garbage is not worth verifying the signature


def _subject(claims: dict) -> str | None:
    """In a Neon Auth JWT the user id is sub; the sample in the docs also has id. Accept both so that having only one does not make the user look absent."""
    sub = claims.get("sub") or claims.get("id")
    return sub if isinstance(sub, str) and sub else None


class Identity:
    """Identify the caller from settings. verifier: tests pass their own (no connection to Neon)."""

    def __init__(self, settings, connect, verifier: NeonVerifier | None = None):
        self.settings, self.connect = settings, connect
        self.verifier = verifier or (NeonVerifier(settings.neon_auth_url) if settings.neon_auth_url else None)

    @property
    def open(self) -> bool:
        """Local development: no master token and no Neon Auth configured, no check."""
        return not self.settings.api_token and self.verifier is None

    def machine(self, token: str) -> bool:
        want = self.settings.api_token
        return bool(want) and hmac.compare_digest(token.encode(), want.encode())

    def person(self, token: str) -> dict | None:
        """JWT right: {user_id, email, name}; otherwise None."""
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
        """The gate of the console API: the master token, or signed in and a member. Otherwise 401 / 403."""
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
        """Join the lab. Already a member: return as before (changing the invite code does not affect existing members)."""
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
    """FastAPI dependency: put on every console endpoint. The identified caller is stored in request.state.caller, which require_admin looks at."""

    def dependency(request: Request, authorization: str | None = Header(None)) -> Caller:
        c = identity.caller(authorization)
        request.state.caller = c
        return c

    return dependency


def require_admin(request: Request) -> None:
    """Endpoints that change data add this check: only admin (local, the master token, or someone who is admin in the member table). Must come after guard."""
    c = getattr(request.state, "caller", None)
    if c is None or c.role != "admin":
        raise HTTPException(403, "Admins only")


class JoinBody(BaseModel):
    invite_code: str


def router(identity: Identity) -> APIRouter:
    r = APIRouter(prefix="/api/lab")

    @r.get("/me")
    def me(authorization: str | None = Header(None)):
        """Who am I. Not signed in 401; signed in but not a member: member=false (the page uses it to ask for the invite code)."""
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
        # the keys are the same in all three cases (tests/web/shapes/lab_me.json has only one sample)
        return {"kind": "member", "member": ok, "disabled": bool(m and m["disabled"]), "role": m["role"] if ok else None,
                "user_id": who["user_id"], "email": (m and m["email"]) or who["email"],
                "name": (m and m["name"]) or who["name"]}

    @r.post("/join")
    def join(body: JoinBody, authorization: str | None = Header(None)):
        m = identity.join(authorization, body.invite_code)
        return {"member": True, "role": m["role"], "email": m["email"], "name": m["name"]}

    return r


__all__ = ["Caller", "Identity", "NeonVerifier", "guard", "require_admin", "router"]
