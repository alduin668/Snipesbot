"""
Authentication and CSRF protection for the admin UI.

The old webapp had neither, listened on 0.0.0.0, and could run scripts that
delete Slack messages. Now:
  * set WEBAPP_PASSWORD to require HTTP Basic auth (any username): the front door, which
    opens the read-only Search and Graph tabs;
  * set WEBAPP_ADMIN_PASSWORD to lock every other tab behind a second password, entered in the
    page (a signed, HttpOnly cookie remembers it for 12 hours);
  * binding to a non-loopback address without a password refuses to start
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

from flask import Flask, Response, g, jsonify, request

from ..config import Config, ConfigError

CSRF_HEADER = ("X-Requested-With", "snipesbot")
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def is_loopback(host: str) -> bool:
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_startup(cfg: Config, environ=os.environ) -> None:
    if cfg.webapp_password or is_loopback(cfg.webapp_host):
        return
    if environ.get("WEBAPP_ALLOW_INSECURE") == "1":
        return
    raise ConfigError(
        f"Refusing to serve an unauthenticated admin UI on {cfg.webapp_host}. Set WEBAPP_PASSWORD, "
        f"bind WEBAPP_HOST=127.0.0.1 (and tunnel in), or set WEBAPP_ALLOW_INSECURE=1 to accept the risk."
    )


# Without the admin password a visitor may only read what Search and Graph call.
_OPEN_READS = re.compile(
    r"^(/|/static/.+|/api/(session|status|users|files/[^/]+|graph/[^/]+|entries|entries/[^/]+/(context|replies)))$")
_QUEUE_FILTERS = ("review", "pending", "manual")        # the Review/Manual queues, not Search
_COOKIE, _TTL = "snipesbot_admin", 12 * 3600
_fails: dict = {}                                       # ip -> [count, first_failure_ts]


def open_to_everyone(method: str, path: str, args) -> bool:
    return (method in ("GET", "HEAD") and bool(_OPEN_READS.match(path))
            and not any(args.get(k) for k in _QUEUE_FILTERS))


def _token(secret: str, expires: int) -> str:
    key = hashlib.sha256(("snipesbot-admin|" + secret).encode()).digest()   # changing the password revokes old cookies
    return f"{expires}.{hmac.new(key, f'admin|{expires}'.encode(), hashlib.sha256).hexdigest()}"


def valid_admin_cookie(secret: str, value, now=None) -> bool:
    try:
        expires = int((value or "").split(".", 1)[0])
    except ValueError:
        return False
    return expires > (now or time.time()) and hmac.compare_digest(value.encode(), _token(secret, expires).encode())


def install(app: Flask, cfg: Config) -> None:
    def challenge():
        return Response("Authentication required", 401, {"WWW-Authenticate": 'Basic realm="SnipesBot"'})

    def client_key() -> str:
        return (request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr or "?")

    @app.before_request
    def guard():
        if cfg.webapp_password:
            supplied = request.authorization.password if request.authorization else None
            if supplied is None or not hmac.compare_digest(supplied.encode(), cfg.webapp_password.encode()):
                return challenge()
        g.admin = (not cfg.webapp_admin_password) or valid_admin_cookie(cfg.webapp_admin_password, request.cookies.get(_COOKIE))
        if request.method not in _SAFE_METHODS and request.headers.get(CSRF_HEADER[0]) != CSRF_HEADER[1]:
            return jsonify({"error": "missing X-Requested-With header"}), 403
        login = request.path in ("/api/admin-login", "/api/admin-logout")
        if not g.admin and not login and not open_to_everyone(request.method, request.path, request.args):
            return jsonify({"error": "admin password required"}), 403
        return None

    @app.get("/api/session")
    def session():
        return jsonify({"role": "admin" if g.admin else "viewer", "admin_protected": bool(cfg.webapp_admin_password)})

    @app.post("/api/admin-login")
    def admin_login():
        if not cfg.webapp_admin_password:
            return jsonify({"role": "admin"})
        key, now = client_key(), time.time()
        count, first = _fails.get(key, [0, now])
        if now - first > 300:
            count, first = 0, now
        if count >= 5:
            return jsonify({"error": "too many wrong tries; wait a few minutes"}), 429
        given = str((request.get_json(silent=True) or {}).get("password") or "")
        if not hmac.compare_digest(given.encode(), cfg.webapp_admin_password.encode()):
            _fails[key] = [count + 1, first]
            return jsonify({"error": "wrong admin password"}), 401
        _fails.pop(key, None)
        resp = jsonify({"role": "admin"})
        https = request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"
        resp.set_cookie(_COOKIE, _token(cfg.webapp_admin_password, int(now) + _TTL), max_age=_TTL,
                        httponly=True, samesite="Strict", secure=https)
        return resp

    @app.post("/api/admin-logout")
    def admin_logout():
        resp = jsonify({"role": "viewer"})
        resp.delete_cookie(_COOKIE)
        return resp
