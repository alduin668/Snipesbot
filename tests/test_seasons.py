"""Seasons: the registry, starting a new season, the hot switch, the start-date guard, browsing old seasons."""
import json
from datetime import date

import pytest

from conftest import ALICE, BOB, CAROL, photo_msg
from snipesbot import seasons
from snipesbot.env import Env
from snipesbot.models import Kind
from snipesbot.seasons import SeasonError
from snipesbot.services import archiver, entries as svc, seasons as season_service
from snipesbot.store import Busy, Store
from snipesbot.web import create_app

H = {"X-Requested-With": "snipesbot"}
TODAY = date(2026, 12, 17)
TS_OLD = "1788000000.000100"          # 2026-08-29: inside the fall season


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(season_service, "_today", lambda env: TODAY)


def add(env, ts, caption="", user=CAROL, kind=None, victim=ALICE):
    msg = photo_msg(ts, user, caption)
    archiver.archive_message(env, msg)
    entry, _ = svc.record_photo(env, msg)
    if entry and kind:
        entry = svc.apply_state(env, entry.id, kind, sniped=[victim] if kind is Kind.SNIPE else ())
    return entry


# ---- the registry ---------------------------------------------------------------------------------------

def test_without_a_registry_there_is_one_season_in_the_original_place(env, cfg):
    snap = env.snapshot()
    assert snap.synthetic and [s.name for s in snap.seasons] == ["2026-fall"]
    assert env.cfg.season_name == "2026-fall" and env.cfg.db_path == cfg.data_dir / "snipesbot.db"
    assert not (cfg.data_dir / "seasons.json").exists()          # nothing is written until a second season exists


@pytest.mark.parametrize("name", ["", "a b", "../x", "x/y", "all", "ALL", "-bad", "x" * 41])
def test_bad_season_names_are_refused(name):
    with pytest.raises(SeasonError):
        seasons.check_name(name)


def test_default_and_suggested_names():
    assert seasons.default_name(date(2026, 8, 15)) == "2026-fall"
    assert seasons.default_name(date(2027, 1, 20)) == "2027-spring"
    snap = seasons.Snapshot(seasons=(seasons.Season("2027-spring", date(2027, 1, 20)),), active="2027-spring")
    assert seasons.suggest_name(snap, date(2027, 2, 1)) == "2027-spring-2"


def test_registry_refuses_unsafe_paths_and_broken_files(tmp_path, cfg):
    reg = seasons.Registry(tmp_path)
    reg.path.write_text(json.dumps({"active": "a", "seasons": [{"name": "a", "start": "2026-08-15", "path": "../elsewhere"}]}))
    with pytest.raises(SeasonError):
        reg.snapshot(cfg)
    reg.path.write_text("{ not json")
    with pytest.raises(SeasonError):
        reg.snapshot(cfg)
    reg.path.write_text(json.dumps({"active": "ghost", "seasons": [{"name": "a", "start": "2026-08-15"}]}))
    with pytest.raises(SeasonError):
        reg.snapshot(cfg)


# ---- preview / validation -----------------------------------------------------------------------------------

def test_preview_explains_the_steps_and_flags_problems(env):
    add(env, TS_OLD, "who is this")                                   # still needs review
    plan = season_service.preview(env, "2027-spring", "2027-01-20")
    assert plan["ok"] and len(plan["steps"]) >= 6
    assert any("still need a decision" in w for w in plan["warnings"])
    assert any("Do Not Snipe" in s for s in plan["steps"])
    assert not season_service.preview(env, "2026-fall", "2027-01-20")["ok"]            # name taken
    assert not season_service.preview(env, "x", "2026-08-15")["ok"]                    # not after the current start
    assert not season_service.preview(env, "x", "soon")["ok"]


# ---- starting a season ---------------------------------------------------------------------------------------

def test_apply_closes_the_old_season_and_starts_a_clean_one(env, cfg, slack, no_download):
    add(env, TS_OLD, f"<@{ALICE}> snipe", kind=Kind.SNIPE)
    env.store.names.set(ALICE, "Alice")
    env.store.dns.add(BOB)
    env.store.scoring.set_adjustment(ALICE, 2)
    env.store.settings.set("dm_review_enabled", True)

    lines = []
    result = season_service.apply(env, "2027-spring", "2027-01-20", progress=lines.append)

    assert result["closed"] == "2026-fall" and result["active"] == "2027-spring"
    assert result["end"] == "2026-12-17"                                  # today: the new season hasn't started
    # the live Env switched
    assert env.cfg.season_name == "2027-spring" and env.cfg.season_start == date(2027, 1, 20)
    assert env.cfg.db_path == cfg.data_dir / "seasons" / "2027-spring" / "snipesbot.db"
    # all-zero, with names and Do Not Snipe carried over
    assert env.store.entries.count() == 0 and env.store.scoring.adjustments() == {}
    assert env.store.archive.count() == 0
    assert env.store.names.get(ALICE) == "Alice" and env.store.dns.list() == [BOB]
    assert env.store.settings.get("dm_review_enabled") is True
    # nothing was lost: the old season is where it was, with its recap saved next to it
    old = Store.open(cfg, readonly=True)
    assert old.entries.count() == 1 and old.scoring.adjustments() == {ALICE: 2}
    assert (cfg.data_dir / "reports" / "season_report.html").read_text().startswith("<!doctype html>")
    assert (cfg.data_dir / "reports" / "snipes_log.xlsx").stat().st_size > 0
    # the registry records both
    snap = seasons.Registry(cfg.data_dir).snapshot(cfg)
    assert snap.active == "2027-spring" and snap.revision == 1
    assert snap.get("2026-fall").closed and snap.get("2026-fall").path == "" and snap.get("2026-fall").end == date(2026, 12, 17)
    assert any("final sync" in line for line in lines)


