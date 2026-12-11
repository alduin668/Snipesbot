from datetime import datetime
from zoneinfo import ZoneInfo

from snipesbot.analysis.stats import Stats, time_bucket
from snipesbot.models import Entry, FileRef, Kind, new_id
from conftest import ALICE, BOB, CAROL, CHANNEL

NY = ZoneInfo("America/New_York")


def ts_at(y, m, d, h, mi=0):
    return f"{datetime(y, m, d, h, mi, tzinfo=NY).timestamp():.6f}"


def snipe(env, sniper, victims, when, kind=Kind.SNIPE, **kw):
    return env.store.entries.insert(Entry(
        id=new_id(), kind=kind, sniper=sniper, sniped=tuple(victims), channel=CHANNEL, message_ts=when,
        file=FileRef("F" + when[:6], "a.jpg", "image/jpeg"), created_at=1.0, **kw))


def test_only_confirmed_snipes_score(env):
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 1, 12))
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 1, 13), kind=Kind.SNOPE)
    snipe(env, ALICE, [], ts_at(2026, 9, 1, 14), kind=Kind.INCORRECT_SNIPE)
    snipe(env, ALICE, [], ts_at(2026, 9, 1, 15), kind=Kind.LIKELY_SNIPE)
    lb = {r["user"]: r for r in Stats(env).leaderboard()}
    assert (lb[ALICE]["snipes"], lb[BOB]["sniped"]) == (1, 1)


def test_deleted_entries_do_not_score(env):
    e = snipe(env, ALICE, [BOB], ts_at(2026, 9, 1, 12))
    env.store.entries.update(e.id, deleted_at=1.0)
    assert Stats(env).leaderboard() == []


def test_true_matrix_is_coded_plus_manual_and_scores_follow_it(env):
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 1, 12))
    env.store.scoring.set_cell(ALICE, BOB, 2)
    env.store.scoring.set_cell(BOB, CAROL, 1)
    env.store.scoring.set_adjustment(CAROL, 0.5)
    s = Stats(env)
    assert s.coded_matrix()["cells"] == {ALICE: {BOB: 1}}
    assert s.true_matrix()["cells"] == {ALICE: {BOB: 3}, BOB: {CAROL: 1}}
    lb = {r["user"]: r for r in s.leaderboard()}
    assert lb[ALICE]["score"] == 3 and lb[BOB]["score"] == -2 and lb[CAROL]["score"] == -0.5


def test_a_negative_manual_cell_corrects_an_overcount(env):
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 1, 12))
    env.store.scoring.set_cell(ALICE, BOB, -1)
    assert Stats(env).true_matrix()["cells"] == {}


def test_ranking_shares_ties_and_skips_the_next_rank(env):
    snipe(env, ALICE, [CAROL], ts_at(2026, 9, 1, 12))
    snipe(env, BOB, [CAROL], ts_at(2026, 9, 1, 13))
    ranks = {r["user"]: r["rank"] for r in Stats(env).leaderboard()}
    assert ranks == {ALICE: 1, BOB: 1, CAROL: 3}


def test_group_snipes_count_once_per_victim(env):
    snipe(env, ALICE, [BOB, CAROL], ts_at(2026, 9, 1, 12))
    s = Stats(env)
    assert s.true_matrix()["row_totals"][ALICE] == 2
    assert s.group_snipe_frequency()[0] == {ALICE: 1}


def test_streaks_and_peak_windows_use_local_time_not_utc(env):
    # 11 pm and 12:30 am New York are the same night in UTC, different local days.
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 1, 23))
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 2, 0, 30))
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 5, 9))
    s = Stats(env)
    assert s.streaks()[ALICE]["best"] == 2
    by_day, by_bucket = s.peak_windows()
    assert by_day == {"Tuesday": 1, "Wednesday": 1, "Saturday": 1}
    assert by_bucket == {"night": 2, "morning": 1}


