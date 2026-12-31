"""Return to the dashboard from a side pane and an independent tmux client."""
import os
import uuid
from functools import partial

from support import app, append, root, stub, tmux, wait_for

outer = partial(tmux, server="outer")
private = partial(tmux, server="agentwatch-live")
stub("claude", 'echo "$2"; read draft')
stub("osascript", 'echo "$3" >> "$HOME/focused"; echo focused')
(root / "focused").touch()
(root / "projects/demo").mkdir(parents=True)
for title in ("First", "Second"):
    sid = str(uuid.uuid4())
    append(root / f"sessions/{title}.json", pid=os.getpid(), sessionId=sid, kind="interactive",
           status="waiting", cwd=str(root), name=title)
    append(root / "projects/demo" / (sid + ".jsonl"), type="assistant", message=dict(content=[]))

def dashboard():
    return private("capture-pane", "-p", "-t", "%0")

def check_return(source):
    (root / "focused").write_text("")
    outer("send-keys", "-t", source, "C-b", "h")
    try:
        wait_for((root / "focused").read_text, host)
    except AssertionError:
        print(private("list-keys", "-T", "prefix", "h"), dashboard()[:300], flush=True)
        raise
    assert private("display-message", "-p", "-t", "%0", "#{pane_active}") == "1"
    outer("send-keys", "-t", "%0", "a", "Down")
    wait_for(dashboard, "2/2")

outer("new-session", "-d", "-x", "150", "-y", "30", "env", "-u", "TMUX", "-u", "TMUX_PANE",
      "TERM_PROGRAM=Apple_Terminal", "TERM=xterm-256color", app)
try:
    wait_for(lambda: outer("capture-pane", "-p"), "First")
    host = private("list-clients", "-t", "%0", "-F", "#{client_tty}")
    assert host.startswith("/dev/")
    outer("send-keys", "Enter")
    wait_for(lambda: private("list-panes", "-t", "%0", "-F", "#{pane_id}"), "%1")
    outer("send-keys", "-l", "draft-h")
    wait_for(lambda: private("capture-pane", "-p", "-t", "%1"), "draft-h")
    wait_for(lambda: private("display-message", "-p", "-t", "%1", "#{pane_active}"), "1")
    wait_for((root / "focused").read_text, host)
    outer("send-keys", "-t", "%0", "C-b", "v")
    wait_for(lambda: private("list-panes", "-F", "#{pane_id}"), "%2")
    wait_for(lambda: private("capture-pane", "-p", "-t", "%2"), "[Terminal]")
    private("send-keys", "-t", "%2", "q")
    wait_for(lambda: private("display-message", "-p", "-t", "%1", "#{pane_active}"), "1")
    check_return("%0")
    assert "draft-h" in private("capture-pane", "-p", "-t", "%1")
    other = outer("new-window", "-dP", "-F", "#{pane_id}", "env", "-u", "TMUX", "-u", "TMUX_PANE",
                  "tmux", "-L", "agentwatch-live", "new-session", "-s", "other", "cat")
    outer("send-keys", "-t", "%0", "Up")
    wait_for(dashboard, "1/2")
    wait_for(lambda: private("list-clients", "-F", "#{session_name}"), "other")
    check_return(other)
    assert "other" in private("list-clients", "-F", "#{session_name}")
finally:
    private("kill-server")
