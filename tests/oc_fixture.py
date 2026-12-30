"""Small local OpenCode database for isolated tests."""
import json
import sqlite3
import time
from contextlib import closing


def session(root, sid, folder, title, preview="", tokens=0):
    path = root / ".local/share/opencode/opencode.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS session(id PRIMARY KEY, directory, title, time_updated,
                parent_id, time_archived, tokens_input, tokens_output);
            CREATE TABLE IF NOT EXISTS message(id PRIMARY KEY, session_id, time_created, data);
            CREATE TABLE IF NOT EXISTS part(id PRIMARY KEY, message_id, session_id, data);
        """)
        now = int(time.time()*1000)
        db.execute("REPLACE INTO session VALUES(?,?,?,?,NULL,NULL,?,0)",
                   (sid, str(folder), title, now, tokens))
        if preview:
            data = dict(role="assistant", finish="stop", time=dict(completed=now))
            db.execute("REPLACE INTO message VALUES(?,?,?,?)", (sid, sid, now, json.dumps(data)))
            db.execute("REPLACE INTO part VALUES(?,?,?,?)",
                       (sid, sid, sid, json.dumps(dict(type="text", text=preview))))
    return path
