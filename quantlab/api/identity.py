"""Who is calling the console API, and what they may do (Allen 2026-11-28: quant-lab has its own accounts, no invite code).

Accounts live in quant-lab's own Neon Auth (managed Better Auth on the Neon project that holds the qclab database, not sweetvaluelab's):
Google sign-in, or email and password with email verification and password reset (its emails go out through Resend, set up in Neon Auth).
Sign-in happens between the browser and Neon; here we only verify the JWT it issues. The lab keeps one member table, lab_members: role and disabled.

Two kinds of credentials, both sent in `Authorization: Bearer ...`:

    master token QCLAB_API_TOKEN   machines (the website, scheduled jobs) and Allen in an emergency. Treated as admin
    Neon Auth JWT                  obtained after browser sign-in (valid 15 minutes). Verify the signature and iss with Neon Auth's public keys (JWKS),
                                   take the user id (sub) and email, then look up lab_members

Anyone with an account and a verified email may enter: the first signed-in request adds them to lab_members with DEFAULT_ROLE
(an email in QCLAB_ADMIN_EMAILS becomes admin). An admin can change roles or disable accounts on the Users page.

Roles are a table of permissions (ROLES below). Endpoints ask for a permission, never a role name, so a new role is one line here plus the
lab_members.role check in a new migration:

    member   read     every page of the dashboard
    admin    + write  endpoints that change data (verdicts, issues)
             + users  the Users page: change roles, disable accounts

No master token and no Neon Auth (QCLAB_NEON_AUTH_URL) configured locally: no check (local development), treated as admin.

    GET   /api/lab/me                 who am I: {kind, member, role, permissions, email_verified, ...}. Also adds a new account to the lab
    GET   /api/lab/users              everyone in lab_members (users permission)
    PATCH /api/lab/users/{user_id}    {role?, disabled?} (users permission; not on your own account)

Every other console endpoint goes through guard(); endpoints that change data add Depends(require_admin).
"""
from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel

log = logging.getLogger(__name__)

ALGORITHMS = ["EdDSA", "ES256", "RS256"]        # Neon Auth uses EdDSA now; the other two are options in Better Auth
SEEN_EVERY = "1 hour"                           # last_seen_at is written at most once an hour: so not every read request carries a write

# role -> what it may do. The only place role names mean anything; endpoints ask for a permission (require("write")).
# Adding a role: a line here, and a migration that widens the check on lab_members.role.
ROLES: dict[str, frozenset[str]] = {
    "member": frozenset({"read"}),
    "admin": frozenset({"read", "write", "users"}),
}
DEFAULT_ROLE = "member"                         # what a new account gets on its first sign-in


@dataclass(frozen=True)
class Caller:
    kind: str                       # local (no check locally) / machine (master token) / member (a signed-in person)
    role: str                       # a key of ROLES
    user_id: str | None = None
    email: str | None = None
    name: str | None = None

    def can(self, permission: str) -> bool:
        return permission in ROLES.get(self.role, frozenset())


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
        """JWT right: {user_id, email, name, verified}; otherwise None."""
        if self.verifier is None or not _is_jwt(token):
            return None
        claims = self.verifier.claims(token)
        user_id = _subject(claims) if claims else None
        if user_id is None:
            return None
        email = claims.get("email")
        name = claims.get("name")
        # Better Auth puts the user's emailVerified in the JWT. Google accounts are verified; an email-and-password account is verified
        # once its link is clicked. Only an explicit false keeps someone out (a token without the claim is not taken as unverified)
        return {"user_id": user_id, "email": email if isinstance(email, str) else None,
                "name": name if isinstance(name, str) and name else None,
                "verified": claims.get("emailVerified") is not False}

    def member(self, user_id: str) -> dict | None:
        with self.connect() as conn:
            return conn.execute("select user_id, email, name, role, disabled from lab_members where user_id = %s",
                                (user_id,)).fetchone()

    def enter(self, who: dict) -> dict | None:
        """The member row of a signed-in person, adding them on their first visit. None: their email is not verified yet (nothing is written).
        Someone already in the table under the same email (an account from before quant-lab had its own Neon Auth, which had other ids)
        keeps that row, its role and its disabled flag: the row moves to the new id."""
        m = self.member(who["user_id"])
        if m is not None:
            return m
        if not who["verified"]:
            return None
        email = (who["email"] or "").lower()
        role = "admin" if email and email in self.settings.admin_emails else DEFAULT_ROLE
        with self.connect() as conn:
            moved = conn.execute("update lab_members set user_id = %s where user_id = ("
                                 "  select user_id from lab_members where %s <> '' and lower(email) = %s order by joined_at desc limit 1)"
                                 " returning user_id", (who["user_id"], email, email)).fetchone()
            if moved is None:
                conn.execute("insert into lab_members (user_id, email, name, role, last_seen_at) values (%s, %s, %s, %s, now()) "
                             "on conflict (user_id) do nothing", (who["user_id"], who["email"], who["name"], role))
        log.info("lab member %s: %s", "moved to a new account id" if moved else f"joined as {role}", who["email"] or who["user_id"])
        return self.member(who["user_id"])

    def seen(self, user_id: str) -> None:
        with self.connect() as conn:
            conn.execute(f"update lab_members set last_seen_at = now() where user_id = %s "
                         f"and (last_seen_at is null or last_seen_at < now() - interval '{SEEN_EVERY}')", (user_id,))

    def caller(self, authorization: str | None) -> Caller:
        """The gate of the console API: the master token, or signed in with a verified email and not disabled. Otherwise 401 / 403."""
        if self.open:
            return LOCAL
        token = _bearer(authorization)
        if self.machine(token):
            return MACHINE
        who = self.person(token)
        if who is None:
            raise HTTPException(401, "Not signed in, or the session expired")
        m = self.enter(who)
        if m is None:
            raise HTTPException(403, "Verify your email first: open the link we sent you")
        if m["disabled"]:
            raise HTTPException(403, "This account is disabled in the lab")
        self.seen(who["user_id"])
        return Caller("member", m["role"], who["user_id"], m["email"] or who["email"], m["name"] or who["name"])

    def users(self) -> list[dict]:
        with self.connect() as conn:
            return conn.execute("select user_id, email, name, role, disabled, joined_at, last_seen_at from lab_members "
                                "order by disabled, last_seen_at desc nulls last, joined_at desc").fetchall()

    def change(self, by: Caller, user_id: str, role: str | None, disabled: bool | None) -> dict:
        """An admin changes someone's role or disables them. Not on your own account: that is how the last admin locks everyone out."""
        if role is not None and role not in ROLES:
            raise HTTPException(422, f"No such role: {role} (roles: {', '.join(ROLES)})")
        if by.user_id is not None and by.user_id == user_id:
            raise HTTPException(403, "You can't change your own account; ask another admin")
        with self.connect() as conn:
            row = conn.execute("update lab_members set role = coalesce(%s, role), disabled = coalesce(%s, disabled) where user_id = %s "
                               "returning user_id, email, name, role, disabled, joined_at, last_seen_at",
                               (role, disabled, user_id)).fetchone()
        if row is None:
            raise HTTPException(404, "No such account in the lab")
        log.info("lab member %s changed by %s: role=%s disabled=%s", row["email"] or user_id, by.email or by.kind, row["role"], row["disabled"])
        return row


