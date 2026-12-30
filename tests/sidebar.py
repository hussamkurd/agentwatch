"""Exercise the real viewer and standalone diff through a private test server."""
import subprocess

from support import app, root, screen, tmux, wait_for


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
