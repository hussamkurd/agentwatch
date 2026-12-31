"""Render a frame and return the clickable rows for that exact frame."""

import curses
import time
from contextlib import suppress
from pathlib import Path

from .model import PROVIDERS, clean
from .projection import ATTENTION
from .view import (
    age,
    clip,
    fit,
    last_touch,
    line,
    marker,
    short_title,
    task,
    token_label,
)

COLORS = [3, 2, 4, 1, 0, 2, 0, 0]


def configure(win):
    curses.mousemask(curses.BUTTON1_PRESSED)
    curses.mouseinterval(0)
    with suppress(curses.error):
        curses.curs_set(0)
    win.timeout(400)
    if curses.has_colors():
        with suppress(curses.error):
            curses.use_default_colors()
        for i, color in enumerate([6, 3, 2, 4], 1):
            with suppress(curses.error):
                curses.init_pair(i, color, -1)


def draw(
    win,
    sessions,
    rows,
    view,
    pos,
    start,
    label_mode,
    show_hidden,
    notice,
    *,
    auto=False,
    two_windows=False,
    projection,
    prefs,
    insights,
    live,
    mode,
    query,
    git,
):
    hours, times, errors = sessions.hours, sessions.times, sessions.errors
    h, w = win.getmaxyx()
    win.erase()

    def put(y, s, attr=0):
        if 0 <= y < h:
            try:
                win.addstr(y, 0, clip(s, w - 1), attr)
            except curses.error:
                pass

    if h < 12 or w < 24:
        put(0, "Enlarge terminal · q quit")
        return start, {}
    count = max(1, h - 7)
    lines = []
    cursor = 0
    for group, heading, items in projection.sections:
        color = curses.color_pair(COLORS[group]) if curses.has_colors() else 0
        label = f" {clean(heading)}  {len(items)} "
        header = (label + "─" * max(0, w - len(label) - 2), color | curses.A_BOLD)
        lines.append((*header, None))
        for i, row in items:
            if i == pos:
                cursor = len(lines)
            key = row.identity
            child = key in projection.children
            prefix = "└ " if child else "  "
            star = "◆ " if key in prefs.pins else marker(row, times, hours)
            if star == "● ":
                star = "  "
            reason = projection.reasons.get(key)
            insight = insights.get(key)
            activity = insight.activity if insight and row.status == "Working" else ""
            status = row.status if row.mini or mode != "Status" else ""
            note = reason or row.work or activity or status
            title = prefs.aliases.get(key) or short_title(row)
            if row.mini and not title.startswith("Mini ·"):
                title = "Mini · " + title
            if n := projection.counts.get(key):
                title = f"[{n}] {title}"
            if key in live:
                title = "● " + title
            display = row._replace(title=title, work=note if w >= 54 else "")
            lines.append(
                (
                    ("› " if i == pos else prefix) + star + line(display, w - 5),
                    color | (curses.A_REVERSE if i == pos else 0),
                    i,
                )
            )
    start = max(0, min(start, max(0, len(lines) - count)))
    if cursor < start + 1:
        start = max(0, cursor - 1)
    if cursor >= start + count:
        start = cursor - count + 1
    visible = lines[start : start + count]
    if start and visible and not (visible[0][1] & curses.A_BOLD):
        visible[0] = next(item for item in reversed(lines[:start]) if item[1] & curses.A_BOLD)
    label = f"{label_mode} ({len(view)})"
    if projection.unlinked and label_mode != ATTENTION:
        label += f" · {projection.unlinked} unlinked helpers"
    toggle = "T Auto " + ("on" if auto else "off")
    if label_mode == ATTENTION:
        label += " · " + toggle
    scope = f"/{query}" if query else mode
    alerts = "alerts on" if prefs.alerts else "alerts off"
    if label_mode == "All" and not query.strip():
        rows = view
    counts = "  ".join(
        f"{sum(r.app == app for r in rows)} {app}" for app in PROVIDERS
    )
    if two_windows:
        label += " · 2 windows"
    header = f"AGENTWATCH   {label}   {scope} · {hours}h   |   {alerts}"
    for extra in ("t attention", "m actions", counts, "/ search", "G group", "U usage", "? help"):
        if len(header) + len(extra) + 3 >= w:
            continue
        header += "   " + extra
    put(0, header, curses.A_BOLD)
    hits = {}
    for y, (text, attr, i) in enumerate(visible, 1):
        put(y, text, attr)
        if i is None:
            continue
        row = view[i]
        hits[y] = (i, 4 + min(len(row.key), 11 if w - 5 >= 60 else 9))
        if row.key:
            length = hits[y][1] - 4
            try:
                win.chgat(y, 4, length, attr | curses.A_UNDERLINE)
            except curses.error:
                pass
    if view:
        r = view[pos]
        key = r.identity
        insight = insights.get(key)
        alias = prefs.aliases.get(key)
        reason = projection.reasons.get(key)
        activity = insight.activity if insight else ""
        checks = insight.tests if insight and insight.tests else "Tests unknown"
        state = "live" if key in live else ("job" if r.mini else "history")
        last = last_touch(r, times)
        touched = " · touched " + age(time.time() - last) + " ago" if last else ""
        detail = " · ".join(dict.fromkeys(x for x in (reason, r.work, activity, r.detail) if x))
        put(
            h - 6,
            f"{pos + 1}/{len(view)}  " + (alias + " · " if alias else "") + task(r),
            curses.A_BOLD,
        )
        put(
            h - 5,
            f"{state} · {r.app} · {r.status} · {detail} · {token_label(r.tokens, True)}{touched}",
        )
        put(h - 4, f"{git.context(r)} · {checks} · {r.cwd}")
    else:
        put(
            3,
            "No matches · / search"
            if query
            else (
                "Nothing needs attention" if label_mode == ATTENTION else
                "No hidden sessions · H back" if show_hidden else "No sessions · H hidden · n new"
            ),
        )
    put(
        h - 3,
        notice
        or " | ".join(errors)
        or (f"{r.app} {r.sid} · ★ recent  ◆ pinned  ● live" if view else "Press ? for help"),
        curses.A_BOLD if notice else curses.A_DIM,
    )
    put(
        h - 2,
        (("Enter switch  W one window" if two_windows else "Enter side  W two windows")
         + "  O display  Space preview  m actions  n new  N window  D delegate  M new job  Tab filter  q quit")
        if not show_hidden
        else "x restore  X restore section  H back  u undo  q quit",
    )
    if w < 54:
        compact = f"AW · {label}  {scope}"
        if label_mode == ATTENTION:
            compact = f"{toggle} · Attention {len(view)}" + (" · 2 windows" if two_windows else "")
        put(0, fit(compact, w - 1), curses.A_BOLD)
        if view:
            put(h - 6, fit(alias or short_title(r), w - 1), curses.A_BOLD)
            put(h - 5, fit(reason or r.work or activity or Path(r.cwd).name, w - 1))
            detail = "@" + r.branches[0] if r.branches else f"{token_label(r.tokens, True)} · {r.app} {r.status} {r.key}"
            put(h - 4, fit(detail, w - 1))
        put(
            h - 2,
            fit(
                "x restore  H back  q quit" if show_hidden else "m actions  / find  ? help  q quit",
                w - 1,
            ),
        )
    return start, hits
