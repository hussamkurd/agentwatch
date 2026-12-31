import os
import sqlite3
import subprocess
import time
import uuid

from support import app, append, dashboard, press, root, screen, stub, tmux, wait_for

folder = root / "project $ with spaces"
folder.mkdir()
other = root / "second project"
other.mkdir()
interactive, background, codex = [str(uuid.uuid4()) for _ in range(3)]
for name in ("codex", "claude"):
    stub(
        name,
        r"""printf "%s %s %s\n" "$1" "$2" "$PWD" >> "$HOME/log"
echo "$2"
read answer""",
    )
for kind, sid, status in [("interactive", interactive, "waiting"), ("bg", background, "idle")]:
    append(
        root / f"sessions/{kind}.json",
        pid=os.getpid(),
        sessionId=sid,
        kind=kind,
        status=status,
        cwd=str(folder),
        name=kind,
    )
db = sqlite3.connect(root / "state_5.sqlite")
db.execute("create table threads(id,cwd,title,updated_at,rollout_path,source,archived)")
append(root / "events", type="event_msg", payload=dict(type="task_complete"))
db.execute(
    "insert into threads values(?,?,?,?,?,?,0)",
    (codex, str(folder), "cx", time.time(), str(root / "events"), "cli"),
)
db.commit()
db.close()

with dashboard():
    assert "interactive" in screen()
    prompt = press("m", "x")
    assert "Hide 1 session?" in prompt and "interactive" in prompt, prompt
    assert "interactive" in press("Enter")
    assert "Nothing to undo" in press("u")
    assert "interactive" not in press("x", "y")
    assert "interactive" not in subprocess.check_output([app, "--once"], text=True)
    assert "interactive" in press("H")
    assert "interactive" not in press("x")
    assert "interactive" in press("H")
    assert "Hide" in press("X")
    press("Escape")
    wait_for(screen, "interactive")
    assert "interactive" not in press("X", "y")
    assert "interactive" in press("u")

    launches = root / "log"

    def launched():
        return launches.read_text() if launches.exists() else ""

    resume = f"--resume {interactive} {folder}"
    for keys, expected in [
        (("Enter",), resume),
        (("c", "Enter"), f"resume {codex} {folder}"),
        (("l", "Down", "Enter"), f"attach {background} {folder}"),
        (("Up", "Enter"), resume),
        (("n", "Tab", "Enter"), f"  {folder}"),
        (("n", str(root / "second p"), "Tab", "Enter"), str(other)),
    ]:
        press(*keys)
        wait_for(launched, expected)
        assert len(tmux("list-panes").splitlines()) == 2, screen()
    log = launched().splitlines()
    assert len(log) == 5, log
    action, sid, cwd = log[4].split(" ", 2)
    assert (action, cwd) == ("--session-id", str(other)), log
    uuid.UUID(sid)

    def active_agent():
        return tmux("capture-pane", "-p")

    assert "Close side pane?" in press("b")
    press("n")
    assert len(tmux("list-panes").splitlines()) == 2
    assert "Antigravity (0)" in press("b", "y", "P", "Tab")
    press("Tab", "Tab")
    assert "Need Attention (1) · T Auto off" in screen(), screen()
    assert "Auto on" in press("T")
    wait_for(active_agent, interactive)
    assert "Auto on" in press("b", "y")
    assert len(tmux("list-panes").splitlines()) == 1
    press("Enter")
    with sqlite3.connect(root / "state_5.sqlite") as db:
        db.execute("create table thread_read_receipts(thread_id,first_unread_turn)")
        db.execute("insert into thread_read_receipts values(?,1)", (codex,))
    session = root / "sessions/interactive.json"
    session.write_text(session.read_text().replace("waiting", "busy"))
    wait_for(screen, "READY FOR REVIEW")
    time.sleep(0.8)
    assert interactive in active_agent()
    press("b", "y")
    wait_for(active_agent, codex)
    assert "Auto off" in press("b", "y", "T")
    assert "Nothing needs attention" in press("d")
    assert "Auto off" in press("T", "a", "t")
    missing = root / "sessions/missing.json"
    append(missing, pid=os.getpid(), sessionId=str(uuid.uuid4()), kind="interactive",
           status="waiting", cwd=str(root / "gone"), name="missing")
    press("f", "T")
    assert "Auto off" in wait_for(screen, "Folder unavailable")
    missing.unlink()
    session.write_text(session.read_text().replace("busy", "waiting"))
    press("f")

    for name in ("codex", "claude"):
        stub(
            name,
            """echo "$*" >> "$HOME/remote"
if [ "$1" != "remote-control" ]; then read answer; fi""",
        )
    assert "Open remote control? · Claude" in press("l", "r")
    press("Enter")
    assert "Open remote control?" in press("m", "r")
    press("Escape")
    assert "host-wide" in press("c", "R")
    press("n")
    assert not (root / "remote").exists()
    press("l", "r", "y")
    wait_for((root / "remote").read_text, f"--resume {interactive} --remote-control")
    press("c", "R", "y")
    wait_for(lambda: tmux("capture-pane", "-p"), "Enable host remote control?")
    tmux("send-keys", "y", "Enter", "y", "Enter", "Enter")
    remote = wait_for((root / "remote").read_text, f"resume {codex}")
    assert remote.splitlines() == [
        f"--resume {interactive} --remote-control",
        "remote-control start",
        "remote-control pair",
        f"resume {codex}",
    ], remote

# Search shows only the parent. The completed grandchild still belongs to it.
with sqlite3.connect(root / "state_5.sqlite") as db:
    db.execute("create table thread_spawn_edges(parent_thread_id,child_thread_id,status)")
    db.executemany("insert into thread_spawn_edges values(?,?,?)", [
        (codex, "child", "open"), ("child", "grand", "completed"),
    ])
    for sid in ("child", "grand", "peer"):
        db.execute(
            "insert into threads values(?,?,?,?,?,?,0)",
            (sid, str(folder), sid, time.time(), str(root / "events"), "cli"),
        )
    append(root / "review", type="session_meta", payload=dict(id="guard", parent_thread_id="child"))
    append(root / "review", type="event_msg", payload=dict(type="task_complete"))
    db.execute("insert into threads values(?,?,?,?,?,?,0)",
               ("guard", str(folder), "Guardian review", time.time(), str(root / "review"), '{"subagent":{"other":"guardian"}}'))
    db.execute("update threads set title='TreeRoot' where id=?", (codex,))

with dashboard():
    prompt = press("/", "TreeRoot", "Enter", "x")
    assert "Hide 4 sessions?" in prompt and "TreeRoot" in prompt, prompt
    press("y")
    with sqlite3.connect(root / "agentwatch/hidden.sqlite") as db:
        assert set(db.execute("select app,sid from hidden")) == {
            ("Codex", codex), ("Codex", "child"), ("Codex", "grand"), ("Codex", "guard")
        }
    restored = press("u")
    for listing in (restored, press("s")):
        assert "[3] TreeRoot" in listing and "peer" in listing, listing
        assert all(name not in listing for name in ("child", "grand", "Guardian review", "[s]")), listing

# A previously hidden root can acquire new children after the archive action.
with sqlite3.connect(root / "agentwatch/hidden.sqlite") as db:
    db.execute("insert into hidden values(?,?)", ("Codex", codex))
with dashboard():
    for listing in (screen(), press("c")):
        assert "peer" in listing and "TreeRoot" not in listing, listing
        assert all(name not in listing for name in ("child", "grand", "Guardian review")), listing
    assert "[3] TreeRoot" in press("H")
    assert "[3] TreeRoot" in press("x", "H")
