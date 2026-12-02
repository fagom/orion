"""Dashboard sign-in: first-run setup, login by email or username, protected API, refresh, logout."""

import os
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from orion.api.app import create_app
from orion.api.auth import AuthError, Session, SupabaseAuth, password_problem

pytestmark = pytest.mark.db
GOOD = "Str0ng!pass"


class FakeAuth:
    def __init__(self):
        self.users: dict[str, tuple[str, str]] = {}  # email -> (id, password)
        self.valid: dict[str, str] = {}             # access token -> user id
        self.refresh_tokens: dict[str, str] = {}

    def create_user(self, email, password, username):
        uid = str(uuid.uuid4())
        self.users[email] = (uid, password)
        return uid

    def _issue(self, uid, email):
        at, rt = f"at-{uuid.uuid4()}", f"rt-{uuid.uuid4()}"
        self.valid[at], self.refresh_tokens[rt] = uid, uid
        return Session(at, rt, 3600, uid, email)

    def password_login(self, email, password):
        uid, pw = self.users.get(email, (None, None))
        if pw != password:
            raise AuthError("invalid")
        return self._issue(uid, email)

    def refresh(self, rt):
        uid = self.refresh_tokens.pop(rt, None)
        if uid is None:
            raise AuthError("bad refresh")
        email = next(e for e, (i, _) in self.users.items() if i == uid)
        return self._issue(uid, email)

    def logout(self, at):
        self.valid.pop(at, None)

    def verify(self, token):
        if token not in self.valid:
            raise AuthError("expired")
        return {"sub": self.valid[token]}


def test_password_rules():
    assert password_problem("short1!") and password_problem("alllower1!") and password_problem("NoDigits!!")
    assert password_problem("NoSymbol11") and password_problem(GOOD) is None


def test_setup_login_and_protection(clean_engine):
    fake = FakeAuth()
    with TestClient(create_app(clean_engine, run_firm=False, auth=fake)) as c:
        assert c.get("/api/auth/status").json() == {"enabled": True, "needs_setup": True, "user": None}
        assert c.get("/api/decisions").status_code == 401
        assert c.get("/api/health").status_code == 200                       # open
        assert c.post("/api/auth/setup", json={"username": "board", "email": "me@x.io",
                                               "password": "weakpass"}).status_code == 422
        r = c.post("/api/auth/setup", json={"username": "board", "email": "Me@X.io", "password": GOOD})
        assert r.status_code == 200 and "orion_at" in r.cookies
        assert c.get("/api/decisions").status_code == 200                    # signed in by setup
        assert c.get("/api/auth/status").json()["user"]["username"] == "board"
        # setup is now closed
        assert c.post("/api/auth/setup", json={"username": "evil", "email": "e@x.io",
                                               "password": GOOD}).status_code == 409
        c.post("/api/auth/logout")
        c.cookies.clear()
        assert c.get("/api/decisions").status_code == 401
        assert c.post("/api/auth/login", json={"login": "board", "password": "nope"}).status_code == 401
        assert c.post("/api/auth/login", json={"login": "me@x.io", "password": GOOD}).status_code == 200
        c.cookies.clear()
        assert c.post("/api/auth/login", json={"login": "BOARD", "password": GOOD}).status_code == 200


def test_expired_access_token_is_refreshed(clean_engine):
    fake = FakeAuth()
    with TestClient(create_app(clean_engine, run_firm=False, auth=fake)) as c:
        c.post("/api/auth/setup", json={"username": "board", "email": "me@x.io", "password": GOOD})
        fake.valid.clear()                                                    # access token expired
        r = c.get("/api/decisions")
        assert r.status_code == 200 and "orion_at" in r.cookies                # new cookies issued
        assert c.get("/api/decisions").status_code == 200


def test_failed_logins_are_rate_limited(clean_engine):
    fake = FakeAuth()
    with TestClient(create_app(clean_engine, run_firm=False, auth=fake)) as c:
        c.post("/api/auth/setup", json={"username": "board", "email": "me@x.io", "password": GOOD})
        for _ in range(5):
            assert c.post("/api/auth/login", json={"login": "board", "password": "x"}).status_code == 401
        assert c.post("/api/auth/login", json={"login": "board", "password": GOOD}).status_code == 429


LOCAL_URL = os.environ.get("ORION_TEST_SUPABASE_URL", "http://127.0.0.1:56321")


def _local_keys():
    import subprocess
    try:
        out = subprocess.run(["supabase", "status", "-o", "env"], capture_output=True, text=True, timeout=20,
                             cwd=os.path.dirname(__file__) + "/../../..").stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    env = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    env = {k: v.strip('"') for k, v in env.items()}
    return env if env.get("ANON_KEY") and env.get("SERVICE_ROLE_KEY") else None