def test_time_buckets_cover_the_whole_day():
    assert [time_bucket(h) for h in (0, 4, 5, 11, 12, 16, 17, 20, 21, 23)] == [
        "night", "night", "morning", "morning", "afternoon", "afternoon", "evening", "evening", "night", "night"]


def test_untouchable_current_and_highest(env):
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 1, 12))
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 11, 12))   # 10 days after the first
    s = Stats(env, now=datetime(2026, 9, 14, 13, tzinfo=NY))
    assert s.untouchable() == {BOB: {"current": 3, "best": 10}}


def test_untouchable_open_stretch_can_be_the_highest(env):
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 1, 12))
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 3, 12))
    s = Stats(env, now=datetime(2026, 9, 20, 12, tzinfo=NY))
    assert s.untouchable() == {BOB: {"current": 17, "best": 17}}


def test_streaks_current_and_highest(env):
    for d in (1, 2, 3, 4, 10, 11):                      # best run 4, latest run 2
        snipe(env, ALICE, [BOB], ts_at(2026, 9, d, 12))
    snipe(env, CAROL, [BOB], ts_at(2026, 9, 2, 15))     # long dead
    s = Stats(env, now=datetime(2026, 9, 11, 20, tzinfo=NY))
    assert s.streaks() == {ALICE: {"current": 2, "best": 4}, CAROL: {"current": 0, "best": 1}}
    # Still alive the morning after the last snipe, dead the day after that.
    assert Stats(env, now=datetime(2026, 9, 12, 9, tzinfo=NY)).streaks()[ALICE]["current"] == 2
    assert Stats(env, now=datetime(2026, 9, 13, 9, tzinfo=NY)).streaks()[ALICE]["current"] == 0


def test_rivalry_score_is_the_smaller_direction(env):
    for i in range(12):
        snipe(env, ALICE, [BOB], ts_at(2026, 9, 1 + i, 9))
    for i in range(6):
        snipe(env, BOB, [ALICE], ts_at(2026, 9, 1 + i, 20))
    snipe(env, ALICE, [CAROL], ts_at(2026, 9, 20, 9))   # one-way only: not a rivalry
    r = Stats(env).rivalries()
    assert r == [{"pair": tuple(sorted((ALICE, BOB))), "score": 6,
                  "a_to_b": 12 if ALICE < BOB else 6, "b_to_a": 6 if ALICE < BOB else 12}]


def test_retaliation_speed_is_fastest_first_with_counts(env):
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 1, 12))
    snipe(env, BOB, [ALICE], ts_at(2026, 9, 1, 14))      # Bob: 2h
    snipe(env, BOB, [CAROL], ts_at(2026, 9, 2, 12))
    snipe(env, CAROL, [BOB], ts_at(2026, 9, 2, 22))      # Carol: 10h
    s = Stats(env)
    assert s.retaliation_speed() == {BOB: {"avg": 2.0, "count": 1}, CAROL: {"avg": 10.0, "count": 1}}
    assert list(s.retaliation_speed()) == [BOB, CAROL]


def test_notable_ratio_needs_a_minimum_sample(env):
    for i in range(3):
        snipe(env, ALICE, [BOB], ts_at(2026, 9, 1, 10 + i), notable_auto=(i == 0))
    snipe(env, CAROL, [BOB], ts_at(2026, 9, 1, 15), notable_auto=True)
    assert Stats(env).notable_ratio() == {ALICE: 1 / 3}


def test_season_report_renders_every_section(env):
    from snipesbot.services import season_report
    snipe(env, ALICE, [BOB], ts_at(2026, 9, 1, 12))
    snipe(env, BOB, [ALICE], ts_at(2026, 9, 1, 14))
    page = season_report.build(env, "Fall <2026>")
    for needle in ("Leaderboard", "Rivalries", "Sniping streaks", "Untouchable", "Retaliation speed",
                   "When they strike", "Group snipes", "Fall &lt;2026&gt;"):
        assert needle in page
