import json
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from functools import lru_cache

from .model import clean
from .paths import CL, CX, STATE


@lru_cache(maxsize=8)
def prompt_times(app, path, version):
    times = {}
    with path.open("rb") as stream:
        for raw in stream:
            try:
                entry = json.loads(raw)
                if app == "Claude":
                    sid, stamp = entry["sessionId"], float(entry["timestamp"]) / 1000
                else:
                    sid, stamp = entry["session_id"], float(entry["ts"])
                if isinstance(sid, str) and stamp > 0:
                    times[app, sid] = max(times.get((app, sid), 0), stamp)
            except (ValueError, KeyError, TypeError, OverflowError):
                continue
    return times


def interactions():
    times = {}
    for app, folder in [("Codex", CX), ("Claude", CL)]:
        path = folder / "history.jsonl"
        try:
            st = path.stat()
            times.update(prompt_times(app, path, (st.st_ino, st.st_size, st.st_mtime_ns)))
        except OSError:
            pass
    if STATE.exists():
        with closing(
            sqlite3.connect(STATE.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.5)
        ) as conn:
            if conn.execute("pragma table_info(interactions)").fetchone():
                for app, sid, stamp in conn.execute("select app,sid,stamp from interactions"):
                    times[app, sid] = max(times.get((app, sid), 0), stamp)
    return times


def remember(row, times):
    stamp = time.time()
    times[row.app, row.sid] = stamp
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(STATE, timeout=0.5)) as conn, conn:
        conn.execute(
            "create table if not exists interactions(app text,sid text,stamp real,primary key(app,sid))"
        )
        conn.execute("insert or replace into interactions values(?,?,?)", (row.app, row.sid, stamp))


def hidden_sessions():
    if not STATE.exists():
        return set()
    with closing(
        sqlite3.connect(STATE.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.5)
    ) as conn:
        if not conn.execute("pragma table_info(hidden)").fetchone():
            return set()
        return set(conn.execute("select app,sid from hidden"))


def change_hidden(keys, hide):
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(STATE, timeout=1)) as conn, conn:
        conn.execute("create table if not exists hidden(app text,sid text,primary key(app,sid))")
        conn.executemany(
            "insert or ignore into hidden values (?,?)"
            if hide
            else "delete from hidden where app=? and sid=?",
            keys,
        )


@dataclass
class Preferences:
    aliases: dict = field(default_factory=dict)
    pins: set = field(default_factory=set)
    alerts: bool = False


def preferences():
    prefs = Preferences()
    if not STATE.exists():
        return prefs
    with closing(
        sqlite3.connect(STATE.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.5)
    ) as conn:
        if conn.execute("pragma table_info(preferences)").fetchone():
            for app, sid, name, value in conn.execute("select app,sid,name,value from preferences"):
                if name == "alias":
                    prefs.aliases[app, sid] = clean(value)
                elif name == "pin" and value == "1":
                    prefs.pins.add((app, sid))
                elif (app, sid, name) == ("", "", "alerts"):
                    prefs.alerts = value == "1"
    return prefs


def _save(identity, name, value):
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(STATE, timeout=0.5)) as conn, conn:
        conn.execute(
            "create table if not exists preferences("
            "app text,sid text,name text,value text,primary key(app,sid,name))"
        )
        if value:
            conn.execute(
                "insert or replace into preferences values(?,?,?,?)", (*identity, name, value)
            )
        else:
            conn.execute(
                "delete from preferences where app=? and sid=? and name=?", (*identity, name)
            )


def set_alias(identity, text):
    _save(identity, "alias", clean(text))


def set_pin(identity, pinned):
    _save(identity, "pin", "1" if pinned else "")


def set_alerts(enabled):
    _save(("", ""), "alerts", "1" if enabled else "")
