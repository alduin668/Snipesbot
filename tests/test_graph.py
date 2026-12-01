"""The SQL graph must agree with the Python matrix it replaces for the Graph tab."""
import pytest

from snipesbot.analysis.stats import Stats
from snipesbot.models import Entry, FileRef, Kind, new_id
from snipesbot.web import create_app
from conftest import ALICE, BOB, CAROL, CHANNEL

H = {"X-Requested-With": "snipesbot"}
_n = iter(range(1, 10_000))


def snipe(env, sniper, victims, kind=Kind.SNIPE, **kw):
    ts = f"{1788000000 + next(_n) * 100}.000100"
    return env.store.entries.insert(Entry(
        id=new_id(), kind=kind, sniper=sniper, sniped=tuple(victims), channel=CHANNEL, message_ts=ts,
        file=FileRef("F" + ts[:8], "a.jpg", "image/jpeg"), created_at=1.0, **kw))


@pytest.fixture
def client(env, no_download):
    app = create_app(env)
    app.testing = True
    return app.test_client()


def seed(env):
    snipe(env, ALICE, [BOB])
    snipe(env, ALICE, [BOB, CAROL])            # one photo, two victims
    snipe(env, BOB, [ALICE])
    snipe(env, CAROL, [BOB], kind=Kind.SNOPE)  # not a snipe
    snipe(env, CAROL, [ALICE], kind=Kind.LIKELY_SNIPE)
    snipe(env, BOB, [BOB])                     # self-snipe is ignored
    gone = snipe(env, CAROL, [ALICE])
    env.store.entries.update(gone.id, deleted_at=5.0)


def test_coded_cells_and_totals_come_from_sql(env):
    seed(env)
    m = env.store.graph.matrix("coded")
    assert m["cells"] == {ALICE: {BOB: 2, CAROL: 1}, BOB: {ALICE: 1}}
    assert m["row_totals"] == {ALICE: 3, BOB: 1}
    assert m["col_totals"] == {BOB: 2, CAROL: 1, ALICE: 1}


def test_coded_matches_the_python_matrix(env):
    seed(env)
    py = Stats(env).coded_matrix()
    sql = env.store.graph.matrix("coded")
    py_cells = {s: {v: n for v, n in row.items() if v != s} for s, row in py["cells"].items()}
    assert sql["cells"] == {s: r for s, r in py_cells.items() if r}


def test_do_not_snipe_victims_are_dropped(env):
    snipe(env, ALICE, [BOB, CAROL])
    env.store.dns.add(CAROL)
    assert env.store.graph.matrix("coded")["cells"] == {ALICE: {BOB: 1}}


def test_true_adds_the_manual_matrix_and_matches_stats(env):
    seed(env)
    env.store.scoring.set_cell(ALICE, BOB, 3)       # missed snipes
    env.store.scoring.set_cell(BOB, ALICE, -1)      # over-count cancels the one coded snipe
    env.store.scoring.set_cell(CAROL, BOB, 2)       # a pair with no coded snipes
    m = env.store.graph.matrix("true")
    assert m["cells"] == {ALICE: {BOB: 5, CAROL: 1}, CAROL: {BOB: 2}}
    py = Stats(env).true_matrix()
    assert m["cells"] == {s: r for s, r in py["cells"].items()}
    assert m["row_totals"] == {s: py["row_totals"][s] for s in m["row_totals"]}


def test_endpoint_shape_orphans_and_unknown_view(env, client):
    seed(env)
    env.store.scoring.set_adjustment("UORPHAN01", 2)   # on the roster, but no links
    d = client.get("/api/graph/coded").get_json()
    assert d["cells"] == {ALICE: {BOB: 2, CAROL: 1}, BOB: {ALICE: 1}}
    ids = [u["id"] for u in d["users"]]
    assert ids[0] == ALICE and "UORPHAN01" in ids          # biggest sniper first; orphan still listed
    assert d["row_totals"][ALICE] == 3 and d["col_totals"]["UORPHAN01"] == 0
    assert set(d) >= {"users", "row_totals", "col_totals", "cells"}
    assert client.get("/api/graph/manual").status_code == 404
