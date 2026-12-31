"""Control tmux panes, Terminal windows and dashboard callbacks."""

import curses
import fcntl
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

from .mini import JOB_ID
from .model import AGENTS, PROVIDERS, Row, clean
from .paths import EXECUTABLE, STATE
from .view import clip, reply_lines, short_title


def _binary(app):
    binary = shutil.which("agy" if app == "Antigravity" else app.lower())
    if not binary:
        raise ValueError(app + " CLI not found")
    return binary


def command(row: Row):
    if row.mini:
        return [sys.executable, EXECUTABLE, "--mini-job", row.sid]
    if row.app == "OpenCode":
        if not re.fullmatch(r"ses_[a-zA-Z0-9_-]{1,128}", row.sid):
            raise ValueError("Invalid OpenCode session ID")
        return [_binary(row.app), "--session", row.sid]
    if not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", row.sid):
        raise ValueError("Invalid session UUID")
    binary = _binary(row.app)
    if row.app == "Antigravity":
        return [binary, "--conversation", row.sid]
    if row.app == "Codex":
        action = "resume"
    else:
        action = "attach" if row.background else "--resume"
    return [binary, action, row.sid]


def tm(*args):
    p = subprocess.run(["tmux", *args], text=True, capture_output=True, check=False, timeout=5)
    if p.returncode:
        raise ValueError(p.stderr.strip() or "tmux failed")
    return p.stdout.strip()


SCREENS = """
ObjC.import("AppKit")
const screens = $.NSScreen.screens
const top = screens.objectAtIndex(0).frame.size.height
const result = []
for (let i = 0; i < screens.count; i++) {
    const screen = screens.objectAtIndex(i)
    const id = ObjC.unwrap(screen.deviceDescription.objectForKey("NSScreenNumber"))
    const frame = screen.visibleFrame
    const x = frame.origin.x, y = top - frame.origin.y
    result.push([id, ObjC.unwrap(screen.localizedName),
                 ...[x, y - frame.size.height, x + frame.size.width, y].map(Math.round)])
}
JSON.stringify(result)
"""


def displays():
    try:
        data = subprocess.check_output(
            ["/usr/bin/osascript", "-l", "JavaScript", "-e", SCREENS],
            text=True, stderr=subprocess.DEVNULL, timeout=5,
        )
        result = {}
        for number, name, left, top, right, bottom in json.loads(data):
            if (isinstance(name, str) and all(type(n) is int for n in (number, left, top, right, bottom))
                    and right > left and bottom > top):
                result[number] = (clean(name), (left, top, right, bottom))
        return result
    except (ValueError, TypeError, OSError, subprocess.SubprocessError):
        return {}


TERMINAL_SCRIPT = """on run argv
    tell application "Terminal"
        if (count argv) is 5 then set previousIDs to id of every window
        set agentTab to do script (item 1 of argv)
        activate
        if (count argv) is 5 then
            try
                set agentTTY to tty of agentTab
                repeat with candidate in windows
                    if (id of candidate) is not in previousIDs and (count tabs of candidate) is 1 then
                        if tty of selected tab of candidate is agentTTY then
                            set {x1, y1, x2, y2} to items 2 thru 5 of argv
                            set bounds of candidate to {x1 as integer, y1 as integer, x2 as integer, y2 as integer}
                            return "placed " & agentTTY
                        end if
                    end if
                end repeat
            end try
        end if
        return "opened " & (tty of agentTab)
    end tell
end run"""


FOCUS_SCRIPT = """on run argv
    set targetTTY to item 1 of argv
    tell application "Terminal"
        repeat with candidate in windows
            repeat with agentTab in tabs of candidate
                if tty of agentTab is targetTTY then
                    if miniaturized of candidate then set miniaturized of candidate to false
                    set selected of agentTab to true
                    set frontmost of candidate to true
                    activate
                    repeat 8 times
                        if frontmost and (tty of selected tab of front window is targetTTY) then return "focused"
                        delay 0.05
                    end repeat
                    return "unfocused"
                end if
            end repeat
        end repeat
    end tell
end run"""


