"""Private dashboards share live PTYs but never take over an attached controller."""

import fcntl
import os
import pty
import select
import struct
import subprocess
import termios
import uuid

from oc_fixture import session as oc_session
from contextlib import contextmanager
from functools import partial

from support import app, append, root, stub, tmux, wait_for

private = partial(tmux, server="agentwatch-live")
(root / "launches").touch()
(root / "attach").touch()
for binary in ("claude", "opencode"):
    stub(binary, 'echo "$2 $$" >> "$HOME/launches"\necho "$2 $$"\nread answer')
stub("osascript", 'echo "$3" >> "$HOME/attach"')
project = root / "project end;"
project.mkdir()
claude, opencode = str(uuid.uuid4()), "ses_" + uuid.uuid4().hex
append(
    root / "sessions/1.json",
    pid=os.getpid(),
    sessionId=claude,
    status="waiting",
    cwd=str(project),
    name="One",
)
transcript = root / "projects/demo" / (claude + ".jsonl")
transcript.parent.mkdir(parents=True)
append(transcript, gitBranch="feature/one", type="assistant", message={"content": "Fixed receipts"})
oc_session(root, opencode, root, "Two")


@contextmanager
def launch(command=None):
    pid, fd = pty.fork()
    if not pid:
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 120, 0, 0))
        if command == "viewer":
            (root / "tty").write_text(os.ttyname(0))
            command = wait_for((root / "attach").read_text, "attach-session")
        if command:
            os.execl("/bin/zsh", "zsh", "-fc", command)
        os.execl(app, str(app))

    def console():
        while select.select([fd], [], [], 0)[0]:
            data = os.read(fd, 65536)
            if not data:
                break
            output.extend(data)
        return output

    console.send = lambda keys: os.write(fd, keys)
    output = bytearray()
    try:
        yield console
    finally:
        os.close(fd)
        os.waitpid(pid, 0)


def home():
    return private("list-panes", "-a", "-f", "#{@aw_home}", "-F", "#{pane_id}")


def panes():
    return private(
        "list-panes",
        "-a",
        "-f",
        "#{@aw_agent}",
        "-F",
        "#{pane_id} #{pane_pid} #{pane_tty} #{@aw_agent}",
    )


def quit_dashboard(target):
    private("send-keys", "-t", target, "q", "y")
    wait_for(lambda: str(not private("list-clients")), "True")


def viewer():
    return private("list-clients", "-f", "#{m:aw-*,#{session_name}}", "-F", "#{pane_id}")


@contextmanager
def managed(target, *keys):
    (root / "attach").write_text("")
    (root / "tty").write_text("")
    with launch("viewer"):
        wait_for((root / "tty").read_text, "/dev/")
        private("send-keys", "-t", target, *keys)
        wait_for(viewer, "%")
        yield


