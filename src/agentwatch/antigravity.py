"""Read local Google Antigravity CLI conversation summaries."""

import json
import re
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import closing
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .model import Row, clean, ticket
from .paths import GM


def _workspace(uris):
    for uri in json.loads(uris):
        if not isinstance(uri, str):
            continue
        parsed = urlsplit(uri)
        if parsed.scheme == "file" and parsed.netloc in ("", "localhost"):
            path = unquote(parsed.path)
            if path.startswith("/") and "\0" not in path:
                return path
    return ""


def _records(path, cut, *, immutable=False):
    uri = path.as_uri() + "?mode=ro" + ("&immutable=1" if immutable else "")
    with closing(sqlite3.connect(uri, uri=True, timeout=0.3)) as db:
        columns = {row[1] for row in db.execute("pragma table_info(conversation_summaries)")}
        parent = "parent_conversation_id" if "parent_conversation_id" in columns else "NULL"
        return db.execute(
            f"""SELECT conversation_id, title, last_modified_time, workspace_uris, status, killed, {parent}
               FROM conversation_summaries WHERE julianday(last_modified_time)
               >= julianday(?, 'unixepoch')""", (cut,)
        ).fetchall()


def _version(path):
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


@lru_cache(maxsize=1)
def _snapshot(path, wal, version, day):
    # Some SQLite builds cannot open a read-only live WAL. Include pending
    # commits in a private temporary copy and reject concurrent changes.
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "sessions.db"
        shutil.copyfile(path, copy)
        shutil.copyfile(wal, str(copy) + "-wal")
        if (_version(path), _version(wal)) != version:
            raise OSError("Antigravity history changed during refresh")
        return _records(copy, day * 86400)


def antigravity(now, cut):
    path = GM / "antigravity-cli" / "conversation_summaries.db"
    if not path.is_file():
        return
    try:
        records = _records(path, cut)
    except sqlite3.OperationalError as exc:
        wal = path.with_name(path.name + "-wal")
        if "unable to open database file" not in str(exc):
            raise
        if not wal.is_file():
            records = _records(path, cut, immutable=True)
        else:
            records = _snapshot(path, wal, (_version(path), _version(wal)), cut // 86400)
    for sid, title, modified, uris, state, killed, parent in records:
        try:
            sid = str(uuid.UUID(sid))
            # Python 3.9 requires three or six fractional digits. SQLite can omit trailing zeros.
            modified = re.sub(r"(?<=\.)[0-9]{1,9}", lambda m: m[0][:6].ljust(6, "0"), modified)
            stamp = datetime.fromisoformat(modified.replace("Z", "+00:00")).timestamp()
            cwd = _workspace(uris)
            if not cwd or stamp < cut:
                continue
            status = "Stopped" if killed else {
                "CASCADE_RUN_STATUS_IDLE": "Idle",
                "CASCADE_RUN_STATUS_RUNNING": "Working",
                "CASCADE_RUN_STATUS_WAITING_FOR_USER": "Require input",
            }.get(state, "Unknown")
            title = clean(title)[:100] or sid[:8]
            yield Row("Antigravity", status, stamp, cwd, title, sid,
                      "Antigravity CLI", False, *ticket(title, "", cwd, ""),
                      parent=("Antigravity", parent) if isinstance(parent, str) and parent else None)
        except (ValueError, TypeError, AttributeError):
            continue
