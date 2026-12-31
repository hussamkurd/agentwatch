"""Exercise the real viewer and standalone diff through a private test server."""
import os
import re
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
transcript = root / "private-transcript.jsonl"
append(transcript, type="user", message=dict(content="private user message"))
append(transcript, type="assistant", message=dict(model="claude-test-1", content=[]))


def edit(path, *, structured=False):
    call = str(uuid.uuid4())
    change = dict(type="tool_use", id=call, name="Edit", input=dict(file_path=str(path)))
    append(transcript, type="assistant", message=dict(model="claude-test-2", content=[change], stop_reason="tool_use"))
    result = dict(type="tool_result", tool_use_id=call)
    if not structured:
        result["is_error"] = False
    evidence = dict(filePath=str(path), structuredPatch=[]) if structured else None
    append(transcript, type="user", message=dict(content=[result]), toolUseResult=evidence)


def finish_turn():
    append(transcript, type="assistant", message=dict(model="claude-test-2", content=[], stop_reason="end_turn"))


def click_row(pane, label):
    listing = wait_for(lambda: screen(pane), label)
    y = next(i for i, line in enumerate(listing.splitlines(), 1) if label in line)
    sgr = tmux("display-message", "-pt", pane, "#{mouse_sgr_flag}") == "1"
    if sgr:
        click = f"\033[<0;6;{y}M\033[<0;6;{y}m"
    else:
        click = "".join("\033[M" + bytes((button, 38, 32 + y)).decode() for button in (32, 35))
    tmux("send-keys", "-t", pane, "-l", click)


def open_sidebar(provider="Claude", log=transcript, recorded="topic"):
    return tmux("split-window", "-dhP", "-F", "#{pane_id}", "-l", "40", app,
                "--changes", "%0", provider, str(repo), log, recorded)


for path in (small, repo / ".env.test", repo / "config.py"):
    edit(path)
