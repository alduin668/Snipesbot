"""Seasons: the list every role can browse, and starting a new one (admin, under Maintenance)."""
from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from ... import seasons as season_registry
from ...services import seasons as season_service
from ...store import Busy
from ..deps import base_env

bp = Blueprint("seasons", __name__)


@bp.get("/seasons")
def list_seasons():
    """Every season whose files are on this server, newest first. Feeds the Season menus."""
    base = base_env()
    base.refresh_season()
    snap = base.snapshot()
    out = []
    for s in snap.newest_first():
        if not season_registry.apply_to_cfg(base.cfg, s).db_path.exists():
            continue                                    # listed but its files are gone: don't offer a dead choice
        out.append({"name": s.name, "start": s.start.isoformat(), "end": s.end.isoformat() if s.end else None,
                    "closed": s.closed, "active": s.name == snap.current.name})
    return jsonify({"active": snap.current.name, "seasons": out})


# ---- admin only: /api/maintenance/* needs the admin role (see auth.ADMIN_ONLY) ------------------------------

def _body() -> dict:
    body = request.get_json(silent=True) or {}
    return {"name": str(body.get("name") or "").strip(), "start": str(body.get("start") or "").strip(),
            "keep_dns": bool(body.get("keep_dns", True)), "skip_sync": bool(body.get("skip_sync")), "confirm": str(body.get("confirm") or "")}


@bp.get("/maintenance/seasons/current")
def current():
    return jsonify(season_service.current_card(base_env()))


@bp.post("/maintenance/seasons/preview")
def preview():
    b = _body()
    return jsonify(season_service.preview(base_env(), b["name"], b["start"], b["keep_dns"], b["skip_sync"]))


@bp.post("/maintenance/seasons/apply")
def apply():
    """Starts the job (progress shows in the header pill, like a sync). The new season's name must be
    typed back as `confirm`: this closes the current season."""
    b = _body()
    plan = season_service.preview(base_env(), b["name"], b["start"], b["keep_dns"], b["skip_sync"])
    if not plan["ok"]:
        return jsonify({"error": " ".join(plan["errors"])}), 400
    if b["confirm"].strip() != b["name"]:
        return jsonify({"error": "Type the new season's name exactly to confirm."}), 400
    try:
        run_id = current_app.config["RUNNER"].start("new_season", {"name": b["name"], "start": b["start"], "keep_dns": b["keep_dns"],
                                                                      "skip_sync": b["skip_sync"]})
    except Busy as exc:
        return jsonify({"error": str(exc)}), 409
    return jsonify({"run_id": run_id})