def focus_terminal(tty):
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-e", FOCUS_SCRIPT, tty],
            capture_output=True, text=True, timeout=3,
        )
        return result.returncode == 0 and result.stdout.strip() == "focused"
    except (OSError, subprocess.TimeoutExpired):
        return False


def focus_host(pane, *, picker=False):
    # A tmux pane can be visible in several clients. Only raise a unique host.
    try:
        if not picker and tm("display-message", "-p", "-t", pane, "#{TERM_PROGRAM}") != "Apple_Terminal":
            return True
        tty = tm("list-clients", "-t", pane, "-F", "#{client_tty}")
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return False
    return not tty or ("\n" not in tty and focus_terminal(tty))


def terminal(name, bounds=None, shared=False):
    socket = tm("display-message", "-p", "#{socket_path}")
    # zsh expands unquoted =name as an executable lookup before tmux sees it.
    if not re.fullmatch(r"aw-[0-9a-f]{14}", name):
        raise ValueError("Invalid window ID")
    mux = [shutil.which("tmux"), "-S", socket]
    if shared and private_tmux():
        # A cancelled or superseded Terminal launch must not attach late.
        token = uuid.uuid4().hex
        tm("set-option", "-g", "@aw_pending", token)
        condition = "#{==:#{@aw_pending}," + token + "}"
        # exec preserves the shell PID as the identity of the tmux client.
        attach = shlex.join([*mux, "if-shell", "-F", condition]) + (
            ' "set-option -g @aw_viewer_pid $$ ; set-option -gu @aw_pending ; '
            f'attach-session -t ={name}"'
        )
    else:
        attach = shlex.join([*mux, "attach-session", "-t"]) + f" '={name}'"
    p = subprocess.run(
        ["/usr/bin/osascript", "-e", TERMINAL_SCRIPT, "exec " + attach, *map(str, bounds or ())],
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
    )
    if p.returncode:
        raise ValueError("Terminal failed: " + p.stderr.strip())
    result, _, tty = p.stdout.strip().partition(" ")
    return result == "placed", tty


def _layout(fields):
    lines = tm("list-panes", "-a", "-F", fields).splitlines()
    return dict(line.split() for line in lines)


def new_command(app, sid):
    argv = [_binary(app)]
    if app == "Claude":
        argv.extend(["--session-id", sid])
    return argv


SERVER = "agentwatch-live"


def private_tmux():
    return os.path.basename(os.environ.get("TMUX", "").rsplit(",", 2)[0]) == SERVER


def tag_agent(pane, key, cwd):
    if private_tmux():
        tm("set-option", "-p", "-t", pane, "@aw_agent", json.dumps([key, cwd, time.time()]))


def new_id(app, sid):
    # Codex, OpenCode and Antigravity assign their own IDs. Keep the PTY addressable without guessing a thread.
    return "live-" + sid if app in ("Codex", "Antigravity", "OpenCode") else sid


def _literal_args(*args):
    # tmux splits a trailing semicolon even when argv bypasses the shell.
    return tm(*(arg[:-1] + r"\;" if arg.endswith(";") else arg for arg in args))


def open_terminal(owner, cwd):
    if not os.path.isabs(cwd) or not os.path.isdir(cwd) or not os.access(cwd, os.R_OK | os.X_OK):
        return "Folder unavailable"
    try:
        target = tm("display-message", "-p", "-t", owner,
                    "#{pane_id} #{pane_dead} #{session_id}: #{?SSH_CONNECTION,1,0}")
        pane, dead, session, ssh = target.split()
    except (OSError, ValueError, subprocess.SubprocessError):
        return "Agent unavailable"
    if pane != owner or dead != "0":
        return "Agent unavailable"
    try:
        if sys.platform == "darwin" and ssh == "0" and "SSH_CONNECTION" not in os.environ:
            subprocess.run(["/usr/bin/open", "-b", "com.apple.Terminal", cwd],
                           check=True, capture_output=True, timeout=5)
        else:
            shell = os.environ.get("SHELL", "")
            _literal_args("new-window", "-t", session, "-n", "Terminal", sys.executable,
                          "-c", RUN_SESSION, cwd, shell if os.path.isabs(shell) else "/bin/sh", "-i")
        return ""
    except (OSError, ValueError, subprocess.SubprocessError):
        return "Cannot open Terminal"


