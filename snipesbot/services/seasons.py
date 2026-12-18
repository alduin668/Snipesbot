"""
Starting a new season, and what the UI needs to show about seasons.

`preview()` says, in plain words, exactly what `apply()` is about to do; `apply()` does it:

    1. final sync        so the old season is complete before it closes
    2. save the recap    reports/season_report.html and snipes_log.xlsx, inside the old season's folder
    3. build the season  data/seasons/<name>/ with an empty database; names (and, if asked, the
                         Do Not Snipe list) are carried over, everything else starts at zero
    4. switch            one atomic rewrite of data/seasons.json closes the old season and activates the
                         new one; the webapp follows at once, the bot within a few seconds
    5. first sync        pulls in photos posted since the new start date (if that date has arrived)

Nothing is deleted. Steps 1-3 change nothing the running programs depend on, so a failure there leaves
the old season exactly as it was; step 4 is the only commit point.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import date, datetime, timedelta
from typing import Callable

from .. import seasons
from ..db import fold
from ..env import Env
from ..seasons import SeasonError
from ..store import Store
from . import exports, season_report, sync as sync_service

log = logging.getLogger("snipesbot")
Progress = Callable[[str], None]

#: Settings that describe the Slack workspace or how the bot behaves, not a season's results.
CARRIED_SETTINGS = ("workspace_url", "dm_review_enabled")
LOCK_NAME = "season"


def _today(env: Env) -> date:
    return datetime.now(env.cfg.tz).date()


def current_card(env: Env) -> dict:
    """What the Maintenance tab's 'current season' card shows."""
    s, cfg = env.store, env.cfg
    snap = env.snapshot()
    today = _today(env)
    last = s.settings.get(sync_service.WATERMARK_KEY)
    return {
        "name": cfg.season_name,
        "start": cfg.season_start.isoformat(),
        "entries": s.entries.count(),
        "needs_review": s.entries.count_needs_review(),
        "last_sync": datetime.fromtimestamp(last, cfg.tz).isoformat(timespec="seconds") if last else None,
        "folder": str(cfg.season_root),
        "suggested_name": seasons.suggest_name(snap, today),
        "suggested_start": today.isoformat(),
        "retention_days": cfg.retention_days,
        "seasons": len(snap.seasons),
    }


def _validate(env: Env, name: str, start_text: str):
    """(name, start, errors). Never raises for bad input; the errors say what to fix."""
    errors, start = [], None
    try:
        name = seasons.check_name(name)
        if env.snapshot().has(name):
            errors.append(f"A season called '{name}' already exists.")
    except SeasonError as exc:
        errors.append(str(exc))
    try:
        start = seasons.parse_day(start_text, "start date")
        if start <= env.cfg.season_start:
            errors.append(f"The start date must be after the current season's start ({env.cfg.season_start.isoformat()}).")
    except SeasonError as exc:
        errors.append(str(exc))
    return name, start, errors


def _closing_end(env: Env, start: date) -> date:
    """The last day the old season counts: today, but never into the new season."""
    return max(env.cfg.season_start, min(_today(env), start - timedelta(days=1)))


def preview(env: Env, name: str, start_text: str, keep_dns: bool = True, skip_sync: bool = False) -> dict:
    """{ok, errors, warnings, steps}: all plain text, nothing changed."""
    name, start, errors = _validate(env, name, start_text)
    out = {"ok": not errors, "errors": errors, "warnings": [], "steps": []}
    if errors:
        return out
    cfg, s = env.cfg, env.store
    today, old, end = _today(env), env.cfg.season_name, _closing_end(env, start)
    dns, names = s.dns.list(), s.names.all()
    stale = [e for e in s.entries.all_active() if datetime.fromtimestamp(e.posted_at, cfg.tz).date() > end]
    queue = s.entries.count_needs_review()

    if queue:
        out["warnings"].append(f"{queue} photo(s) in {old} still need a decision. Closed seasons can't be edited, "
                               f"so resolve them in the Review Queue first.")
    if stale:
        out["warnings"].append(f"{len(stale)} entr{'y' if len(stale) == 1 else 'ies'} in {old} are dated after "
                               f"{end.isoformat()}. They stay in {old} and will also be imported into {name}.")
    if start <= today - timedelta(days=cfg.retention_days):
        out["warnings"].append(f"{start.isoformat()} is more than {cfg.retention_days} days ago: Slack no longer "
                               f"has the older photos, so {name} will only get what is still there.")
    if env.slack is None and not skip_sync:
        out["warnings"].append("This process has no Slack connection, so the final sync cannot run.")

    out["steps"] = [
        ("Skip the final sync (you asked to); anything posted since the last sync is not in " + old + "."
         if skip_sync else f"Run a quick final sync so {old} is complete (it does not re-check reactions, so it can't get stuck on Slack's rate limits)."),
        f"Save {old}'s recap and .xlsx log in its folder, then close it (end date {end.isoformat()}); "
        f"from then on it is read-only and browsable from the season menus.",
        f"Create {name} in {cfg.data_dir / seasons.SEASONS_DIR / name}, starting {start.isoformat()}. "
        f"Photos posted before that day, and anything after {old} closed, are ignored.",
        (f"Carry over {len(names)} name(s) and the Do Not Snipe list ({len(dns)} people)."
         if keep_dns else f"Carry over {len(names)} name(s); the Do Not Snipe list starts empty."),
        "Everything else starts at zero: entries, scores, adjustments, manual matrices, the review queue and archived messages.",
        f"Switch the website and the Slack bot to {name} (the bot follows within about 15 seconds).",
        (f"Import photos posted since {start.isoformat()} from Slack." if start <= today
         else f"{name} starts on {start.isoformat()}, so there is nothing to import yet; the bot picks photos up from then."),
        f"Nothing is deleted. {old} stays at {cfg.season_root}. Once Slack's {cfg.retention_days} days pass, "
        f"that folder is the only copy of its photos; zip it and keep a copy off the server.",
    ]
    return out


