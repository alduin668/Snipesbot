"""Live log, status, export and the Maintenance tab."""
from __future__ import annotations

from datetime import datetime

from flask import Blueprint, Response, current_app, jsonify, request

from ...services import exports, maintenance, season_report, sync as sync_service
from ...store import Busy
from ..deps import env
from ..serializers import ViewContext, entry_view

bp = Blueprint("system", __name__)


def _activity() -> dict:
    """What's running: a task started from this webapp, and/or a sync somebody else
    (the bot's scheduled pass, the CLI) is running right now."""
    holder = env().store.locks.holder(sync_service.LOCK_NAME)
    return {"running": current_app.config["RUNNER"].current(),
            "external_sync": bool(holder and not holder["mine"])}


@bp.get("/status")
def status():
    e = env()
    last = e.store.settings.get(sync_service.WATERMARK_KEY)
    return jsonify({
        "activity": _activity(),
        "season": e.cfg.season_name,
        "entries": e.store.entries.count(),
        "needs_review": e.store.entries.count_needs_review(),
        "last_sync": datetime.fromtimestamp(last, e.cfg.tz).isoformat(timespec="seconds") if last else None,
    })


@bp.get("/log")
def log():
    """Newest entries first, for the Live Log tab."""
    e = env()
    try:
        limit = max(1, min(5000, int(request.args.get("limit", 1000))))
    except ValueError:
        limit = 1000
    rows = e.store.entries.find(limit=limit)
    ctx = ViewContext.build(e, rows)
    return jsonify({"rows": [entry_view(ctx, x) for x in rows], "total": e.store.entries.count()})


@bp.get("/export.xlsx")
def export_xlsx():
    return Response(
        exports.build_xlsx(env()),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="snipes_log.xlsx"'},
    )


@bp.get("/database.sqlite")
def download_database():
    """A consistent snapshot of the SQLite database (safe while the bot is writing)."""
    import os, sqlite3, tempfile, time as _time
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        dest = sqlite3.connect(tmp)
        try:
            env().store.db.conn().backup(dest)
        finally:
            dest.close()
        with open(tmp, "rb") as f:
            data = f.read()
    finally:
        os.unlink(tmp)
    season = f"{env().cfg.season_name}-" if env().read_only else ""
    name = "snipesbot-%s%s.db" % (season, _time.strftime("%Y%m%d-%H%M"))
    return Response(data, mimetype="application/vnd.sqlite3",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@bp.get("/season-report.html")
def season_report_page():
    """The season-end report, built fresh. ?download=1 saves it instead of showing it."""
    e = env()
    page = season_report.build(e, request.args.get("title") or (
        f"Snipes season report \u2014 {e.cfg.season_name}" if e.read_only else "Snipes season report"))
    filename = f"season_report_{e.cfg.season_name}.html" if e.read_only else "season_report.html"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'} if request.args.get("download") else {}
    return Response(page, mimetype="text/html", headers=headers)


@bp.get("/maintenance/status")
def maintenance_status():
    return jsonify(_activity())


@bp.get("/maintenance/tasks")
def tasks():
    return jsonify({k: {"label": t.label, "description": t.description, "dangerous": t.dangerous,
                        "params": [{"name": p.name, "label": p.label, "kind": p.kind, "help": p.help} for p in t.params]}
                    for k, t in maintenance.TASKS.items() if not t.hidden})


@bp.post("/maintenance/<key>/run")
def run_task(key):
    runner = current_app.config["RUNNER"]
    try:
        run_id = runner.start(key, request.get_json(silent=True) or {})
    except KeyError:
        return jsonify({"error": "unknown task"}), 404
    except Busy as exc:
        return jsonify({"error": str(exc)}), 409
    return jsonify({"run_id": run_id})


@bp.get("/maintenance/runs/<run_id>")
def run_status(run_id):
    run = current_app.config["RUNNER"].get(run_id)
    return jsonify(run) if run else (jsonify({"error": "unknown run"}), 404)