try:
    os.environ["XDG_CONFIG_HOME"] = str(root / "old")
    with launch() as read:
        wait_for(read, b"AGENTWATCH")
        first = home()
        wait_for(read, b"@feature/one")
        private("send-keys", "-t", first, "l", "Enter")
        side = wait_for(panes, claude).split()[0]
        wait_for(read, b"Fixed receipts")
        assert private("display-message", "-p", "#{pane_id}") == side
        append(transcript, gitBranch="feature/two", type="assistant",
               message={"content": "Updated taxes #[bold] #(echo unsafe)"})
        wait_for(read, b"Updated taxes")
        wait_for(read, b"feature/two")
        assert private("display-message", "-p", "#{pane_id}") == side
        append(transcript, type="assistant", message={"content": (
            "Restored **904 of 916** connections. " + "Verified pool health. " * 20
            + "\n| Pool | Count |\n|---|---|\n| East | 61 |\nRestore the remaining files?"
        )})
        wait_for(read, b"Restore the remaining files?")
        assert private("show-options", "-v", "status") == "5"
        assert "Restored 904 of 916" in private("display-message", "-p", "#{E:status-format[2]}")
        assert "Verified pool" in private("display-message", "-p", "#{E:status-format[3]}")
        assert private("display-message", "-p", "#{pane_id}") == side
        append(transcript, type="assistant", message={"content": "Updated taxes again"})
        wait_for(read, b"Updated taxes again")
        assert private("show-options", "-v", "status") == "3"
        # Opening the sidebar must never replace the original PTY or lose input.
        subprocess.run(["git", "init", "-q", project], check=True)
        (project / "example.txt").write_text("pending change\n")
        private("send-keys", "-t", side, "draft")
        def owned(tag):
            read()
            return private("list-panes", "-a", "-f", "#{@aw_" + tag + "_owner}",
                           "-F", "#{pane_id} #{@aw_" + tag + "_owner}")

        read.send(b"\x02v")
        full = wait_for(lambda: owned("full"), side).split()[0]
        wait_for(lambda: private("capture-pane", "-p", "-t", full), "example.txt")
        private("send-keys", "-t", full, "Enter")
        wait_for(lambda: owned("diff"), side)
        read.send(b"\x02h")
        wait_for(lambda: str(not owned("full") and not owned("diff")), "True")
        wait_for(lambda: private("list-panes", "-t", first, "-F", "#{pane_id}").strip(), first)
        private("send-keys", "-t", first, "Enter")
        wait_for(lambda: private("list-panes", "-t", first, "-F", "#{pane_id}"), side)
        private("resize-window", "-t", side, "-x", "190")
        sidebar = wait_for(lambda: owned("changes"), side).split()[0]
        assert private("display-message", "-p", "-t", side, "#{pane_active}") == "1"
        wait_for(lambda: private("capture-pane", "-p", "-t", sidebar), "example.txt")
        read.send(b"\x02v")
        wait_for(lambda: str(not owned("changes")), "True")
        read.send(b"\x02v")
        wait_for(lambda: owned("changes"), side)
        read.send(b"\x02h")
        wait_for(lambda: str(not owned("changes")), "True")
        assert private("list-panes", "-t", first, "-F", "#{pane_id}") == first
        private("send-keys", "-t", first, "Enter")
        wait_for(lambda: owned("changes"), side)
        private("resize-window", "-t", side, "-x", "120")
        wait_for(lambda: str(not owned("changes")), "True")
        assert "draft" in private("capture-pane", "-p", "-t", side)
        private("select-pane", "-t", first)
        private("send-keys", "-t", first, "P", "o")
        original = sorted(wait_for(panes, opencode).splitlines())
        standalone = next(line.split()[0] for line in original if opencode in line)
        def footer(pane):
            return private("display-message", "-p", "-t", pane, "#{E:status-format[2]}")
        wait_for(lambda: footer(standalone), "Two")
        assert "Updated taxes" in footer(side)
        assert "Updated taxes" not in footer(standalone)
        wait_for(lambda: (root / "launches").read_text(), opencode)
        with launch() as second:
            wait_for(second, b"already open")
            assert home() == first
        quit_dashboard(first)

    os.environ["AGENTWATCH_USD_PER_MILLION"] = '{"Claude":4}'
    os.environ["DELEGATE_HOST"] = "fixture-host"
    os.environ["XDG_CONFIG_HOME"] = str(root / "current")
    with launch() as read:
        wait_for(read, b"AGENTWATCH")
        current = home()
        assert current and current != first
        for name in ("AGENTWATCH_USD_PER_MILLION", "DELEGATE_HOST", "XDG_CONFIG_HOME"):
            assert private("show-environment", "-t", current, name) == f"{name}={os.environ[name]}"
        private("send-keys", "-t", current, "l", "Enter")
        wait_for(lambda: private("list-panes", "-t", current, "-F", "#{pane_id}"), side)
        private("select-pane", "-t", current)
        private("send-keys", "-t", current, "P", "o")
        wait_for(lambda: str(len((root / "attach").read_text().splitlines())), "2")
        assert sorted(panes().splitlines()) == original
        assert len((root / "launches").read_text().splitlines()) == 2
        private("send-keys", "-t", side, "Enter")
        wait_for(lambda: str(claude not in panes()), "True")
        private("send-keys", "-t", current, "l", "Enter")
        replacement = wait_for(panes, claude)
        assert not any(line.startswith(side + " ") for line in replacement.splitlines())
        quit_dashboard(current)
    stub("osascript", '''if [ "$1" = "-l" ]; then echo '[[1,"Left",0,0,800,600],[2,"Right",800,0,1600,600]]'; exit; fi
case "$3" in /dev/*) echo "$3" >> "$HOME/focus"; echo focused; exit;; esac
echo "$3" >> "$HOME/attach"
echo "$4 $5 $6 $7" >> "$HOME/positions"
echo "placed $(cat "$HOME/tty")"''')
    private("set-environment", "-g", "TERM_PROGRAM", "Apple_Terminal")
    del os.environ["XDG_CONFIG_HOME"]
    with launch() as first_read:
        wait_for(first_read, b"AGENTWATCH")
        first = home()
        assert private("show-environment", "-t", first, "XDG_CONFIG_HOME") == "-XDG_CONFIG_HOME"
        with managed(first, "P", "O", "Down", "Enter"):
            live = viewer()
            private("send-keys", "-t", live, "unfinished")
            original = sorted(panes().splitlines())
            private("send-keys", "-t", first, "q", "y")
            wait_for(lambda: str(not home()), "True")
            wait_for(lambda: str("dashboard-" not in private("list-clients", "-F", "#{session_name}")), "True")
            with launch() as read:
                wait_for(read, b"2 windows")
                current = home()
                assert (root / "focus").read_text().splitlines() == [(root / "tty").read_text()]
                private("send-keys", "-t", current, "f", "l", "Enter")
                wait_for(lambda: str(viewer() != live and bool(viewer())), "True")
                private("send-keys", "-t", current, "P", "Enter")
                wait_for(viewer, live)
                assert private("list-panes", "-t", current, "-F", "#{pane_id}") == current
                assert len((root / "attach").read_text().splitlines()) == 1
                assert sorted(panes().splitlines()) == original
                private("detach-client", "-s", private("display-message", "-p", "-t", live, "#{session_name}"))
                with managed(current, "Enter"):
                    assert viewer() == live
                    assert (root / "positions").read_text().splitlines() == ["800 0 1600 600"] * 2
                wait_for(lambda: str(not viewer()), "True")
                private("send-keys", "-t", current, "W")
                wait_for(lambda: private("list-panes", "-t", current, "-F", "#{pane_id}"), live)
                host = private("list-clients", "-t", current, "-F", "#{client_tty}")
                assert host.startswith("/dev/")
                wait_for(lambda: (root / "focus").read_text().splitlines()[-1], host)
                assert private("display-message", "-p", "-t", live, "#{pane_active}") == "1"
                assert "unfinished" in private("capture-pane", "-p", "-t", live)
                private("select-pane", "-t", current)
                (root / "attach").write_text("")
                private("send-keys", "-t", current, "o", "W")
                late = wait_for((root / "attach").read_text, "attach-session")
                screen = lambda: private("capture-pane", "-p", "-t", current)
                # The previous return notice can still be visible while the new launch is pending.
                wait_for(lambda: str(not private("show-options", "-gqv", "@aw_pending")), "True")
                wait_for(screen, "One window · agent beside the list")
                with launch(f"({late}) && echo cancelled") as delayed:
                    wait_for(delayed, b"cancelled")
                assert not viewer()
                assert private("display-message", "-p", "-t", live, "#{pane_active}") == "1"
                private("select-pane", "-t", current)
                session = "aw-11111111111111"
                independent = private("new-session", "-ds", session, "-P", "-F", "#{pane_id}", "sleep 60")
                with launch(f"exec tmux -L agentwatch-live attach-session -t {session}"):
                    wait_for(viewer, independent)
                    private("send-keys", "-t", current, "W", "Enter")
                    wait_for(screen, "Two windows")
                    private("send-keys", "-t", current, "W")
                    wait_for(screen, "One window")
                    assert viewer() == independent
                wait_for(lambda: str(not viewer()), "True")
                private("send-keys", "-t", current, "W", "Enter")
                wait_for(screen, "Two windows")
                with managed(current, "n", "Enter"):
                    created = viewer()
                    assert created != live
                    wait_for(lambda: (root / "focus").read_text().splitlines()[-1], (root / "tty").read_text())
                    private("send-keys", "-t", current, "W")
                    wait_for(lambda: private("list-panes", "-t", current, "-f", "#{pane_active}", "-F", "#{pane_id}"), created)
                    wait_for(lambda: (root / "focus").read_text().splitlines()[-1], host)
                quit_dashboard(current)
finally:
    private("kill-server")