def test_the_new_dns_list_can_start_empty(env):
    env.store.dns.add(BOB)
    season_service.apply(env, "2027-spring", "2027-01-20", keep_dns=False, progress=lambda _l: None)
    assert env.store.dns.list() == []


def test_a_closed_season_is_read_only(env, cfg):
    add(env, TS_OLD, f"<@{ALICE}> snipe", kind=Kind.SNIPE)
    season_service.apply(env, "2027-spring", "2027-01-20", progress=lambda _l: None)
    old = env.season_view("2026-fall")
    assert old.read_only and old.store.entries.count() == 1
    with pytest.raises(Exception):
        old.store.dns.add(BOB)
    with pytest.raises(Exception):
        old.store.entries.update(old.store.entries.all_active()[0].id, caption="edited")
    assert env.season_view("2027-spring") is env
    with pytest.raises(KeyError):
        env.season_view("nope")


def test_a_failed_final_sync_changes_nothing(env, cfg, slack):
    add(env, TS_OLD, "x")
    slack.fail.add("conversations_history")
    with pytest.raises(Exception):
        season_service.apply(env, "2027-spring", "2027-01-20", progress=lambda _l: None)
    assert env.cfg.season_name == "2026-fall" and not (cfg.data_dir / "seasons.json").exists()
    assert not (cfg.data_dir / "seasons").exists()


def test_two_seasons_cannot_start_at_once(env, cfg):
    other = Store.open(cfg)
    other.locks.acquire(season_service.LOCK_NAME, 60)
    with pytest.raises(Busy):
        season_service.apply(env, "2027-spring", "2027-01-20", progress=lambda _l: None)


def test_a_leftover_folder_from_a_failed_attempt_is_moved_aside_not_reused(env, cfg):
    stale = cfg.data_dir / "seasons" / "2027-spring"
    stale.mkdir(parents=True)
    (stale / "marker.txt").write_text("old attempt")
    season_service.apply(env, "2027-spring", "2027-01-20", progress=lambda _l: None)
    assert not (stale / "marker.txt").exists()
    assert any(p.name.startswith("2027-spring.unused-") for p in (cfg.data_dir / "seasons").iterdir())


# ---- the hot switch: the bot and the webapp are separate processes -----------------------------------------------

def test_another_process_follows_the_switch_without_a_restart(env, cfg, slack):
    bot = Env.create(cfg, slack=slack)                      # "the bot": its own Env over the same data dir
    assert bot.cfg.season_name == "2026-fall"
    season_service.apply(env, "2027-spring", "2027-01-20", progress=lambda _l: None)       # "the webapp"
    bot._last_check = 0                                     # the throttle (2 s) is not what is being tested
    assert bot.refresh_season() is True
    assert bot.cfg.season_name == "2027-spring" and bot.store.db.path == env.store.db.path
    assert bot.refresh_season(force=True) is False          # already there


def test_an_unreadable_registry_is_ignored_by_a_running_process(env, cfg):
    season_service.apply(env, "2027-spring", "2027-01-20", progress=lambda _l: None)
    (cfg.data_dir / "seasons.json").write_text("{ broken")
    env._last_check = 0
    assert env.refresh_season() is False and env.cfg.season_name == "2027-spring"


# ---- start-date protection ---------------------------------------------------------------------------------------

def test_photos_outside_the_season_window_are_ignored(env, no_download):
    season_service.apply(env, "2027-spring", "2027-01-20", progress=lambda _l: None)
    before = photo_msg(TS_OLD, CAROL, f"<@{ALICE}> snipe")                          # last season's photo, still in Slack
    assert env.cfg.season_accepts(TS_OLD) is False
    archiver.archive_message(env, before)
    assert svc.record_photo(env, before) == (None, False)
    assert env.store.entries.count() == 0
    during = photo_msg("1801000000.000100", CAROL, f"<@{ALICE}> snipe")
    assert env.cfg.season_accepts("1801000000.000100") is True
    assert svc.record_photo(env, during)[1] is True


