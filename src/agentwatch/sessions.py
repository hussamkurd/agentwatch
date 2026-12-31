import json
import re
import sqlite3
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
import time
from dataclasses import dataclass, field

from .antigravity import antigravity
from .claude import claude
from .codex import codex
from .opencode import opencode
from .mini import mini_jobs
from .model import GROUP, GROUPS
from .state import hidden_sessions, interactions


@lru_cache(maxsize=128)
def _dispatches(path, inode, size, modified):
    found = set()
    with path.open("rb") as stream:
        stream.seek(max(0, size - 4_000_000))
        for line in stream.read(4_000_000).splitlines():
            if b"consult:" not in line:
                continue
            try:
                event = json.loads(line)
                if event.get("isSidechain"):
                    continue
                if event["type"] == "response_item":
                    payload = event["payload"]
                    if payload["type"] not in ("function_call_output", "custom_tool_call_output"):
                        continue
                    data = payload["output"]
                    outputs = [part.get("text") for part in data if isinstance(part, dict)] if isinstance(data, list) else [data]
                elif event["type"] == "user":
                    outputs = [a.get("content") for a in event["message"]["content"]
                               if isinstance(a, dict) and a.get("type") == "tool_result"]
                else:
                    continue
                for output in outputs:
                    if isinstance(output, str) and "consult:" in output:
                        if output.startswith("{"):
                            output = json.loads(output)["output"]
                        for directory in re.findall(r"(?m)^consult: \d+ of \d+ agents answered\. Files: (/[^\r\n]+)$", output):
                            found.add(str(Path(directory) / "empty-workdir"))
            except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
                continue
    return found


def _round(cwd):
    return re.subn(r"-local-(?:codex|claude|gemini|agy|antigravity)/empty-workdir$", "", cwd)


def _consultations(rows):
    # A shared folder alone never turns an interactive chat into a helper.
    batches = defaultdict(set)
    for row in rows:
        if row.batch and row.cwd.endswith("/empty-workdir"):
            batches[_round(row.cwd)].add(row.app)
    if not batches:
        return rows
    owners = defaultdict(set)
    for row in rows:
        if row.app not in ("Codex", "Claude") or not row.transcript or row.cwd.endswith("/empty-workdir"):
            continue
        path = Path(row.transcript)
        try:
            info = path.stat()
            if path.is_file():
                for cwd in _dispatches(path, info.st_ino, info.st_size, info.st_mtime_ns):
                    owners[cwd].add(row.identity)
        except OSError:
            continue
    result = []
    for row in rows:
        if (row.batch or row.app == "Antigravity") and _round(row.cwd) in batches:
            matches = owners[row.cwd]
            if matches or (row.batch and len(batches[_round(row.cwd)]) > 1):
                owner = next(iter(matches)) if len(matches) == 1 else None
                row = row._replace(helper=True, parent=row.parent or owner)
        result.append(row)
    return result


def scan(hours):
    now = time.time()
    rows = []
    errors = []
    for fn in (codex, claude, opencode, antigravity, mini_jobs):
        try:
            rows.extend(fn(now, now - hours * 3600))
        except (OSError, sqlite3.Error) as e:
            errors.append(f"{fn.__name__} unavailable: {e}")
    return sorted(_consultations(rows), key=lambda r: (GROUPS.index(GROUP[r.status]), -r.stamp)), errors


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