edit(big, structured=True)
finish_turn()
append(transcript, type="assistant", isSidechain=True, message=dict(model="claude-other", content=[]))
os.environ["ANTHROPIC_API_KEY"] = "claude-fixture"
os.environ["OPENAI_API_KEY"] = "codex-fixture"
tmux("new-session", "-d", "-x", "140", "-y", "22", "-s", "review", "cat")
try:
    assert open_sidebar(recorded="previous") == "%1"
    listing = wait_for(lambda: screen("%1"), "+120 -1")
    assert "Origin (cached) · matches" in listing and "Session · previous" in listing, listing
    assert listing.index("larger") < listing.index(small.name)
    colors = tmux("capture-pane", "-ep", "-t", "%1")
    assert "\x1b[" in colors and "+120" in colors
    tmux("select-pane", "-t", "%1")
    tmux("send-keys", "-t", "%1", "Down")
    wait_for(lambda: screen("%1"), "2/2")
    small.write_text("updated\n" + "".join(f"updated {i}\n" for i in range(1, 150)) + "last line\n")
    wait_for(lambda: screen("%1"), "1/2")
    tmux("send-keys", "-t", "%1", "Enter")
    diff = wait_for(lambda: tmux("capture-pane", "-p"), "+updated")
    assert small.name in diff and "-old" in diff and "+large" not in diff, diff
    summary = "Summary · +151 −1 · 1 changed block"
    assert summary in diff, diff
    colored = tmux("capture-pane", "-ep")
    for color, marker in [(1, "-"), (2, "+")]:
        assert re.search(rf"\x1b\[(?:3|38;5;){color}m{re.escape(marker)}\x1b", colored), colored[:1200]
    assert "48;5;" not in colored
    tmux("send-keys", "End")
    assert summary in wait_for(lambda: tmux("capture-pane", "-p"), "+last line")
    tmux("send-keys", "q")
    wait_for(lambda: tmux("display-message", "-p", "#{pane_id}"), "%0")
    # Opening a file is local. Only e asks for its explanation. Hold the
    # simulated answer until the viewer has demonstrated it can still scroll.
    config = root / ".config/agentwatch/explain-change"
    config.parent.mkdir(parents=True)
    config.write_text("session\n")
    calls = root / "calls"
    calls.touch()
    provider_stub = r'''
test "$PWD" = / && test -z "$TMUX" || exit 1
case "$0" in
  */claude) test -z "$OPENAI_API_KEY$CODEX_HOME" || exit 1 ;;
  */codex) test -z "$ANTHROPIC_API_KEY$CLAUDE_CONFIG_DIR" || exit 1 ;;
esac
printf '%s\n' "${0##*/}" "$@" > "$HOME/arguments"
cat > "$HOME/request"
echo $$ >> "$HOME/calls"
while [ ! -e "$HOME/answer" ]; do sleep 0.1; done
test -s "$HOME/answer" || exit 1
cat "$HOME/answer"
'''
    stub("claude", provider_stub)
    stub("codex", provider_stub)

    def check_model(provider, model):
        command = (root / "arguments").read_text().splitlines()
        assert command[0] == provider and command[command.index("--model") + 1] == model, command
        assert not {"--resume", "--continue"} & set(command)
        if provider == "claude":
            assert "--no-session-persistence" in command and command[command.index("--tools") + 1] == ""
        else:
            assert "--ephemeral" in command

    big.write_text("staged\n")
    git("add", "larger")
    big.write_text("large\n" * 119 + "final row\n")
    wait_for(lambda: screen("%1"), "+121")
    assert not calls.read_text()
    click_row("%1", "larger")
    diff = wait_for(lambda: tmux("capture-pane", "-p"), "+large")
    assert "larger" in diff and "+updated" not in diff and "e explain" in diff.lower(), diff
    tmux("send-keys", "End")
    wait_for(lambda: tmux("capture-pane", "-p"), "+final row")
    assert not calls.read_text()
    tmux("send-keys", "Home", "e")
    wait_for(lambda: tmux("capture-pane", "-p"), "explaining this file")
    wait_for(calls.read_text, "\n")
    check_model("claude", "claude-test-2")
    request = (root / "request").read_text()
    assert "$explain-change" in request and "Staged ·" in request and "Unstaged ·" in request
    assert "+staged" in request and "+final row" in request and "+updated" not in request
    tmux("send-keys", "End")
    wait_for(lambda: tmux("capture-pane", "-p"), "+final row")
    answer = root / "answer"
    answer.write_text("Updates the list.\nBefore one → Now large\nLook at line 1\n")
    wait_for(lambda: tmux("capture-pane", "-p"), "Updates the list.")
    tmux("send-keys", "Home")
    assert "Look at line 1" in wait_for(lambda: tmux("capture-pane", "-p"), "-one")
    assert len(calls.read_text().splitlines()) == 1

    def close_patch():
        tmux("send-keys", "q")
        wait_for(lambda: tmux("display-message", "-p", "#{pane_id}"), "%0")

    close_patch()
    answer.write_text("")
    tmux("send-keys", "-t", "%1", "Home", "Enter")
    wait_for(lambda: tmux("capture-pane", "-p"), "+updated")
    tmux("send-keys", "e")
    failed = wait_for(lambda: tmux("capture-pane", "-p"), "Claude unavailable")
    assert "+updated" in failed and "Updates the list." not in failed
    close_patch()
    answer.unlink()
    tmux("send-keys", "-t", "%1", "Enter")
    wait_for(lambda: tmux("capture-pane", "-p"), "+updated")
    tmux("send-keys", "e")
    wait_for(lambda: tmux("capture-pane", "-p"), "explaining this file")
    wait_for(lambda: str(len(calls.read_text().splitlines())), "3")
    pid = int(calls.read_text().splitlines()[-1])
    close_patch()
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pass
    else:
        raise AssertionError("Closing the file left the CLI running")
    secret = repo / ".env.test"
    secret.write_text("private fixture\n")
    wait_for(lambda: screen("%1"), ".env.test")
    tmux("send-keys", "-t", "%1", "End", "Enter")
    assert "private fixture" not in wait_for(lambda: tmux("capture-pane", "-p"), "Content hidden")
    close_patch()
    assert len(calls.read_text().splitlines()) == 3
    secret.unlink()
    settings = repo / "config.py"
    for key in ("DB_PASSWORD", "CLIENT_SECRET", "GITHUB_TOKEN"):
        settings.write_text(f"{key} = 'demo'\n")
        wait_for(lambda: screen("%1"), "config.py")
        tmux("send-keys", "-t", "%1", "End", "Enter")
        wait_for(lambda: tmux("capture-pane", "-p"), key)
        tmux("send-keys", "e")
        assert key in wait_for(lambda: tmux("capture-pane", "-p"), "Local only")
        close_patch()
        assert len(calls.read_text().splitlines()) == 3
    # The overview covers eligible files in the list, without the transcript,
    # hidden paths or credentials. Navigation and unchanged refreshes reuse it.
    tmux("kill-pane", "-t", "%1")
    secret.write_text("private fixture\n")
    unrelated = repo / "unrelated.py"
    unrelated.write_text("outside this session\n")
    config.write_text("session-overview\n")
    answer.write_text("Two files changed.\n")
    sidebar = open_sidebar()
    wait_for(lambda: screen(sidebar), "Two files changed.")
    check_model("claude", "claude-test-2")
    request = (root / "request").read_text()
    assert "$explain-change" in request and "session overview" in request.lower()
    assert "+updated" in request and "+final row" in request
    for excluded in ("private fixture", "GITHUB_TOKEN", "private user message", "outside this session", str(transcript)):
        assert excluded not in request
    tmux("send-keys", "-t", sidebar, "Down", "Home", "Enter")
    wait_for(lambda: tmux("capture-pane", "-p"), "+updated")
    close_patch()
    time.sleep(3.5)
    assert "Two files changed." in screen(sidebar)
    assert len(calls.read_text().splitlines()) == 4
    # Reopening the same sidebar reuses the last result even if the next
    # provider call would produce a different answer.
    tmux("kill-pane", "-t", sidebar)
    answer.write_text("Refreshed on click.\n")
    sidebar = open_sidebar()
    wait_for(lambda: screen(sidebar), "Two files changed.")
    click_row(sidebar, "unrelated.py")
    opened = wait_for(lambda: tmux("capture-pane", "-p"), "+outside this session")
    assert "e explain" in opened.lower(), opened
    close_patch()
    assert len(calls.read_text().splitlines()) == 4
    click_row(sidebar, "Overview")
    wait_for(lambda: screen(sidebar), "Refreshed on click.")
    assert len(calls.read_text().splitlines()) == 5
    answer.write_text("Refreshed by key.\n")
    tmux("send-keys", "-t", sidebar, "r")
    wait_for(lambda: screen(sidebar), "Refreshed by key.")
    assert len(calls.read_text().splitlines()) == 6

    # Matching line counts must not hide a completed change. Intermediate
    # writes and unrelated checkout edits must not spend a request.
    answer.write_text("Updated overview.\n")
    original = small.read_text()
    edit(small)
    small.write_text(original.replace("updated", "pending"))
    unrelated.write_text("new unrelated content\nanother line\n")
    time.sleep(3.6)
    assert "Refreshed by key." in screen(sidebar)
    assert len(calls.read_text().splitlines()) == 6
    small.write_text(original.replace("updated", "changed"))
    finish_turn()
    wait_for(lambda: screen(sidebar), "Updated overview.")
    request = (root / "request").read_text()
    assert "+changed" in request and "pending" not in request and "new unrelated" not in request
    assert len(calls.read_text().splitlines()) == 7
    small.write_text(original)
    tmux("kill-pane", "-t", sidebar)

    codex = root / "codex.jsonl"
    append(codex, type="turn_context", payload=dict(model="gpt-test"))
    append(codex, type="event_msg", payload=dict(type="task_started"))
    append(codex, type="event_msg", payload=dict(type="patch_apply_end", success=True, changes={str(big): {}}))
    append(codex, type="event_msg", payload=dict(type="task_complete"))
    answer.write_text("Only Codex edits.\n")
    sidebar = open_sidebar("Codex", codex)
    wait_for(lambda: screen(sidebar), "Only Codex edits.")
    check_model("codex", "gpt-test")
    request = (root / "request").read_text()
    assert "+final row" in request and "+updated" not in request and "new unrelated" not in request
    assert len(calls.read_text().splitlines()) == 8
    # A failed manual retry preserves the last answer and never auto-retries.
    answer.write_text("")
    tmux("send-keys", "-t", sidebar, "r")
    assert "Only Codex edits." in wait_for(lambda: screen(sidebar), "Codex unavailable")
    tmux("kill-pane", "-t", sidebar)
    sidebar = open_sidebar("Codex", codex)
    wait_for(lambda: screen(sidebar), "Only Codex edits.")
    time.sleep(1)
    assert len(calls.read_text().splitlines()) == 9
    tmux("kill-pane", "-t", sidebar)
    # Never guess a model when there is edit evidence but no model record.
    missing = root / "no-model.jsonl"
    append(missing, type="event_msg", payload=dict(type="patch_apply_end", success=True, changes={str(big): {}}))
    sidebar = open_sidebar("Codex", missing)
    wait_for(lambda: screen(sidebar), "larger")
    tmux("send-keys", "-t", sidebar, "r")
    time.sleep(1)
    assert len(calls.read_text().splitlines()) == 9
    tmux("kill-pane", "-t", sidebar)
    # A model without edit evidence permits a single explicit request only.
    manual = root / "manual.jsonl"
    append(manual, type="turn_context", payload=dict(model="gpt-test"))
    sidebar = open_sidebar("Codex", manual)
    wait_for(lambda: screen(sidebar), "Overview · local Git")
    click_row(sidebar, "unrelated.py")
    opened = wait_for(lambda: tmux("capture-pane", "-p"), "new unrelated")
    assert "e explain" in opened.lower() and len(calls.read_text().splitlines()) == 9
    answer.write_text("Selected file only.\n")
    tmux("send-keys", "e")
    wait_for(lambda: tmux("capture-pane", "-p"), "Selected file only.")
    request = (root / "request").read_text()
    assert "new unrelated" in request and "+final row" not in request and "$explain-change" in request
    assert len(calls.read_text().splitlines()) == 10
    check_model("codex", "gpt-test")
    close_patch()
    tmux("kill-pane", "-t", sidebar)
    unrelated.unlink()
    secret.unlink()
    settings.unlink()
    config.unlink()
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


