import sqlite3
import time
from dataclasses import dataclass, field

from .antigravity import antigravity
from .claude import claude
from .codex import codex
from .opencode import opencode
from .mini import mini_jobs
from .model import GROUP, GROUPS
from .state import hidden_sessions, interactions


def scan(hours):
    now = time.time()
    rows = []
    errors = []
    for fn in (codex, claude, opencode, antigravity, mini_jobs):
        try:
            rows.extend(fn(now, now - hours * 3600))
        except (OSError, sqlite3.Error) as e:
            errors.append(f"{fn.__name__} unavailable: {e}")
    return sorted(rows, key=lambda r: (GROUPS.index(GROUP[r.status]), -r.stamp)), errors


@dataclass
class Sessions:
    hours: int
    history_loaded: bool = False
    rows: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    times: dict = field(default_factory=dict)
    hidden: set = field(default_factory=set)

    def refresh(self):
        self.rows, self.errors = scan(self.hours)
        self.history_loaded = False
        try:
            self.hidden = hidden_sessions()
            self.times = interactions()
            self.history_loaded = True
        except (OSError, sqlite3.Error) as exc:
            self.errors.append(str(exc))
