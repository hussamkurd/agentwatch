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

    for name in ("codex", "claude"):
        stub(
            name,
            """echo "$*" >> "$HOME/remote"
if [ "$1" != "remote-control" ]; then read answer; fi""",
        )
    press("l", "R")
    press("c", "R")
    wait_for(lambda: tmux("capture-pane", "-p"), "Enable host remote control?")
    tmux("send-keys", "y", "Enter", "y", "Enter", "Enter")
    remote = wait_for((root / "remote").read_text, f"resume {codex}")
    assert remote.splitlines() == [
        f"--resume {interactive} --remote-control",
        "remote-control start",
        "remote-control pair",
        f"resume {codex}",
    ], remote