def _close_sidebar(owner):
    if private_tmux():
        panes = tm("list-panes", "-s", "-t", owner, "-F",
                   "#{pane_id} #{@aw_changes_owner} #{@aw_full_owner} #{@aw_diff_owner}")
        for line in panes.splitlines():
            pane, *owners = line.split()
            if owner in owners:
                with suppress(ValueError):
                    tm("kill-pane", "-t", pane)


def _sync_sidebar(owner, row, previous):
    layout = tm("list-panes", "-t", owner, "-F",
                "#{pane_id} #{pane_width} #{session_attached} #{?@aw_changes_toggle,1,0} "
                "#{?@aw_changes_off,1,0} #{@aw_changes_owner}")
    width = 0
    toggle = enabled = False
    sidebar = None
    for line in layout.splitlines():
        pane, size, attached, request, off, *tag = line.split()
        if pane == owner:
            width += int(size)
            toggle = request == "1"
            enabled = attached != "0" and off != "1"
        elif tag == [owner]:
            width += int(size) + 1
            sidebar = pane
    if toggle:
        tm("set-option", "-pu", "-t", owner, "@aw_changes_toggle")
        enabled = sidebar is None
        tm("set-option", "-p", "-t", owner, "@aw_changes_off", "0" if enabled else "1")
    branch = row.branches[0] if row.branches else ""
    wide = width >= 112
    if sidebar:
        if enabled and wide and previous == (row.transcript, branch, row.cwd):
            return
        tm("kill-pane", "-t", sidebar)
    if not enabled or (not wide and not toggle):
        return
    path = Path(row.cwd)
    if not toggle and not any((directory / ".git").exists() for directory in (path, *path.parents)):
        return
    args = (["split-window", "-dh", "-l", "40", "-t", owner] if wide
            else ["new-window", "-t", tm("display-message", "-p", "-t", owner, "#{session_id}:"),
                  "-n", "Changes"])
    pane = _literal_args(*args, "-P", "-F", "#{pane_id}", sys.executable, EXECUTABLE, "--changes",
              owner, row.app, row.cwd, row.transcript, branch, *([] if wide else ["full"]))
    tag = "@aw_changes_owner" if wide else "@aw_full_owner"
    tm("set-option", "-p", "-t", pane, tag, owner)


