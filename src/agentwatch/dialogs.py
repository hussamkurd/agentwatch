"""Keyboard overlays for the dashboard. No agent process is started here."""

import curses
import textwrap
from contextlib import contextmanager, suppress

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
            "Drag to copy · Click a web link to open it · Cmd+V to paste",
            "Ctrl+B then Shift+O display · h list · q shell · Shift+N new window · Shift+D delegate",
            "Window placement, desktop alerts and link opening require macOS.",
        ],
    )
