"""Sign-in for the dashboard, on Supabase Auth.

Like OpenAlgo: the first visit runs a one-time setup (username, email, password) that creates the
administrator; after that the setup is closed and everyone signs in with email or username + password.

The browser only ever talks to Orion. Orion calls Supabase Auth server-side (the service key never
leaves the server) and keeps the session in httpOnly cookies. Every /api route except the auth
routes and /api/health requires a valid session. Access tokens are verified locally against the
project's published signing keys (JWKS), or the legacy HS256 secret when one is configured, and
refreshed transparently with the refresh token.

Two backends with the same flow: Supabase Auth (ORION_SUPABASE_URL set), or self-hosted (LocalAuth:
ORION_AUTH_SECRET set; password hashes live in app_users). Neither set: sign-in is off (tests, local use).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from orion.settings import Settings

log = logging.getLogger("orion.auth")

ACCESS_COOKIE = "orion_at"
REFRESH_COOKIE = "orion_rt"
OPEN_PATHS = ("/api/auth/", "/api/health")


class AuthError(Exception):
    pass


@dataclass
class Session:
    access_token: str
    refresh_token: str
    expires_in: int
    user_id: str
    email: str


def password_problem(pw: str) -> str | None:
    """OpenAlgo's rule: at least 8 characters with upper and lower case, a digit and a symbol."""
    if len(pw) < 8:
        return "Password must be at least 8 characters"
    if not re.search(r"[A-Z]", pw) or not re.search(r"[a-z]", pw):
        return "Password needs upper- and lower-case letters"
    if not re.search(r"\d", pw):
        return "Password needs a number"
    if not re.search(r"[^A-Za-z0-9]", pw):
        return "Password needs a symbol"
    return None


class SupabaseAuth:
    """The few Supabase Auth (GoTrue) calls Orion needs."""

    def __init__(self, url: str, anon_key: str, service_key: str, jwt_secret: str = ""):
        self.url = url.rstrip("/")
        self.anon_key = anon_key
        self.service_key = service_key
        self.jwt_secret = jwt_secret
        self._jwks = jwt.PyJWKClient(f"{self.url}/auth/v1/.well-known/jwks.json", cache_keys=True, lifespan=3600)
        self._http = httpx.Client(timeout=10)

    def _post(self, path: str, body: dict, key: str, bearer: str | None = None) -> dict:
        r = self._http.post(f"{self.url}/auth/v1{path}", json=body,
                            headers={"apikey": key, "Authorization": f"Bearer {bearer or key}"})
        if r.status_code >= 400:
            try:
                msg = r.json().get("msg") or r.json().get("error_description") or r.json().get("message")
            except ValueError:
                msg = r.text[:200]
            raise AuthError(msg or f"Supabase Auth error {r.status_code}")
        return r.json() if r.content else {}

    def create_user(self, email: str, password: str, username: str) -> str:
        data = self._post("/admin/users", {"email": email, "password": password, "email_confirm": True,
                                           "user_metadata": {"username": username, "app": "orion"}},
                          self.service_key)
        return data["id"]

    @staticmethod
    def _session(data: dict) -> Session:
        return Session(data["access_token"], data["refresh_token"], int(data.get("expires_in", 3600)),
                       data["user"]["id"], data["user"]["email"])

    def password_login(self, email: str, password: str) -> Session:
        return self._session(self._post("/token?grant_type=password", {"email": email, "password": password},
                                        self.anon_key))

    def refresh(self, refresh_token: str) -> Session:
        return self._session(self._post("/token?grant_type=refresh_token", {"refresh_token": refresh_token},
                                        self.anon_key))

    def logout(self, access_token: str) -> None:
        try:
            self._post("/logout", {}, self.anon_key, bearer=access_token)
        except (AuthError, httpx.HTTPError):
            pass

    def verify(self, token: str) -> dict:
        """The token's claims, or AuthError. ES256/RS256 via JWKS; HS256 with the legacy secret."""
        try:
            alg = jwt.get_unverified_header(token).get("alg")
            if alg == "HS256":
                if not self.jwt_secret:
                    raise AuthError("HS256 token but no JWT secret configured")
                return jwt.decode(token, self.jwt_secret, algorithms=["HS256"], audience="authenticated")
            key = self._jwks.get_signing_key_from_jwt(token).key
            return jwt.decode(token, key, algorithms=["ES256", "RS256"], audience="authenticated")
        except jwt.ExpiredSignatureError as e:
            raise AuthError("expired") from e
        except (jwt.PyJWTError, httpx.HTTPError) as e:
            raise AuthError(str(e)) from e


