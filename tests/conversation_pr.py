"""Check PR attribution, offline sidebar behavior and explicit browser handoff."""
import subprocess

from support import app, append, root, screen, stub, tmux, wait_for

repo = root / "repo"
repo.mkdir()
def git(*args):
    return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()

git("init", "-qb", "topic")
git("remote", "add", "origin", "https://github.com/example/project.git")
target = repo / "counter.py"
def commit(value):
    target.write_text(f"count = {value}\n")
    git("add", ".")
    git("-c", "user.name=Example", "-c", "user.email=test@example.invalid", "commit", "-qm", "update")
    return git("rev-parse", "HEAD")

base = commit(1)
log = root / "session.jsonl"
append(log, type="session_meta", payload=dict(git=dict(commit_hash=base)))
append(log, type="turn_context", payload=dict(model="gpt-test"))
append(log, type="event_msg", payload=dict(type="patch_apply_end", success=True, changes={str(target): {}}))
git("update-ref", "refs/remotes/origin/topic", commit(2))
url = "https://github.com/example/project/pull/42"
append(log, type="response_item", payload=dict(type="message", role="user", content=[
    dict(type="input_text", text="PR: https://github.com/example/project/pull/91")]))
append(log, type="response_item", payload=dict(type="message", role="assistant", content=[
    dict(type="output_text", text="Created PR: " + url)]))
config = root / ".config/agentwatch"
config.mkdir(parents=True)
(config / "explain-change").write_text("session-overview\n")
stub("gh", 'echo unexpected >> "$HOME/unexpected"; exit 1')
stub("open", 'printf "%s\\n" "$@" >> "$HOME/opened"')
stub("codex", 'cat > "$HOME/patch"; echo call >> "$HOME/calls"; echo "Count is now two"')
tmux("new-session", "-d", "-x", "150", "-y", "36", "cat")

def click(label):
    rows = wait_for(lambda: screen(side), label).splitlines()
    y, line = next((i, line) for i, line in enumerate(rows, 1) if label in line)
    x = line.index(label) + 1
    sgr = tmux("display-message", "-pt", side, "#{mouse_sgr_flag}") == "1"
    keys = (f"\033[<0;{x};{y}M\033[<0;{x};{y}m" if sgr else
            "".join("\033[M" + bytes((b, 32+x, 32+y)).decode() for b in (32, 35)))
    tmux("send-keys", "-t", side, "-l", keys)

try:
    side = tmux("split-window", "-dhP", "-F", "#{pane_id}", "-l", "40", app,
                "--changes", "%0", "Codex", str(repo), log, "topic")
    listing = wait_for(lambda: screen(side), "Count is now two")
    assert "PR #42" in listing and "#91" not in listing and "counter.py" in listing, listing
    assert "+count = 2" in (root / "patch").read_text()
    assert not (root / "opened").exists()
    click("Explain change")
    wait_for((root / "calls").read_text, "call\ncall")
    click("Review & merge")
    wait_for(lambda: screen(side), "Open PR #42")
    tmux("send-keys", "-t", side, "Enter")
    wait_for(lambda: screen(side), "Review & merge")
    assert not (root / "opened").exists()
    tmux("send-keys", "-t", side, "M")
    wait_for(lambda: screen(side), "Open PR #42")
    tmux("send-keys", "-t", side, "y")
    opened = root / "opened"
    assert wait_for(lambda: opened.read_text() if opened.exists() else "", url).strip() == url
    assert "check before merging" in (root / "patch").read_text()
    click("[Terminal]")
    assert wait_for(opened.read_text, str(repo)).splitlines() == [url, "-b", "com.apple.Terminal", str(repo)]
    git("remote", "remove", "origin")
    listing = wait_for(lambda: screen(side), "Review 1 ★")
    assert "Review & merge" not in listing and "Explain change" in listing, listing
    click("Explain change")
    wait_for((root / "calls").read_text, "call\ncall\ncall")
    git("switch", "-qc", "unrelated")
    commit(3)
    listing = wait_for(lambda: screen(side), "CHANGES · unrelated")
    assert "Review & merge" not in listing and "PR #42" not in listing, listing
    assert "Count is now two" not in listing and "No files to display" in listing, listing
    assert (root / "calls").read_text() == "call\ncall\ncall\n"
finally:
    tmux("kill-server")
