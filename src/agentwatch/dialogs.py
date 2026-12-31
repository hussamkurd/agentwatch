"""Keyboard overlays and the read-only file viewer."""

import curses
import fcntl
import json
import os
import pkgutil
import re
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from . import gitinfo
from .insights import session_edits, session_pr
from .model import Row
from .paths import EXECUTABLE, STATE
from .screen import configure
from .terminal import open_link, open_terminal, tm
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


def confirm_action(win, title, detail, action):
    return _choose(win, None, title, [("n", "Cancel", False), ("y", action, True)], detail=detail)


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


def _choose(win, row, title, options, index=0, *, detail=None):
    with _overlay(win):
        while True:
            win.erase()
            h, w = win.getmaxyx()
            _put(win, 0, title, curses.A_BOLD)
            _put(win, 1, detail or (task(row) if row else "Agent window"))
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
            "e rename · p pin · d reviewed · x archive tree · X section · H hidden · u undo · y confirm",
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
            "New agent · @co or @agy then Tab or Enter · ↑↓ choose · Tab completes ./paths",
            "",
            "5 · Agent console",
            "Ctrl+B then v Changes · Ctrl+B then → focus · t Terminal · Enter diff · q close",
            "Recorded PR · e explain change · M review on GitHub · Drag to copy · Cmd+V to paste",
            "Ctrl+B then h dashboard (pauses Auto) · q shell · Shift+O display · Shift+N new window · Shift+D delegate",
            "Window placement, desktop alerts and link opening require macOS.",
            "",
            "6 · Open file",
            "Mac · wheel or trackpad · Cmd+C copy · Cmd+W close · Explain file on demand",
            "Terminal · wheel 3 lines · ↑↓ 2 · j/k 1 · ←→ pan · e explain · q close",
            "Click Overview or press r to refresh · ★ patches only · same Claude or Codex model",
            "~/.config/agentwatch/explain-change · off / session / session-overview",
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


def _explain_enabled(app, overview=False):
    config = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    if not config.is_absolute():
        config = Path.home() / ".config"
    if app not in ("Claude", "Codex"):
        return False
    try:
        setting = (config / "agentwatch/explain-change").read_bytes().strip()
    except OSError:
        return False
    if app == "Codex":
        setting = {b"codex": b"session", b"codex-overview": b"session-overview"}.get(setting, setting)
    return setting == b"session-overview" or (not overview and setting == b"session")


def _eligible(policy, patch, path=""):
    return (bool(patch) and len(patch.encode()) <= 65536
            and not re.search(policy["sensitive"], path) and not re.search(policy["sensitive"], patch))


