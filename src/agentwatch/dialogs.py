"""Keyboard overlays for the dashboard. No agent process is started here."""

import curses
import json
import os
import subprocess
import sys
import time
import textwrap
from contextlib import contextmanager, suppress

from . import gitinfo
from .model import Row
from .paths import EXECUTABLE
from .screen import configure
from .terminal import tm
from .view import clip, fit, task

ENTER = ("\n", "\r", curses.KEY_ENTER)


@contextmanager
def _overlay(win):
    win.timeout(350)
    try:
        yield
    finally:
        win.timeout(400)
        win.erase()


def _key(win):
    try:
        return win.get_wch()
    except curses.error:
        return None


def _put(win, y, text, attr=0):
    h, w = win.getmaxyx()
    if 0 <= y < h:
        with suppress(curses.error):
            win.addstr(y, 0, clip(text, w - 1), attr)


def panel(win, title, lines):
    """Render a scrollable local preview or a refreshing checkout summary."""
    start = 0
    with _overlay(win):
        while True:
            h, w = win.getmaxyx()
            height = max(1, h - 4)
            content = lines() if callable(lines) else lines
            body = []
            for line in content:
                body.extend(textwrap.wrap(line, max(1, w - 3), replace_whitespace=False) or [""])
            start = min(max(0, start), max(0, len(body) - height))
            win.erase()
            _put(win, 0, title, curses.A_BOLD)
            for i, line in enumerate(body[start : start + height], 2):
                _put(win, i, line)
            _put(
                win,
                h - 1,
                f"Esc back · ↑↓ scroll   {min(start + height, len(body))}/{len(body)}",
                curses.A_DIM,
            )
            key = _key(win)
            if key in ("\x1b", "q", " ", *ENTER):
                return
            start += {
                curses.KEY_UP: -1,
                "k": -1,
                curses.KEY_DOWN: 1,
                "j": 1,
                curses.KEY_NPAGE: height,
                curses.KEY_PPAGE: -height,
            }.get(key, 0)


def actions(win, row, pinned, hidden, two_windows=False):
    options = [
        ("Enter", "Switch agent window" if two_windows else "Open side pane", 10),
        ("o", "Use separate window for all agents", ord("o")),
        ("O", "Choose display for all agents", ord("O")),
        ("W", "Return to side pane" if two_windows else "Use two windows", ord("W")),
        ("Space", "Preview last response", 32),
        ("D", "Delegate this task", ord("D")),
        ("r", "Remote control", ord("r")),
        ("v", "View Git changes", ord("v")),
        ("J", "Open Jira ticket", ord("J")),
        ("e", "Rename locally", ord("e")),
        ("p", "Unpin" if pinned else "Pin", ord("p")),
        ("x", "Restore" if hidden else "Archive with subagents", ord("x")),
    ]
    return _choose(win, row, "ACTIONS · " + row.app, options)


def confirm_remote(win, row):
    if row.mini or row.app not in ("Claude", "Codex"):
        raise ValueError("Remote control only supports local Claude and Codex")
    action = (
        "Resume this session with remote control"
        if row.app == "Claude"
        else "Continue to host-wide remote control setup"
    )
    return _choose(
        win, row, "Open remote control? · " + row.app,
        [("n", "Cancel", False), ("y", action, True)],
    )


def choose_display(win, row, displays, previous):
    options = []
    for i, (number, (name, (x, y, right, bottom))) in enumerate(displays.items(), 1):
        options.append((str(i), f"{name} · {right-x}×{bottom-y} · ({x}, {y})", number))
    index = list(displays).index(previous) if previous in displays else 0
    return _choose(win, row, "OPEN ON DISPLAY", options, index)


def _choose(win, row, title, options, index=0):
    with _overlay(win):
        while True:
            win.erase()
            h, w = win.getmaxyx()
            _put(win, 0, title, curses.A_BOLD)
            _put(win, 1, task(row) if row else "Agent window")
            count = max(1, h - 5)
            first = max(0, index - count + 1)
            for i, (shortcut, label, _) in enumerate(options[first : first + count], first):
                text = f" {shortcut:<6} {label}"
                _put(
                    win,
                    i - first + 3,
                    fit(text, max(1, w - 1)),
                    curses.A_REVERSE if i == index else 0,
                )
            _put(win, h - 1, "↑↓ choose · Enter run · Esc back", curses.A_DIM)
            key = _key(win)
            if key in ("\x1b", "q", "m"):
                return None
            if key in ENTER:
                return options[index][2]
            if key in (curses.KEY_UP, "k"):
                index = (index - 1) % len(options)
            elif key in (curses.KEY_DOWN, "j"):
                index = (index + 1) % len(options)
            elif isinstance(key, str):
                for shortcut, _, value in options:
                    if key == shortcut or (key == " " and shortcut == "Space"):
                        return value


