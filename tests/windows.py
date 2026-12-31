import json
import os
import pty
import shlex
import uuid

from oc_fixture import session as oc_session

from support import append, dashboard, press, root, screen, stub, tmux, wait_for

folder = root / "project $ with spaces"
folder.mkdir()
sid = "ses_" + uuid.uuid4().hex
for name in ("codex", "claude", "opencode"):
    stub(name, 'echo "$0 $*" >> "$HOME/log"\nread answer')
stub("osascript", 'echo "$3" >> "$HOME/attach"')
oc_session(root, sid, folder, "TestOpenCode")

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
    assert "TestOpenCode" in press("P")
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
    oc_session(root, sid, folder, "TestOpenCode", tokens=12345)
    assert "12.3K" in press("f")
    press("o")
    assert attach() == command
    assert "One window" in press("W")
    assert tmux("display-message", "-p", "#{pane_id}") == pane
    log = root / "log"
    assert log.read_text().splitlines() == [f"{root}/opencode --session {sid}"]

    monitors = root / "displays"
    monitors.write_text(json.dumps([
        [61, "Demo", 0, 24, 1024, 768], [74, "Demo", -1280, -300, 0, 500],
    ]))
    stub("osascript", '''if [ "$1" = "-l" ]; then
    cat "$HOME/displays"
    if [ -f "$HOME/disconnect" ]; then echo '[]' > "$HOME/displays"; fi
else
    echo "$3" >> "$HOME/attach"
    echo "$4 $5 $6 $7" >> "$HOME/positions"
    if [ "$#" = 7 ]; then echo placed; fi
fi''')
    positions = root / "positions"
    menu = press("m", "O")
    assert "OPEN ON DISPLAY" in menu and menu.count("Demo") == 2, menu
    press("Escape")
    wait_for(screen, "OpenCode (1)")
    assert not positions.exists()
    tmux("send-keys", "-t", pane, "draft")
    press("O", "Down", "Enter")
    assert "2 windows" in wait_for(screen, "Terminal opened on Demo")
    assert positions.read_text().strip() == "-1280 -300 0 500"
    assert "draft" in screen(pane)
    oc_session(root, sid, folder, "TestOpenCode", tokens=23456)
    wait_for(screen, "23.5K")
    press("O", "Enter")
    assert positions.read_text().splitlines() == ["-1280 -300 0 500"] * 2
    (root / "disconnect").touch()
    assert "Display unavailable" in press("O", "Enter")
    monitors.write_text('[[42, "Solo", 0, 0, 960, 640]]')
    assert "Display unavailable" in press("O")
    assert len(positions.read_text().splitlines()) == 4
    assert log.read_text().splitlines() == [f"{root}/opencode --session {sid}"]
    assert "One window" in press("W")
    assert tmux("display-message", "-p", "#{pane_id}") == pane
    assert "draft" in screen(pane)

    for keys, agent in [((), "claude"), (("@op", "Tab"), "opencode")]:
        before = attach()
        press("N")
        assert attach() != before, "N did not request a new Terminal window immediately"
        new_target = shlex.split(attach())[-1][1:] + ":"
        assert "OpenCode" in wait_for(lambda: screen(new_target), "NEW WINDOW")
        tmux("send-keys", "-t", new_target, *keys, "Enter")
        wait_for(log.read_text, "claude --session-id" if agent == "claude" else "/opencode \n")

    assert "@ agent" in press("n")
    assert "No matching agents" in press("@none", "Enter")
    assert "[Codex]" in press("C-u", "@c", "Down", "Enter")
    assert "[Antigravity]" in press("@agy", "Tab")
    assert "[Codex]" in press("@CO", "Tab")
    assert "Find or path" in press(str(root / "missing/child"), "Enter")
    (root / "project Z").mkdir()
    options = press("C-u", "~/proj")
    assert options.index("project $ with spaces") < options.index("project Z"), options
    assert "project Z/▏" in press("Down", "Tab")
    press("Escape")
    independent = press("M", "Left")
    assert "[OpenCode]" in independent and "Find or path" in independent, independent
    press("Escape")
    menu = press("D")
    assert "[Claude]" in menu
    assert (
        "DELEGATE TO MAC MINI" in menu and "Claude" in menu and "OpenCode" in menu and "Codex" in menu
    ), menu
    assert "TestOpenCode" in menu and "Find or path" not in menu
    locked = press("Down", "/tmp", "Tab")
    assert "[Codex]" in locked and "TestOpenCode" in locked and "/tmp▏" not in locked
    selected = press("Tab")
    assert "[OpenCode]" in selected and sid[:24] in selected and "TestOpenCode" in selected, selected
    press("Tab")
    assert not (root / "skill").exists()
    press("Enter")
    target = shlex.split(attach())[-1][1:] + ":"
    form = wait_for(lambda: screen(target), "DELEGATE TO MAC MINI")
    assert "Selected:" in form and "TestOpenCode" in form and sid in form, form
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
    assert saved["source"]["sid"] == sid and saved["source"]["app"] == "OpenCode"
    assert (
        root / "prompt"
    ).read_text() == "Selected task: project $ with spaces - TestOpenCode\n\nExample task"
    assert "Mini ·" in press("a", "f")
    press("P", "Tab", "Tab", "Enter")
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
    press("a", "f")
    press("X", "y")
    hidden = press("H")
    assert "hidproj-1" in hidden and "hidproj-2" in hidden, hidden
    press("N")
    target = shlex.split(attach())[-1][1:] + ":"
    wait_for(lambda: screen(target), "NEW WINDOW")
    tmux("send-keys", "-t", target, "hidproj")
    result = wait_for(lambda: screen(target), "hidproj-1")
    assert "hidproj-2" in result, result
    tmux("send-keys", "-t", target, "Escape")