def test_a_closed_seasons_end_date_is_enforced_too(cfg):
    closed = cfg.with_(season_end=date(2026, 9, 1))
    assert closed.season_accepts(TS_OLD) is True                 # 2026-08-29
    assert closed.season_accepts("1789000000.000100") is False   # mid-September


def test_sync_only_imports_what_belongs_to_the_new_season(env, slack, no_download):
    season_service.apply(env, "2027-spring", "2027-01-20", progress=lambda _l: None)
    slack.history = [photo_msg(TS_OLD, CAROL, f"<@{ALICE}> snipe"), photo_msg("1801000000.000100", CAROL, f"<@{BOB}> snipe")]
    from snipesbot.services import sync as sync_service
    sync_service.run_sync(env, since=0.0, progress=lambda _l: None)
    assert [e.message_ts for e in env.store.entries.all_active()] == ["1801000000.000100"]


def test_a_start_date_that_has_arrived_gets_a_first_sync(env, slack, no_download):
    slack.history = [photo_msg("1789500000.000100", CAROL, f"<@{ALICE}> snipe")]            # 2026-09-15
    lines = []
    season_service.apply(env, "2026-09-10", "2026-09-10", progress=lines.append)
    assert env.store.entries.count() == 1 and any("first sync" in line for line in lines)
    assert env.season_view("2026-fall").cfg.season_end == date(2026, 9, 9)                  # never overlaps the new season


# ---- the web API ---------------------------------------------------------------------------------------------------

@pytest.fixture
def client(env, no_download):
    app = create_app(env)
    app.testing = True
    return app.test_client()


def wait_done(client, run_id, timeout=5):
    import time
    end = time.time() + timeout
    while time.time() < end:
        s = client.get(f"/api/maintenance/runs/{run_id}").get_json()
        if s["done"]:
            return s
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_the_season_list_and_current_card(env, client):
    d = client.get("/api/seasons").get_json()
    assert d["active"] == "2026-fall" and [s["name"] for s in d["seasons"]] == ["2026-fall"]
    card = client.get("/api/maintenance/seasons/current").get_json()
    assert card["name"] == "2026-fall" and card["suggested_name"] and card["entries"] == 0


def test_applying_needs_the_typed_name_and_runs_as_a_job(env, client, cfg):
    body = {"name": "2027-spring", "start": "2027-01-20", "keep_dns": True}
    plan = client.post("/api/maintenance/seasons/preview", json=body, headers=H).get_json()
    assert plan["ok"]
    r = client.post("/api/maintenance/seasons/apply", json=body, headers=H)
    assert r.status_code == 400 and "confirm" in r.get_json()["error"]
    assert client.post("/api/maintenance/seasons/apply", json={**body, "confirm": "nope"}, headers=H).status_code == 400
    r = client.post("/api/maintenance/seasons/apply", json={**body, "confirm": "2027-spring"}, headers=H)
    done = wait_done(client, r.get_json()["run_id"])
    assert done["ok"] and "2027-spring is live" in done["output"]
    assert client.get("/api/status").get_json()["season"] == "2027-spring"
    assert [s["name"] for s in client.get("/api/seasons").get_json()["seasons"]] == ["2027-spring", "2026-fall"]
    assert "new_season" not in client.get("/api/maintenance/tasks").get_json()          # it has its own UI


def test_bad_season_input_is_a_400_not_a_job(client):
    r = client.post("/api/maintenance/seasons/apply", json={"name": "all", "start": "2027-01-20", "confirm": "all"}, headers=H)
    assert r.status_code == 400


def test_only_admins_start_seasons_but_every_role_can_browse_them(env, no_download):
    env.cfg = env.cfg.with_(webapp_viewer_password="v", webapp_reviewer_password="r", webapp_admin_password="a")
    c = create_app(env).test_client()
    c.post("/api/login", json={"password": "r"}, headers=H)
    assert c.get("/api/seasons").status_code == 200
    assert c.post("/api/maintenance/seasons/preview", json={}, headers=H).status_code == 403
    v = create_app(env).test_client()
    v.post("/api/login", json={"password": "v"}, headers=H)
    assert v.get("/api/seasons").status_code == 200 and v.get("/api/entries?season=2026-fall").status_code == 200


def _two_seasons(env):
    add(env, TS_OLD, f"<@{ALICE}> snipe", kind=Kind.SNIPE)
    env.store.names.set_many({ALICE: "Alice", CAROL: "Carol", BOB: "Bob"})
    season_service.apply(env, "2027-spring", "2027-01-20", progress=lambda _l: None)
    add(env, "1801000000.000100", f"<@{BOB}> snipe", user=ALICE, kind=Kind.SNIPE, victim=BOB)