class Panes:
    def __init__(self):
        self.viewer = None
        self.shared_pane = None
        self.attaching_until = 0
        self.sources = {}
        self.contexts = {}
        self.visible = {}
        self.status_height = None
        self.opened = {}
        self.windows = {}
        self.home = os.environ.get("TMUX_PANE")
        self.live_rows([])

    def is_live(self, row):
        return row.identity in self.opened or row.identity + ("remote",) in self.opened

    def live_rows(self, rows):
        if not private_tmux():
            return rows
        try:
            records = tm(
                "list-panes",
                "-a",
                "-f",
                "#{@aw_agent}",
                "-F",
                "#{pane_id} #{session_name} #{window_active} #{window_width} #{@aw_agent}",
            )
        except (ValueError, OSError, subprocess.TimeoutExpired):
            return rows
        opened, windows, visible = {}, {}, {}
        known = {row.identity for row in rows}
        result = list(rows)
        for record in records.splitlines():
            try:
                pane, name, active, width, tag = record.split(" ", 4)
                key, cwd, started = json.loads(tag)
                app, sid = key[:2]
                key = tuple(key)
                if (
                    app not in PROVIDERS
                    or not isinstance(cwd, str)
                    or not isinstance(sid, str)
                    or (app not in AGENTS and not JOB_ID.fullmatch(sid))
                    or key[2:] not in ((), ("remote",))
                ):
                    continue
                started = float(started)
                opened[key] = pane
                if active == "1":
                    visible[pane] = max(12, int(width) - 2)
            except (TypeError, ValueError):
                continue
            if re.fullmatch(r"aw-[0-9a-f]{14}", name):
                windows[pane] = name
            if (app, sid) not in known:
                known.add((app, sid))
                result.append(
                    Row(
                        app,
                        "Unknown",
                        started,
                        cwd,
                        f"Live {app} · {sid[-8:]}",
                        sid,
                        "Running pane · no matching session record",
                        mini=bool(JOB_ID.fullmatch(sid)),
                    )
                )
        self.visible = visible
        self.opened = opened
        self.windows = windows
        return result

    def update_context(self, rows, insights, git):
        if not private_tmux():
            return
        by_id = {row.identity: row for row in rows}
        current = {}
        sources = {}
        height = 1
        for key, pane in self.opened.items():
            if pane not in self.visible or key[:2] not in by_id:
                if pane in self.sources:
                    sources[pane] = self.sources[pane]
                continue
            row = by_id[key[:2]]
            if not row.mini and not JOB_ID.fullmatch(row.sid):
                with suppress(ValueError, OSError, subprocess.TimeoutExpired):
                    _sync_sidebar(pane, row, self.sources.get(pane))
                sources[pane] = row.transcript, row.branches[0] if row.branches else "", row.cwd
            info = insights[row.identity]
            summary = "Task · " + short_title(row)
            if info.preview:
                summary = "Last reply · " + info.preview
            if info.activity and row.status == "Working":
                summary = "Now · " + info.activity + (" · " + summary if info.preview else "")
            title = (row.key or row.app) + " · " + git.context(row)
            lines = reply_lines(summary, self.visible[pane])
            context = tuple(clean(s).replace("#[", "＃[") for s in [clip(title, 512), *lines])
            count = len(context) + 1
            if pane not in self.windows:
                height = count
            state = (pane in self.windows, context)
            if self.contexts.get(pane) != state:
                args = []
                for index, name in enumerate(("@aw_branch", "@aw_work", "@aw_more", "@aw_last")):
                    value = context[index] if index < len(context) else ""
                    args.extend(["set-option", "-p", "-t", pane, name, value, ";"])
                if pane in self.windows:
                    args.extend(["set-option", "-t", pane, "status", str(count), ";"])
                try:
                    tm(*args[:-1])
                except (ValueError, OSError, subprocess.TimeoutExpired):
                    continue
            current[pane] = state
        self.sources = sources
        self.contexts = current
        if self.status_height != height and self.home:
            with suppress(ValueError, OSError, subprocess.TimeoutExpired):
                tm("set-option", "-t", self.home, "status", str(height))
                self.status_height = height

    def _key(self, row, active, remote=False, prefer_remote=True):
        key = (row.app, row.sid)
        pending = ("New", row.sid)
        if pending in self.opened:
            self.opened[key] = self.opened.pop(pending)
        remote_key = key + ("remote",)
        if remote or (prefer_remote and self.opened.get(remote_key) in active):
            return remote_key
        return key

    def dashboard_active(self):
        if not self.home:
            raise ValueError("Restart agentwatch in tmux to split")
        return tm("display-message", "-p", "-t", self.home, "#{window_active} #{pane_active}") == "1 1"

    def hide_side(self, identity=None, *, confirm=None):
        if not self.home or not self.opened:
            return False
        visible = tm("list-panes", "-t", self.home, "-F", "#{pane_id}").splitlines()
        for key, pane in self.opened.items():
            if pane in visible and (identity is None or key[:2] == identity):
                if confirm and not confirm(key[:2]):
                    return True  # Consume the click even when the user cancels.
                _close_sidebar(pane)
                tm("break-pane", "-d", "-s", pane)
                tm("select-pane", "-t", self.home)
                return True
        return False

    def _managed_client(self):
        clients = tm(
            "list-clients", "-f", "#{==:#{client_pid},#{@aw_viewer_pid}}",
            "-F", "#{client_tty} #{session_name} #{@aw_target}",
        )
        for line in clients.splitlines():
            tty, name, *target = line.split()
            if target == [tty, name] and name in self.windows.values():
                return tty, name

    def recover_viewer(self):
        if private_tmux():
            tm("set-option", "-gu", "@aw_pending")
            self.viewer = self._managed_client()
        if self.viewer:
            self.shared_pane = next(p for p, name in self.windows.items() if name == self.viewer[1])
            display = tm("show-options", "-gqv", "@aw_display")
            return True, int(display) if display.isdecimal() else None
        return False, None

    def remember_display(self, display):
        if private_tmux():
            tm("set-option", "-g", "@aw_display", "" if display is None else str(display))

    def viewer_attached(self, *, closing=False):
        if not self.viewer:
            return False
        tty, name = self.viewer
        connecting = not closing and time.monotonic() < self.attaching_until
        if private_tmux():
            # Settle pending launches before taking the live client snapshot.
            if connecting and tm("show-options", "-gqv", "@aw_pending"):
                raise ValueError("Agent window is connecting · try again shortly")
            if not connecting and self.attaching_until:
                tm("set-option", "-gu", "@aw_pending")
            attached = self._managed_client() == self.viewer
        else:
            attached = f"{tty} {name}" in tm(
                "list-clients", "-F", "#{client_tty} #{session_name}"
            ).splitlines()
            if connecting and not attached:
                raise ValueError("Agent window is connecting · try again shortly")
        self.attaching_until = 0
        if not attached:
            self.viewer = None
        return attached

    def close_viewer(self):
        if private_tmux():
            tm("set-option", "-gu", "@aw_pending")
        if self.viewer_attached(closing=True):
            tm("detach-client", "-t", self.viewer[0])
            self.viewer = None

    def _set_viewer(self, tty, name):
        if private_tmux():
            tm("set-option", "-g", "@aw_target", f"{tty} {name}")
        self.viewer = (tty, name)

    def return_to_side(self):
        pane = self.shared_pane
        self.close_viewer()
        self.shared_pane = None
        if not pane or pane not in self.windows:
            return None
        layout = _layout("#{pane_id} #{window_id}")
        if pane not in layout or tm("display-message", "-p", "-t", pane, "#{session_attached}") != "0":
            return None
        self._dock(layout, pane)
        return next((key[:2] for key, value in self.opened.items() if value == pane), None)

    def _attach(self, pane, bounds, shared):
        name = self.windows[pane]
        tm("select-pane", "-t", pane)
        if shared and self.viewer_attached():
            tty, previous = self.viewer
            if previous != name:
                tm("switch-client", "-c", tty, "-t", "=" + name)
                self._set_viewer(tty, name)
            placed = True
        else:
            placed, tty = terminal(name, bounds, shared)
            if shared and tty.startswith("/dev/"):
                self._set_viewer(tty, name)
                self.attaching_until = time.monotonic() + 3
        if shared:
            self.shared_pane = pane
        if tty.startswith("/dev/") and not focus_terminal(tty):
            return None
        return placed

    def standalone(self, row, argv=None, bounds=None, shared=False):
        if not self.home:
            raise ValueError("Start AgentWatch in tmux")
        active = _layout("#{pane_id} #{session_id}")
        key = self._key(row, active)
        pane = self.opened.get(key)
        name = "aw-" + uuid.uuid4().hex[:14]
        create = ["new-session", "-d", "-P", "-F", "#{pane_id}", "-s", name]
        if pane in active:
            previous = self.windows.get(pane)
            if previous and tm("display-message", "-p", "-t", pane, "#{session_name}") == previous:
                return self._attach(pane, bounds, shared)
            # Move the live PTY to an independent session, preserving the process.
            _close_sidebar(pane)
            empty = tm(*create, "/bin/sleep", "120")
            tm("join-pane", "-d", "-s", pane, "-t", empty)
            tm("kill-pane", "-t", empty)
        else:
            if not os.path.isdir(row.cwd):
                raise ValueError("Project folder missing")
            reuse = argv is None
            if argv is None:
                argv = command(row)
            pane = _literal_args(*create, sys.executable, "-c", RUN_SESSION, row.cwd, *argv)
            if reuse or shared:
                tag_agent(pane, key, row.cwd)
            self.opened[key] = pane
        self.windows[pane] = name
        try:
            return self._attach(pane, bounds, shared)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            if row.app == "New":
                with suppress(ValueError, OSError, subprocess.TimeoutExpired):
                    if tm("display-message", "-p", "-t", pane, "#{session_attached}") == "0":
                        tm("kill-pane", "-t", pane)
                        del self.opened[key], self.windows[pane]
            raise

    def active_source(self, rows, selected):
        active = tm("list-panes", "-t", self.home, "-f", "#{pane_active}", "-F",
                    "#{?@aw_changes_owner,#{@aw_changes_owner},#{pane_id}}")
        if active == self.home:
            return selected
        tm("select-pane", "-t", self.home)
        for row in rows:
            if (
                self.opened.get(row.identity) == active
                or self.opened.get(row.identity + ("remote",)) == active
            ):
                return row
        raise ValueError("Session unavailable · select it in the list")

    def delegate(self, app, cwd, title, source=None):
        row = Row(app, "Working", time.time(), cwd, "Delegate", str(uuid.uuid4()), "")
        self.standalone(
            row,
            [
                sys.executable,
                EXECUTABLE,
                "--delegate-form",
                app,
                "--context=" + clean(title),
                *(["--source-app", source.app, "--source-id=" + source.sid] if source else []),
            ],
        )

    def new(self, app, cwd, shared=False, bounds=None):
        sid = str(uuid.uuid4())
        row = Row(app, "Working", time.time(), cwd, "New agent", new_id(app, sid), "")
        if shared:
            focused = self.standalone(row, new_command(app, sid), bounds, shared=True) is not None
        else:
            self.show(row, new_command(app, sid))
            focused = focus_host(self.home)
        return row.identity, focused

    def new_window(self, current, hours, hidden):
        sid = str(uuid.uuid4())
        row = Row("New", "Idle", time.time(), os.getcwd(), "Project picker", sid, "")
        return self.standalone(
            row,
            [
                sys.executable,
                EXECUTABLE,
                "--window-picker",
                sid,
                "--context=" + current,
                "--hours",
                str(hours),
                *(["--show-hidden"] if hidden else []),
            ],
        )

    def remote(self, row):
        if row.mini or row.app not in ("Claude", "Codex"):
            raise ValueError("Remote control only supports local Claude and Codex")
        binary = command(row)[0]
        if row.app == "Claude":
            argv = [binary, "--resume", row.sid, "--remote-control"]
        else:
            argv = [sys.executable, "-c", CODEX_REMOTE, binary, row.sid]
        self.show(row, argv, remote=True)

    def show(self, row, argv=None, remote=False):
        if not self.home:
            raise ValueError("Restart agentwatch in tmux to split")
        layout = _layout("#{pane_id} #{window_id}")
        window = layout[self.home]
        key = self._key(row, layout, remote=remote, prefer_remote=argv is None)
        target = self.opened.get(key)
        if layout.get(target) == window:
            tm("select-pane", "-t", target)
            return
        if (
            target in self.windows
            and target in layout
            and tm("display-message", "-p", "-t", target, "#{session_attached}") != "0"
        ):
            raise ValueError("Already open in Terminal · detach that window to move it here")
        if target not in layout:
            if not os.path.isabs(row.cwd) or not os.path.isdir(row.cwd):
                raise ValueError("Folder unavailable: " + row.cwd)
            if argv is None:
                argv = command(row)
        self._dock(layout, target, row, key, argv)

    def _dock(self, layout, target, row=None, key=None, argv=None):
        window = layout[self.home]
        for pane in self.opened.values():
            if layout.get(pane) == window:
                _close_sidebar(pane)
                tm("break-pane", "-d", "-s", pane)
        width = int(tm("display-message", "-p", "-t", self.home, "#{pane_width}"))
        side = min(52, max(26, round(width * 0.30)))
        size = str(max(12, width - side - 1))
        if target in layout:
            _close_sidebar(target)
            tm("join-pane", "-h", "-l", size, "-s", target, "-t", self.home)
            self.windows.pop(target, None)
        else:
            # Separate argv entries keep shell syntax out of the command.
            target = _literal_args(
                "split-window",
                "-h",
                "-l",
                size,
                "-t",
                self.home,
                "-P",
                "-F",
                "#{pane_id}",
                sys.executable,
                "-c",
                RUN_SESSION,
                row.cwd,
                *argv,
            )
            tag_agent(target, key, row.cwd)
            self.opened[key] = target
        tm("select-pane", "-t", target)


