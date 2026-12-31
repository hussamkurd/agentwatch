"""Exercise the packaged dashboard with local jobs and a simulated notification sender."""

import json
import sqlite3
import time

from support import dashboard, press, root, screen, stub, wait_for

alerts = root / "alerts"
stub("osascript", 'echo "$3" >> "$HOME/alerts"')
jobs = root / "agentwatch/mini"
jobs.mkdir(parents=True)


def save(number, project, status):
    folder = root / project
    folder.mkdir(exist_ok=True)
    job = jobs / f"20261224-120000-claude-{number}.json"
    record = dict(
        app="Claude",
        title=f"Private job {number}",
        started=time.time(),
        status=status,
        cwd=str(folder),
        mode="read",
    )
    tmp = job.with_suffix(".tmp")
    tmp.write_text(json.dumps(record))
    tmp.replace(job)


save(1, "alpha", "Working")
save(2, "alpha", "Done")
save(3, "beta", "Done")

with dashboard():
    assert "alerts off" in screen()
    assert "Archive" in press("m")
    assert "AGENTWATCH" in press("m")
    assert "◆" in press("m", "p")
    assert "Project" in press("G")
    # Archive the displayed project across statuses, leaving the other Done job alone.
    prompt = press("X")
    assert "Hide 2 sessions?" in prompt and "alpha" in prompt, prompt
    after = press("y")
    assert "Private job 3" in after and "alpha" not in after, after
    assert "Restored 2" in press("u")
    with sqlite3.connect(root / "agentwatch/hidden.sqlite") as db:
        db.execute("begin immediate")
        press("A")
        wait_for(screen, "locked")
        assert "alerts off" in screen()
    assert "alerts on" in press("A")
    assert not alerts.exists()

with dashboard():
    assert "alerts on" in screen() and "◆" in screen()
    assert not alerts.exists()
    assert "Codex (0)" in press("c")
    save(1, "alpha", "Review")
    press("f")
    wait_for(lambda: alerts.read_text() if alerts.exists() else "", "finished")
    assert "1/3  alpha - Mini · Private job 1" in press("!")
    assert "alerts off" in press("A")
    save(1, "alpha", "Require input")
    assert "Retry remote job" in press("f")
    assert alerts.read_text().splitlines() == ["A session finished."]
