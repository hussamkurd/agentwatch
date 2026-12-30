"""Reproducible mixed-provider load check. No real CLI accounts or network needed."""

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

APP = Path(os.environ.get("AW_TEST_BINARY", Path(__file__).resolve().parents[1] / "dist/agentwatch")).resolve()
LIVE = 32


def record(path, *events):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in events))


def fixtures(root):
    live = []
    projects = [root / name for name in ("billing", "catalog", "web", "search", "mobile")]
    tasks = (
        "Reconcile invoices",
        "Rebuild product index",
        "Test cart discounts",
        "Audit search filters",
        "Check offline queue",
        "Verify refund limits",
        "Refresh product images",
        "Check login flow",
        "Compare ranking results",
        "Verify push delivery",
        "Handle failed renewals",
        "Update SKU mapping",
        "Review landing page",
        "Measure query time",
        "Fix offline sync",
        "Validate tax rounding",
        "Detect duplicate products",
        "Review routing",
        "Check search pagination",
        "Test deep links",
    )
    for directory in projects:
        directory.mkdir()
    with sqlite3.connect(root / "state_5.sqlite") as db:
        db.execute("create table threads(id,cwd,title,updated_at,rollout_path,source,archived)")
        for i in range(120):
            folder = str(projects[i % len(projects)])
            sid = str(uuid.uuid4())
            if i < LIVE:
                live.append((sid, folder))
            record(
                root / "sessions" / f"{i}.json",
                dict(
                    pid=os.getpid(),
                    sessionId=sid,
                    status="waiting" if i % 31 == 0 else "busy",
                    cwd=folder,
                    name=f"APP-{1000 + i} {tasks[i % len(tasks)]}",
                    kind="interactive",
                ),
            )
            path = root / f"rollout-{i}.jsonl"
            record(path, dict(type="event_msg", payload=dict(type="task_started")))
            db.execute(
                "insert into threads values (?,?,?,?,?,?,0)",
                (
                    str(uuid.uuid4()),
                    folder,
                    f"OPS-{2000 + i} Run integration tests",
                    time.time(),
                    str(path),
                    "cli",
                ),
            )
            chat = root / ".gemini/tmp" / str(i) / "chats/session-demo.jsonl"
            source = str(uuid.uuid4())
            record(
                chat,
                dict(sessionId=source),
                dict(type="user", id="q", content=f"WEB-{3000 + i} Review layout"),
                dict(type="gemini", id="a", content=f"Review complete for WEB-{3000 + i}."),
            )
            (chat.parent.parent / ".project_root").write_text(folder)
            if i < 40:
                record(
                    root / "agentwatch/mini" / f"20260101-120000-claude-{i}.json",
                    dict(
                        app="Claude",
                        title="Verify layout",
                        status="Working",
                        started=time.time(),
                        cwd=folder,
                        mode="read",
                        source=dict(app="Gemini", sid=source),
                    ),
                )
    return live


def exercise(root, capture):
    env = dict.fromkeys(
        ("HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "XDG_STATE_HOME", "TMUX_TMPDIR", "TMPDIR"),
        str(root),
    )
    mux = shutil.which("tmux")
    if not mux:
        raise SystemExit("Install tmux first")
    (root / "tmux").symlink_to(mux)
    env.update(
        PATH=f"{root}:/usr/bin:/bin", TERM="xterm-256color", SHELL="/bin/sh", LANG="en_US.UTF-8"
    )

    def tm(*args):
        return subprocess.check_output(
            [mux, "-L", "agentwatch-live", "-f", "/dev/null", *args],
            text=True,
            cwd=root,
            env=env,
            timeout=10,
        ).strip()

    def wait(read, expected):
        deadline = time.monotonic() + 15
        while True:
            result = read()
            if expected in result:
                return result
            if time.monotonic() > deadline:
                raise AssertionError((expected, result))
            time.sleep(0.1)

    live = fixtures(root)
    tm("new-session", "-d", "-s", "workers", "/bin/sleep", "240")
    try:
        workers = []
        for sid, folder in live:
            pane = tm(
                "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", "workers:", "/bin/sleep", "240"
            )
            tm(
                "set-option",
                "-p",
                "-t",
                pane,
                "@aw_agent",
                json.dumps([["Claude", sid], folder, time.time()]),
            )
            workers.append(pane)

        def pids():
            return set(
                tm("list-panes", "-a", "-f", "#{@aw_agent}", "-F", "#{pane_pid}").splitlines()
            )

        original = pids()
        assert len(original) == LIVE
        start = time.monotonic()
        home = tm(
            "new-session",
            "-d",
            "-s",
            "demo",
            "-P",
            "-F",
            "#{pane_id}",
            "-x",
            "119",
            "-y",
            "22",
            str(APP),
        )

        def screen():
            return tm("capture-pane", "-p", "-t", home)

        def send(*keys):
            tm("send-keys", "-t", home, *keys)

        wait(screen, "All (400)")
        print(
            f"400 rows, {LIVE} live stand-ins. First list observed in {time.monotonic() - start:.2f}s"
        )
        if capture:
            time.sleep(0.8)
            capture.write_text(tm("capture-pane", "-e", "-p", "-t", home) + "\n")
        for key, label in (
            ("l", "Claude (160)"),
            ("c", "Codex (120)"),
            ("g", "Gemini (120)"),
            ("a", "All (400)"),
        ):
            send(key)
            wait(screen, label)
        send("/", "WEB-3119", "Enter")
        wait(screen, "All (1)")
        send("Space")
        wait(screen, "Review complete for WEB-3119.")
        send("q", "/", "C-u", "APP-1031", "Enter")
        wait(screen, live[-1][0])
        send("Enter")
        wait(lambda: tm("list-panes", "-t", home, "-F", "#{pane_id}"), workers[-1])
        assert original == pids()
        send("b", "/", "C-u", "Enter")
        wait(screen, "All (400)")
        for mode in ("Project", "Ticket", "Agent", "Status"):
            send("G")
            wait(screen, mode + " · 24h")
        record(
            root / "sessions/31.json",
            dict(
                pid=os.getpid(),
                sessionId=live[-1][0],
                status="waiting",
                name="APP-1031 Confirm rollout",
                cwd=live[-1][1],
            ),
        )
        wait(screen, "Confirm rollout")
        assert original == pids()
        print(
            "PASS filters, precise search, preview, same live pane, grouping and automatic refresh"
        )
    finally:
        tm("kill-server")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, help="write an ANSI capture of the sample list")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp:
        exercise(Path(tmp), options.capture)
