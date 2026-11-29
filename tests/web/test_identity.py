"""Dashboard sign-in (quantlab/api/identity.py): the master token, a Neon Auth JWT plus the lab member table, open sign-up with a verified email,
roles as permissions, and the users admin.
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


def token(keys, sub="u1", email="a@x.com", name="Alex", issuer=ISSUER, exp=600, key=None, verified=True):
    private, _ = keys
    claims = {"sub": sub, "email": email, "name": name, "iss": issuer, "iat": int(time.time()),
              "exp": int(time.time()) + exp}
    if verified is not None:
        claims["emailVerified"] = verified
    return jwt.encode(claims, key or private, algorithm="EdDSA", headers={"kid": "k1"})


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture
def lab(fresh, keys):
    """The online setup: master token, Neon Auth, and admin@x.com is admin on first sign-in."""
    return fresh.client(api_token="secret", neon_auth_url=AUTH, admin_emails=("admin@x.com",),
                        verifier=NeonVerifier(AUTH, jwks=keys[1]))


def test_new_account_joins_on_first_sign_in(lab, keys, fresh):
    t = bearer(token(keys))
    assert lab.get("/api/overview", headers=t).status_code == 200                     # no invite code: a verified account is in at once
    me = lab.get("/api/lab/me", headers=t).json()
    assert me["member"] is True and me["role"] == "member" and me["permissions"] == ["read", "run"] and me["name"] == "Alex"
    assert lab.post(WRITE, json={}, headers=t).status_code == 403                      # member cannot write
    with fresh.connect() as conn:
        row = conn.execute("select email, role, last_seen_at from lab_members where user_id = 'u1'").fetchone()
    assert row["email"] == "a@x.com" and row["role"] == "member" and row["last_seen_at"] is not None


def test_unverified_email_waits(lab, keys, fresh):
    t = bearer(token(keys, sub="u9", email="new@x.com", verified=False))
    me = lab.get("/api/lab/me", headers=t).json()
    assert me["member"] is False and me["email_verified"] is False and me["role"] is None and me["permissions"] == []
    r = lab.get("/api/overview", headers=t)
    assert r.status_code == 403 and "Verify your email" in r.json()["detail"]
    with fresh.connect() as conn:
        assert conn.execute("select count(*) n from lab_members where user_id = 'u9'").fetchone()["n"] == 0   # nothing written
    later = bearer(token(keys, sub="u9", email="new@x.com", verified=True))               # clicked the link: the next JWT says so
    assert lab.get("/api/overview", headers=later).status_code == 200
    no_claim = bearer(token(keys, sub="u10", email="g@x.com", verified=None))           # a token without the claim is not taken as unverified
    assert lab.get("/api/overview", headers=no_claim).status_code == 200


def test_admin_email_joins_as_admin_and_can_write(lab, keys):
    t = bearer(token(keys, sub="u2", email="Admin@X.com"))                            # email is case-insensitive
    me = lab.get("/api/lab/me", headers=t).json()
    assert me["role"] == "admin" and me["permissions"] == ["read", "run", "users", "write"]
    assert lab.post(WRITE, json={}, headers=t).status_code == 422                      # past admin, stopped by the request body


def test_old_row_with_the_same_email_moves_to_the_new_account(lab, keys, fresh):
    """Accounts from the shared sweetvaluelab Neon Auth had other ids: the same email keeps its row, role and disabled flag."""
    with fresh.connect() as conn:
        conn.execute("insert into lab_members (user_id, email, name, role) values ('old-id', 'Bo@x.com', 'Bo', 'admin')")
    t = bearer(token(keys, sub="new-id", email="bo@x.com"))
    assert lab.get("/api/lab/me", headers=t).json()["role"] == "admin"
    with fresh.connect() as conn:
        ids = [r["user_id"] for r in conn.execute("select user_id from lab_members where lower(email) = 'bo@x.com'").fetchall()]
    assert ids == ["new-id"]


def test_disabled_member_is_locked_out(lab, keys, fresh):
    t = bearer(token(keys, sub="u5"))
    lab.get("/api/lab/me", headers=t)
    with fresh.connect() as conn:
        conn.execute("update lab_members set disabled = true where user_id = 'u5'")
    assert lab.get("/api/overview", headers=t).status_code == 403
    me = lab.get("/api/lab/me", headers=t).json()
    assert me["member"] is False and me["disabled"] is True


def test_users_admin(lab, keys):
    admin = bearer(token(keys, sub="a1", email="admin@x.com"))
    member = bearer(token(keys, sub="m1", email="m@x.com"))
    lab.get("/api/lab/me", headers=admin)
    lab.get("/api/lab/me", headers=member)
    assert lab.get("/api/lab/users", headers=member).status_code == 403                # members cannot see the list
    got = lab.get("/api/lab/users", headers=admin).json()
    assert {u["user_id"] for u in got["users"]} >= {"a1", "m1"}
    assert [r["name"] for r in got["roles"]] == ["member", "admin"]

    r = lab.patch("/api/lab/users/m1", json={"role": "admin"}, headers=admin)
    assert r.status_code == 200 and r.json()["role"] == "admin"
    assert lab.post(WRITE, json={}, headers=member).status_code == 422                  # the promotion counts on the next request
    assert lab.patch("/api/lab/users/m1", json={"role": "owner"}, headers=admin).status_code == 422
    assert lab.patch("/api/lab/users/a1", json={"disabled": True}, headers=admin).status_code == 403   # not your own account
    assert lab.patch("/api/lab/users/nobody", json={"disabled": True}, headers=admin).status_code == 404
    r = lab.patch("/api/lab/users/m1", json={"disabled": True}, headers=admin)
    assert r.status_code == 200 and r.json()["disabled"] is True and r.json()["role"] == "admin"
    assert lab.get("/api/overview", headers=member).status_code == 403
    assert lab.patch("/api/lab/users/m1", json={"disabled": False}, headers=bearer("secret")).status_code == 200   # the master token is admin


def test_roles_are_permissions():
    from quantlab.api.identity import ROLES, Caller, require
    assert Caller("member", "admin").can("users") and not Caller("member", "member").can("write")
    assert not Caller("member", "retired-role").can("read")                       # a role no longer in ROLES can do nothing
    assert all("read" in p for p in ROLES.values())
    with pytest.raises(ValueError):
        require("no-such-permission")


def test_bad_tokens_are_401(lab, keys):
    other = Ed25519PrivateKey.generate()
    for bad in (token(keys, exp=-10),                              # expired
                token(keys, issuer="https://evil.example.com"),     # issued elsewhere
                token(keys, key=other),                             # wrong signature
                "not-a-jwt", ""):
        assert lab.get("/api/overview", headers=bearer(bad)).status_code == 401
        assert lab.get("/api/lab/me", headers=bearer(bad)).status_code == 401
        assert lab.get("/api/lab/users", headers=bearer(bad)).status_code == 401
    assert lab.get("/api/overview").status_code == 401


def test_machine_token_and_local_mode_still_work(lab, fresh):
    ok = bearer("secret")
    assert lab.get("/api/overview", headers=ok).status_code == 200
    assert lab.post(WRITE, json={}, headers=ok).status_code == 422                     # the master token counts as admin
    assert lab.get("/api/lab/me", headers=ok).json() == {"kind": "machine", "role": "admin", "user_id": None,
                                                          "email": None, "name": None, "member": True,
                                                          "disabled": False, "email_verified": True,
                                                          "permissions": ["read", "run", "users", "write"], "managed": True,
                                                          "joined_at": None}
    local = fresh.client()                                                             # local: nothing configured, no check
    assert local.get("/api/overview").status_code == 200 and local.post(WRITE, json={}).status_code == 422
    assert local.get("/api/lab/me").json()["kind"] == "local"


def test_member_review_is_signed_with_their_email(fresh, keys, monkeypatch):
    from quantlab.data import quality as q
    monkeypatch.setattr(q, "REVIEW_DAYS", 10_000)
    c = fresh.client(api_token="secret", neon_auth_url=AUTH, admin_emails=("admin@x.com",),
                     verifier=NeonVerifier(AUTH, jwks=keys[1]))
    t = bearer(token(keys, sub="u6", email="admin@x.com"))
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
    """Every console endpoint that changes anything (POST/PUT/PATCH/DELETE) returns 403 to ordinary members, except the ones members may use
    on purpose (MEMBER_WRITES: Run backtest, the "run" permission). List the endpoints from OpenAPI (without touching how FastAPI stores routes)
    and call them one by one. If a write endpoint is added later without require_admin, this fails."""
    import re
    member_writes = {("POST", "/api/team/strategies/{name}/backtests")}
    t = bearer(token(keys, sub="u7"))
    lab.get("/api/lab/me", headers=t)
    writes = [(m.upper(), path) for path, ops in lab.app.openapi()["paths"].items() if path.startswith("/api/")
              for m in ops if m in ("post", "put", "patch", "delete")]
    assert len(writes) >= 3, writes                                  # at least: recording a verdict, handling an issue, changing a user
    assert member_writes <= set(writes)
    for method, path in writes:
        url = re.sub(r"\{[^}]+\}", "1", path)
        code = lab.request(method, url, json={}, headers=t).status_code
        assert (code != 403) if (method, path) in member_writes else (code == 403), (method, path, code)


def test_every_api_endpoint_needs_credentials(lab):
    """With sign-in configured, every console endpoint (any method) answers 401 to a request without credentials, /api/lab/me included.
    Lists the endpoints from OpenAPI, so an endpoint added later without the guard fails here."""
    import re
    paths = lab.app.openapi()["paths"]
    calls = [(m.upper(), re.sub(r"\{[^}]+\}", "1", p)) for p, ops in paths.items() if p.startswith("/api/") for m in ops]
    assert len(calls) > 20, calls
    for method, url in calls:
        assert lab.request(method, url, json={}).status_code == 401, (method, url)
        assert lab.request(method, url, json={}, headers=bearer("not-a-jwt")).status_code == 401, (method, url)


def test_the_last_admin_stays(lab, keys, fresh):
    a = bearer(token(keys, sub="a1", email="admin@x.com"))
    lab.get("/api/lab/me", headers=a)
    master = bearer("secret")                                                    # the master token is not a member: it could remove anyone
    r = lab.patch("/api/lab/users/a1", json={"role": "member"}, headers=master)
    assert r.status_code == 409 and "last admin" in r.json()["detail"]
    assert lab.patch("/api/lab/users/a1", json={"disabled": True}, headers=master).status_code == 409
    lab.get("/api/lab/me", headers=bearer(token(keys, sub="m1", email="m@x.com")))
    assert lab.patch("/api/lab/users/m1", json={"role": "admin"}, headers=master).status_code == 200
    r = lab.patch("/api/lab/users/a1", json={"role": "member"}, headers=master)    # now there is another admin
    assert r.status_code == 200 and r.json()["updated_by"] == "master token" and r.json()["updated_at"]
    got = {u["user_id"]: u for u in lab.get("/api/lab/users", headers=master).json()["users"]}
    assert got["a1"]["role"] == "member" and got["a1"]["updated_by"] == "master token"


def test_changes_record_the_admin(lab, keys):
    admin = bearer(token(keys, sub="a1", email="admin@x.com"))
    lab.get("/api/lab/me", headers=admin)
    lab.get("/api/lab/me", headers=bearer(token(keys, sub="m1", email="m@x.com")))
    r = lab.patch("/api/lab/users/m1", json={"disabled": True}, headers=admin)
    assert r.json()["updated_by"] == "admin@x.com"


def test_name_follows_neon_auth(lab, keys, fresh):
    """The Account page changes the name at Neon Auth; the next request carries it in the JWT and the member table follows."""
    lab.get("/api/lab/me", headers=bearer(token(keys, sub="n1", email="n@x.com", name="Old Name")))
    me = lab.get("/api/lab/me", headers=bearer(token(keys, sub="n1", email="n@x.com", name="New Name"))).json()
    assert me["name"] == "New Name" and me["joined_at"]
    with fresh.connect() as conn:
        assert conn.execute("select name from lab_members where user_id = 'n1'").fetchone()["name"] == "New Name"


def test_database_account_without_the_member_table(lab, keys, monkeypatch):
    """Local development on qclab_member: lab_members can't be read. A verified person is a read-only member, the Users page is refused,
    an unverified one is still held."""
    import psycopg

    from quantlab.api.identity import Identity

    def refused(self, who):
        raise psycopg.errors.InsufficientPrivilege("permission denied for table lab_members")

    monkeypatch.setattr(Identity, "enter", refused)
    t = bearer(token(keys, sub="l1", email="admin@x.com"))                     # an admin email too: roles are not known here
    me = lab.get("/api/lab/me", headers=t).json()
    assert me["member"] is True and me["managed"] is False and me["role"] == "member" and me["permissions"] == ["read", "run"]
    assert lab.get("/api/overview", headers=t).status_code == 200
    assert lab.post(WRITE, json={}, headers=t).status_code == 403
    assert lab.get("/api/lab/users", headers=t).status_code == 403
    unverified = bearer(token(keys, sub="l2", email="u@x.com", verified=False))
    assert lab.get("/api/overview", headers=unverified).status_code == 403
    assert lab.get("/api/lab/me", headers=unverified).json()["member"] is False
