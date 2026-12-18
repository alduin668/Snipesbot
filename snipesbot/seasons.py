"""
Seasons.

A season is a folder: its own SQLite database, its own photos, its own reports.

    data/
      seasons.json                  registry: every season, its dates, its folder, which one is active
      snipesbot.db, archive/, ...   the first season, left exactly where it always was ("path": "")
      seasons/
        2027-spring/                every later season gets its own folder
          snipesbot.db, archive/files/, reports/

The registry is the only thing the two long-running programs (the Slack bot and the webapp) have to
agree on. Whoever starts a new season rewrites it atomically; both programs notice the change within
a few seconds (see `Env.refresh_season`) and switch databases without a restart.

Before the first season is ever started there is no `seasons.json`, and none is needed: the one season
is described by `SEASON_START_DATE` and lives where it always did. The file is first written when the
second season is started, at which point the original season is recorded in it with its old path.

Nothing here touches a database; this module is only names, dates and one small JSON file.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Optional

REGISTRY_FILE = "seasons.json"
SEASONS_DIR = "seasons"
FORMAT_VERSION = 1

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
RESERVED_NAMES = frozenset({"all", "current", "active"})     # words the UI and API already use


class SeasonError(ValueError):
    """A season name/date that can't be used, or a registry file that can't be read."""


def default_name(start: date) -> str:
    """'2026-fall' for a season that starts in autumn 2026, and so on."""
    label = "fall" if start.month >= 8 else "spring" if start.month <= 5 else "summer"
    return f"{start.year}-{label}"


def check_name(name: str) -> str:
    name = (name or "").strip()
    if not _NAME_RE.match(name):
        raise SeasonError("A season name may use letters, digits, '-' and '_' (up to 40 characters), "
                          "for example 2027-spring.")
    if name.lower() in RESERVED_NAMES:
        raise SeasonError(f"'{name}' is reserved; choose another name.")
    return name


def parse_day(value, what: str = "date") -> date:
    try:
        return value if isinstance(value, date) else date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise SeasonError(f"The {what} must look like YYYY-MM-DD.") from exc


@dataclass(frozen=True)
class Season:
    name: str
    start: date
    path: str = ""                      # relative to the data directory; "" = the data directory itself
    end: Optional[date] = None          # set when the season is closed
    closed: bool = False
    created_at: float = 0.0
    closed_at: Optional[float] = None

    def to_dict(self) -> dict:
        return {"name": self.name, "start": self.start.isoformat(), "end": self.end.isoformat() if self.end else None,
                "path": self.path, "closed": self.closed, "created_at": self.created_at, "closed_at": self.closed_at}

    @classmethod
    def from_dict(cls, d: dict) -> "Season":
        try:
            path = str(d.get("path") or "")
            parts = Path(path).parts
            if Path(path).is_absolute() or ".." in parts:
                raise SeasonError(f"Season '{d.get('name')}' has an unsafe folder: {path!r}")
            return cls(name=check_name(d["name"]), start=parse_day(d["start"], "start date"),
                       end=parse_day(d["end"], "end date") if d.get("end") else None, path=path,
                       closed=bool(d.get("closed")), created_at=float(d.get("created_at") or 0),
                       closed_at=float(d["closed_at"]) if d.get("closed_at") else None)
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, SeasonError):
                raise
            raise SeasonError(f"A season in {REGISTRY_FILE} is incomplete: {exc}") from exc

    @property
    def label(self) -> str:
        return self.name


@dataclass(frozen=True)
class Snapshot:
    """The registry as of one read."""
    seasons: tuple
    active: str
    revision: int = 0
    synthetic: bool = False             # True when there is no seasons.json yet (the original single season)

    @property
    def current(self) -> Season:
        return self.get(self.active)

    def get(self, name: str) -> Season:
        for s in self.seasons:
            if s.name == name:
                return s
        raise KeyError(name)

    def has(self, name: str) -> bool:
        return any(s.name.lower() == (name or "").lower() for s in self.seasons)

    def newest_first(self) -> list:
        return sorted(self.seasons, key=lambda s: (s.start, s.created_at), reverse=True)

    def after_starting(self, new: Season, *, closing_end: date, now: Optional[float] = None) -> "Snapshot":
        """This registry with the active season closed on `closing_end` and `new` made active."""
        now = time.time() if now is None else now
        closed = replace(self.current, closed=True, end=closing_end, closed_at=now)
        others = tuple(s for s in self.seasons if s.name != self.active)
        return Snapshot(seasons=others + (closed, new), active=new.name, revision=self.revision + 1)

    def to_json(self) -> str:
        return json.dumps({"version": FORMAT_VERSION, "revision": self.revision, "active": self.active,
                           "seasons": [s.to_dict() for s in self.seasons]}, indent=2) + "\n"


class Registry:
    """`data/seasons.json`: read it cheaply, rewrite it atomically."""

    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / REGISTRY_FILE

    def exists(self) -> bool:
        return self.path.exists()

    def stamp(self):
        """Changes whenever the file does (None while it doesn't exist). One stat() call."""
        try:
            st = self.path.stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def snapshot(self, cfg) -> Snapshot:
        """The registry file if there is one; otherwise the single original season, described by
        the configuration. Raises SeasonError if the file exists but can't be used."""
        if not self.exists():
            first = Season(name=cfg.season_name or default_name(cfg.season_start), start=cfg.season_start)
            return Snapshot(seasons=(first,), active=first.name, synthetic=True)
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SeasonError(f"Can't read {self.path}: {exc}") from exc
        seasons = tuple(Season.from_dict(d) for d in raw.get("seasons") or [])
        names = [s.name.lower() for s in seasons]
        if not seasons or len(set(names)) != len(names):
            raise SeasonError(f"{REGISTRY_FILE} must list at least one season, each with its own name.")
        active = raw.get("active")
        if active not in {s.name for s in seasons}:
            raise SeasonError(f"{REGISTRY_FILE} names an active season ({active!r}) that isn't in its list.")
        return Snapshot(seasons=seasons, active=active, revision=int(raw.get("revision") or 0))

    def save(self, snap: Snapshot) -> None:
        """Atomic: a reader sees the old file or the new one, never half of one."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{REGISTRY_FILE}.{os.getpid()}.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(snap.to_json())
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def root(self, season: Season) -> Optional[Path]:
        """The folder for `season`; None for the original season, which lives in the data dir itself."""
        return (self.data_dir / season.path).resolve() if season.path else None


def apply_to_cfg(cfg, season: Season):
    """`cfg` pointed at `season`: its name, dates and folder."""
    root = (cfg.data_dir / season.path).resolve() if season.path else None
    return cfg.with_(season_name=season.name, season_start=season.start, season_end=season.end, season_dir=root)


def suggest_name(snap: Snapshot, start: date) -> str:
    """A free name for a season starting on `start` ('2027-spring', or '2027-spring-2' if taken)."""
    base = default_name(start)
    name, n = base, 2
    while snap.has(name):
        name, n = f"{base}-{n}", n + 1
    return name


def new_season(name: str, start: date, *, now: Optional[float] = None) -> Season:
    return Season(name=name, start=start, path=f"{SEASONS_DIR}/{name}",
                  created_at=time.time() if now is None else now)