CODEX_REMOTE = """
import subprocess
import sys

binary, sid = sys.argv[1:]
print("Codex Remote · " + sid)
print("Pairing gives access to this Mac’s Codex host, including other sessions.")
print(
    "Closing the pane leaves the daemon running. To stop it: codex remote-control stop"
)
print("If already connected, press Enter to resume without changing host settings.")
choice = (
    input("Enable host remote control? [y / Enter to resume / q to cancel] ")
    .lower()
    .strip()
)
if choice == "y":
    if subprocess.call([binary, "remote-control", "start"]):
        sys.exit(1)
    if (
        input("Need a new pairing code for ChatGPT mobile? [y/N] ").lower().strip()
        == "y"
    ):
        if subprocess.call([binary, "remote-control", "pair"]):
            sys.exit(1)
        input("Keep the pairing code private. Press Enter when paired.")
elif choice:
    sys.exit(0)
sys.exit(subprocess.call([binary, "resume", sid]))
"""

RUN_SESSION = """
import os
import subprocess
import sys

try:
    os.chdir(sys.argv[1])
    os.environ["PWD"] = os.getcwd()
    code = subprocess.call(sys.argv[2:])
    if code:
        input("Session command exited (%s). Enter to close." % code)
except OSError as error:
    input(str(error) + "  Enter to close.")
"""


