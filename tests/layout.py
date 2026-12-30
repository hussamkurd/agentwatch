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
stub("osascript", '''if [ "$1" = "-l" ]; then echo '[[11,"Left",0,0,900,600],[22,"Right",900,0,1800,600]]'; exit; fi
case "$3" in /dev/*) echo "$3" >> "$HOME/focus"; [ ! -f "$HOME/deny" ] || exit 1; echo focused; exit;; esac
echo "$3" >> "$HOME/requests"
echo "placed $(cat "$HOME/tty")"''')

with dashboard():
    # Send the mouse protocol requested by curses inside this tmux pane.
    sgr = tmux("display-message", "-p", "#{mouse_sgr_flag}") == "1"
    click_second = "\033[<0;25;4M" if sgr else "\033[M" + bytes((32, 32 + 25, 32 + 4)).decode()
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
        assert "2 windows" in press("m", "O", "Down", "Enter")

        def viewer():
            return tmux("list-clients", "-F", "#{pane_id}")

        wait_for(viewer, first)
        assert tmux("list-panes", "-t", "%0", "-F", "#{pane_id}") == "%0"
        press(click_second)
        second = viewer()
        assert second and first != second, (first, second, screen())
        assert len((root / "launches").read_text().splitlines()) == 2
        target = (root / "tty").read_text()
        assert (root / "focus").read_text().splitlines() == [target] * 2
        press("Down", "r")
        assert (root / "focus").read_text().splitlines() == [target] * 2
        press("Enter")
        press("Enter")
        assert (root / "focus").read_text().splitlines() == [target] * 4
        (root / "deny").touch()
        assert "Could not confirm keyboard focus" in press("Enter")
        assert viewer() == first
        assert "unfinished" in screen(first)
        assert len((root / "requests").read_text().splitlines()) == 1
        press("Down")
        assert "One window" in press("m", "Down", "Down", "Down", "Enter")
        assert not viewer()
        panes = tmux("list-panes", "-t", "%0", "-f", "#{pane_active}", "-F", "#{pane_id}")
        assert panes == first, (panes, first, screen(), tmux("list-panes", "-a"))
        assert "unfinished" in screen(first)
        press(click_second)
        assert tmux("display-message", "-p", "#{pane_id}") == second, screen()
        assert "2 windows" in press("W", "Enter")
        assert "One window" in press("W")
    finally:
        os.close(fd)
        os.waitpid(pid, 0)
