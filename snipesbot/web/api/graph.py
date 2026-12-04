"""Graph tab: who sniped whom, aggregated in SQL (see store/graph.py)."""
from __future__ import annotations

from flask import Blueprint, jsonify

from ...services import people, roster
from ...store.graph import VIEWS
from ..deps import env

bp = Blueprint("graph", __name__)


@bp.get("/graph/<view>")
def graph(view):
    """Same shape as /matrix/<view> (users, row_totals, col_totals, cells) so the two
    tabs agree, but the counting happens in the database. `users` is the snipes-channel
    roster -- people with no links are still listed so the tab can show or hide them."""
    if view not in VIEWS:
        return jsonify({"error": "unknown graph view"}), 404
    e = env()
    m = e.store.graph.matrix(view)
    linked = set(m["row_totals"]) | set(m["col_totals"])
    ids = roster.roster_ids(e, linked)
    people.ensure_names(e, ids, limit=40)
    names = e.store.names.all()
    order = sorted(ids, key=lambda u: (-m["row_totals"].get(u, 0), people.display(u, names).lower()))
    return jsonify({
        "view": view,
        "users": [{"id": u, "display": people.display(u, names)} for u in order],
        "row_totals": {u: m["row_totals"].get(u, 0) for u in order},
        "col_totals": {u: m["col_totals"].get(u, 0) for u in order},
        "cells": m["cells"],
    })