def wheel(direction):
    outer("send-keys", "-l", f"\033[<{direction};15;12M")


def check_patch(first_line):
    def body():
        lines = private("capture-pane", "-p").splitlines()
        return lines[body_row] if summary in lines else ""

    assert wait_for(body, first_line) == first_line


outer("new-session", "-d", "-x", "190", "-y", "36", "env", "-u", "TMUX", "-u", "TMUX_PANE",
      "TERM=xterm-256color", app)
try:
    wait_for(lambda: outer("capture-pane", "-p"), "Receipts")
    first, x, y = open_session("Receipts", small)
    outer("send-keys", "-l", "draft")
    outer("send-keys", "-l", f"\033[<0;{x};{y}M\033[<0;{x};{y}m")
    patch = wait_for(lambda: private("capture-pane", "-p"), "+updated")
    assert "-old" in patch and "+large" not in patch, patch
    body_row = next(i for i, line in enumerate(patch.splitlines()) if line.startswith("Unstaged"))
    body = patch.splitlines()[body_row:-1]
    wheel(65)
    check_patch(body[3])
    wheel(64)
    check_patch(body[0])
    wheel(64)
    outer("send-keys", "Down")
    check_patch(body[2])
    outer("send-keys", "Up", "j")
    check_patch(body[1])
    outer("send-keys", "k")
    check_patch(body[0])
    outer("send-keys", "Right")
    wait_for(lambda: private("capture-pane", "-p"), "\n" + body[2][16:])
    outer("send-keys", "Left", "PageDown")
    check_patch("+updated " + str(int(body[-1].split()[-1]) + 1))
    outer("send-keys", "PageUp")
    check_patch(body[0])
    outer("send-keys", "End")
    bottom = wait_for(lambda: private("capture-pane", "-p"), "+last line")
    wheel(65)
    outer("send-keys", "Up")
    check_patch("+updated " + str(int(bottom.splitlines()[body_row].split()[-1]) - 2))
    # Leave the diff open across refreshes, then verify the same sidebar survives.
    before = private("list-panes", "-t", first, "-F", "#{pane_id}")
    time.sleep(3.5)
    outer("send-keys", "q")
    wait_for(lambda: private("display-message", "-p", "#{pane_id}"), first)
    time.sleep(3.5)
    assert private("list-panes", "-t", first, "-F", "#{pane_id}") == before
    assert "draft" in private("capture-pane", "-p")
    outer("send-keys", "-l", f"\033[<0;{x};{y}M\033[<0;{x};{y}m")
    wait_for(lambda: private("capture-pane", "-p"), "+updated")
    wheel(65)
    check_patch(body[3])
    outer("send-keys", "q")
    wait_for(lambda: private("display-message", "-p", "#{pane_id}"), first)
    outer("send-keys", "C-b", "h")
    wait_for(lambda: private("display-message", "-p", "#{pane_id}"), "%0")
    second, _, _ = open_session("Invoices", big)
    assert first != second
finally:
    private("kill-server")
