"""Dashboard actions. Selection follows the same session across updates."""

import curses
import os
import sqlite3
import subprocess
import time

from .alerts import Alerts
from .dialogs import actions, choose_display, confirm_action, confirm_remote, edit, help_screen, panel
from .gitinfo import GitInfo
from .insights import inspect_row, usage_lines
from .model import GROUPS
from .picker import picker
from .projection import ATTENTION, MODES, project
from .screen import configure, draw
from .sessions import Sessions, scan
from .state import (
    Preferences,
    change_hidden,
    preferences,
    remember,
    set_alerts,
    set_alias,
    set_pin,
)
from .terminal import Panes, displays, focus_host, open_link
from .view import task

JIRA = os.getenv("AGENTWATCH_JIRA_URL", "").strip().rstrip("/")
FILTERS = ["All", "Codex", "Claude", "OpenCode", "Antigravity", "Mini", ATTENTION, *GROUPS]
FILTER_KEYS = {ord(k): v for k, v in zip("aclPi", FILTERS)}
FILTER_KEYS[ord("t")] = ATTENTION
FOCUS_WARNING = "Could not confirm keyboard focus · click the agent window to type"
NEW_KEYS = {
    ord("n"): "NEW SIDE",
    ord("N"): "NEW WINDOW",
    ord("M"): "DELEGATE TO MAC MINI",
}
ENTER = (10, 13, curses.KEY_ENTER)