class LocalAuth:
    """Sign-in without Supabase: scrypt password hashes in app_users, HS256 tokens signed with
    ORION_AUTH_SECRET. Signing out bumps the user's session_version, revoking every token."""

    ACCESS_S = 3600
    REFRESH_S = 30 * 24 * 3600

    def __init__(self, engine, secret: str):
        if len(secret) < 32:
            raise ValueError("ORION_AUTH_SECRET must be at least 32 characters")
        self.engine, self.secret = engine, secret

    @staticmethod
    def password_hash(password: str) -> str:
        import base64
        import hashlib
        import os
        salt = os.urandom(16)
        h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return "scrypt$16384$8$1$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()

    @staticmethod
    def _check(password: str, stored: str | None) -> bool:
        import base64
        import hashlib
        import hmac
        try:
            algo, n, r, p, salt, h = (stored or "").split("$")
            if algo != "scrypt":
                return False
            got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                                 dklen=len(base64.b64decode(h)))
            return hmac.compare_digest(got, base64.b64decode(h))
        except (ValueError, TypeError):
            return False

    def create_user(self, email: str, password: str, username: str) -> str:
        import uuid
        return str(uuid.uuid4())

    def _row(self, where: str, value: str) -> dict | None:
        with self.engine.connect() as c:
            row = c.execute(text(f"select id::text as id, email, password_hash, session_version from app_users "
                                 f"where {where}"), {"v": value}).mappings().one_or_none()
        return dict(row) if row else None

    def _issue(self, row: dict) -> Session:
        now = int(time.time())
        base = {"sub": row["id"], "sv": row["session_version"], "aud": "authenticated", "iat": now}
        at = jwt.encode({**base, "typ": "access", "exp": now + self.ACCESS_S}, self.secret, algorithm="HS256")
        rt = jwt.encode({**base, "typ": "refresh", "exp": now + self.REFRESH_S}, self.secret, algorithm="HS256")
        return Session(at, rt, self.ACCESS_S, row["id"], row["email"])

    def password_login(self, email: str, password: str) -> Session:
        row = self._row("lower(email) = lower(:v)", email)
        if row is None:
            self._check(password, "scrypt$16384$8$1$AAAAAAAAAAAAAAAAAAAAAA==$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
            raise AuthError("invalid login")
        if not self._check(password, row["password_hash"]):
            raise AuthError("invalid login")
        return self._issue(row)

    def _decode(self, token: str, typ: str) -> dict:
        try:
            claims = jwt.decode(token, self.secret, algorithms=["HS256"], audience="authenticated")
        except jwt.ExpiredSignatureError as e:
            raise AuthError("expired") from e
        except jwt.PyJWTError as e:
            raise AuthError(str(e)) from e
        if claims.get("typ") != typ:
            raise AuthError("wrong token type")
        row = self._row("id = cast(:v as uuid)", claims.get("sub") or "00000000-0000-0000-0000-000000000000")
        if row is None or row["session_version"] != claims.get("sv"):
            raise AuthError("session ended")
        return claims

    def verify(self, token: str) -> dict:
        return self._decode(token, "access")

    def refresh(self, refresh_token: str) -> Session:
        claims = self._decode(refresh_token, "refresh")
        return self._issue(self._row("id = cast(:v as uuid)", claims["sub"]))

    def logout(self, access_token: str) -> None:
        try:
            sub = self._decode(access_token, "access")["sub"]
        except AuthError:
            return
        with self.engine.begin() as c:
            c.execute(text("update app_users set session_version = session_version + 1 where id = cast(:i as uuid)"),
                      {"i": sub})


def auth_from_settings(s: Settings, engine=None) -> SupabaseAuth | LocalAuth | None:
    """Supabase Auth when a Supabase URL is set; else local sign-in when ORION_AUTH_SECRET is set; else off."""
    if s.supabase_url:
        return SupabaseAuth(s.supabase_url, s.supabase_anon_key, s.supabase_service_key.get_secret_value(),
                            s.supabase_jwt_secret.get_secret_value())
    if s.auth_secret.get_secret_value():
        return LocalAuth(engine, s.auth_secret.get_secret_value())
    return None


# ------------------------------------------------------------------ helpers --


class _RateLimit:
    """Failed sign-ins per client: at most `limit` per `window` seconds."""

    def __init__(self, limit: int = 5, window: float = 300):
        self.limit, self.window = limit, window
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def blocked(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < self.window]
            self._hits[key] = hits
            return len(hits) >= self.limit

    def fail(self, key: str) -> None:
        with self._lock:
            self._hits.setdefault(key, []).append(time.monotonic())

    def clear(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?")


def _secure(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def set_session_cookies(response: Response, request: Request, s: Session) -> None:
    common = {"httponly": True, "secure": _secure(request), "samesite": "lax", "path": "/"}
    response.set_cookie(ACCESS_COOKIE, s.access_token, max_age=s.expires_in, **common)
    response.set_cookie(REFRESH_COOKIE, s.refresh_token, max_age=30 * 24 * 3600, **common)


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie(REFRESH_COOKIE, path="/")


def _users(request: Request) -> list[dict[str, Any]]:
    with request.app.state.engine.connect() as c:
        return [dict(r) for r in c.execute(text("select id, username, email from app_users")).mappings()]


def _activity(request: Request, action: str, who: str, details: dict | None = None) -> None:
    import json
    with request.app.state.engine.begin() as c:
        c.execute(text("insert into activity_log (actor_type, actor_id, action, entity_kind, entity_key, details) "
                       "values ('user', :w, :a, 'auth', :w, cast(:d as jsonb))"),
                  {"w": who, "a": action, "d": json.dumps(details or {})})


# ------------------------------------------------------------------ routes ---


class SetupBody(BaseModel):
    username: str = Field(pattern=r"^[A-Za-z0-9_.-]{3,32}$")
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)
    password: str = Field(min_length=8, max_length=128)


class LoginBody(BaseModel):
    login: str = Field(min_length=3, max_length=254, description="Email or username")
    password: str = Field(min_length=1, max_length=128)


def auth_router() -> APIRouter:
    r = APIRouter(prefix="/auth")
    limiter = _RateLimit()

    @r.get("/status")
    def status(request: Request):
        auth = request.app.state.auth
        if auth is None:
            return {"enabled": False, "needs_setup": False, "user": None}
        user = getattr(request.state, "user", None) or _user_from_cookies(request)
        refreshed: Session | None = None
        if user is None and request.cookies.get(REFRESH_COOKIE):
            # The 1-hour access cookie is gone but the 30-day refresh token may still be good: renew the
            # session here, or every app open after an idle hour would land on the sign-in screen.
            try:
                refreshed = auth.refresh(request.cookies[REFRESH_COOKIE])
                user = _known_user(request, refreshed.user_id)
            except (AuthError, httpx.HTTPError):
                user = None
        resp = JSONResponse({"enabled": True, "needs_setup": not _users(request), "user": user})
        if refreshed is not None and user is not None:
            set_session_cookies(resp, request, refreshed)
        return resp

    @r.post("/setup")
    def setup(body: SetupBody, request: Request):
        auth = request.app.state.auth
        if auth is None:
            raise HTTPException(400, "Sign-in is not configured on this server")
        with request.app.state.engine.begin() as c:
            c.execute(text("select pg_advisory_xact_lock(4242)"))  # one setup at a time
            if c.execute(text("select count(*) from app_users")).scalar_one():
                raise HTTPException(409, "Setup is already complete. Sign in instead.")
            problem = password_problem(body.password)
            if problem:
                raise HTTPException(422, problem)
            try:
                uid = auth.create_user(body.email.lower(), body.password, body.username)
            except AuthError as e:
                raise HTTPException(400, f"Could not create the account: {e}") from e
            pw_hash = auth.password_hash(body.password) if isinstance(auth, LocalAuth) else None
            c.execute(text("insert into app_users (id, username, email, password_hash) values (:i, :u, :e, :h)"),
                      {"i": uid, "u": body.username, "e": body.email.lower(), "h": pw_hash})
        _activity(request, "auth.setup", body.username)
        session = auth.password_login(body.email.lower(), body.password)
        resp = JSONResponse({"ok": True, "user": {"username": body.username, "email": body.email.lower()}})
        set_session_cookies(resp, request, session)
        return resp

    @r.post("/login")
    def login(body: LoginBody, request: Request):
        auth = request.app.state.auth
        if auth is None:
            raise HTTPException(400, "Sign-in is not configured on this server")
        ip = _client_ip(request)
        if limiter.blocked(ip):
            raise HTTPException(429, "Too many failed sign-ins. Try again in a few minutes.")
        users = _users(request)
        if not users:
            raise HTTPException(409, "Setup has not been done yet")
        ident = body.login.strip().lower()
        user = next((u for u in users if u["email"].lower() == ident or u["username"].lower() == ident), None)
        try:
            if user is None:
                raise AuthError("unknown user")
            session = auth.password_login(user["email"], body.password)
        except AuthError:
            limiter.fail(ip)
            _activity(request, "auth.login_failed", body.login[:64], {"ip": ip})
            raise HTTPException(401, "Wrong username/email or password") from None
        limiter.clear(ip)
        with request.app.state.engine.begin() as c:
            c.execute(text("update app_users set last_login_at = now() where id = :i"), {"i": user["id"]})
        _activity(request, "auth.login", user["username"], {"ip": ip})
        resp = JSONResponse({"ok": True, "user": {"username": user["username"], "email": user["email"]}})
        set_session_cookies(resp, request, session)
        return resp

    @r.post("/logout")
    def logout(request: Request):
        auth = request.app.state.auth
        token = request.cookies.get(ACCESS_COOKIE)
        if auth is not None and token:
            auth.logout(token)
        resp = JSONResponse({"ok": True})
        clear_session_cookies(resp)
        return resp

    return r


def _user_from_cookies(request: Request) -> dict | None:
    auth: SupabaseAuth = request.app.state.auth
    token = request.cookies.get(ACCESS_COOKIE)
    if not token:
        return None
    try:
        claims = auth.verify(token)
    except AuthError:
        return None
    return _known_user(request, claims.get("sub"))


def _known_user(request: Request, uid: str | None) -> dict | None:
    if not uid:
        return None
    with request.app.state.engine.connect() as c:
        row = c.execute(text("select username, email from app_users where id = cast(:i as uuid)"),
                        {"i": uid}).mappings().one_or_none()
    return dict(row) if row else None


async def require_session(request: Request, call_next):
    """HTTP middleware: API routes need a signed-in administrator. Pages and assets stay public (the SPA
    shows the sign-in screen); only data is protected."""
    auth = request.app.state.auth
    path = request.url.path
    # /api/widget authenticates with its own read-only key (see orion.api.widget).
    if auth is None or not path.startswith("/api/") or path.startswith(OPEN_PATHS) or path == "/api/widget":
        return await call_next(request)

    refreshed: Session | None = None
    user = None
    token = request.cookies.get(ACCESS_COOKIE)
    try:
        if not token:
            raise AuthError("no session")
        user = _known_user(request, auth.verify(token).get("sub"))
    except AuthError:
        rt = request.cookies.get(REFRESH_COOKIE)
        if rt:
            try:
                refreshed = auth.refresh(rt)
                user = _known_user(request, refreshed.user_id)
            except (AuthError, httpx.HTTPError):
                user = None
    if user is None:
        resp = JSONResponse(status_code=401, content={"error": "Sign in required"})
        clear_session_cookies(resp)
        return resp
    request.state.user = user
    response = await call_next(request)
    if refreshed is not None:
        set_session_cookies(response, request, refreshed)
    return response
