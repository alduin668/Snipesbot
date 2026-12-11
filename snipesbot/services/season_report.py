"""Season-end report: every analysis on one self-contained, presentable HTML page.

    python -m snipesbot season-report season.html [--title "Fall 2026"]

Reads through `Stats` (the same numbers as the Analysis tab), so the report can never
disagree with the leaderboard.
"""
from __future__ import annotations

from html import escape as e

from ..analysis.stats import DAYS, Stats
from . import people

CSS = """
:root{--bg:#f6f4ef;--card:#fff;--ink:#1c1b22;--mute:#6b6a75;--accent:#c2410c;--bar:#fdba74;--line:#e7e3da}
@media(prefers-color-scheme:dark){:root{--bg:#0f1020;--card:#191a30;--ink:#ecebf5;--mute:#9a9bb5;--accent:#fb923c;--bar:#9a3412;--line:#2a2b48}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:980px;margin:0 auto;padding:32px 18px 64px}h1{font-size:2.4rem;margin:.2em 0}
.sub{color:var(--mute);margin:0 0 28px}.hero{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:28px}
.big{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px}
.big b{display:block;font-size:2rem;color:var(--accent)}.big span{color:var(--mute);font-size:.85rem}
.podium{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:8px 0 18px}
.pod{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;text-align:center}
.pod .n{font-size:1.6rem}.pod .s{font-size:2rem;font-weight:700;color:var(--accent)}
section{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 20px;margin:16px 0;overflow-x:auto}
h2{margin:0 0 2px;font-size:1.25rem}.cap{color:var(--mute);font-size:.85rem;margin:0 0 10px}
table{border-collapse:collapse;width:100%}td,th{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left}
th{color:var(--mute);font-weight:600;font-size:.8rem}td.r,th.r{text-align:right;font-variant-numeric:tabular-nums}
.bar{height:10px;border-radius:5px;background:var(--bar)}.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}
footer{color:var(--mute);font-size:.8rem;margin-top:28px}
"""


def _table(heads, rows, right_from=1):
    th = "".join(f'<th class="{"r" if i >= right_from else ""}">{e(h)}</th>' for i, h in enumerate(("#",) + tuple(heads)))
    if not rows:
        return "<p class='cap'>Nothing to show.</p>"
    body = "".join(
        "<tr><td>%d</td>%s</tr>" % (i, "".join(f'<td class="{"r" if j >= right_from else ""}">{e(str(c))}</td>' for j, c in enumerate(r)))
        for i, r in enumerate(rows, 1))
    return f"<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"


def _bars(counts: dict, order=None):
    keys = order or sorted(counts, key=lambda k: -counts[k])
    top = max(counts.values(), default=0) or 1
    rows = "".join(
        f'<tr><td>{e(k)}</td><td style="width:55%"><div class="bar" style="width:{counts.get(k, 0) / top * 100:.0f}%"></div></td>'
        f'<td class="r">{counts.get(k, 0)}</td></tr>' for k in keys)
    return f"<table><tbody>{rows}</tbody></table>"


def _section(title, cap, inner):
    return f"<section><h2>{e(title)}</h2><p class='cap'>{e(cap)}</p>{inner}</section>"


def build(env, title: str = "Snipes season report") -> str:
    st = Stats(env)
    names = env.store.names.all()
    people.ensure_names(env, [s.sniper for s in st.snipes] + [v for s in st.snipes for v in s.sniped])
    names = env.store.names.all()
    n = lambda u: people.display(u, names)  # noqa: E731
    lb = st.leaderboard()
    by_day, by_bucket = st.peak_windows()
    g_sniper, g_victim = st.group_snipe_frequency()
    times = sorted(s.posted_at for s in st.snipes)
    span = "" if not times else "%s → %s" % tuple(
        __import__("datetime").datetime.fromtimestamp(t, st.tz).strftime("%b %-d, %Y") for t in (times[0], times[-1]))

    hero = "".join(f'<div class="big"><b>{v}</b><span>{k}</span></div>' for k, v in (
        ("confirmed snipes", len(st.snipes)), ("players on the board", len(lb)),
        ("group snipes", sum(1 for s in st.snipes if s.group_snipe)), ("no-points snipes", len(st.no_points_snipes()))))
    medals = "".join(
        f'<div class="pod"><div class="n">{m}</div><div><b>{e(n(r["user"]))}</b></div><div class="s">{r["score"]:g}</div>'
        f'<div class="cap">{r["snipes"]} snipes · {r["sniped"]} sniped</div></div>' for m, r in zip("🥇🥈🥉", lb[:3]))
    two = lambda a, b: f'<div class="cols"><div>{a}</div><div>{b}</div></div>'  # noqa: E731

    parts = [
        _section("Leaderboard", "Score = Snipes − Sniped + Adjustment",
                 f'<div class="podium">{medals}</div>' + _table(
                     ("Player", "Snipes", "Sniped", "Adj", "Score"),
                     [(n(r["user"]), r["snipes"], r["sniped"], f'{r["adjustment"]:g}', f'{r["score"]:g}') for r in lb])),
        _section("Rivalries", "Mutual score = the smaller direction (12 vs 6 → 6)",
                 _table(("Pair", "Score", "Each way"), [
                     (" vs ".join(n(u) for u in r["pair"]), r["score"], f'{r["a_to_b"]} / {r["b_to_a"]}')
                     for r in st.rivalries(10)], right_from=2)),
        _section("Sniping streaks", "Consecutive days with a confirmed snipe", _table(
            ("Sniper", "Highest", "Current"), [(n(u), v["best"], v["current"]) for u, v in st.streaks().items()])),
        _section("Untouchable", "Days without being sniped (scoring snipes)", _table(
            ("Person", "Highest", "Current"), [(n(u), v["best"], v["current"]) for u, v in st.untouchable().items()])),
        _section("Retaliation speed", "Average hours to snipe back within 48h, fastest first", _table(
            ("Person", "Avg hrs", "Retaliations"), [(n(u), f'{v["avg"]:.1f}', v["count"]) for u, v in st.retaliation_speed().items()])),
        _section("When they strike", "Confirmed snipes by weekday and by time of day (local time)",
                 two(_bars(by_day, DAYS), _bars(by_bucket, ("morning", "afternoon", "evening", "night")))),
        _section("Group snipes", "Posting them, and being caught in them",
                 two(_table(("As sniper", "Count"), [(n(u), c) for u, c in g_sniper.items()]),
                     _table(("As victim", "Count"), [(n(u), c) for u, c in g_victim.items()]))),
        _section("Notable ratio", "Share of a sniper's snipes marked notable (3+ snipes)", _table(
            ("Sniper", "Share"), [(n(u), f"{r:.0%}") for u, r in st.notable_ratio().items()])),
    ]
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(title)}</title><style>{CSS}</style></head><body><main><h1>{e(title)}</h1><p class="sub">{e(span)}</p>'
            f'<div class="hero">{hero}</div>{"".join(parts)}<footer>Generated {st.now:%Y-%m-%d %H:%M %Z}</footer></main></body></html>')
