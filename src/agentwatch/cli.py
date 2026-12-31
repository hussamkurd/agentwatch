"""Terminal dashboard for Claude, Codex, OpenCode, Antigravity and Mac mini jobs."""

import argparse
import curses
import os
import re
import subprocess
import sys
import uuid

from .dashboard import dashboard
from .dialogs import changes_view
from .mini import delegate_form, mini_wait
from .model import DELEGATES, PROVIDERS
from .picker import picker
from .sessions import Sessions
from .terminal import focus_host, launch, new_command, new_id, open_link, tag_agent, tm
from .view import line, marker, sections, visible_rows


def snapshot(hours):
    sessions = Sessions(hours)
    sessions.refresh()
    _, rows = visible_rows(
        sessions.rows,
        sessions.hidden,
        sessions.times if sessions.history_loaded else None,
    )
    for error in sessions.errors:
        print(error, file=sys.stderr)
    for _, heading, items in sections(rows):
        print(heading + "  " + str(len(items)))
        print("─" * 80)
        for _, row in items:
            print(marker(row, sessions.times, hours) + line(row, 98))
        print()
    if not rows:
        print("No recent sessions")


def window_picker(sid, current, hours, hidden):
    if str(uuid.UUID(sid)) != sid:
        raise ValueError("Invalid new session ID")
    data = Sessions(hours)
    data.refresh()
    rows, _ = visible_rows(data.rows, data.hidden, data.times, show_hidden=hidden)
    choice = curses.wrapper(picker, rows, current, "NEW WINDOW")
    if choice:
        app, cwd = choice
        argv = new_command(app, sid)
        os.chdir(cwd)
        os.environ["PWD"] = os.getcwd()
        tag_agent(os.environ["TMUX_PANE"], (app, new_id(app, sid)), cwd)
        focus_host(os.environ["TMUX_PANE"], picker=True)
        os.execv(argv[0], argv)


def main():
    if sys.argv[1:2] in (["--changes"], ["--changes-diff"]):
        if len(sys.argv) < 4 or not re.fullmatch(r"%[0-9]+", sys.argv[2]):
            sys.exit("Invalid changes arguments")
        try:
            curses.wrapper(changes_view, *sys.argv[1:])
        except (ValueError, OSError, curses.error, subprocess.SubprocessError):
            sys.exit(1)
        return
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-V", "--version", action="version", version="agentwatch 2.5.0 (Python)")
    ap.add_argument("--once", action="store_true", help="print a snapshot")
    ap.add_argument("--hours", type=int, default=24, help="recent activity window (default 24)")
    ap.add_argument("--private-server", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--open-pane-link", help=argparse.SUPPRESS)
    ap.add_argument("--delegate-form", choices=DELEGATES, help=argparse.SUPPRESS)
    ap.add_argument("--source-app", choices=PROVIDERS, help=argparse.SUPPRESS)
    ap.add_argument("--source-id", help=argparse.SUPPRESS)
    ap.add_argument("--context", default="", help=argparse.SUPPRESS)
    ap.add_argument("--mini-job", help=argparse.SUPPRESS)
    ap.add_argument("--window-picker", help=argparse.SUPPRESS)
    ap.add_argument("--show-hidden", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.hours < 1:
        ap.error("hours must be positive")
    if args.window_picker:
        try:
            window_picker(args.window_picker, args.context, args.hours, args.show_hidden)
        except (ValueError, OSError) as e:
            sys.exit(str(e))
        return
    if args.delegate_form or args.mini_job:
        try:
            if args.delegate_form:
                delegate_form(args.delegate_form, args.context, args.source_app, args.source_id)
            else:
                mini_wait(args.mini_job)
        except (ValueError, OSError, subprocess.CalledProcessError, IndexError) as e:
            sys.exit(str(e))
        sys.exit(0)
    if args.open_pane_link:
        if not re.fullmatch(r"%[0-9]+", args.open_pane_link):
            sys.exit(1)
        sys.exit(bool(open_link(tm("show-options", "-pvt", args.open_pane_link, "@aw_link"))))
    try:
        if args.once or not (sys.stdin.isatty() and sys.stdout.isatty()):
            snapshot(args.hours)
        else:
            launch(args.hours, args.private_server, dashboard)
    except KeyboardInterrupt:
        pass
