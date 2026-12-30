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
    assert "interactive" not in press("x")
    assert "interactive" not in subprocess.check_output([app, "--once"], text=True)
    assert "interactive" in press("H")
    assert "interactive" not in press("x")
    assert "interactive" in press("H")
    assert "interactive" not in press("X")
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
        (("n", str(other), "Enter"), str(other)),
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

    assert "Antigravity (0)" in press("b", "g", "Tab")
    press("Tab", "Tab")
    assert "Need Attention (1) · T Auto off" in screen(), screen()
    assert "Auto on" in press("T")
    wait_for(active_agent, interactive)
    assert "Auto on" in press("b")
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
    press("b")
    wait_for(active_agent, codex)
    assert "Auto off" in press("b", "T")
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
    db.execute("update threads set title='TreeRoot' where id=?", (codex,))

with dashboard():
    press("/", "TreeRoot", "Enter", "x")
    with sqlite3.connect(root / "agentwatch/hidden.sqlite") as db:
        assert set(db.execute("select app,sid from hidden")) == {
            ("Codex", codex), ("Codex", "child"), ("Codex", "grand")
        }
    restored = press("u")
    assert all(title in restored for title in ("TreeRoot", "child", "grand", "peer")), restored