def test_real_supabase_auth_roundtrip():
    """Against the local Supabase Auth (skipped when it is not running)."""
    env = _local_keys()
    if not env:
        pytest.skip("local Supabase not running")
    auth = SupabaseAuth(env["API_URL"], env["ANON_KEY"], env["SERVICE_ROLE_KEY"])
    email = f"orion-test-{uuid.uuid4().hex[:8]}@example.com"
    uid = auth.create_user(email, GOOD, "tester")
    s = auth.password_login(email, GOOD)
    assert auth.verify(s.access_token)["sub"] == uid == s.user_id      # ES256 via JWKS
    s2 = auth.refresh(s.refresh_token)
    assert auth.verify(s2.access_token)["sub"] == uid
    with pytest.raises(AuthError):
        auth.password_login(email, "Wrong!pass1")
    with pytest.raises(AuthError):
        auth.verify(s.access_token[:-4] + "abcd")
    # clean up the test user
    import httpx
    httpx.delete(f"{auth.url}/auth/v1/admin/users/{uid}",
                 headers={"apikey": auth.service_key, "Authorization": f"Bearer {auth.service_key}"})


# ------------------------------------------------------------- self-hosted ---

from orion.api.auth import LocalAuth  # noqa: E402

SECRET = "x" * 40


def test_local_auth_full_flow(clean_engine):
    with TestClient(create_app(clean_engine, run_firm=False, auth=LocalAuth(clean_engine, SECRET))) as c:
        assert c.get("/api/auth/status").json()["needs_setup"] is True
        assert c.get("/api/decisions").status_code == 401
        r = c.post("/api/auth/setup", json={"username": "board", "email": "me@x.io", "password": GOOD})
        assert r.status_code == 200 and c.get("/api/decisions").status_code == 200
        with clean_engine.connect() as conn:
            stored = conn.execute(text("select password_hash from app_users")).scalar_one()
        assert stored.startswith("scrypt$") and GOOD not in stored
        assert c.post("/api/auth/setup", json={"username": "evil", "email": "e@x.io",
                                               "password": GOOD}).status_code == 409
        old_rt = c.cookies.get("orion_rt")
        c.post("/api/auth/logout")
        # signing out revokes outstanding tokens, even a copied refresh token
        c.cookies.clear()
        c.cookies.set("orion_rt", old_rt)
        assert c.get("/api/decisions").status_code == 401
        c.cookies.clear()
        assert c.post("/api/auth/login", json={"login": "board", "password": "Wrong!pass1"}).status_code == 401
        assert c.post("/api/auth/login", json={"login": "nobody", "password": GOOD}).status_code == 401
        assert c.post("/api/auth/login", json={"login": "BOARD", "password": GOOD}).status_code == 200
        # access token gone: refresh token signs back in silently
        rt = c.cookies.get("orion_rt")
        c.cookies.clear()
        c.cookies.set("orion_rt", rt)
        r = c.get("/api/decisions")
        assert r.status_code == 200 and "orion_at" in r.cookies


def test_local_auth_rejects_forged_and_wrong_type_tokens(clean_engine):
    import jwt as pyjwt
    auth = LocalAuth(clean_engine, SECRET)
    with TestClient(create_app(clean_engine, run_firm=False, auth=auth)) as c:
        c.post("/api/auth/setup", json={"username": "board", "email": "me@x.io", "password": GOOD})
        rt = c.cookies.get("orion_rt")
        claims = pyjwt.decode(rt, SECRET, algorithms=["HS256"], audience="authenticated")
        c.cookies.clear()
        c.cookies.set("orion_at", rt)                                    # refresh token used as access token
        assert c.get("/api/decisions").status_code == 401
        forged = pyjwt.encode({**claims, "typ": "access"}, "y" * 40, algorithm="HS256")
        c.cookies.clear()
        c.cookies.set("orion_at", forged)
        assert c.get("/api/decisions").status_code == 401
    with pytest.raises(ValueError):
        LocalAuth(clean_engine, "short")


def test_status_renews_the_session_after_the_access_cookie_expires(clean_engine):
    """Opening the app after an idle hour: the browser has dropped the 1-hour access cookie but still holds
    the 30-day refresh cookie. The status check must sign back in silently, not show the sign-in screen."""
    with TestClient(create_app(clean_engine, run_firm=False, auth=LocalAuth(clean_engine, SECRET))) as c:
        c.post("/api/auth/setup", json={"username": "board", "email": "me@x.io", "password": GOOD})
        rt = c.cookies.get("orion_rt")
        c.cookies.clear()
        c.cookies.set("orion_rt", rt)
        r = c.get("/api/auth/status")
        assert r.json()["user"]["username"] == "board" and "orion_at" in r.cookies
        assert c.get("/api/decisions").status_code == 200
        c.cookies.clear()
        c.cookies.set("orion_rt", "garbage")
        assert c.get("/api/auth/status").json()["user"] is None
