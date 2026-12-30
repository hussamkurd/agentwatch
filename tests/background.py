import json
import os
import sqlite3
import sys
import time
import uuid

from support import app, append, root

if os.getenv("AW_TEST_NATIVE"):
    import subprocess
    from types import SimpleNamespace

    def scan(hours):
        rows, errors = json.loads(subprocess.check_output([app, "--test-scan", "--hours", str(hours)]))
        return [SimpleNamespace(sid=sid, status=status) for sid, status in rows], errors
else:
    sys.path.insert(0, str(app))
    from agentwatch.sessions import scan


def check(sid, status):
    rows, errors = scan(24)
    assert not errors, errors
    row = next(r for r in rows if r.sid == sid)
    assert row.status == status, (row, status)


def event(sid, kind, **fields):
    append(root / sid, type="event_msg", payload=dict(type=kind, **fields))


def codex():
    db = sqlite3.connect(root / "state_5.sqlite")
    db.executescript("""
        create table threads(id,cwd,title,updated_at,rollout_path,source,archived);
        create table thread_spawn_edges(parent_thread_id,child_thread_id,status);
        create table thread_read_receipts(thread_id,first_unread_turn);
        insert into thread_spawn_edges values('parent','child','open'),('child','grand','open');
        insert into thread_read_receipts values('parent','unread');
    """)
    for sid in ("parent", "child", "grand"):
        db.execute(
            "insert into threads values(?,?,?,?,?,?,0)",
            (sid, str(root), sid, time.time(), str(root / sid), "cli"),
        )
        event(sid, "task_started" if sid == "grand" else "task_complete")
    db.commit()
    db.close()
    check("parent", "Working")
    event("grand", "task_complete")
    check("parent", "Review")
    event("child", "exec_command_begin", call_id="check")
    event("child", "task_complete")
    check("parent", "Working")
    event("child", "exec_command_end", call_id="check")
    check("parent", "Review")


def claude():
    sid = str(uuid.uuid4())
    chat = root / "projects/project" / (sid + ".jsonl")
    chat.parent.mkdir(parents=True)
    append(root / "sessions/1.json", pid=os.getpid(), sessionId=sid, cwd=str(root), status="idle")
    for agent in ("a1", "a2"):
        append(chat, type="user", toolUseResult=dict(agentId=agent, status="async_launched"))
    append(chat, type="user", toolUseResult=dict(backgroundTaskId="b1"))
    append(chat, type="assistant", message=dict(stop_reason="end_turn"))
    check(sid, "Working")
    prompt = (
        "<task-notification><task-id>a1</task-id><task-id>a2</task-id>"
        "<status>stopped</status></task-notification>"
    )
    append(chat, type="attachment", attachment=dict(type="queued_command", prompt=prompt))
    check(sid, "Working")
    append(
        chat, type="user", toolUseResult=dict(task_id="b1", message="Successfully stopped task: b1")
    )
    append(chat, type="assistant", message=dict(stop_reason="end_turn"))
    check(sid, "Review")

    meta = chat.with_suffix("") / "subagents/agent-aaa.meta.json"
    meta.parent.mkdir(parents=True)
    meta.write_text('{"finished":false}')
    check(sid, "Working")
    meta.write_text('{"finished":true}')
    check(sid, "Review")
    job = root / "jobs/abc/state.json"
    job.parent.mkdir(parents=True)
    for tasks, status in [(1, "Working"), (0, "Review")]:
        job.write_text(json.dumps(dict(sessionId=sid, state="working", inFlight=dict(tasks=tasks))))
        check(sid, status)


def gemini():
    chat = root / ".gemini/tmp/test/chats/session-test.jsonl"
    chat.parent.mkdir(parents=True)
    (chat.parent.parent / ".project_root").write_text(str(root))
    append(chat, sessionId="g")
    append(chat, id="a", type="user", content="task")
    append(chat, id="b", type="gemini", toolCalls=[dict(id="1", status="executing")])
    append(chat, id="c", type="gemini")
    check("g", "Working")
    append(chat, id="b", type="gemini", toolCalls=[dict(id="1", status="success")])
    check("g", "Review")


codex()
claude()
gemini()