def edit(win, label, initial="", on_change=None):
    value = initial
    with _overlay(win):
        while True:
            if on_change:
                on_change(value)
            else:
                win.erase()
            h, w = win.getmaxyx()
            y = h - 2 if on_change else 1
            _put(
                win,
                y,
                fit(f"{label} › " + value[-max(1, w - len(label) - 6) :] + "▏", max(1, w - 1)),
                curses.A_REVERSE,
            )
            _put(win, y + 1, "Enter save · Esc cancel · Ctrl+U clear", curses.A_DIM)
            key = _key(win)
            if key in ENTER:
                return value.strip()
            if key == "\x1b":
                return None
            if key in ("\x7f", "\b", curses.KEY_BACKSPACE):
                value = value[:-1]
            elif key == "\x15":
                value = ""
            elif isinstance(key, str) and key.isprintable() and len(value) < 120:
                value += key


def help_screen(win):
    panel(
        win,
        "AGENTWATCH · SHORTCUTS",
        [
            "1 · Navigation",
            "Uppercase = Shift + letter. Ctrl is Control on Mac, Windows and Linux keyboards.",
            "↑↓ or k/j move · Page Up/Down scroll · ? help · m actions · Esc clear or quit · q quit",
            "",
            "2 · Find and organize",
            "/ search · Ctrl+U clear · G group by status, project, ticket or agent",
            "t Need Attention · T toggle Auto in that tab",
            "Tab filter · a all · c Codex · l Claude · P OpenCode · i Antigravity",
            "e rename · p pin · d reviewed · x archive tree · X section · H hidden · u undo",
            "",
            "3 · Inspect",
            "m actions · Space answer · v Git · J Jira · U daily usage",
            "A toggle desktop notifications · ! jump to latest alert",
            "",
            "4 · Start and resume",
            "W use two windows or return and focus the side pane",
            "O choose display for all agents · click or Enter to switch",
            "Enter open · o window · n new agent · N new window · r/R remote (confirm)",
            "D delegate this task · M new job · f refresh · b close side",
            "",
            "5 · Agent console",
            "Ctrl+B then v Changes · Ctrl+B then → focus · click or Enter diff · q close",
            "Drag to copy · Click a web link to open it · Cmd+V to paste",
            "Ctrl+B then Shift+O display · h list · q shell · Shift+N new window · Shift+D delegate",
            "Window placement, desktop alerts and link opening require macOS.",
        ],
    )


def _scroll(key, pos, page, size):
    if key == curses.KEY_HOME:
        return 0
    if key == curses.KEY_END:
        return max(0, size - 1)
    distance = {
        curses.KEY_UP: -1, "k": -1, curses.KEY_DOWN: 1, "j": 1,
        curses.KEY_NPAGE: page, curses.KEY_PPAGE: -page,
    }.get(key, 0)
    return max(0, min(pos + distance, size - 1))


def _path(path):
    return "".join(c if c.isprintable() and c != "\\" else ascii(c)[1:-1] for c in path)


def _color(index):
    return curses.color_pair(index) if curses.has_colors() else 0


def _wrapped(text, width, limit):
    lines = []
    while text and len(lines) < limit:
        line = clip(text, width)
        if not line:
            break
        lines.append(line)
        text = text[len(line):]
    return lines


def _show_patch(win, owner, payload):
    app, cwd, transcript, branch, encoded = json.loads(payload)
    file = gitinfo.Change.decode(encoded)
    tm("set-option", "-pt", os.environ["TMUX_PANE"], "@aw_diff_owner", owner)
    row = Row(app, "", 0, cwd, "", "", "", transcript=transcript)
    try:
        patch = gitinfo.patch(row, file)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        patch = f"Diff unavailable · {exc}"
    headers = [f"DIFF · {_path(file.path)}", f"{branch} · {file.scope}"]
    lines = patch.replace("\t", "    ").split("\n")
    width = max(map(len, headers + lines))
    start = left = 0
    while True:
        page = max(1, win.getmaxyx()[0] - 3)
        start = min(start, max(0, len(lines) - page))
        win.erase()
        for i, line in enumerate(headers + lines[start:start + page]):
            if i < 2 or line.startswith("@@"):
                attr = curses.A_BOLD | _color(1)
            elif line.startswith("+"):
                attr = _color(3)
            elif line.startswith("-"):
                attr = _color(5)
            else:
                attr = 0
            _put(win, i, line[left:], attr)
        _put(win, page + 2, f"↑↓ scroll · ←→ pan · q close   {min(start + page, len(lines))}/{len(lines)}", curses.A_BOLD)
        key = _key(win)
        if key in ("q", "\x1b"):
            return
        if key == curses.KEY_RIGHT:
            left = min(left + 16, width - 1)
        elif key == curses.KEY_LEFT:
            left = max(0, left - 16)
        else:
            start = _scroll(key, start, page, len(lines))


