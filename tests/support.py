import json
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

root = Path(os.environ["AW_TEST_HOME"])
app = root / "aw"


def append(path, **record):
    with path.open("a") as stream:
        print(json.dumps(record), file=stream)


def stub(name, body):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)


def tmux(*args, server="test"):
    return subprocess.check_output(
        ["tmux", "-L", server, "-f", "/dev/null", *args], timeout=8, text=True
    ).strip()


def wait_for(read, expected):
    deadline = time.monotonic() + 8
    while True:
        actual = read()
        if expected in actual:
            return actual
        if time.monotonic() >= deadline:
            raise AssertionError((expected, actual))
        time.sleep(0.1)


def screen(target="%0"):
    return tmux("capture-pane", "-p", "-t", target)


def press(*keys):
    tmux("select-pane", "-t", "%0")
    tmux("send-keys", "-t", "%0", *keys)
    time.sleep(0.9)
    return screen()


@contextmanager
def dashboard():
    tmux("new-session", "-d", "-x", "142", "-y", "35", app, "--hours", "24")
    try:
        wait_for(screen, "AGENTWATCH")
        yield
    finally:
        tmux("kill-server")
