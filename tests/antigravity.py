"""Keep Google CLI histories separate and launch agy with the selected ID."""

import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

from support import dashboard, press, root, stub, wait_for

project = root / "sample project"
project.mkdir()
path = root / ".gemini/antigravity-cli/conversation_summaries.db"
path.parent.mkdir(parents=True)
sid = str(uuid.uuid4())
now = datetime.now(timezone.utc)
with sqlite3.connect(path) as db:
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("""CREATE TABLE conversation_summaries
        (conversation_id, title, last_modified_time, workspace_uris, status, killed)""")
    for ident, name, stamp in [(sid, "Latest", now), ("bad", "Invalid", now),
                               (str(uuid.uuid4()), "Old", now - timedelta(days=3))]:
        db.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?)",
                   (ident, name, str(stamp), '["' + project.as_uri() + '"]',
                    "CASCADE_RUN_STATUS_IDLE", 0))

stub("agy", 'echo "$PWD $*" >> "$HOME/launches"\nread answer')
log = root / "launches"
with dashboard():
    assert "1 Antigravity" in press("a")
    assert "OpenCode (0)" in press("P")
    result = press("i")
    assert "Antigravity (1)" in result and "Latest" in result, result
    assert "only supports local Claude and Codex" in press("r")
    assert not log.exists()
    press("Enter")
    assert wait_for(lambda: log.read_text() if log.exists() else "", sid).strip() == f"{project} --conversation {sid}"
    assert "[Antigravity]" in press("b", "y", "n", "Left")
    press("Enter")
    assert log.read_text().splitlines()[-1].strip() == str(project)
db.close()
