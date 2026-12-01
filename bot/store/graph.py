"""The network graph, straight from SQL.

Entries keep their victims as a JSON array in `entries.sniped`, so SQLite's
json_each() unpacks them into one row per (sniper, victim) and GROUP BY does the
counting -- no loading every entry into Python the way the matrix does.

Two views, matching the Matrix tab:
  coded  confirmed snipes only (do-not-snipe victims dropped, like Stats)
  true   coded + the manual matrix (positive = missed snipe, negative = over-count)

Self-snipes are left out of both: a bubble linking to itself says nothing.
"""
from __future__ import annotations

from ..db import Database

_CODED = """
    SELECT e.sniper AS sniper, j.value AS victim, COUNT(*) AS n
    FROM entries e, json_each(e.sniped) j
    WHERE e.deleted_at IS NULL
      AND e.kind = 'snipe'
      AND e.sniper != j.value
      AND j.value NOT IN (SELECT user_id FROM dns_users)
    GROUP BY e.sniper, j.value
"""

_CELLS = {
    "coded": f"""
        WITH cells AS ({_CODED})
    """,
    "true": f"""
        WITH coded AS ({_CODED}),
        merged AS (
            SELECT sniper, victim, n FROM coded
            UNION ALL
            SELECT sniper, victim, value FROM manual_matrix WHERE sniper != victim
        ),
        cells AS (
            SELECT sniper, victim, SUM(n) AS n FROM merged
            GROUP BY sniper, victim HAVING SUM(n) != 0
        )
    """,
}

VIEWS = tuple(_CELLS)


class GraphStore:
    def __init__(self, db: Database):
        self.db = db

    def matrix(self, view: str) -> dict:
        """{'cells': {sniper: {victim: n}}, 'row_totals': {...}, 'col_totals': {...}}"""
        cte = _CELLS[view]                      # KeyError for an unknown view; callers check VIEWS first
        cells: dict = {}
        for r in self.db.query(f"{cte} SELECT sniper, victim, n FROM cells"):
            cells.setdefault(r["sniper"], {})[r["victim"]] = r["n"]
        rows = {r["id"]: r["n"] for r in self.db.query(f"{cte} SELECT sniper AS id, SUM(n) AS n FROM cells GROUP BY sniper")}
        cols = {r["id"]: r["n"] for r in self.db.query(f"{cte} SELECT victim AS id, SUM(n) AS n FROM cells GROUP BY victim")}
        return {"cells": cells, "row_totals": rows, "col_totals": cols}
