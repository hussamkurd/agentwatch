"""Run each suite outside the checkout with its own home and tmux server."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ARCHIVE = TESTS.parent / "dist/agentwatch"
NATIVE = os.getenv("AW_TEST_NATIVE")


def install(root):
    binary = root / "App directory/agentwatch"
    binary.parent.mkdir()
    if NATIVE:
        shutil.copy2(NATIVE, binary)
        (root / "aw").symlink_to(binary)
        return
    with ARCHIVE.open("rb") as source, binary.open("wb") as target:
        target.write(source.readline())
        with zipfile.ZipFile(source) as original, zipfile.ZipFile(target, "w") as copy:
            original.getinfo("agentwatch/terminal.py")
            for name in original.namelist():
                data = original.read(name)
                if name == "agentwatch/alerts.py":
                    data = data.replace(b"/usr/bin/osascript", os.fsencode(root / "osascript"))
                if name == "agentwatch/terminal.py":
                    for tool in ("open", "osascript", "pbcopy"):
                        path = f"/usr/bin/{tool}".encode()
                        if path not in data:
                            raise RuntimeError(f"Cannot stub {path!r}")
                        data = data.replace(path, os.fsencode(root / tool))
                copy.writestr(name, data)
    binary.chmod(0o755)
    (root / "aw").symlink_to(binary)


def run(suite):
    with tempfile.TemporaryDirectory(dir="/private/tmp") as directory:
        root = Path(directory)
        (root / "sessions").mkdir()
        (root / "tmux").symlink_to(shutil.which("tmux"))
        for name in ("codex", "claude", "opencode", "open", "osascript", "pbcopy"):
            stub = root / name
            stub.write_text('#!/bin/sh\necho "$0 $*" >> "$HOME/unexpected"\nexit 1\n')
            stub.chmod(0o755)
        if suite == "background" and not NATIVE:
            shutil.copy2(ARCHIVE, root / "aw")
        else:
            install(root)
        env = dict.fromkeys(
            (
                "HOME",
                "XDG_STATE_HOME",
                "CODEX_HOME",
                "CLAUDE_CONFIG_DIR",
                "TMUX_TMPDIR",
                "TMPDIR",
                "AW_TEST_HOME",
            ),
            directory,
        )
        env.update(
            AGENTWATCH_DIFF_VIEWER="terminal",
            PATH=f"{root}:/usr/bin:/bin", TERM="xterm-256color", LANG="en_US.UTF-8", SHELL="/bin/sh"
        )
        if NATIVE:
            # Release builds use real macOS tools even when PATH points at our stubs.
            probe = subprocess.run(
                [root / "aw", "--test-scan"], cwd=root, env=env, capture_output=True, timeout=10
            )
            if probe.returncode or json.loads(probe.stdout)[0] != []:
                raise RuntimeError("AW_TEST_NATIVE requires a build with --features test-tools")
            env["AW_TEST_NATIVE"] = "1"
        subprocess.run(
            [sys.executable, "-B", "-E", "-s", TESTS / f"{suite}.py"], cwd=root, env=env, check=True
        )
        if (root / "unexpected").exists():
            raise AssertionError((root / "unexpected").read_text())
        print("PASS", suite, flush=True)


if __name__ == "__main__":
    for suite in (
        "background",
        "antigravity",
        "dashboard",
        "sidebar",
        "mouse",
        "windows",
        "layout",
        "exit",
        "focus",
        "conversation_pr",
        "session_terminal",
        "handoff",
        "recovery",
        "workflow",
    ):
        run(suite)