def guard(identity: Identity):
    """FastAPI dependency: put on every console endpoint. The identified caller is stored in request.state.caller, which require() looks at."""

    def dependency(request: Request, authorization: str | None = Header(None)) -> Caller:
        c = identity.caller(authorization)
        request.state.caller = c
        return c

    return dependency


def require(permission: str):
    """FastAPI dependency: the caller's role must include this permission (ROLES). Must come after guard."""
    if not any(permission in p for p in ROLES.values()):
        raise ValueError(f"no role has the permission {permission!r}")

    def dependency(request: Request) -> None:
        c = getattr(request.state, "caller", None)
        if c is None or not c.can(permission):
            raise HTTPException(403, "Admins only" if permission != "read" else "Not allowed")

    return dependency


require_admin = require("write")
"""Endpoints that change data add this check: local, the master token, or a role with the write permission."""


class UserChange(BaseModel):
    role: str | None = None
    disabled: bool | None = None


def _me(c: Caller, member: bool = True, disabled: bool = False, verified: bool = True) -> dict:
    # the keys are the same in every case (tests/web/shapes/lab_me.json has only one sample)
    return {"kind": c.kind, "member": member, "disabled": disabled, "email_verified": verified,
            "role": c.role if member else None, "permissions": sorted(ROLES.get(c.role, ())) if member else [],
            "user_id": c.user_id, "email": c.email, "name": c.name}


def router(identity: Identity) -> APIRouter:
    r = APIRouter(prefix="/api/lab")
    guarded = [Depends(guard(identity)), Depends(require("users"))]

    @r.get("/me")
    def me(authorization: str | None = Header(None)):
        """Who am I. Not signed in 401. Signed in: a new account with a verified email is added to the lab here;
        member=false says why not (email_verified false, or disabled)."""
        if identity.open:
            return _me(LOCAL)
        token = _bearer(authorization)
        if identity.machine(token):
            return _me(MACHINE)
        who = identity.person(token)
        if who is None:
            raise HTTPException(401, "Not signed in, or the session expired")
        m = identity.enter(who)
        c = Caller("member", m["role"] if m else DEFAULT_ROLE, who["user_id"], (m and m["email"]) or who["email"],
                   (m and m["name"]) or who["name"])
        ok = m is not None and not m["disabled"]
        if ok:
            identity.seen(who["user_id"])
        return _me(c, member=ok, disabled=bool(m and m["disabled"]), verified=m is not None or who["verified"])

    @r.get("/users", dependencies=guarded)
    def users():
        return {"users": identity.users(), "roles": [{"name": k, "permissions": sorted(v)} for k, v in ROLES.items()]}

    @r.patch("/users/{user_id}", dependencies=guarded)
    def change(user_id: str, body: UserChange, request: Request):
        return identity.change(request.state.caller, user_id, body.role, body.disabled)

    return r


__all__ = ["DEFAULT_ROLE", "ROLES", "Caller", "Identity", "NeonVerifier", "guard", "require", "require_admin", "router"]
