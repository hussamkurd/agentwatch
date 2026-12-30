"""Exercise the real viewer and standalone diff through a private test server."""
import os
import subprocess
import time
import uuid
from functools import partial

from support import app, append, root, screen, stub, tmux, wait_for


def git(*args):
    subprocess.run(["git", "-C", repo, *args], check=True)


repo = root / "project with spaces"
repo.mkdir()
git("init", "-q", "-b", "topic")
small = repo / "a[1];"
big = repo / "larger"
small.write_text("old\n")
big.write_text("one\n")
git("add", ".")
git("-c", "user.name=Demo", "-c", "user.email=test@example.invalid", "commit", "-qm", "Initial")
git("remote", "add", "origin", "https://example.invalid/demo")
git("update-ref", "refs/remotes/origin/topic", "HEAD")
small.write_text("updated\n")
big.write_text("large\n" * 120)
tmux("new-session", "-d", "-x", "140", "-y", "22", "-s", "review", "cat")
try:
    tmux("split-window", "-dh", "-l", "40", app, "--changes", "%0", "Claude", str(repo), "", "previous")
    listing = wait_for(lambda: screen("%1"), "+120 -1")
    assert "Origin (cached) · matches" in listing and "Session · previous" in listing, listing
    assert listing.index("larger") < listing.index(small.name)
    colors = tmux("capture-pane", "-ep", "-t", "%1")
    assert "\x1b[" in colors and "+120" in colors
    tmux("select-pane", "-t", "%1")
    tmux("send-keys", "-t", "%1", "Down")
    wait_for(lambda: screen("%1"), "2/2")
    small.write_text("updated\n" * 150 + "last line\n")
    wait_for(lambda: screen("%1"), "1/2")
    tmux("send-keys", "-t", "%1", "Enter")
    diff = wait_for(lambda: tmux("capture-pane", "-p"), "+updated")
    assert small.name in diff and "-old" in diff and "+large" not in diff, diff
    tmux("send-keys", "End")
    assert "DIFF" in wait_for(lambda: tmux("capture-pane", "-p"), "+last line")
    tmux("send-keys", "q")
    wait_for(lambda: tmux("display-message", "-p", "#{pane_id}"), "%0")
    listing = screen("%1")
    y = next(i for i, line in enumerate(listing.splitlines(), 1) if "larger" in line)
    sgr = tmux("display-message", "-pt", "%1", "#{mouse_sgr_flag}") == "1"
    click = f"\033[<0;6;{y}M" if sgr else "\033[M" + bytes((32, 38, 32 + y)).decode()
    tmux("send-keys", "-t", "%1", "-l", click)
    diff = wait_for(lambda: tmux("capture-pane", "-p"), "+large")
    assert "larger" in diff and "+updated" not in diff, diff
    tmux("send-keys", "q")
    wait_for(lambda: tmux("display-message", "-p", "#{pane_id}"), "%0")
finally:
    tmux("kill-server")

# The outer terminal sends real mouse coordinates through the private server's bindings.
outer = partial(tmux, server="terminal")
private = partial(tmux, server="agentwatch-live")
stub("claude", 'echo "$2"\nread -r answer')
sessions = {}
(root / "projects/demo").mkdir(parents=True)
for title, path in (("Receipts", small), ("Invoices", big)):
    sid = sessions[title] = str(uuid.uuid4())
    append(root / f"sessions/{title}.json", pid=os.getpid(), sessionId=sid, kind="interactive",
           status="waiting", cwd=str(repo), name=title)
    log = root / "projects/demo" / (sid + ".jsonl")
    edit = dict(type="tool_use", id="edit", name="Edit", input=dict(file_path=str(path)))
    result = dict(type="tool_result", tool_use_id="edit", is_error=False)
    append(log, type="assistant", message=dict(content=[edit]))
    append(log, type="user", message=dict(content=[result]))


def open_session(title, expected):
    private("send-keys", "-t", "%0", "/", "C-u", title, "Enter", "Enter")
    wait_for(lambda: private("capture-pane", "-p"), sessions[title])
    agent = private("display-message", "-p", "#{pane_id}")
    layout = wait_for(lambda: private("list-panes", "-F", "#{pane_id} #{pane_left} #{@aw_changes_owner}"),
                      " " + agent)
    sidebar, left, _ = next(line.split() for line in layout.splitlines() if line.endswith(" " + agent))
    listing = wait_for(lambda: private("capture-pane", "-p", "-t", sidebar), big.name)
    rows = listing.splitlines()
    marked = [i for i, line in enumerate(rows, 1) if "★" in line and expected.name in line]
    assert len(marked) == 1 and sum("★" in line and "+" in line for line in rows) == 1, listing
    return agent, int(left) + 6, marked[0]


outer("new-session", "-d", "-x", "190", "-y", "36", "env", "-u", "TMUX", "-u", "TMUX_PANE",
      "TERM=xterm-256color", app)
try:
    wait_for(lambda: outer("capture-pane", "-p"), "Receipts")
    first, x, y = open_session("Receipts", small)
    outer("send-keys", "-l", "draft")
    outer("send-keys", "-l", f"\033[<0;{x};{y}M\033[<0;{x};{y}m")
    patch = wait_for(lambda: private("capture-pane", "-p"), "+updated")
    assert "-old" in patch and "+large" not in patch, patch
    # Leave the diff open across refreshes, then verify the same sidebar survives.
    before = private("list-panes", "-t", first, "-F", "#{pane_id}")
    time.sleep(3.5)
    outer("send-keys", "q")
    wait_for(lambda: private("display-message", "-p", "#{pane_id}"), first)
    time.sleep(3.5)
    assert private("list-panes", "-t", first, "-F", "#{pane_id}") == before
    assert "draft" in private("capture-pane", "-p")
    outer("send-keys", "C-b", "h")
    wait_for(lambda: private("display-message", "-p", "#{pane_id}"), "%0")
    second, _, _ = open_session("Invoices", big)
    assert first != second
finally:
    private("kill-server")
