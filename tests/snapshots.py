"""Black-box comparisons against an optional original executable."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

source = Path(os.environ.get("AW_TEST_BINARY", Path(__file__).resolve().parents[1] / "dist/agentwatch")).resolve()
reference = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None


def check(*args, stdin="", code=0):
    def run(binary):
        process = subprocess.run(
            [binary, *args],
            input=stdin,
            capture_output=True,
            text=True,
            env=env,
            cwd=home,
            timeout=10,
            check=False,
        )
        return process.returncode, process.stdout, process.stderr

    actual = run(link)
    if reference:
        expected = run(reference)
        assert actual == expected, (args, actual, expected)
    assert actual[0] == code, (args, actual)
    return actual[1:]


with tempfile.TemporaryDirectory() as temp:
    home = Path(temp)
    env = {"HOME": temp, "XDG_STATE_HOME": temp, "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"}
    copy = home / "copied tool"
    copy.mkdir()
    binary = copy / "agentwatch"
    shutil.copy2(source, binary)
    link = home / "bin/agentwatch"
    link.parent.mkdir()
    link.symlink_to(binary)
    for flag in ("--version", "-V"):
        version = subprocess.check_output([link, flag], text=True, env=env, cwd=home, timeout=10)
        assert version.strip() in ("agentwatch 2.5.0 (Rust)", "agentwatch 2.5.0 (Python)"), version
    out, err = check("--once")
    assert out == "No recent sessions\n" and "codex unavailable" in err
    assert "hours must be positive" in check("--hours", "0", code=2)[1]
    assert "Bad job ID" in check("--mini-job", "../wrong", code=1)[1]
    check("--open-pane-link", "invalid", code=1)
    state = home / "agentwatch"
    mini = state / "mini"
    mini.mkdir(parents=True)
    now = int(time.time())

    def job(i, title, status, age):
        sid = f"20261224-101010-claude-{i}"
        file = mini / (sid + ".json")
        stamp = now - age
        file.write_text(
            json.dumps(
                {
                    "app": "Claude",
                    "status": status,
                    "started": stamp,
                    "mode": "read",
                    "cwd": "/example/checkout",
                    "title": title,
                }
            )
        )
        os.utime(file, (stamp, stamp))
        return sid

    job(1, "DEMO-123 long job", "Working", 95000)
    recent = job(2, "Old prompt", "Review", 4200)
    job(3, "Latest prompt", "Review", 8400)
    job(4, "Outside cutoff", "Done", 95000)
    hidden = job(5, "Hidden prompt", "Review", 6900)
    db = sqlite3.connect(state / "hidden.sqlite")
    db.execute("create table hidden(app,sid)")
    db.execute("insert into hidden values(?,?)", ("Claude", hidden))
    db.execute("create table interactions(app,sid,stamp)")
    db.execute(
        "insert into interactions values(?,?,?)", ("Claude", "20261224-101010-claude-3", now - 200)
    )
    db.commit()
    out, err = check()
    assert "DEMO-123" in out and "Hidden prompt" not in out and "Outside cutoff" not in out
    assert out.index("Latest prompt") < out.index("Old prompt")
    assert "Outside cutoff" in check("--hours", "48")[0]
    history = home / "custom"
    history.mkdir()
    env["CLAUDE_CONFIG_DIR"] = "~/custom"
    (history / "history.jsonl").write_text(json.dumps({"sessionId": recent, "timestamp": now * 1000}) + "\n")
    out, _ = check("--once")
    assert out.index("Old prompt") < out.index("Latest prompt")
    del env["CLAUDE_CONFIG_DIR"]
    db.execute("drop table interactions")
    db.execute("create table interactions(broken)")
    db.commit()
    db.close()
    out, err = check("--once")
    assert "no such column" in err and "Hidden prompt" not in out
    assert out.index("Old prompt") < out.index("Latest prompt")
    helper = home / ".claude/skills/delegate-mac-mini/delegate.sh"
    helper.parent.mkdir(parents=True)
    helper.write_text('#!/bin/sh\ntouch "$HOME/unexpected"\nexit 1\n')
    helper.chmod(0o700)
    for mode in ("1", "2", "3"):
        check("--delegate-form", "Claude", stdin="Check fixtures\n.\n" + mode + "\nn\n")
    assert not (home / "unexpected").exists()
    print(
        "PASS standalone snapshots, input errors, state, hidden fallback, delegation cancellation"
    )