def _change_line(file):
    if file.added is None or file.removed is None:
        count, attr = "?", curses.A_DIM
    else:
        count = f"+{file.added} -{file.removed}"
        total = file.added + file.removed
        attr = _color(3) if total < 10 else _color(2) if total < 100 else _color(5) | curses.A_BOLD
    status = "C" if file.scope.startswith("Committed") else "W " + file.status.replace(".", "")
    mark = "★" if file.touched else " "
    return f"{status:<3}{mark} {count} {_path(file.path)}", attr


def changes_view(win, mode, owner, *args):
    configure(win)
    if curses.has_colors():
        with suppress(curses.error):
            curses.init_pair(5, curses.COLOR_RED, -1)
    if mode == "--changes-diff":
        return _show_patch(win, owner, *args)
    app, cwd, transcript, recorded, *rest = args
    full = rest == ["full"]
    row = Row(app, "", 0, cwd, "", "", "", transcript=transcript)
    window = tm("display-message", "-p", "-t", os.environ["TMUX_PANE"], "#{window_id}")
    pos = start = refresh = 0
    files = []
    branch = origin = error = ""
    while True:
        if time.monotonic() >= refresh:
            if not full and tm("display-message", "-p", "-t", owner, "#{window_id}") != window:
                return
            try:
                report = gitinfo.changes(row)
                selected = files[pos] if files else None
                files, branch, origin = report.files, report.branch, report.origin
                pos = next((i for i, f in enumerate(files) if selected and
                            f.path == selected.path and f.scope == selected.scope), 0)
                error = ""
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                files, branch, origin, pos = [], "", "", 0
                error = f"Git unavailable · {exc}"
            refresh = time.monotonic() + 3
        win.erase()
        h, w = win.getmaxyx()
        w = max(1, w - 1)
        top = 0
        session_label = f"Session · {recorded}" if recorded and recorded != branch else ""
        for label in (f"CHANGES · {branch}", origin, session_label):
            for chunk in _wrapped(label, w, h - top - 4):
                _put(win, top, chunk, curses.A_BOLD | _color(1) if top == 0 else 0)
                top += 1
        _put(win, top, "W checkout · C commits · ★ session edit", curses.A_DIM)
        top += 1
        detail = error or (_path(files[pos].path) if files else "")
        chunks = _wrapped(detail, w, min(4, h - top - 2))
        rows = len(chunks)
        for i, chunk in enumerate(chunks):
            _put(win, h - 1 - rows + i, chunk, _color(2))
        page = max(1, h - top - 1 - rows)
        start = max(min(start, pos), pos + 1 - page)
        for i, file in enumerate(files[start:start + page], start):
            line, attr = _change_line(file)
            _put(win, top + i - start, line, attr | (curses.A_REVERSE if i == pos else 0))
        if not files:
            _put(win, top, "No files to display", curses.A_DIM)
        _put(win, h - 1, f"{min(pos + 1, len(files))}/{len(files)} ↑↓ · Enter diff · q close", curses.A_BOLD | _color(1))
        key = _key(win)
        if key == curses.KEY_MOUSE:
            try:
                _, _, y, _, state = curses.getmouse()
            except curses.error:
                continue
            index = start + y - top
            if not (state & curses.BUTTON1_PRESSED and top <= y < top + page and index < len(files)):
                continue
            pos, key = index, "\n"
        if key in ENTER and files:
            payload = json.dumps([app, cwd, transcript, branch, files[pos].encode()])
            try:
                tm("select-pane", "-t", owner)
                session = tm("display-message", "-p", "-t", owner, "#{session_id}:")
                tm("new-window", "-t", session, "-n", "Diff", sys.executable, EXECUTABLE, "--changes-diff", owner, payload)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                error = f"Cannot open diff · {exc}"
        elif key in ("q", "\x1b"):
            if not full:
                tm("set-option", "-pt", owner, "@aw_changes_off", "1")
                tm("select-pane", "-t", owner)
            return
        else:
            pos = _scroll(key, pos, page, len(files))
