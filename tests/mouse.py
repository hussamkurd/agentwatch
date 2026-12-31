import fcntl
import os
import pty
import select
import shlex
import struct
import subprocess
import termios
import time
import uuid
from functools import partial

from support import app, append, root, stub, tmux, wait_for

stub("osascript", '''if [ "$1" = "-l" ]; then echo '[[1,"A",0,0,900,600],[2,"B",900,0,1800,600]]'; exit; fi
echo "$3" >> "$HOME/attach"''')
stub("pbcopy", 'cat > "$HOME/copied"')
stub("open", 'echo "$1" >> "$HOME/log"')
stub(
    "claude",
    r"""printf 'https://example.org/one?a=1&b=2\n\033]8;;https://example.org/two\033\\CLICKME\033]8;;\033\\\n'
printf 'ordinary text file:///tmp/example\n\033[?1000h\033[?1006h'
read -r answer
echo "$answer" > "$HOME/answer"
read again""",
)
append(
    root / "sessions/1.json",
    pid=os.getpid(),
    sessionId=str(uuid.uuid4()),
    kind="interactive",
    status="waiting",
    cwd=str(root),
    name="DEMO-1234 Demo",
)

os.environ["AGENTWATCH_JIRA_URL"] = "https://jira.example.org/"
pid, fd = pty.fork()
if not pid:
    fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 28, 130, 0, 0))
    os.execl(app, str(app), "--hours", "37")

private = partial(tmux, server="agentwatch-live")


def send(data):
    os.write(fd, data)
    time.sleep(0.9)
    while select.select([fd], [], [], 0)[0]:
        if not os.read(fd, 65536):
            break


def click(x, y):
    send(f"\033[<0;{x};{y}M\033[<0;{x};{y}m".encode())


def active():
    return private("display-message", "-p", "#{pane_id}")


try:
    send(b"")
    def initial_screen():
        try:
            return private("capture-pane", "-p")
        except subprocess.CalledProcessError:
            return ""

    wait_for(initial_screen, "37h")
    click(6, 3)
    log = root / "log"
    wait_for(lambda: log.read_text() if log.exists() else "", "DEMO-1234")
    click(25, 3)
    agent = active()
    assert agent != "%0", private("capture-pane", "-p")
    wait_for(lambda: private("capture-pane", "-p"), "CLICKME")
    copied = root / "copied"
    assert private("display-message", "-p", "#{mouse_any_flag}") == "1"
    send(b"\033[<0;41;1M")
    assert len(log.read_text().splitlines()) == 1
    send(b"\033[<32;46;1M\033[<0;46;1m")
    assert copied.read_bytes() == b"https"
    assert private("show-buffer") == "https"
    click(43, 3)
    click(60, 3)
    assert len(log.read_text().splitlines()) == 1
    click(43, 1)
    wait_for(log.read_text, "https://example.org/one")
    click(43, 2)
    wait_for(log.read_text, "https://example.org/two")
    assert log.read_text().splitlines() == [
        "https://jira.example.org/browse/DEMO-1234",
        "https://example.org/one?a=1&b=2",
        "https://example.org/two",
    ]
    private("send-keys", "-t", "%0", "P")
    wait_for(lambda: private("capture-pane", "-p", "-t", "%0"), "OpenCode (0)")
    send(b"\x02D")
    assert active() == "%0"
    menu = private("capture-pane", "-p")
    assert "DELEGATE TO MAC MINI" in menu and "[Claude]" in menu and "OpenCode" in menu, menu
    assert "DEMO-1234" in menu and "Find or path" not in menu, menu
    click(3, 8)
    assert "DELEGATE TO MAC MINI" in private("capture-pane", "-p")
    send(b"\x1b")
    wait_for(lambda: private("capture-pane", "-p"), "AW ·")
    private("send-keys", "-t", "%0", "a")
    wait_for(lambda: private("capture-pane", "-p", "-t", "%0"), "DEMO-1234")
    private("select-pane", "-t", agent)
    send(b"\x02N")
    attach = root / "attach"
    command = wait_for(lambda: attach.read_text() if attach.exists() else "", "attach-session")
    name = shlex.split(command)[-1][1:]
    wait_for(lambda: private("capture-pane", "-p", "-t", name + ":"), "NEW WINDOW")
    private("send-keys", "-t", name + ":", "Escape")
    assert not (root / "skill").exists()
    private("select-pane", "-t", agent)
    for x, y in [(6, 3), (25, 3), (8, 1), (5, 16), (8, 25)]:
        click(x, y)
        assert "Close side pane?" in private("capture-pane", "-p", "-t", "%0")
        send(b"y")
        assert private("list-panes", "-F", "#{pane_id} #{pane_width} #{pane_active}") == "%0 130 1"
        assert len(log.read_text().splitlines()) == 3
        send(b"\r")
        assert active() == agent

    for shortcut in (b"\x02H", b"\x02h"):
        send(shortcut)
        assert private("list-panes", "-F", "#{pane_id}") == "%0"
        send(b"\r")
        assert active() == agent
    private("select-pane", "-t", "%0")
    send(b"by")
    assert private("list-panes", "-F", "#{pane_id}") == "%0"
    assert agent in private("list-panes", "-s", "-F", "#{pane_id}").splitlines()
    send(b"\r")
    assert active() == agent
    send(b"\x02O")
    wait_for(lambda: private("capture-pane", "-p", "-t", "%0"), "OPEN ON DISPLAY")
    send(b"\r")
    assert private("list-panes", "-t", "%0", "-F", "#{pane_id}") == "%0"
    name = private("display-message", "-p", "-t", agent, "#{session_name}")
    private("switch-client", "-t", name)
    assert active() == agent
    send(b"\033[<0;1;3M\033[<32;14;3M\033[<0;14;3m")
    assert copied.read_bytes() == b"ordinary text"
    click(3, 2)
    assert log.read_text().splitlines()[3:] == ["https://example.org/two"]
    send(b"hello\r")
    assert (root / "answer").read_text() == "hello\n"
finally:
    try:
        private("kill-server")
    except subprocess.CalledProcessError:
        pass
    os.close(fd)
    os.waitpid(pid, 0)
