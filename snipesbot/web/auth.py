"""
Authentication, roles and CSRF protection for the web UI.

Three roles, each with its own password (WEBAPP_VIEWER_PASSWORD, WEBAPP_REVIEWER_PASSWORD,
WEBAPP_ADMIN_PASSWORD). One login page, one password box: whichever role's password you type is the
role you get (the highest, if two roles share a password). A signed, HttpOnly cookie remembers it.

  viewer    read-only: Search, Analysis, Matrix, Graph, the season recap, the database download
  reviewer  everything a viewer can do, plus classify, Special, Do Not Snipe, scoring edits, Compare
  admin     everything, including the Maintenance tab (sync, self-test... the scripts)

Rules of thumb used below:
  * the viewer endpoints are an explicit allowlist (VIEWER_READS);
  * /api/maintenance/* needs admin;
  * every other API route needs a reviewer, so a new endpoint is never open to viewers by accident.

With no passwords configured at all nobody has to log in and everyone is an admin (local use).
Other protections:
  * binding to a non-loopback address with no passwords refuses to start
    (override with WEBAPP_ALLOW_INSECURE=1 if you really are on a trusted network);
  * every state-changing request must carry `X-Requested-With: snipesbot`,
    which a cross-site page can't add without a CORS preflight we never grant.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import re
import time
from typing import Optional

from flask import Flask, g, jsonify, redirect, render_template, request

from ..config import Config, ConfigError

CSRF_HEADER = ("X-Requested-With", "snipesbot")
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

VIEWER, REVIEWER, ADMIN = 1, 2, 3
LEVELS = {"viewer": VIEWER, "reviewer": REVIEWER, "admin": ADMIN}
_NAMES = {v: k for k, v in LEVELS.items()}

# What a viewer may read. (Everything else needs a reviewer; /api/maintenance/ needs an admin.)
VIEWER_READS = re.compile(
    r"^(/|/api/(session|status|users|seasons|files/[^/]+|graph/[^/]+|matrix/(coded|manual|true)"
    r"|analysis|analysis/logic|season-report\.html|database\.sqlite"
    r"|entries|entries/[^/]+/(context|replies)))$")
ADMIN_ONLY = re.compile(r"^/api/maintenance(/|$)")
_PUBLIC = re.compile(r"^(/login|/static/.+|/api/login|/api/logout)$")

_COOKIE = "snipesbot_session"
_TTL = {"viewer": 30 * 24 * 3600, "reviewer": 7 * 24 * 3600, "admin": 12 * 3600}
_fails: dict = {}                                       # ip -> [count, first_failure_ts]


def is_loopback(host: str) -> bool:
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def passwords(cfg: Config) -> dict:
    """role -> password, for the roles that have one."""
    found = {"viewer": cfg.webapp_viewer_password, "reviewer": cfg.webapp_reviewer_password,
             "admin": cfg.webapp_admin_password}
    return {role: pw for role, pw in found.items() if pw}


def check_startup(cfg: Config, environ=os.environ) -> None:
    if passwords(cfg) or is_loopback(cfg.webapp_host):
        return
    if environ.get("WEBAPP_ALLOW_INSECURE") == "1":
        return
    raise ConfigError(
        f"Refusing to serve an unauthenticated web UI on {cfg.webapp_host}. Set WEBAPP_ADMIN_PASSWORD "
        f"(and WEBAPP_REVIEWER_PASSWORD / WEBAPP_VIEWER_PASSWORD for the other roles), bind "
        f"WEBAPP_HOST=127.0.0.1 (and tunnel in), or set WEBAPP_ALLOW_INSECURE=1 to accept the risk.")


def required_level(method: str, path: str) -> int:
    if ADMIN_ONLY.match(path):
        return ADMIN
    if method in ("GET", "HEAD") and VIEWER_READS.match(path):
        return VIEWER
    return REVIEWER


def can_edit() -> bool:
    """True when the current visitor may change data (a reviewer or an admin)."""
    return g.get("level", ADMIN) >= REVIEWER


def make_token(role: str, secret: str, expires: int) -> str:
    # The key is derived from the role's password, so changing a password revokes its old cookies.
    key = hashlib.sha256((f"snipesbot-{role}|" + secret).encode()).digest()
    return f"{role}.{expires}.{hmac.new(key, f'{role}|{expires}'.encode(), hashlib.sha256).hexdigest()}"


def role_from_cookie(cfg: Config, value, now=None) -> Optional[str]:
    """The role a cookie proves, or None if it is missing, forged, expired or its password changed."""
    try:
        role, expires, _sig = (value or "").split(".", 2)
        expires = int(expires)
    except ValueError:
        return None
    secret = passwords(cfg).get(role)
    if not secret or expires <= (now or time.time()):
        return None
    return role if hmac.compare_digest(value.encode(), make_token(role, secret, expires).encode()) else None


def role_for_password(cfg: Config, given: str) -> Optional[str]:
    """The highest role whose password matches (every password is compared, none short-circuits)."""
    best = None
    for role, secret in passwords(cfg).items():
        if hmac.compare_digest(given.encode(), secret.encode()) and (best is None or LEVELS[role] > LEVELS[best]):
            best = role
    return best


def install(app: Flask, cfg: Config) -> None:
    def client_key() -> str:
        return (request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr or "?")

    @app.before_request
    def guard():
        login_required = bool(passwords(cfg))
        role = role_from_cookie(cfg, request.cookies.get(_COOKIE)) if login_required else "admin"
        g.role, g.level = role, LEVELS.get(role, 0)
        if request.method not in _SAFE_METHODS and request.headers.get(CSRF_HEADER[0]) != CSRF_HEADER[1]:
            return jsonify({"error": "missing X-Requested-With header"}), 403
        if _PUBLIC.match(request.path):
            return None
        if role is None:
            if request.path.startswith("/api/"):
                return jsonify({"error": "login required"}), 401
            return redirect("/login")
        if g.level < required_level(request.method, request.path):
            return jsonify({"error": f"{_NAMES[required_level(request.method, request.path)]} access required"}), 403
        return None

    @app.get("/login")
    def login_page():
        if not passwords(cfg) or role_from_cookie(cfg, request.cookies.get(_COOKIE)):
            return redirect("/")
        return render_template("login.html")

    @app.get("/api/session")
    def session():
        return jsonify({"role": g.role, "login_required": bool(passwords(cfg))})

    @app.post("/api/login")
    def login():
        key, now = client_key(), time.time()
        count, first = _fails.get(key, [0, now])
        if now - first > 300:
            count, first = 0, now
        if count >= 5:
            return jsonify({"error": "too many wrong tries; wait a few minutes"}), 429
        given = str((request.get_json(silent=True) or {}).get("password") or "")
        role = role_for_password(cfg, given) if given else None
        if role is None:
            _fails[key] = [count + 1, first]
            return jsonify({"error": "wrong password"}), 401
        _fails.pop(key, None)
        resp = jsonify({"role": role})
        https = request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"
        resp.set_cookie(_COOKIE, make_token(role, passwords(cfg)[role], int(now) + _TTL[role]),
                        max_age=_TTL[role], httponly=True, samesite="Strict", secure=https)
        return resp

    @app.post("/api/logout")
    def logout():
        resp = jsonify({"ok": True})
        resp.delete_cookie(_COOKIE)
        return resp
