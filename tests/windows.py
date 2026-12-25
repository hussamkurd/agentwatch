import json
import os
import pty
import shlex
import uuid

from support import append, dashboard, press, root, screen, stub, tmux, wait_for

folder = root / "project $ with spaces"
folder.mkdir()
sid = str(uuid.uuid4())
for name in ("codex", "claude", "gemini"):
    stub(name, 'echo "$0 $*" >> "$HOME/log"\nread answer')
stub("osascript", 'echo "$3" >> "$HOME/attach"')
chat = root / ".gemini/tmp/proj/chats/session-test.jsonl"
chat.parent.mkdir(parents=True)
(chat.parent.parent / ".project_root").write_text(str(folder))
append(chat, sessionId=sid, projectHash="proj")
append(chat, id="123", type="user", content=[dict(text="TestGemini")])

job = "20261224-123456-claude-123"
stub(
    ".claude/skills/delegate-mac-mini/delegate.sh",
    f"""
echo "$@" >> "$HOME/skill"
case "$1" in
    check) echo checked ;;
    start) cat "$7" > "$HOME/prompt"; echo {job} ;;
    wait) echo "=== exit: 0" ;;
esac
""",
)


def attach():
    log = root / "attach"
    return wait_for(lambda: log.read_text() if log.exists() else "", "attach-session").splitlines()[
        -1
    ]


def attached():
    return tmux("display-message", "-p", "-t", pane, "#{session_attached}")


with dashboard():
    assert "TestGemini" in press("g")
    press("Enter")
    pane = tmux("display-message", "-p", "#{pane_id}")
    assert pane != "%0"
    press("o")
    command = attach()
    name = tmux("display-message", "-p", "-t", pane, "#{session_name}")
    assert shlex.split(command)[-1] == "=" + name
    pid, fd = pty.fork()
    if not pid:
        os.execl("/bin/zsh", "zsh", "-fc", command)
    try:
        wait_for(attached, "1")
    finally:
        os.close(fd)
        os.waitpid(pid, 0)
    wait_for(attached, "0")
    append(chat, id="456", type="gemini", tokens=dict(total=12345))
    assert "12.3K" in press("r")
    press("o")
    assert attach() == command
    press("Enter")
    assert tmux("display-message", "-p", "#{pane_id}") == pane
    log = root / "log"
    assert log.read_text().splitlines() == [f"{root}/gemini --resume {sid}"]

    for keys, agent in [((), "claude"), (("Tab", "Tab"), "gemini")]:
        before = attach()
        press("N")
        assert attach() != before, "N did not request a new Terminal window immediately"
        new_target = shlex.split(attach())[-1][1:] + ":"
        assert "OpenCode" not in wait_for(lambda: screen(new_target), "NEW WINDOW")
        tmux("send-keys", "-t", new_target, *keys, "Enter")
        wait_for(log.read_text, agent + " --session-id")

    assert "OpenCode" not in press("n")
    press("Escape")
    independent = press("M", "Left")
    assert "[OpenCode]" in independent and "Find or path" in independent, independent
    press("Escape")
    menu = press("D")
    assert "[Claude]" in menu
    assert (
        "DELEGATE TO MAC MINI" in menu and "Claude" in menu and "Gemini" in menu and "Codex" in menu
    ), menu
    assert "TestGemini" in menu and "Find or path" not in menu
    locked = press("Down", "/tmp", "Tab")
    assert "[Codex]" in locked and "TestGemini" in locked and "/tmp▏" not in locked
    selected = press("Tab", "Tab")
    assert "[OpenCode]" in selected and sid[:24] in selected and "TestGemini" in selected, selected
    press("Tab")
    assert not (root / "skill").exists()
    press("Enter")
    target = shlex.split(attach())[-1][1:] + ":"
    form = wait_for(lambda: screen(target), "DELEGATE TO MAC MINI")
    assert "Selected:" in form and "TestGemini" in form and sid in form, form
    tmux(
        "send-keys",
        "-t",
        target,
        "Example task",
        "Enter",
        ".",
        "Enter",
        "1",
        "Enter",
        "y",
        "Enter",
    )
    wait_for(lambda: screen(target), "Enter to close")
    skill = root / "skill"
    calls = skill.read_text().splitlines()
    assert calls[0] == "check" and calls[1].startswith(
        "start --agent claude --mode read --prompt-file "
    )
    assert calls[2:] == [f"wait {job}"]
    record = root / "agentwatch/mini" / (job + ".json")
    saved = json.loads(record.read_text())
    assert saved["status"] == "Review" and saved["cwd"] == str(folder)
    assert saved["source"]["sid"] == sid and saved["source"]["app"] == "Gemini"
    assert (
        root / "prompt"
    ).read_text() == "Selected task: project $ with spaces - TestGemini\n\nExample task"
    assert "Mini ·" in press("a", "r")
    press("g", "Tab", "Enter")
    wait_for(lambda: tmux("capture-pane", "-p"), job)
    assert skill.read_text().splitlines() == calls + [f"wait {job}"]

    before = tmux("list-panes", "-a", "-F", "#{pane_id}")
    stub("osascript", "echo denied >&2; exit 1")
    assert "Terminal failed: denied" in press("N")
    assert tmux("list-panes", "-a", "-F", "#{pane_id}") == before
    stub("osascript", 'echo "$3" >> "$HOME/attach"')

    data = json.loads(record.read_text())
    for i in (1, 2):
        project = root / f"hidproj-{i}"
        project.mkdir()
        record.with_name(f"20261224-123456-claude-{i}.json").write_text(
            json.dumps(dict(data, cwd=str(project), title=project.name))
        )
    press("a", "r")
    press("X")
    hidden = press("H")
    assert "hidproj-1" in hidden and "hidproj-2" in hidden, hidden
    press("N")
    target = shlex.split(attach())[-1][1:] + ":"
    wait_for(lambda: screen(target), "NEW WINDOW")
    tmux("send-keys", "-t", target, "hidproj")
    result = wait_for(lambda: screen(target), "hidproj-1")
    assert "hidproj-2" in result, result
    tmux("send-keys", "-t", target, "Escape")
