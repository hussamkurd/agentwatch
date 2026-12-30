"""A dashboard exit must return control to the invoking shell even with parked agents."""

import fcntl
import os
import pty
import select
import struct
import termios
from functools import partial

from support import app, root, stub, tmux, wait_for

stub("claude", "echo running; read answer")


def check(key, park):
    marker = root / "returned"
    pid, fd = pty.fork()
    if not pid:
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 120, 0, 0))
        os.execl(
            "/bin/sh",
            "sh",
            "-c",
            '"$1"; echo "$? $PWD" > returned; read answer',
            "sh",
            app,
        )

    output = bytearray()

    def console():
        while select.select([fd], [], [], 0)[0]:
            data = os.read(fd, 65536)
            if not data:
                break
            output.extend(data)
        return output

    private = partial(tmux, server="agentwatch-live")
    try:
        wait_for(console, b"AGENTWATCH")
        home = private("display-message", "-p", "#{pane_id}")
        private("send-keys", "-t", home, "n", "Enter")
        wait_for(lambda: private("capture-pane", "-p"), "running")
        agent = private("display-message", "-p", "#{pane_id}")
        assert agent != home
        if park:
            os.write(fd, b"\x02h")
            wait_for(lambda: private("display-message", "-p", "#{pane_id}"), home)
        os.write(fd, key)
        def returned():
            # Keep reading the PTY like a terminal while tmux flushes its final frame.
            console()
            return marker.read_text() if marker.exists() else ""

        wait_for(returned, f"0 {root}")
        assert "running" in private("capture-pane", "-p", "-t", agent)
        assert not private("list-clients")
        marker.unlink()
    finally:
        private("kill-server")
        os.close(fd)
        os.waitpid(pid, 0)


check(b"q", True)
check(b"\x1b", True)
check(b"\x02q", False)