@contextmanager
def _explanation(row, policy, path, patch, headers, force=False):
    overview = path is None
    _, model, busy = session_edits(row)
    if not _explain_enabled(row.app, overview) or not model or (overview and busy and not force):
        headers.append("Local only · no eligible session model")
        yield None
        return
    if not _eligible(policy, patch, path or ""):
        headers.append("Local only · large or sensitive patch")
        yield None
        return
    first = len(headers)
    instruction = policy["overview"] if overview else f'{policy["prompt"]}\nFile: {_path(path)}'
    prompt = f"{instruction}\n{patch}".encode()
    fallback = f"{row.app} unavailable · local summary"
    provider = policy[row.app]
    args = [model if arg == "{model}" else arg for arg in provider["args"]]
    env = {k: os.environ[k] for k in policy["environment"] + provider["environment"] if k in os.environ}
    try:
        child = subprocess.Popen([provider["command"], *args], cwd="/", env=env, start_new_session=True,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        headers.append(fallback)
        yield None
        return

    def exchange():
        with child.stdin, child.stdout, suppress(OSError):
            child.stdin.write(prompt)
            child.stdin.close()
            answer.append(child.stdout.read(4097))

    def cancel():
        if child.poll() is None:
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            child.wait()

    def poll():
        if time.monotonic() < deadline and (child.poll() is None or worker.is_alive()):
            return None
        cancel()
        if child.returncode or not answer or len(answer[0]) > 4096 or not answer[0].strip():
            headers[-1] = fallback
            return False
        lines = answer[0].decode(errors="replace").splitlines()
        headers[first:] = ["".join(c for c in line if c.isprintable()) for line in lines if line.strip()][:3]
        return True

    deadline = time.monotonic() + 45
    answer = []
    worker = threading.Thread(target=exchange, daemon=True)
    try:
        worker.start()
    except RuntimeError:
        cancel()
        headers.append(fallback)
        yield None
        return
    try:
        headers.append(f"{row.app} · explaining " + ("changes…" if overview else "this file…"))
        yield poll
    finally:
        cancel()


def _digest(text):
    return subprocess.check_output(["/usr/bin/git", "hash-object", "--stdin"], input=text.encode(),
                                   cwd="/", env={}, stderr=subprocess.DEVNULL, timeout=2).decode().strip()


def _stamp(path):
    with suppress(OSError):
        info = path.lstat()
        return info.st_ino, info.st_size, info.st_mtime_ns


class _Overview:
    """Only the lock holder may request and replace this session's last explanation."""

    def __init__(self, row, requests):
        self.row = row
        self.requests = requests
        self.policy = json.loads(pkgutil.get_data(__package__, "explain.json"))
        identity = _digest("\0".join((row.app, row.cwd, row.transcript)))
        self.cache = STATE.parent / "overviews" / (identity + ".json")
        self.cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lines, self.key = [], None
        self.label = "Overview"
        self.worker = self.poll = self.signature = None
        self.pending = False
        self._load()

    def _load(self):
        with suppress(OSError, ValueError, TypeError, KeyError):
            data = json.loads(self.cache.read_bytes())
            if isinstance(data["lines"], list) and all(isinstance(s, str) for s in data["lines"]):
                self.lines = data["lines"][:3]
                self.key = data["key"]
                self.label = self._title(data["count"], data["total"], data["failed"])

    def _title(self, count, total, failed=False):
        if failed:
            return f"Overview · {self.row.app} unavailable · r retry"
        return f"Overview · {count}/{total} · {self.row.app} · r refresh"

    def _finish(self, failed):
        if not failed:
            self.lines = self.answer
        self.label = self._title(self.count, self.total, failed)
        data = dict(key=self.key, lines=self.lines, count=self.count, total=self.total, failed=failed)
        try:
            with tempfile.NamedTemporaryFile(dir=self.cache.parent, delete=False) as temp:
                temp.write(json.dumps(data).encode())
            os.replace(temp.name, self.cache)
        except OSError:
            self.label = "Overview · cache unavailable"
        self.poll = None
        self.requests.close()

    def refresh(self, files, force=False):
        if self.worker or self.poll:
            return
        selected = [file for file in files if file.touched]
        _, model, busy = session_edits(self.row)
        if not model or (busy and not force):
            self.signature = None
            self.label = "Overview · waiting for turn" if busy else "Overview · no session evidence"
            return
        # Same-size edits can leave Git's line counts unchanged. Stat locally first,
        # then compare the actual patch digest under the lock before any model call.
        signature = ([(f, _stamp(Path(f.root) / f.path)) for f in selected],
                     _stamp(Path(selected[0].root) / ".git/index"))
        if not force and self.signature is not None:
            if signature != self.signature:
                self.pending = True
                self.signature = signature
                return
            if not self.pending:
                return
        self.pending = False
        self.signature = signature
        self.force = force
        self.total = len(selected)
        self.parts = []
        self.cancel = threading.Event()
        self.worker = threading.Thread(target=self._collect, args=(selected,), daemon=True)
        try:
            self.worker.start()
            self.requests.callback(self.cancel.set)
        except RuntimeError:
            self.worker = None
            self.label = "Overview unavailable · r retry"

    def _collect(self, files):
        deadline = time.monotonic() + 5
        budget = 65536
        selected = (file for file in files if not re.search(self.policy["hidden"], file.path))
        for index, file in enumerate(selected):
            if index >= 24 or self.cancel.is_set() or time.monotonic() >= deadline:
                break
            try:
                patch = gitinfo.patch(self.row, file)
            except (OSError, ValueError, subprocess.SubprocessError):
                continue
            if file.status != "??" and "\n@@" not in patch:
                continue
            if file.status == "??" and not patch.startswith("+"):
                continue
            part = f"File: {_path(file.path)} · {file.scope}\n{patch}\n"
            size = len(part.encode())
            if size <= budget and _eligible(self.policy, part):
                self.parts.append(part)
                budget -= size

    def _request(self):
        self.count = len(self.parts)
        evidence = "".join(self.parts)
        self.parts.clear()
        if not evidence:
            self.lines = []
            self.label = "Overview · no eligible patches"
            return
        lock = os.open(self.cache.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        self.requests.callback(os.close, lock)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self._load()
        key = _digest(evidence)
        if key == self.key and not self.force:
            return
        if session_edits(self.row)[2] and not self.force:
            self.signature = None
            return
        self.key = key
        self.answer = []
        if not self.lines:
            self.label = f"Overview · {self.row.app} working…"
        self.poll = self.requests.enter_context(
            _explanation(self.row, self.policy, None, evidence, self.answer, self.force))
        if not self.poll:
            self._finish(True)

    def read(self):
        if self.worker and not self.worker.is_alive():
            self.worker = None
            try:
                self._request()
            except BlockingIOError:
                self.label = "Overview · another view is updating"
                self.signature = None
            except (OSError, subprocess.SubprocessError):
                self.label = "Overview · cache unavailable"
            finally:
                if not self.poll:
                    self.requests.close()
        if self.poll and (success := self.poll()) is not None:
            self._finish(not success)
        return [self.label, *self.lines]


def _desktop():
    return (sys.platform == "darwin" and "SSH_CONNECTION" not in os.environ
            and os.environ.get("AGENTWATCH_DIFF_VIEWER") != "terminal")


def _native_patch(row, policy, file, patch, headers, enabled):
    source = pkgutil.get_data(__package__, "viewer.swift").decode()
    with subprocess.Popen(["/usr/bin/swift", "-e", source], cwd="/", stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as viewer:
        def send(value):
            viewer.stdin.write(json.dumps(value, ensure_ascii=False).encode() + b"\n")
            viewer.stdin.flush()

        send(dict(headers=headers, patch=patch, untracked=file.status == "??", enabled=enabled))
        if viewer.stdout.readline() == b"explain\n" and enabled:
            with _explanation(row, policy, file.path, patch, headers) as poll:
                while poll and poll() is None:
                    if viewer.poll() is not None:
                        return True
                    time.sleep(0.1)
                with suppress(BrokenPipeError):
                    send(headers)
        return viewer.wait() == 0


def _show_patch(win, owner, payload):
    app, cwd, transcript, branch, recorded, encoded = json.loads(payload)
    file = gitinfo.Change.decode(encoded)
    tm("set-option", "-pt", os.environ["TMUX_PANE"], "@aw_diff_owner", owner)
    row = Row(app, "", 0, cwd, "", "", "", transcript=transcript, branches=(recorded,) if recorded else ())
    policy = json.loads(pkgutil.get_data(__package__, "explain.json"))
    try:
        if re.search(policy["hidden"], file.path):
            patch = "Content hidden · this file may hold secrets"
        else:
            patch = gitinfo.patch(row, file)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        patch = f"Diff unavailable · {exc}"
    headers = [f"DIFF · {_path(file.path)}", f"{branch} · {file.scope}"]
    styles = [_color(3), _color(5), _color(1) | curses.A_BOLD]
    lines = []
    in_hunk = file.status == "??"
    added = removed = blocks = 0
    for line in patch.rstrip("\n").split("\n"):
        attr = 0
        if line.startswith("diff --"):
            in_hunk = False
        elif line.startswith("@@"):
            in_hunk = True
            blocks += 1
            attr = styles[2]
        elif in_hunk and line.startswith("+"):
            added += 1
            attr = styles[0]
        elif in_hunk and line.startswith("-"):
            removed += 1
            attr = styles[1]
        lines.append((line.replace("\t", "    "), attr))
    if added + removed:
        summary = f"Summary · +{added} −{removed}"
        if blocks:
            summary += f" · {blocks} changed block" + ("s" if blocks != 1 else "")
        headers.append(summary)
    else:
        reason = next((s for s, _ in lines if s.startswith(("Binary files", "Diff unavailable"))),
                      "No text lines changed" if "diff --" in patch else patch.strip())
        headers.append("Summary · " + reason)
    blocked = ""
    if not added + removed:
        blocked = "no text changes"
    elif not _explain_enabled(row.app):
        blocked = "explanations disabled for this agent"
    elif not _eligible(policy, patch, file.path):
        blocked = "large or sensitive patch"
    elif not session_edits(row)[1]:
        blocked = "no recorded session model"
    if blocked:
        headers.append("Local only · " + blocked)
    if _desktop():
        with suppress(OSError):
            if _native_patch(row, policy, file, patch, headers, not blocked):
                return
        tm("select-window", "-t", os.environ["TMUX_PANE"])
    with ExitStack() as requests:
        _patch_view(win, lines, headers, requests, row, policy, file.path, patch if not blocked else "")


def _patch_view(win, lines, headers, requests, row, policy, path, patch):
    poll = None
    width = max(max(map(len, headers)), max(len(line) for line, _ in lines))
    start = left = 0
    while True:
        h, w = win.getmaxyx()
        if poll and poll() is not None:
            poll = None
            width = max(width, max(map(len, headers)))
        top = min(len(headers), max(0, h - 2))
        page = max(1, h - top - 1)
        start = min(start, max(0, len(lines) - page))
        win.erase()
        for i, line in enumerate(headers[:top]):
            attr = (_color(1) | curses.A_BOLD) if i == 0 else 0
            if i == 2:
                attr = _color(2) | curses.A_BOLD
            _put(win, i, line if i == 2 else line[left:], attr)
        for i, (line, attr) in enumerate(lines[start:start + page], top):
            marker = attr and line.startswith(("+", "-"))
            _put(win, i, line[left:], 0 if marker else attr)
            if marker and not left:
                _put(win, i, line[0], attr)
        action = "e explain · " if patch else ""
        _put(win, page + top, f"{action}Wheel/↑↓ scroll · j/k line · ←→ pan · q close   {min(start + page, len(lines))}/{len(lines)}", curses.A_BOLD)
        key = _key(win)
        if key in ("q", "\x1b"):
            return
        if key == "e" and patch:
            poll = requests.enter_context(_explanation(row, policy, path, patch, headers))
            patch = ""
        elif key == curses.KEY_RIGHT:
            left = min(left + 16, width - 1)
        elif key == curses.KEY_LEFT:
            left = max(0, left - 16)
        elif key in (curses.KEY_F6, curses.KEY_F7):
            start = max(0, start + (-3 if key == curses.KEY_F6 else 3))
        elif key in (curses.KEY_UP, curses.KEY_DOWN):
            start = max(0, start + (-2 if key == curses.KEY_UP else 2))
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
    with ExitStack() as requests:
        _changes_list(win, owner, args, requests)


def _current_pr(row, branch, recorded):
    if not row.transcript or (recorded and recorded != branch) or branch.startswith("detached "):
        return None
    repo = gitinfo.github_repo(row.cwd)
    number = session_pr(row, repo, branch) if repo else None
    if number:
        return repo, number


def _changes_list(win, owner, args, requests):
    app, cwd, transcript, recorded, *rest = args
    full = rest == ["full"]
    row = Row(app, "", 0, cwd, "", "", "", transcript=transcript, branches=(recorded,) if recorded else ())
    window = tm("display-message", "-p", "-t", os.environ["TMUX_PANE"], "#{window_id}")
    terminal = f"[Terminal] t · {_path(Path(cwd).name or cwd)}"
    pos = start = refresh = 0
    files = []
    branch = origin = error = ""
    overview = None
    local = []
    force = False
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
            paths = {file.path for file in files if file.touched}
            pr = _current_pr(row, branch, recorded) if branch else None
            enabled = _explain_enabled(app, overview=True)
            local = []
            if enabled and any(file.touched for file in files):
                try:
                    overview = overview or _Overview(row, requests)
                    overview.refresh(files, force)
                except (OSError, subprocess.SubprocessError):
                    error = "Overview cache unavailable"
            else:
                requests.close()
                overview = None
                if files and enabled:
                    checkout = sum(not file.revision for file in files)
                    local = ["Overview · local Git",
                             f"{checkout} checkout · {len(files) - checkout} committed. No confirmed session edits.",
                             "Open a file to request an explanation." if session_edits(row)[1]
                             else "No recorded session model."]
            force = False
            refresh = time.monotonic() + 3
        win.erase()
        h, w = win.getmaxyx()
        w = max(1, w - 1)
        _put(win, 0, terminal, curses.A_REVERSE)
        top = 1
        session_label = f"Session · {recorded}" if recorded and recorded != branch else ""
        for label in (f"CHANGES · {branch}", origin, session_label):
            for chunk in _wrapped(label, w, h - top - 4):
                _put(win, top, chunk, curses.A_BOLD | _color(1) if top == 1 else 0)
                top += 1
        buttons = None
        if pr and top + 6 < h:
            repo, number = pr
            _put(win, top, f"PR #{number} · recorded · {repo}", _color(1) | curses.A_BOLD)
            buttons = top + 1
            _put(win, buttons, "[Explain change] [Review & merge]", curses.A_REVERSE)
            top += 2
        if paths and top + 5 < h:
            if not pr and enabled:
                buttons = top
                _put(win, top, f"[Explain change] · Review {len(paths)} ★", curses.A_REVERSE)
            else:
                _put(win, top, f"Session files to review · {len(paths)}", curses.A_BOLD)
            top += 1
        labels = overview.read() if overview else local
        header = top
        # Keep the click targets fixed as the overview arrives.
        end = top + min(7, max(0, h - top - 4)) if labels else top
        if labels and end > top:
            _put(win, top, labels[0], _color(2))
            for i, chunk in enumerate(textwrap.wrap(" ".join(labels[1:]), w)[:end - top - 1], 1):
                _put(win, top + i, chunk)
        top = end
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
                _, x, y, _, state = curses.getmouse()
            except curses.error:
                continue
            if not state & curses.BUTTON1_PRESSED:
                continue
            index = start + y - top
            if y == 0 and x < 12:
                key = "t"
            elif y == buttons and x < 16:
                key = "e"
            elif y == buttons and 17 <= x < 33:
                key = "M"
            elif overview and y == header and header < top - 1:
                key = "r"
            elif top <= y < top + page and index < len(files):
                pos, key = index, "\n"
            else:
                continue
        if key == "t":
            error = open_terminal(owner, cwd)
            if error:
                refresh = time.monotonic() + 3
            continue
        if pr and key == "M":
            repo, number = pr
            if confirm_action(win, f"Open PR #{number} in browser?", repo, "Review and merge on GitHub"):
                try:
                    current = gitinfo.changes(row).branch
                    if current == branch and _current_pr(row, current, recorded) == pr:
                        error = open_link(f"https://github.com/{repo}/pull/{number}")
                    else:
                        error = "PR changed · refresh first"
                except (OSError, ValueError, subprocess.SubprocessError):
                    error = "Could not verify checkout"
            continue
        if key == "e":
            if not overview:
                error = "No eligible session edits" if enabled else "Session overview disabled"
                continue
            key = "r"
        if key == "r":
            if overview and not overview.poll:
                if overview.worker:
                    overview.force = True
                else:
                    force, refresh = True, 0
        elif key in ENTER and files:
            payload = json.dumps([app, cwd, transcript, branch, recorded, files[pos].encode()])
            try:
                tm("select-pane", "-t", owner)
                session = tm("display-message", "-p", "-t", owner, "#{session_id}:")
                flags = ["-d"] if _desktop() else []
                tm("new-window", *flags, "-t", session, "-n", "Diff", sys.executable, EXECUTABLE, "--changes-diff", owner, payload)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                error = f"Cannot open diff · {exc}"
        elif key in ("q", "\x1b"):
            if not full:
                tm("set-option", "-pt", owner, "@aw_changes_off", "1")
                tm("select-pane", "-t", owner)
            return
        else:
            pos = _scroll(key, pos, page, len(files))
