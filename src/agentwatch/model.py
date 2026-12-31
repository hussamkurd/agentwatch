from __future__ import annotations

import re
from pathlib import Path
from typing import NamedTuple, Optional


class Row(NamedTuple):
    app: str
    status: str
    stamp: float
    cwd: str
    title: str
    sid: str
    detail: str
    background: bool = False
    key: str = ""
    source: str = ""
    tokens: Optional[int] = None
    prompted: float = 0
    mini: bool = False
    work: str = ""
    transcript: str = ""
    parent: Optional[tuple] = None
    branches: tuple = ()
    preview: str = ""
    batch: bool = False
    helper: bool = False

    @property
    def identity(self):
        return (self.app, self.sid)

    @property
    def revision(self):
        return (self.app, self.sid, self.stamp)


def clean(value):
    return " ".join("".join(c if c.isprintable() else " " for c in str(value)).split())


KEY = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9_]{1,14}-[1-9][0-9]*)(?![A-Za-z0-9])")


def ticket(title, prompt, cwd, branch):
    for source, text in [
        ("title", title),
        ("prompt", prompt),
        ("folder", Path(cwd).name),
        ("branch", branch),
    ]:
        keys = list(
            dict.fromkeys(
                k
                for k in KEY.findall(text or "")
                if not k.startswith(("UTF-", "ISO-", "RFC-", "SHA-", "GPT-", "HTTP-"))
            )
        )
        if len(keys) > 1:
            return "", "multiple tickets"
        if keys:
            return keys[0], source
    return "", ""


FINISHED = {
    "completed",
    "complete",
    "done",
    "success",
    "succeeded",
    "failed",
    "error",
    "stopped",
    "killed",
    "cancelled",
    "canceled",
    "aborted",
    "terminated",
}


def with_work(row, count, reason="background task"):
    if not count:
        return row
    note = f"{count} {reason}" + ("s" if count > 1 else "")
    if row.status == "Require input":
        note += " · input needed"
    return row._replace(status="Working", detail=note, work=note)


def rollup(rows, links):
    # Resolve the entire tree before any UI filters, including hidden children.
    by_id = {r.sid: r for r in rows}
    children = {}
    for parent, child in links:
        if child != parent and child in by_id:
            children.setdefault(parent, set()).add(child)
    for row in rows:
        todo = list(children.get(row.sid, ()))
        visited = {row.sid}
        busy = 0
        blocked = False
        uncertain = False
        while todo:
            sid = todo.pop()
            if sid in visited:
                continue
            visited.add(sid)
            sub = by_id[sid]
            busy += int(sub.status == "Working")
            blocked |= sub.status == "Require input"
            uncertain |= sub.status in ("Quiet", "Unknown")
            todo.extend(children.get(sid, ()))
        if busy:
            row = with_work(row, busy, "active subagent")
        elif row.status != "Working":
            if blocked:
                row = row._replace(status="Require input", detail="Child needs input")
            elif uncertain and row.status in ("Review", "Done"):
                row = row._replace(status="Quiet", detail="Child completion unconfirmed")
        yield row


COMMON = ("Claude", "Codex", "OpenCode")
AGENTS = (*COMMON, "Antigravity")
DELEGATES = COMMON
PROVIDERS = AGENTS


GROUP = {
    "Working": "ACTIVE",
    "Require input": "NEEDS DECISION",
    "Review": "READY FOR REVIEW",
    "Done": "DONE",
    "Idle": "IDLE",
    "Stopped": "STOPPED",
    "Quiet": "QUIET",
    "Unknown": "UNKNOWN",
}
GROUPS = list(GROUP.values())
