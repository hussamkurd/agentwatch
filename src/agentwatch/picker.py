import curses
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .model import AGENTS, DELEGATES
from .paths import CL, CX
from .view import clip, fit, task


def projects(rows, current):
    candidates = (
        [current, str(Path.cwd())]
        + [r.cwd for r in sorted(rows, key=lambda r: -r.stamp)]
    )
    try:
        with closing(
            sqlite3.connect(
                (CX / "state_5.sqlite").absolute().as_uri() + "?mode=ro",
                uri=True,
                timeout=0.3,
            )
        ) as db:
            candidates.extend(
                x[0]
                for x in db.execute(
                    "select cwd from threads group by cwd order by max(updated_at) desc"
                )
            )
            candidates.extend(x[0] for x in db.execute("select path from project_roots"))
    except sqlite3.Error:
        pass
    try:
        with (CL / "history.jsonl").open("rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 2097152))
            for raw in reversed(f.readlines()):
                try:
                    entry = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(entry, dict):
                    candidates.append(entry.get("project"))
    except OSError:
        pass
    return [
        p
        for p in dict.fromkeys(candidates)
        if isinstance(p, str) and os.path.isabs(p) and os.path.isdir(p)
    ]


def _folders(query):
    path = os.path.expanduser(query)
    parent, prefix = os.path.split(path) if query != "~" else (path, "")
    try:
        with os.scandir(parent) as entries:
            found = sorted(e.path for e in entries if e.name.startswith(prefix) and e.is_dir())
    except OSError:
        return []
    if prefix in ("", ".", ".."):
        found.insert(0, path)
    return found


def picker(win, rows, current, kind, *, locked=None):
    choices = [] if locked else projects(rows, current)
    query = ""
    index = 0
    local = kind != "DELEGATE TO MAC MINI"
    agents = AGENTS if local else DELEGATES
    app = agents[0]
    win.timeout(-1)
    try:
        while True:
            h, w = win.getmaxyx()
            win.erase()

            def draw(y, s, attr=0, h=h, w=w):
                if 0 <= y < h:
                    try:
                        win.addstr(y, 0, clip(s, w - 1), attr)
                    except curses.error:
                        pass

            agent = local and query.startswith("@")
            folder = query == "~" or query.startswith(("/", "~/", "./", "../"))
            if agent:
                prefix = query[1:].casefold()
                matches = [name for name in agents if name.casefold().startswith(prefix)
                           or (name == "Antigravity" and "agy".startswith(prefix))]
            elif local and folder:
                matches = _folders(query)
            else:
                matches = [p for p in choices if query.casefold() in p.casefold()]
                if folder:
                    path = os.path.abspath(os.path.expanduser(query))
                    matches = [path] + [p for p in matches if p != path] if os.path.isdir(path) else []
            index = max(0, min(index, len(matches) - 1))
            draw(0, kind, curses.A_BOLD)
            draw(
                1,
                "  ".join(f"[{name}]" if name == app else name for name in agents),
                curses.A_BOLD,
            )
            if agent:
                draw(2, "↑↓ choose agent · Tab or Enter accept · Esc cancel")
            elif local and folder:
                draw(2, "↑↓ folder · Tab complete · Enter start · Esc cancel")
            elif local:
                draw(2, "@ agent · Tab or ←/→ cycle · Enter start · Esc cancel")
            else:
                draw(2, "Tab or ←/→ agent · Esc cancel")
            if locked:
                draw(4, f"{locked.app} · {locked.sid}", curses.A_BOLD)
                draw(5, task(locked), curses.A_BOLD)
                draw(6, locked.cwd)
                draw(8, f"Enter handoff to {app}")
                matches = [locked.cwd]
            else:
                draw(3, "Find or path › " + query[-max(1, w - 18) :] + "▏", curses.A_BOLD)
                count = max(1, h - 9)
                first = max(0, index - count + 1)
                for i, p in enumerate(matches[first : first + count], first):
                    draw(
                        5 + i - first,
                        ("› " if i == index else "  ")
                        + (p if agent else fit(Path(p).name or "/", min(26, w // 2)) + "  " + p),
                        curses.A_REVERSE if i == index else 0,
                    )
                if agent:
                    if not matches:
                        draw(5, "No matching agents")
                elif matches:
                    path = matches[index]
                    draw(h - 3, path if len(path) < w else "…" + path[-max(1, w - 2) :])
                    action = "handoff" if kind == "DELEGATE TO MAC MINI" else "start"
                    draw(h - 2, f"↑↓ project · Enter {action} {app}", curses.A_BOLD)
                else:
                    draw(5, "No project found. Enter a folder path.")
            k = win.get_wch()
            if k == "\x1b":
                return None
            enter = k in ("\n", "\r", curses.KEY_ENTER)
            if agent and (enter or k == "\t"):
                if matches:
                    app = matches[index]
                    query = ""
                    index = 0
            elif local and folder and k == "\t":
                if matches:
                    query = matches[index].rstrip("/") + "/"
                    index = 0
            elif k in ("\t", curses.KEY_LEFT, curses.KEY_RIGHT, curses.KEY_BTAB):
                step = -1 if k in (curses.KEY_LEFT, curses.KEY_BTAB) else 1
                app = agents[(agents.index(app) + step) % len(agents)]
            elif enter and matches:
                if not local:
                    return app, matches[index]
                path = os.path.abspath(matches[index])
                if os.path.isdir(path) and os.access(path, os.R_OK | os.X_OK):
                    return app, path
            elif locked:
                continue
            elif k == curses.KEY_UP:
                index -= 1
            elif k == curses.KEY_DOWN:
                index += 1
            elif k in ("\x7f", "\b", curses.KEY_BACKSPACE):
                query = query[:-1]
                index = 0
            elif k == "\x15":
                query = ""
                index = 0
            elif isinstance(k, str) and k.isprintable():
                query += k
                index = 0
    finally:
        win.timeout(400)