def mouse_setup():
    ui = "#{||:#{@aw_home},#{||:#{@aw_changes_owner},#{||:#{@aw_full_owner},#{@aw_diff_owner}}}}"
    # These settings apply only to the private AgentWatch server.
    tm("set-option", "-g", "mouse", "on")
    tm("set-option", "-g", "word-separators", " ")
    tm("set-option", "-s", "copy-command", "/usr/bin/pbcopy")
    tm("bind-key", "-n", "MouseDown1Pane", "if-shell", "-F", "-t", "=", ui,
       "select-pane -t = ; send-keys -M", "select-pane -t =")
    # tmux ends a drag with MouseDragEnd rather than MouseUp.
    tm("bind-key", "-n", "MouseDrag1Pane", "if-shell", "-F", "-t", "=",
       "#{||:" + ui + ",#{pane_in_mode}}", "send-keys -M", "copy-mode -M")
    # Some curses versions cannot report wheel-down. Send one key per tick in diffs.
    wheel_up = 'if-shell -F "#{||:#{alternate_on},#{pane_in_mode},#{mouse_any_flag}}" { send-keys -M } { copy-mode -e }'
    for event, key, fallback in (("WheelUpPane", "F6", wheel_up), ("WheelDownPane", "F7", "send-keys -M")):
        tm("bind-key", "-n", event, "if-shell", "-F", "-t", "=",
           "#{&&:#{@aw_diff_owner},#{==:#{pane_in_mode},0}}", f"send-keys -t = {key}", fallback)
    # Only the tmux pane ID reaches the shell. Read the URL as data.
    cmd = shlex.join([sys.executable, EXECUTABLE, "--open-pane-link"]) + " #{pane_id}"

    url = "#{?mouse_hyperlink,#{mouse_hyperlink},#{mouse_word}}"
    tm(
        "bind-key", "-n", "MouseUp1Pane", "if-shell", "-F", "-t", "=",
        ui, "send-keys -M",
        'if-shell -F "#{m/ri:^https?://,' + url + '}" { '
        'set-option -pF -t = @aw_link "' + url + '" ; run-shell -b ' + shlex.quote(cmd) + ' }',
    )


