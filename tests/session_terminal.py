"""Open an SSH shell from a full-width Changes view in an isolated tmux server."""
from support import app, root, screen, tmux, wait_for

folder = root / "project" / "work #S #{session_name} ' $(touch unexpected);"
folder.mkdir(parents=True)
tmux("new-session", "-d", "-x", "80", "-y", "24", "-s", "review", "cat")


def menu(cwd):
    cwd = str(cwd)
    if cwd.endswith(";"):
        cwd = cwd[:-1] + r"\;"
    pane = tmux("new-window", "-P", "-F", "#{pane_id}", "env", "SSH_CONNECTION=test",
                app, "--changes", "%0", "Claude", cwd, "", "", "full")
    wait_for(lambda: screen(pane), "[Terminal]")
    return pane


try:
    side = menu(folder)
    tmux("send-keys", "-t", side, "t")
    wait_for(lambda: tmux("list-windows", "-F", "#{window_name}"), "Terminal")
    shell = tmux("display-message", "-p", "#{pane_id}")
    assert shell not in ("%0", side)
    tmux("send-keys", "-t", shell, 'pwd -P > "$HOME/actual"', "Enter")
    actual = root / "actual"
    wait_for(lambda: actual.read_text() if actual.exists() else "", str(folder.resolve()))
    tmux("move-window", "-d", "-s", "review:0", "-t", "review:9")
    tmux("send-keys", "-t", shell, "echo still-running", "Enter")
    wait_for(lambda: screen(shell), "still-running")
    tmux("send-keys", "-t", shell, "exit", "Enter")
    wait_for(lambda: tmux("list-windows", "-F", "#{session_windows}"), "2")
    tmux("send-keys", "-t", "%0", "agent-ok", "Enter")
    wait_for(screen, "agent-ok")
    folder.rmdir()
    for pane in (side, menu("project")):
        tmux("send-keys", "-t", pane, "t")
        wait_for(lambda: screen(pane), "Folder unavailable")
    assert tmux("display-message", "-p", "#{session_windows}") == "3"
    folder.mkdir()
    tmux("kill-pane", "-t", "%0")
    tmux("send-keys", "-t", side, "t")
    wait_for(lambda: screen(side), "Agent unavailable")
    assert tmux("display-message", "-p", "#{session_windows}") == "2"
finally:
    tmux("kill-server")
