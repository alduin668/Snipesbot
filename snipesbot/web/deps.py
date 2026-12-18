"""Access to the shared Env from request handlers."""
from urllib.parse import quote

from flask import abort, current_app, g, jsonify, make_response, request

from ..env import Env


def base_env() -> Env:
    """The live Env: always the active season."""
    return current_app.config["ENV"]


def _refuse(message: str, status: int):
    abort(make_response(jsonify({"error": message}), status))


def requested_season() -> str:
    return (request.args.get("season") or "").strip()


def env(allow_all: bool = False) -> Env:
    """The Env for this request: the active season, or -- for a GET that carries `?season=NAME` --
    that closed season, opened read-only. `?season=all` is only meaningful to the few endpoints that
    pass `allow_all=True` (they loop over `all_envs()` themselves); anywhere else it is refused."""
    cached = g.get("_season_env")
    if cached is not None:
        return cached
    base = base_env()
    name, found = requested_season(), base
    if name == "all":
        if not allow_all:
            _refuse("'all seasons' is only available for Search", 400)
    elif name and name != base.cfg.season_name:
        if request.method not in ("GET", "HEAD"):
            _refuse("closed seasons are read-only", 400)
        try:
            found = base.season_view(name)
        except KeyError:
            _refuse(f"unknown season '{name}'", 404)
        except FileNotFoundError:
            _refuse(f"the files for season '{name}' are missing from this server", 404)
    g._season_env = found
    return found


def all_envs() -> list:
    """[(Season, Env)] for every season, newest first (the active one is the live Env)."""
    return base_env().all_seasons()


def season_query(e: Env) -> str:
    """'?season=NAME' for anything served out of a closed season, so a photo or a link keeps
    pointing at the season it came from. Empty for the active season."""
    return f"?season={quote(e.cfg.season_name, safe='')}" if e.read_only else ""