def open_link(url):
    url = url.rstrip(".,;!>")
    for left, right in [("(", ")"), ("[", "]"), ("{", "}")]:
        while url.endswith(right) and url.count(right) > url.count(left):
            url = url[:-1]
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or any(c.isspace() or not c.isprintable() for c in url)
        ):
            return "Invalid web link"
        subprocess.run(["/usr/bin/open", url], check=True, capture_output=True)
        return ""
    except (ValueError, OSError, subprocess.CalledProcessError):
        return "Could not open link"


def _private_dashboard(hours):
    # Keep one launcher for the life of the attached client. A detached dashboard
    # (e.g. Terminal closed) can be reattached without starting a second controller.
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE.parent / "dashboard.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("AgentWatch is already open.")
        server = ["tmux", "-T", "hyperlinks", "-L", SERVER, "-f", "/dev/null"]
        existing = subprocess.run(
            server
            + ["list-panes", "-a", "-f", "#{@aw_home}", "-F", "#{session_id} #{session_attached}"],
            text=True,
            capture_output=True,
            timeout=5,
        )
        # Refresh config before the next session inherits a previous launcher's opt-in.
        if not existing.returncode:
            settings = tm(*server[1:], "show-options", "-gv", "update-environment")
            for name in ("XDG_CONFIG_HOME", "AGENTWATCH_DIFF_VIEWER", "SSH_CONNECTION"):
                if name not in settings.split():
                    tm(*server[1:], "set-option", "-ag", "update-environment", " " + name)
        found = existing.stdout.strip()
        if found:
            session, clients = found.split()
            if clients != "0":
                sys.exit("AgentWatch is already open.")
            args = ["attach-session", "-t", session]
        else:
            args = [
                "new-session",
                "-s",
                "dashboard-" + uuid.uuid4().hex[:12],
                "-n",
                "dashboard",
                sys.executable,
                EXECUTABLE,
                "--hours",
                str(hours),
                "--private-server",
            ]
        sys.exit(subprocess.call(server + args))


