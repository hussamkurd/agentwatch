"""Local OpenCode sessions. The database is shared with the running CLI."""

import os
import pkgutil
import sqlite3
from contextlib import closing
from pathlib import Path

from .model import Row, clean, ticket


def opencode(now, cut):
    data = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
    path = data / "opencode/opencode.db"
    if not path.is_file():
        return
    sql = pkgutil.get_data(__package__, "opencode.sql").decode()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.3)) as db:
        columns = {r[1] for r in db.execute("pragma table_info(session)")}
        if {"tokens_input", "tokens_output"} <= columns:
            sql = sql.replace("/*tokens*/ NULL", "s.tokens_input + s.tokens_output")
        for sid, cwd, title, updated, parent, status, preview, tokens in db.execute(sql, (cut * 1000,)):
            title = clean(title or sid)
            key, source = ticket(title, "", cwd, "")
            yield Row("OpenCode", status, updated / 1000, cwd, title, sid, "Local OpenCode",
                      key=key, source=source, parent=("OpenCode", parent) if parent else None,
                      preview=clean(preview or ""), tokens=tokens or None)
