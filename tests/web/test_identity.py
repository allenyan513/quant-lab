"""Console sign-in (quantlab/api/identity.py): the master token, a Neon Auth JWT plus the lab member table, the invite code, write endpoints for admin only.
Neon Auth is replaced by a locally made Ed25519 key pair: the JWT is signed here, and NeonVerifier checks it with the public key set."""
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from quantlab.api.identity import NeonVerifier

AUTH = "https://ep-x.neonauth.example.com/neondb/auth"
ISSUER = "https://ep-x.neonauth.example.com"
WRITE = "/api/data/reviews"                  # past authentication and admin it is stopped by validation of the request body (422), changing nothing


@pytest.fixture(scope="module")
def keys():
    private = Ed25519PrivateKey.generate()
    public = jwt.algorithms.OKPAlgorithm.to_jwk(private.public_key(), as_dict=True)
    return private, {"keys": [{**public, "kid": "k1", "alg": "EdDSA", "use": "sig"}]}


def token(keys, sub="u1", email="a@x.com", name="Alex", issuer=ISSUER, exp=600, key=None):
    private, _ = keys
    claims = {"sub": sub, "email": email, "name": name, "iss": issuer, "iat": int(time.time()),
              "exp": int(time.time()) + exp}
    return jwt.encode(claims, key or private, algorithm="EdDSA", headers={"kid": "k1"})


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture
def lab(fresh, keys):
    """The online setup: master token, Neon Auth, invite code sesame, and admin@x.com is admin when joining."""
    return fresh.client(api_token="secret", neon_auth_url=AUTH, invite_code="sesame", admin_emails=("admin@x.com",),
                        verifier=NeonVerifier(AUTH, jwks=keys[1]))


def test_join_with_invite_code_then_use_the_console(lab, keys, fresh):
    t = bearer(token(keys))
    assert lab.get("/api/overview", headers=t).status_code == 403                     # signed in, not a member yet
    me = lab.get("/api/lab/me", headers=t).json()
    assert me["member"] is False and me["email"] == "a@x.com" and me["role"] is None
    r = lab.post("/api/lab/join", json={"invite_code": "wrong"}, headers=t)
    assert r.status_code == 403 and "invite code" in r.json()["detail"]
    r = lab.post("/api/lab/join", json={"invite_code": " sesame "}, headers=t)        # spaces around it do not count
    assert r.status_code == 200 and r.json()["role"] == "member"
    assert lab.get("/api/overview", headers=t).status_code == 200
    me = lab.get("/api/lab/me", headers=t).json()
    assert me["member"] is True and me["role"] == "member" and me["name"] == "Alex"
    assert lab.post(WRITE, json={}, headers=t).status_code == 403                      # member cannot write
    with fresh.connect() as conn:
        row = conn.execute("select email, role, last_seen_at from lab_members where user_id = 'u1'").fetchone()
    assert row["email"] == "a@x.com" and row["role"] == "member" and row["last_seen_at"] is not None


def test_admin_email_joins_as_admin_and_can_write(lab, keys):
    t = bearer(token(keys, sub="u2", email="Admin@X.com"))                            # email is case-insensitive
    assert lab.post("/api/lab/join", json={"invite_code": "sesame"}, headers=t).json()["role"] == "admin"
    assert lab.post(WRITE, json={}, headers=t).status_code == 422                      # past admin, stopped by the request body


def test_old_members_keep_access_when_the_code_changes(fresh, keys, lab):
    t = bearer(token(keys, sub="u3"))
    lab.post("/api/lab/join", json={"invite_code": "sesame"}, headers=t)
    later = fresh.client(api_token="secret", neon_auth_url=AUTH, invite_code="new-code",
                         verifier=NeonVerifier(AUTH, jwks=keys[1]))
    assert later.get("/api/overview", headers=t).status_code == 200
    assert later.post("/api/lab/join", json={"invite_code": "anything"}, headers=t).status_code == 200   # existing members no longer have the invite code checked
    nobody = fresh.client(api_token="secret", neon_auth_url=AUTH, verifier=NeonVerifier(AUTH, jwks=keys[1]))
    t4 = bearer(token(keys, sub="u4"))
    assert nobody.post("/api/lab/join", json={"invite_code": ""}, headers=t4).status_code == 403   # no invite code configured: nobody can get in


