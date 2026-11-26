"""后台的登录（quantlab/api/identity.py）：主令牌、Neon Auth 的 JWT 加实验室成员表、邀请码、只给 admin 的写接口。
Neon Auth 用本机造的一对 Ed25519 密钥代替：这里签 JWT，NeonVerifier 拿公钥集合核对。"""
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from quantlab.api.identity import NeonVerifier

AUTH = "https://ep-x.neonauth.example.com/neondb/auth"
ISSUER = "https://ep-x.neonauth.example.com"
WRITE = "/api/data/reviews"                  # 过了鉴权和 admin 会被请求体的校验拦下（422），什么都不改


@pytest.fixture(scope="module")
def keys():
    private = Ed25519PrivateKey.generate()
    public = jwt.algorithms.OKPAlgorithm.to_jwk(private.public_key(), as_dict=True)
    return private, {"keys": [{**public, "kid": "k1", "alg": "EdDSA", "use": "sig"}]}


def token(keys, sub="u1", email="a@x.com", name="阿甲", issuer=ISSUER, exp=600, key=None):
    private, _ = keys
    claims = {"sub": sub, "email": email, "name": name, "iss": issuer, "iat": int(time.time()),
              "exp": int(time.time()) + exp}
    return jwt.encode(claims, key or private, algorithm="EdDSA", headers={"kid": "k1"})


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture
def lab(fresh, keys):
    """线上的配法：主令牌、Neon Auth、邀请码 sesame、admin@x.com 加入时是 admin。"""
    return fresh.client(api_token="secret", neon_auth_url=AUTH, invite_code="sesame", admin_emails=("admin@x.com",),
                        verifier=NeonVerifier(AUTH, jwks=keys[1]))


def test_join_with_invite_code_then_use_the_console(lab, keys, fresh):
    t = bearer(token(keys))
    assert lab.get("/api/overview", headers=t).status_code == 403                     # 登录了，还不是成员
    me = lab.get("/api/lab/me", headers=t).json()
    assert me["member"] is False and me["email"] == "a@x.com" and me["role"] is None
    r = lab.post("/api/lab/join", json={"invite_code": "wrong"}, headers=t)
    assert r.status_code == 403 and "invite code" in r.json()["detail"]
    r = lab.post("/api/lab/join", json={"invite_code": " sesame "}, headers=t)        # 前后的空格不算
    assert r.status_code == 200 and r.json()["role"] == "member"
    assert lab.get("/api/overview", headers=t).status_code == 200
    me = lab.get("/api/lab/me", headers=t).json()
    assert me["member"] is True and me["role"] == "member" and me["name"] == "阿甲"
    assert lab.post(WRITE, json={}, headers=t).status_code == 403                      # member 不能写
    with fresh.connect() as conn:
        row = conn.execute("select email, role, last_seen_at from lab_members where user_id = 'u1'").fetchone()
    assert row["email"] == "a@x.com" and row["role"] == "member" and row["last_seen_at"] is not None


def test_admin_email_joins_as_admin_and_can_write(lab, keys):
    t = bearer(token(keys, sub="u2", email="Admin@X.com"))                            # 邮箱不分大小写
    assert lab.post("/api/lab/join", json={"invite_code": "sesame"}, headers=t).json()["role"] == "admin"
    assert lab.post(WRITE, json={}, headers=t).status_code == 422                      # 过了 admin，被请求体拦下


def test_old_members_keep_access_when_the_code_changes(fresh, keys, lab):
    t = bearer(token(keys, sub="u3"))
    lab.post("/api/lab/join", json={"invite_code": "sesame"}, headers=t)
    later = fresh.client(api_token="secret", neon_auth_url=AUTH, invite_code="new-code",
                         verifier=NeonVerifier(AUTH, jwks=keys[1]))
    assert later.get("/api/overview", headers=t).status_code == 200
    assert later.post("/api/lab/join", json={"invite_code": "随便"}, headers=t).status_code == 200   # 老成员不再查邀请码
    nobody = fresh.client(api_token="secret", neon_auth_url=AUTH, verifier=NeonVerifier(AUTH, jwks=keys[1]))
    t4 = bearer(token(keys, sub="u4"))
    assert nobody.post("/api/lab/join", json={"invite_code": ""}, headers=t4).status_code == 403   # 没配邀请码：谁都进不来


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
    for bad in (token(keys, exp=-10),                              # 过期了
                token(keys, issuer="https://evil.example.com"),     # 别处发的
                token(keys, key=other),                             # 签名不对
                "not-a-jwt", ""):
        assert lab.get("/api/overview", headers=bearer(bad)).status_code == 401
        assert lab.get("/api/lab/me", headers=bearer(bad)).status_code == 401
        assert lab.post("/api/lab/join", json={"invite_code": "sesame"}, headers=bearer(bad)).status_code == 401
    assert lab.get("/api/overview").status_code == 401


def test_machine_token_and_local_mode_still_work(lab, fresh):
    ok = bearer("secret")
    assert lab.get("/api/overview", headers=ok).status_code == 200
    assert lab.post(WRITE, json={}, headers=ok).status_code == 422                     # 主令牌当作 admin
    assert lab.get("/api/lab/me", headers=ok).json() == {"kind": "machine", "role": "admin", "user_id": None,
                                                          "email": None, "name": None, "member": True,
                                                          "disabled": False}
    local = fresh.client()                                                             # 本机：什么都没配，不校验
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
                                                      "verdict": "wrong", "note": "测试"})
    assert r.status_code == 200
    got = c.get("/api/data/reviews?kind=cap", headers=t).json()["reviews"][0]
    assert got["set_by"] == "admin@x.com"


def test_jwks_url_keeps_the_path():
    """公钥的地址是拼上去的：…/neondb/auth/.well-known/jwks.json（用 urljoin 会丢掉 /neondb/auth，sweetvaluelab 踩过）。"""
    v = NeonVerifier(AUTH)
    assert v._client.uri == f"{AUTH}/.well-known/jwks.json" and v.issuer == ISSUER


def test_every_write_route_needs_admin(lab, keys):
    """后台所有会改东西的接口（POST/PUT/PATCH/DELETE）对普通成员都回 403；只有加入实验室例外。
    从 OpenAPI 列接口（不碰 FastAPI 内部怎么存路由），挨个调。以后加写接口忘了挂 require_admin，这里会失败。"""
    import re
    t = bearer(token(keys, sub="u7"))
    lab.post("/api/lab/join", json={"invite_code": "sesame"}, headers=t)
    writes = [(m.upper(), path) for path, ops in lab.app.openapi()["paths"].items() if path.startswith("/api/")
              for m in ops if m in ("post", "put", "patch", "delete") and path != "/api/lab/join"]
    assert len(writes) >= 2, writes                                  # 至少有记判决、处理问题这两个
    for method, path in writes:
        url = re.sub(r"\{[^}]+\}", "1", path)
        assert lab.request(method, url, json={}, headers=t).status_code == 403, (method, path)
