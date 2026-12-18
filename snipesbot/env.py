"""
`Env` is what every service receives: configuration, the store, and a Slack
client. Passing it explicitly (instead of module-level globals) is what makes
the services testable with a fake Slack client and a temp database.

It is also where seasons are switched. `env.cfg` and `env.store` always describe the
*active* season; when somebody starts a new one (see seasons.py), `refresh_season()` opens
the new season's database and swaps both in place, so the bot and the webapp follow
without a restart. `season_view(name)` hands out a read-only Env for a closed season.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from . import seasons
from .config import Config
from .db import fold
from .store import Store

log = logging.getLogger("snipesbot")

SEASON_CHECK_SECONDS = 2.0      # at most one stat() of seasons.json per this many seconds, per Env
_KEEP_RETIRED = 4               # old stores kept (not closed under another thread's feet) after a switch


@dataclass
class Env:
    cfg: Config
    store: Store
    slack: Any = None                      # slack_sdk.WebClient (or a test double)
    read_only: bool = False                # True for a closed season opened for browsing
    parent: Optional["Env"] = field(default=None, repr=False)      # the live Env a read-only view came from
    _bot_user_id: Optional[str] = field(default=None, repr=False)
    _name_misses: dict = field(default_factory=dict, repr=False)   # user id -> when a lookup last failed
    _registry: Optional[seasons.Registry] = field(default=None, repr=False)
    _snapshot: Optional[seasons.Snapshot] = field(default=None, repr=False)
    _stamp: Any = field(default=None, repr=False)
    _last_check: float = field(default=0.0, repr=False)
    _season_lock: Any = field(default_factory=threading.RLock, repr=False)
    _retired: list = field(default_factory=list, repr=False)
    _views: dict = field(default_factory=dict, repr=False)

    @classmethod
    def create(cls, cfg: Config, slack: Any = None) -> "Env":
        registry = seasons.Registry(cfg.data_dir)
        snap = registry.snapshot(cfg)
        cfg = seasons.apply_to_cfg(cfg, snap.current)
        env = cls(cfg=cfg, store=Store.open(cfg), slack=slack)
        env._registry, env._snapshot, env._stamp = registry, snap, registry.stamp()
        return env

    # ------------------------------------------------------------------ seasons
    @property
    def registry(self) -> seasons.Registry:
        if self._registry is None:
            self._registry = seasons.Registry(self.cfg.data_dir)
        return self._registry

    def snapshot(self) -> seasons.Snapshot:
        """The season registry as it is on disk right now."""
        base = self.parent or self
        return base.registry.snapshot(base.cfg)

    def refresh_season(self, force: bool = False) -> bool:
        """Follow `seasons.json`: if another process (or this one) made a different season active,
        open its database and switch. Cheap enough to call on every request or Slack event: it
        stats one file, at most every couple of seconds. True if the active season changed."""
        if self.read_only:
            return False
        now = time.monotonic()
        if not force and now - self._last_check < SEASON_CHECK_SECONDS:
            return False
        self._last_check = now
        registry = self.registry
        stamp = registry.stamp()
        if not force and stamp == self._stamp:
            return False
        with self._season_lock:
            try:
                snap = registry.snapshot(self.cfg)
            except seasons.SeasonError as exc:
                log.warning("ignoring an unreadable season registry: %s", exc)
                self._stamp = stamp
                return False
            if snap.synthetic and self._snapshot is not None and not self._snapshot.synthetic:
                return False                       # the file vanished; keep what we have rather than jump back
            self._stamp, self._snapshot = stamp, snap
            new_cfg = seasons.apply_to_cfg(self.cfg, snap.current)
            if new_cfg.season_root == self.cfg.season_root:
                moved = (new_cfg.season_name, new_cfg.season_start, new_cfg.season_end) != (
                    self.cfg.season_name, self.cfg.season_start, self.cfg.season_end)
                self.cfg = new_cfg                  # same database; just a new name or new dates
                return moved
            new_store = Store.open(new_cfg)
            self._retired.append(self.store)
            for old in self._retired[:-_KEEP_RETIRED]:
                _close(old)
            del self._retired[:-_KEEP_RETIRED]
            old_name = self.cfg.season_name
            self.cfg, self.store = new_cfg, new_store
            self._views.clear()
            self._name_misses.clear()
            log.info("switched season: %s -> %s (%s)", old_name, snap.current.name, new_cfg.season_root)
            return True

    def season_view(self, name: str) -> "Env":
        """A read-only Env for the season called `name` (the live Env itself if that is the active one).
        Raises KeyError if there is no such season, FileNotFoundError if its database is gone."""
        base = self.parent or self
        base.refresh_season()
        if name == base.cfg.season_name:
            return base
        snap = base.snapshot()
        season = snap.get(name)                                  # KeyError
        if name == snap.current.name:
            base.refresh_season(force=True)
            return base
        key = (season.name, season.path, season.start, season.end, season.closed)
        with base._season_lock:
            cached = base._views.get(season.name)
            if cached and cached[0] == key:
                return cached[1]
            cfg = seasons.apply_to_cfg(base.cfg, season)
            wal = cfg.db_path.with_name(cfg.db_path.name + "-wal")
            if wal.exists():
                fold(cfg.db_path)                                 # best effort: one file, once nobody writes it
            view = Env(cfg=cfg, store=Store.open(cfg, readonly=True), slack=None, read_only=True, parent=base)
            base._views[season.name] = (key, view)
            return view

    def all_seasons(self) -> list:
        """[(Season, Env)] newest first: the live Env for the active season, read-only views for the
        rest. A season whose files have gone missing is skipped (and logged) instead of failing the rest."""
        base = self.parent or self
        out = []
        for season in base.snapshot().newest_first():
            try:
                out.append((season, base.season_view(season.name)))
            except (KeyError, FileNotFoundError) as exc:
                log.warning("season %s is unavailable: %s", season.name, exc)
        return out

    def close_connections(self) -> None:
        """Close this thread's database connections (the live store, any store just switched away
        from, and any season view). Each request and job thread calls this when it finishes."""
        base = self.parent or self
        for store in [base.store, *base._retired, *(v[1].store for v in list(base._views.values()))]:
            _close(store)

    # ------------------------------------------------------------------ slack
    def bot_user_id(self) -> Optional[str]:
        if self._bot_user_id is None and self.slack is not None:
            try:
                self._bot_user_id = self.slack.auth_test().get("user_id")
            except Exception as exc:  # noqa: BLE001 - network/Slack errors are expected
                log.warning("auth.test failed: %s", exc)
        return self._bot_user_id

    def workspace_url(self) -> Optional[str]:
        if self.read_only and self.parent is not None:
            return self.parent.workspace_url()                  # a closed season can't (and needn't) save it
        url = self.store.settings.get("workspace_url")
        if not url and self.slack is not None:
            try:
                url = self.slack.auth_test().get("url")
                if url:
                    self.store.settings.set("workspace_url", url)
            except Exception as exc:  # noqa: BLE001
                log.warning("could not learn workspace url: %s", exc)
        return url

    def permalink(self, channel: str, ts: str) -> str:
        """Build a message permalink locally; no Slack call per row."""
        base = self.workspace_url()
        if not base:
            return ""
        return f"{base.rstrip('/')}/archives/{channel}/p{ts.replace('.', '')}"


def _close(store: Store) -> None:
    try:
        store.db.close()
    except Exception:  # noqa: BLE001 - closing is best effort
        pass