def test_disabled_member_is_locked_out(lab, keys, fresh):
    t = bearer(token(keys, sub="u5"))
    lab.post("/api/lab/join", json={"invite_code": "sesame"}, headers=t)
    with fresh.connect() as conn:
        conn.execute("update lab_members set disabled = true where user_id = 'u5'")
    assert lab.get("/api/overview", headers=t).status_code == 403
    assert lab.get("/api/lab/me", headers=t).json()["member"] is False
    assert lab.post("/api/lab/join", json={"invite_code": "sesame"}, headers=t).status_code == 403


def test_bad_tokens_are_401(lab, keys):
    other = Ed25519PrivateKey.generate()
    for bad in (token(keys, exp=-10),                              # expired
                token(keys, issuer="https://evil.example.com"),     # issued elsewhere
                token(keys, key=other),                             # wrong signature
                "not-a-jwt", ""):
        assert lab.get("/api/overview", headers=bearer(bad)).status_code == 401
        assert lab.get("/api/lab/me", headers=bearer(bad)).status_code == 401
        assert lab.post("/api/lab/join", json={"invite_code": "sesame"}, headers=bearer(bad)).status_code == 401
    assert lab.get("/api/overview").status_code == 401


def test_machine_token_and_local_mode_still_work(lab, fresh):
    ok = bearer("secret")
    assert lab.get("/api/overview", headers=ok).status_code == 200
    assert lab.post(WRITE, json={}, headers=ok).status_code == 422                     # the master token counts as admin
    assert lab.get("/api/lab/me", headers=ok).json() == {"kind": "machine", "role": "admin", "user_id": None,
                                                          "email": None, "name": None, "member": True,
                                                          "disabled": False}
    local = fresh.client()                                                             # local: nothing configured, no check
    assert local.get("/api/overview").status_code == 200 and local.post(WRITE, json={}).status_code == 422
    assert local.get("/api/lab/me").json()["kind"] == "local"


def test_member_review_is_signed_with_their_email(fresh, keys, monkeypatch):
    from quantlab.data import quality as q
    monkeypatch.setattr(q, "REVIEW_DAYS", 10_000)
    c = fresh.client(api_token="secret", neon_auth_url=AUTH, invite_code="sesame", admin_emails=("admin@x.com",),
                     verifier=NeonVerifier(AUTH, jwks=keys[1]))
    t = bearer(token(keys, sub="u6", email="admin@x.com"))
    c.post("/api/lab/join", json={"invite_code": "sesame"}, headers=t)
    s = c.get("/api/data/suspects?kind=cap", headers=t).json()["suspects"][0]
    r = c.post("/api/data/reviews", headers=t, json={"kind": "cap", "sid": s["sid"], "day": s["date"],
                                                      "verdict": "wrong", "note": "test"})
    assert r.status_code == 200
    got = c.get("/api/data/reviews?kind=cap", headers=t).json()["reviews"][0]
    assert got["set_by"] == "admin@x.com"


def test_jwks_url_keeps_the_path():
    """The address of the public keys is joined on: .../neondb/auth/.well-known/jwks.json (urljoin would drop /neondb/auth, which sweetvaluelab ran into)."""
    v = NeonVerifier(AUTH)
    v._ready()                     # the key client is made on the first JWT (jwt is not imported at startup, issue #268)
    assert v._client.uri == f"{AUTH}/.well-known/jwks.json" and v.issuer == ISSUER


def test_every_write_route_needs_admin(lab, keys):
    """Every console endpoint that changes anything (POST/PUT/PATCH/DELETE) returns 403 to ordinary members; joining the lab is the only exception.
    List the endpoints from OpenAPI (without touching how FastAPI stores routes) and call them one by one. If a write endpoint is added later without require_admin, this fails."""
    import re
    t = bearer(token(keys, sub="u7"))
    lab.post("/api/lab/join", json={"invite_code": "sesame"}, headers=t)
    writes = [(m.upper(), path) for path, ops in lab.app.openapi()["paths"].items() if path.startswith("/api/")
              for m in ops if m in ("post", "put", "patch", "delete") and path != "/api/lab/join"]
    assert len(writes) >= 2, writes                                  # at least these two: recording a verdict and handling an issue
    for method, path in writes:
        url = re.sub(r"\{[^}]+\}", "1", path)
        assert lab.request(method, url, json={}, headers=t).status_code == 403, (method, path)