def apply(env: Env, name: str, start_text: str, keep_dns: bool = True, progress: Progress = print,
          *, skip_sync: bool = False) -> dict:
    """Do it. Raises SeasonError (bad input) or store.Busy (another season change or sync is running)
    before anything changes; a failure before the switch leaves the old season untouched."""
    name, start, errors = _validate(env, name, start_text)
    if errors:
        raise SeasonError(" ".join(errors))
    old_cfg, old_store = env.cfg, env.store
    old = old_cfg.season_name

    with old_store.locks.held(LOCK_NAME, ttl=3600):
        # 1. final sync ----------------------------------------------------------------------------
        if skip_sync:
            progress("[season] skipping the final sync as requested")
        elif env.slack is None:
            raise SeasonError("No Slack connection in this process, so the final sync can't run.")
        else:
            progress(f"[season] final sync of {old}")
            sync_service.run_sync(env, quick=True, progress=progress)   # raises Busy / Slack errors: nothing has changed yet

        # 2. recap + spreadsheet, kept inside the old season's folder ---------------------------------
        old_cfg.reports_dir.mkdir(parents=True, exist_ok=True)
        recap = old_cfg.reports_dir / "season_report.html"
        recap.write_text(season_report.build(env, f"Snipes season report \u2014 {old}"), encoding="utf-8")
        sheet = old_cfg.reports_dir / "snipes_log.xlsx"
        n = exports.write_xlsx(env, sheet)
        progress(f"[season] saved the recap and a {n}-entry spreadsheet in {old_cfg.reports_dir}")

        # 3. the new, empty season ----------------------------------------------------------------------
        season = seasons.new_season(name, start)
        new_cfg = seasons.apply_to_cfg(old_cfg, season)
        root = new_cfg.season_root
        if root.exists():                                     # a half-built attempt that never became active
            aside = root.with_name(f"{root.name}.unused-{int(time.time())}")
            os.replace(root, aside)
            progress(f"[season] moved an unused folder aside to {aside.name}")
        new_store = Store.open(new_cfg)
        try:
            names = old_store.names.all()
            new_store.names.set_many(dict(names))
            if keep_dns:
                for user in old_store.dns.list():
                    new_store.dns.add(user)
            for key in CARRIED_SETTINGS:
                value = old_store.settings.get(key)
                if value is not None:
                    new_store.settings.set(key, value)
        finally:
            new_store.db.close()
        progress(f"[season] created {name} in {root} with {len(names)} name(s)"
                 + (f" and {len(old_store.dns.list())} do-not-snipe" if keep_dns else ""))

        # 4. the switch: one atomic write ----------------------------------------------------------------
        registry = env.registry
        snap = registry.snapshot(old_cfg)
        end = _closing_end(env, start)
        registry.save(snap.after_starting(season, closing_end=end))
        progress(f"[season] {old} closed (ends {end.isoformat()}); {name} is now the active season")
        env.refresh_season(force=True)
        env.close_connections()

    # 5. wrap-up (outside the lock: the new season has its own) --------------------------------------------
    if fold(old_cfg.db_path):
        progress(f"[season] {old}'s database is now a single file")
    if start <= _today(env) and env.slack is not None:
        try:
            progress(f"[season] first sync of {name}")
            sync_service.run_sync(env, quick=True, progress=progress)
        except Exception as exc:  # noqa: BLE001 - the season exists either way; the bot syncs on its own schedule
            progress(f"[season] the first sync did not finish ({exc}); the bot will retry it")
    progress(f"[season] done. {name} is live; {old} is read-only.")
    return {"closed": old, "active": name, "start": start.isoformat(), "end": end.isoformat()}
