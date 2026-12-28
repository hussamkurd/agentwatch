"""Switch a single agent window between sessions while retaining a draft."""

import os
import pty
import uuid

from support import append, dashboard, press, root, screen, stub, tmux, wait_for

stub("claude", 'echo "$2" >> "$HOME/launches"\necho "$2"\nread answer')
for name in ("First", "Second"):
    append(
        root / f"sessions/{name}.json",
        pid=os.getpid(), sessionId=str(uuid.uuid4()), kind="interactive",
        status="waiting", cwd=str(root), name=name,
    )
stub("osascript", '''if [ "$1" = "-l" ]; then echo '[]'; exit; fi
echo "$3" >> "$HOME/requests"
echo "opened $(cat "$HOME/tty")"''')

with dashboard():
    assert "W two windows" in screen()
    press("Enter")
    first = tmux("display-message", "-p", "#{pane_id}")
    assert first != "%0" and not (root / "requests").exists()
    tmux("send-keys", "-t", first, "unfinished")
    pid, fd = pty.fork()
    if not pid:
        (root / "tty").write_text(os.ttyname(0))
        wait_for(lambda: "ready" if (root / "requests").exists() else "", "ready")
        os.execl("/bin/zsh", "zsh", "-fc", (root / "requests").read_text().strip())
    try:
        assert "2 windows" in press("W")
        press("Enter")

        def viewer():
            return tmux("list-clients", "-F", "#{pane_id}")

        wait_for(viewer, first)
        assert tmux("list-panes", "-t", "%0", "-F", "#{pane_id}") == "%0"
        press("Down", "Enter")
        second = viewer()
        assert second and first != second, (first, second, screen())
        assert len((root / "launches").read_text().splitlines()) == 2
        press("Down", "Enter")
        assert viewer() == first
        assert "unfinished" in screen(first)
        assert len((root / "requests").read_text().splitlines()) == 1
        assert "One window" in press("W")
        assert not viewer()
        press("Enter")
        panes = tmux("list-panes", "-t", "%0", "-f", "#{pane_active}", "-F", "#{pane_id}")
        assert panes == first, (panes, first, screen(), tmux("list-panes", "-a"))
        assert "unfinished" in screen(first)
    finally:
        os.close(fd)
        os.waitpid(pid, 0)