def launch(hours, private_server, dashboard):
    if not os.environ.get("TMUX") and shutil.which("tmux"):
        _private_dashboard(hours)
    private_server = private_server and private_tmux()
    if private_server:
        mouse_setup()
        tm("set-option", "-g", "status", "3")
        tm("set-option", "-g", "status-format[1]", "#[bg=colour24,fg=white,bold] #{P:#{@aw_branch}}")
        for index, name in enumerate(("@aw_work", "@aw_more", "@aw_last"), 2):
            tm("set-option", "-g", f"status-format[{index}]",
               "#[bg=colour235,fg=white] #{P:#{" + name + "}}")
        # A persistent server otherwise reuses the first launcher's configuration.
        settings = "AGENTWATCH_USD_PER_MILLION AGENTWATCH_JIRA_URL DELEGATE_HOST DELEGATE_USER DELEGATE_SSH_KEY CODEX_HOME CLAUDE_CONFIG_DIR XDG_STATE_HOME PATH"
        if "AGENTWATCH_USD_PER_MILLION" not in tm("show-options", "-gv", "update-environment"):
            tm("set-option", "-ag", "update-environment", " " + settings)
        home = os.environ["TMUX_PANE"]
        tm("set-option", "-p", "-t", home, "@aw_home", "1")
        window = tm("display-message", "-p", "-t", home, "#{window_id}")
        for key in ("h", "H"):
            tm("bind-key", key, "select-window", "-t", window, r"\;",
               "select-pane", "-t", home, r"\;", "send-keys", "-t", home, "F8")
        tm("bind-key", "v", "if-shell", "-F", "#{@aw_agent}",
           f"set-option -p @aw_changes_toggle 1 ; send-keys -t {home} F9",
           'if-shell -F "#{||:#{@aw_changes_owner},#{@aw_full_owner}}" "send-keys q"')
        # Keep unprefixed letters available to the agent's prompt.
        for key, action in (("D", "F12"), ("O", "F11")):
            tm(
                "bind-key", key, "if-shell", "-F",
                "#{==:#{window_id}," + window + "}",
                f"send-keys -t {home} {action}",
                'display-message "Select this session in the AgentWatch list"',
            )
        for key in ("N", "q"):
            tm(
                "bind-key",
                key,
                "select-window",
                "-t",
                window,
                r"\;",
                "select-pane",
                "-t",
                home,
                r"\;",
                "send-keys",
                "-t",
                home,
                "-l",
                key,
            )
        tm("set-option", "-g", "status-right-length", "75")
        tm(
            "set-option",
            "-g",
            "status-right",
            " Ctrl+b then v changes · D delegate · N window · h dashboard · q quit ",
        )
    try:
        curses.wrapper(dashboard, hours)
    finally:
        # Without a detach, tmux switches to the next surviving agent pane.
        if private_server:
            with suppress(ValueError, OSError, subprocess.TimeoutExpired):
                tm("set-option", "-pu", "-t", home, "@aw_home")
                session = tm("display-message", "-p", "-t", home, "#{session_id}")
                tm("detach-client", "-s", session)