class Dashboard:
    def __init__(self, hours):
        self.sessions = Sessions(hours)
        self.panes = Panes()
        self.two_windows, self.viewer_display = self.panes.recover_viewer()
        self.display = self.viewer_display
        self.git = GitInfo()
        self.alerts = Alerts()
        self.prefs = Preferences()
        self.query = ""
        self.mode = MODES[0]
        self.reviewed = set()
        self.history = []
        self.hidden = False
        self.notice = ""
        self.refresh_at = 0
        self.filter_by("All")

    def filter_by(self, name):
        self.auto = False
        self.following = None
        self.filter = name
        self.selected = None
        self.pos = self.start = 0

    def frame(self, win):
        data = self.sessions
        refresh = time.monotonic() >= self.refresh_at
        if refresh:
            data.refresh()
            data.rows = self.panes.live_rows(data.rows)
            self.insights = {r.identity: inspect_row(r) for r in data.rows}
            data.rows = [
                r._replace(branches=tuple(dict.fromkeys(
                    self.insights[r.identity].branches + r.branches
                ))[:3])
                for r in data.rows
            ]
            self.panes.update_context(data.rows, self.insights, self.git)
            try:
                self.prefs = preferences()
            except (OSError, sqlite3.Error) as exc:
                data.errors.append(str(exc))
                self.prefs.alerts = False
            self.refresh_at = time.monotonic() + 3
        self.projection = project(
            data.rows,
            data.hidden,
            data.times,
            show_hidden=self.hidden,
            selected_filter=self.filter,
            reviewed=self.reviewed,
            prefs=self.prefs,
            mode=self.mode,
            query=self.query,
            insights=self.insights,
        )
        self.rows, self.view = self.projection.visible, self.projection.view
        if refresh:
            self.alerts.enabled = self.prefs.alerts and data.history_loaded
            error = self.alerts.update(
                [r for r in self.projection.rows if r.identity not in data.hidden],
                self.projection.reasons,
            )
            if error:
                self.notice = error
        last = max(0, len(self.view) - 1)
        self.pos = next(
            (i for i, r in enumerate(self.view) if r.identity == self.selected),
            min(self.pos, last),
        )
        if self.view:
            self.selected = self.view[self.pos].identity
        self.start, self.hits = draw(
            win,
            data,
            self.rows,
            self.view,
            self.pos,
            self.start,
            "Hidden" if self.hidden else self.filter,
            self.hidden,
            self.notice,
            auto=self.auto,
            two_windows=self.two_windows,
            projection=self.projection,
            prefs=self.prefs,
            insights=self.insights,
            live={r.identity for r in self.view if self.panes.is_live(r)},
            mode=self.mode,
            query=self.query,
            git=self.git,
        )

    def advance(self):
        if not self.auto or not self.sessions.history_loaded:
            return
        if self.following is not None:
            if any(r.identity == self.following for r in self.view):
                return
            provider = self.following[0].lower() + " unavailable"
            if any(error.startswith(provider) for error in self.sessions.errors):
                return
            self.following = None
            self.selected = None
            self.pos = 0
        if self.view and self.panes.dashboard_active():
            if self.two_windows and self.panes.viewer_attached():
                return
            self.activate(10, self.view[self.pos], automatic=True)

    def search(self, win):
        self.auto = False
        original = self.query, self.selected, self.pos, self.start

        def update(text):
            self.query = text
            self.frame(win)

        value = edit(win, "Search", self.query, update)
        if value is None:
            self.query, self.selected, self.pos, self.start = original
        else:
            self.query = value

    def jump(self):
        target = self.alerts.latest
        if not any(
            r.identity == target
            for r in self.projection.rows
            if r.identity not in self.sessions.hidden
        ):
            self.notice = "No recent alert available"
            return
        self.query = ""
        self.hidden = False
        self.filter_by("All")
        self.selected = target

    def close_side(self, win, identity=None):
        def confirm(target):
            row = next((r for r in self.sessions.rows if r.identity == target), None)
            return confirm_action(win, "Close side pane?", task(row) if row else " · ".join(target),
                                  "Close pane and keep agent running")

        return self.panes.hide_side(identity, confirm=confirm)

    def mouse(self, win):
        try:
            _, x, y, _, button = curses.getmouse()
        except curses.error:
            return None
        if not button & curses.BUTTON1_PRESSED:
            return None
        if y not in self.hits:
            self.close_side(win)
            return None
        pos, end = self.hits[y]
        if not self.two_windows and self.close_side(win, self.view[pos].identity):
            return None
        self.pos = pos
        self.selected = self.view[self.pos].identity
        return ord("J") if 4 <= x < end else 10

    def archive_keys(self, root):
        children = {}
        for row in self.sessions.rows:
            if row.parent:
                children.setdefault(row.parent, []).append(row.identity)
        keys = []
        seen = set()
        pending = [root]
        while pending:
            key = pending.pop()
            if key in seen:
                continue
            seen.add(key)
            if key not in self.sessions.hidden:
                keys.append(key)
            pending.extend(children.get(key, ()))
        return keys

    def visibility(self, win, key):
        undo = key == ord("u")
        if undo:
            if not self.history:
                self.notice = "Nothing to undo"
                return
            keys, hide = self.history[-1]
            target = "Undo the last restore"
        elif self.view:
            row = self.view[self.pos]
            keys = [row.identity]
            target = f"{row.app} · {task(row)}"
            if key == ord("X"):
                for _, heading, section in self.projection.sections:
                    if any(i == self.pos for i, _ in section):
                        keys = [item.identity for _, item in section]
                        target = f"Section · {heading}"
                        break
            elif not self.hidden:
                keys = self.archive_keys(row.identity)
            hide = not self.hidden
        else:
            return
        if hide:
            title = f"Hide {len(keys)} session{'s' if len(keys) != 1 else ''}?"
            if not confirm_action(win, title, target, "Hide from dashboard"):
                return
        change_hidden(keys, hide)
        if undo:
            self.history.pop()
            self.hidden = hide
            self.filter_by("All")
            self.query = ""
            self.selected = keys[0]
        else:
            self.history.append((keys, not hide))
            self.selected = None
        self.notice = (
            ("Hidden " if hide else "Restored ") + str(len(keys)) + ("" if undo else " · u undo")
        )
        self.refresh_at = 0

    def create(self, win, key, row):
        current = row.cwd if row else ""
        if key == ord("D"):
            if not row:
                raise ValueError("Select a session to delegate · M for a new job")
            choice = picker(win, (), current, "DELEGATE TO MAC MINI", locked=row)
            if choice:
                self.panes.delegate(choice[0], row.cwd, task(row), row)
            return
        if key == ord("N"):
            opened = self.panes.new_window(current, self.sessions.hours, self.hidden)
            self.notice = "New Terminal · pick your agent and project there" if opened is not None else FOCUS_WARNING
            return
        choice = picker(win, self.rows, current, NEW_KEYS[key])
        self.refresh_at = 0
        if not choice:
            return
        if key == ord("M"):
            self.panes.delegate(*choice, "")
        else:
            self.selected, focused = self.panes.new(
                *choice, shared=self.two_windows, bounds=self.viewer_bounds()
            )
            if not focused:
                self.notice = FOCUS_WARNING

    def viewer_bounds(self):
        if self.two_windows and self.viewer_display is not None and not self.panes.viewer_attached():
            display = displays().get(self.viewer_display)
            if display:
                return display[1]

    def toggle_windows(self, win, row):
        if self.two_windows:
            identity = self.panes.return_to_side()
            self.viewer_display = None
            self.two_windows = False
            self.refresh_at = 0
            self.notice = "One window · Enter opens beside the list"
            if identity:
                self.selected = self.following = identity
                self.notice = "One window · agent beside the list"
                if not focus_host(self.panes.home):
                    self.notice = FOCUS_WARNING
            return
        screens = displays()
        if len(screens) > 1:
            target = choose_display(win, row, screens, self.display)
            if target is None:
                return
            self.viewer_display = self.display = target
        self.panes.remember_display(self.viewer_display)
        self.panes.hide_side()
        self.two_windows = True
        self.notice = "Two windows · Enter opens or switches the agent window"

    def open_window(self, win, row, choose):
        target = self.viewer_display
        destination = None
        if choose:
            screens = displays()
            if len(screens) > 1:
                target = choose_display(win, row, screens, self.display)
                if target is None:
                    return False
                destination = displays().get(target)
            if not destination:
                target = None
            if target != self.viewer_display:
                self.panes.close_viewer()
            bounds = destination[1] if destination else None
        else:
            bounds = self.viewer_bounds()
        if choose or not self.two_windows:
            self.panes.remember_display(target)
        placed = self.panes.standalone(row, bounds=bounds, shared=True)
        self.two_windows = True
        self.viewer_display = target
        self.panes.hide_side()
        if placed is None:
            self.notice = FOCUS_WARNING
        elif destination and placed:
            self.display = target
            self.notice = "Terminal opened on " + destination[0]
        elif choose:
            self.notice = "Display unavailable · using a separate window"
        else:
            self.notice = "Agent window active · W returns to side pane"
        return True

    def activate(self, key, row, win=None, *, automatic=False):
        if key in ENTER or key in (ord("o"), ord("O")):
            if self.two_windows or key not in ENTER:
                if not self.open_window(win, row, key == ord("O")):
                    return
            else:
                self.panes.show(row)
                if not automatic and not focus_host(self.panes.home):
                    self.notice = FOCUS_WARNING
            self.following = row.identity
            self.refresh_at = 0
        elif key in (ord("r"), ord("R")):
            if not confirm_remote(win, row):
                return
            self.panes.remote(row)
        elif key == ord("d") and row.status == "Review":
            self.reviewed.add(row.revision)
            self.selected = None
            self.notice = "Reviewed for this dashboard session"
        else:
            return
        try:
            remember(row, self.sessions.times)
        except (OSError, sqlite3.Error) as e:
            self.notice = "Could not save recency · " + str(e)

    def handle(self, win, key):
        if key == curses.KEY_RESIZE:
            return
        self.notice = ""
        if key == curses.KEY_MOUSE:
            key = self.mouse(win)
            if key is None:
                return
        row = self.view[self.pos] if self.view else None
        if key == ord("m"):
            if not row:
                self.notice = "Select a session for actions"
                return
            key = actions(win, row, row.identity in self.prefs.pins, self.hidden, self.two_windows)
            if key is None:
                return
        page = max(1, win.getmaxyx()[0] - 7)
        steps = {
            ord("j"): 1,
            curses.KEY_DOWN: 1,
            ord("k"): -1,
            curses.KEY_UP: -1,
            curses.KEY_NPAGE: page,
            curses.KEY_PPAGE: -page,
        }
        if key in steps:
            self.pos = max(0, min(len(self.view) - 1, self.pos + steps[key]))
            self.selected = None
        elif key == ord("W"):
            self.toggle_windows(win, row)
        elif key == ord("?"):
            help_screen(win)
        elif key == ord("/"):
            self.search(win)
        elif key == 27:
            self.query = ""
        elif key == ord("G"):
            self.mode = MODES[(MODES.index(self.mode) + 1) % len(MODES)]
        elif key == ord("T") and self.filter == ATTENTION and not self.hidden:
            self.auto = not self.auto
            self.following = None
        elif key == ord("A"):
            enabled = not self.prefs.alerts
            set_alerts(enabled)
            self.refresh_at = 0
            self.notice = (
                "Desktop alerts on · ! jump to latest" if enabled else "Desktop alerts off"
            )
        elif key == ord("!"):
            self.jump()
        elif key == ord("U"):
            rows, errors = scan(max(25, self.sessions.hours))
            panel(win, "DAILY USAGE", usage_lines(rows) + errors)
        elif row and key == ord(" "):
            preview = self.insights[row.identity].preview
            panel(
                win,
                "LAST RESPONSE · " + task(row),
                preview.splitlines() or ["Response unavailable"],
            )
        elif row and key == ord("v"):
            checks = self.insights[row.identity].tests or "Tests unknown"
            panel(win, "GIT · " + row.cwd, lambda: [checks, *self.git.lines(row.cwd, row.branches)])
        elif row and key == ord("e"):
            alias = edit(win, "Local name", self.prefs.aliases.get(row.identity, ""))
            if alias is not None:
                set_alias(row.identity, alias)
                self.refresh_at = 0
        elif row and key == ord("p"):
            set_pin(row.identity, row.identity not in self.prefs.pins)
            self.refresh_at = 0
        elif key == 9:
            filters = FILTERS if not self.hidden else [f for f in FILTERS if f != ATTENTION]
            self.filter_by(filters[(filters.index(self.filter) + 1) % len(filters)])
        elif key in FILTER_KEYS:
            if FILTER_KEYS[key] == ATTENTION:
                self.hidden = False
            self.filter_by(FILTER_KEYS[key])
        elif key == ord("H"):
            self.hidden = not self.hidden
            self.filter_by("All")
            if self.hidden:
                self.notice = "x restore · X section · H back"
        elif key in (ord("x"), ord("X"), ord("u")):
            self.visibility(win, key)
        elif key in (curses.KEY_F11, curses.KEY_F12):
            source = self.panes.active_source(self.sessions.rows, row)
            if key == curses.KEY_F12:
                self.create(win, ord("D"), source)
            elif source:
                self.activate(ord("O"), source, win)
        elif key in NEW_KEYS or key == ord("D"):
            self.create(win, key, row)
        elif key == curses.KEY_F8:
            self.auto = False
            self.following = None
            self.panes.hide_side()
            if not focus_host(self.panes.home):
                self.notice = "Select the AgentWatch dashboard window to finish returning"
        elif key in (ord("f"), curses.KEY_F9):
            self.refresh_at = 0
        elif key == ord("b"):
            self.close_side(win)
        elif row and key == ord("J"):
            if not row.key:
                self.notice = "No unique Jira key found"
            elif not JIRA:
                self.notice = "Set AGENTWATCH_JIRA_URL to your Jira site and restart"
            else:
                self.notice = open_link(f"{JIRA}/browse/{row.key}")
        elif row:
            self.activate(key, row, win)


def dashboard(win, hours):
    configure(win)
    app = Dashboard(hours)
    try:
        while True:
            app.frame(win)
            key = win.getch()
            if key == ord("q") or (key == 27 and not app.query):
                count = len(app.panes.opened)
                if not count or confirm_action(win, "Quit AgentWatch?",
                                               f"Keep {count} agent pane(s) running", "Quit dashboard"):
                    return
                continue
            try:
                if key == -1:
                    app.advance()
                else:
                    app.handle(win, key)
            except (
                OSError,
                ValueError,
                KeyError,
                subprocess.TimeoutExpired,
                sqlite3.Error,
            ) as exc:
                app.auto = False
                app.notice = str(exc)
    finally:
        app.git.close()