def test_browsing_a_closed_season_from_the_ui(env, client):
    _two_seasons(env)
    now = client.get("/api/entries").get_json()
    old = client.get("/api/entries?season=2026-fall").get_json()
    assert now["total"] == 1 and old["total"] == 1
    e = old["entries"][0]
    assert e["season"] == "2026-fall" and e["photo_url"].endswith("?season=2026-fall") and now["entries"][0]["season"] is None
    assert client.get(e["photo_url"]).status_code == 200                      # served from the old season's own folder
    assert client.get(f"/api/entries/{e['id']}/context?season=2026-fall").status_code == 200
    assert client.get(f"/api/entries/{e['id']}").status_code == 404           # it isn't in the current season
    lb = client.get("/api/analysis?season=2026-fall").get_json()["leaderboard"]
    assert {r["user"] for r in lb} == {"Alice", "Carol"}
    assert client.get("/api/analysis").get_json()["leaderboard"][0]["user"] == "Alice"
    m = client.get("/api/matrix/true?season=2026-fall").get_json()
    assert m["editable"] is False and client.get("/api/graph/true?season=2026-fall").status_code == 200
    assert client.get("/api/season-report.html?season=2026-fall").status_code == 200
    assert client.get("/api/database.sqlite?season=2026-fall").status_code == 200


def test_closed_seasons_cannot_be_changed_through_the_api(env, client):
    _two_seasons(env)
    old_id = client.get("/api/entries?season=2026-fall").get_json()["entries"][0]["id"]
    assert client.post(f"/api/entries/{old_id}/kind?season=2026-fall", json={"kind": "snope"}, headers=H).status_code == 400
    assert client.post("/api/dns?season=2026-fall", json={"user_id": BOB}, headers=H).status_code == 400
    assert client.get("/api/entries?season=ghost").status_code == 404
    assert client.get("/api/matrix/true?season=all").status_code == 400          # 'all' is a Search-only choice


def test_search_across_all_seasons(env, client):
    _two_seasons(env)
    d = client.get("/api/entries?season=all").get_json()
    assert d["total"] == 2
    assert [e["season"] for e in d["entries"]] == [None, "2026-fall"]            # newest first, each labelled by season
    assert d["entries"][1]["photo_url"].endswith("?season=2026-fall")
    assert client.get("/api/entries?season=all&order=asc").get_json()["entries"][0]["season"] == "2026-fall"
    assert client.get("/api/entries?season=all&sniper=" + CAROL).get_json()["total"] == 1
    assert client.get("/api/entries?season=all&limit=1&offset=1").get_json()["entries"][0]["season"] == "2026-fall"
    users = client.get("/api/users?season=all").get_json()["users"]
    assert {u["display"] for u in users} >= {"Alice", "Bob", "Carol"}


def test_the_webapp_follows_a_season_started_elsewhere(env, cfg, slack, client, monkeypatch):
    bot = Env.create(cfg, slack=slack)
    season_service.apply(bot, "2027-spring", "2027-01-20", progress=lambda _l: None)       # started from the CLI/bot side
    env._last_check = 0
    assert client.get("/api/status").get_json()["season"] == "2027-spring"


# ---- a slow or stuck reaction check must never hold up closing a season ------------------------------------------------

def test_closing_a_season_never_runs_the_slow_reaction_pass(env, monkeypatch):
    from snipesbot.services import sync as sync_service
    def boom(*_a, **_k):
        raise AssertionError("the reaction re-check ran")
    monkeypatch.setattr(sync_service, "_recount", boom)
    season_service.apply(env, "2027-spring", "2027-01-20", progress=lambda _l: None)       # would raise if it ran
    assert env.cfg.season_name == "2027-spring"


def test_the_final_sync_can_be_skipped_when_sync_is_stuck(env, cfg):
    stuck = Store.open(cfg)
    stuck.locks.acquire("sync", 3600)                         # a sync that never finishes holds this lock
    with pytest.raises(Busy):
        season_service.apply(env, "2027-spring", "2027-01-20", progress=lambda _l: None)
    lines = []
    season_service.apply(env, "2027-spring", "2027-01-20", progress=lines.append, skip_sync=True)
    assert env.cfg.season_name == "2027-spring" and any("skipping the final sync" in l for l in lines)


def test_recount_reports_progress_so_it_never_looks_hung(env):
    from snipesbot.services import sync as sync_service
    lines = []
    sync_service.run_sync(env, progress=lines.append)
    assert any(l.startswith("[recount] checking") for l in lines) and any(l.startswith("[recount] done") for l in lines)
    quick = []
    sync_service.run_sync(env, quick=True, progress=quick.append)
    assert any("quick pass" in l for l in quick) and not any(l.startswith("[recount]") for l in quick)
