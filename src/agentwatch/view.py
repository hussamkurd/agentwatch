import re
import time
import unicodedata
from pathlib import Path

from .model import GROUP, GROUPS, clean


def clip(s, width):
    out = ""
    for c in (c if c.isprintable() else " " for c in str(s)):
        width -= 2 if unicodedata.east_asian_width(c) in ("F", "W") else 1
        if width < 0:
            break
        out += c
    return out


def reply_lines(text, width):
    paragraphs = []
    for line in text.splitlines():
        line = clean(line)
        if not line or re.fullmatch(r"[| :\-]+", line):
            continue
        line = re.sub(r"^#{1,6} +", "", line)
        line = re.sub(r"\*\*(.+?)\*\*|`([^`]+)`", lambda m: m[1] or m[2], line)
        if line.startswith("|") and line.endswith("|"):
            line = " · ".join(cell.strip() for cell in line[1:-1].split("|"))
        paragraphs.append(line)

    remaining = " ".join(paragraphs)
    lines = []
    while remaining and len(lines) < 2:
        part = clip(remaining, width)
        if len(part) < len(remaining) and not remaining[len(part)].isspace():
            head, _, _ = part.rpartition(" ")
            part = head or part
        lines.append(part)
        remaining = remaining[len(part):].lstrip()
    if remaining:
        question = paragraphs[-1]
        if clip(remaining, width) != remaining:
            if question.endswith("?") and remaining.endswith(question):
                remaining = "… " + question
            if clip(remaining, width) != remaining:
                remaining = clip(remaining, width - 1).rstrip() + "…"
        lines.append(remaining)
    return lines


def age(seconds):
    for unit, size in [("d", 86400), ("h", 3600), ("m", 60), ("s", 1)]:
        if seconds >= size:
            return str(int(seconds / size)) + unit
    return "0s"


def short_title(r):
    title = clean(r.title)
    if r.key:
        title = re.sub(r"^\[?" + re.escape(r.key) + r"\]?(?:\s*[-:–—]\s*|\s+|$)", "", title)
    return title


def task(r):
    title = short_title(r)
    project = Path(r.cwd).name or "/"
    return " - ".join(x for x in (r.key, project, title) if x)


def token_label(n, exact=False):
    if n is None:
        return "—"
    if exact:
        return f"{n:,} tokens"
    for unit, scale in [("B", 10**9), ("M", 10**6), ("K", 1000)]:
        if n >= scale:
            return f"{n / scale:.1f}{unit}"
    return str(n)


def sections(view):
    for index, heading in enumerate(GROUPS):
        items = [(i, r) for i, r in enumerate(view) if GROUP[r.status] == heading]
        if items:
            yield index, heading, items


def fit(s, width):
    s = clean(s)
    text = clip(s, width)
    if text != s:
        text = clip(s, width - 1) + "…"
    return text + " " * max(
        0, width - sum(2 if unicodedata.east_asian_width(c) in ("F", "W") else 1 for c in text)
    )


def line(r, width=110):
    app = r.app if width >= 60 else r.app[:2]
    keywidth = 11 if width >= 60 else (min(9, len(r.key)) if r.key else 0)
    projectwidth = min(32, max(6, width // 4))
    suffix = f" {app:<{6 if width >= 60 else 2}} {age(time.time() - r.stamp):>4}"
    if width >= 50:
        suffix = f" {token_label(r.tokens):>6} tok" + suffix
    key = (fit(r.key or "—", keywidth) + " ") if keywidth else ""
    project = fit(Path(r.cwd).name or "/", projectwidth)
    if r.branches and width >= 90:
        branch = fit("@" + clean(r.branches[0]), min(30, width // 5)) + " "
        key += branch
        project = fit(Path(r.cwd).name or "/", min(16, projectwidth))
    titlewidth = width - len(key) - projectwidth - len(suffix) - 2
    if titlewidth < 4:
        suffix = " " + age(time.time() - r.stamp)
        titlewidth = width - len(key) - projectwidth - len(suffix) - 2
        if titlewidth < 1:
            return clip(key + project, width)
    return (
        key
        + project
        + "  "
        + fit(("[" + r.work + "] " if r.work else "") + short_title(r), titlewidth)
        + suffix
    )


def last_touch(row, times):
    return max(row.prompted, times.get((row.app, row.sid), 0))


def priority(row, times):
    return GROUPS.index(GROUP[row.status]), -last_touch(row, times), -row.stamp


def marker(row, times, hours):
    return "★ " if last_touch(row, times) >= time.time() - hours * 3600 else "● "


def visible_rows(rows, hidden, times, *, show_hidden=False, selected_filter="All", reviewed=()):
    visible = []
    matching = []
    for row in rows:
        if (row.identity in hidden) != show_hidden:
            continue
        if row.status == "Review" and row.revision in reviewed:
            row = row._replace(status="Done")
        visible.append(row)
        if selected_filter in ("All", row.app, GROUP[row.status]) or (
            row.mini and selected_filter == "Mini"
        ):
            matching.append(row)
    if times is not None:
        matching.sort(key=lambda row: priority(row, times))
    return visible, matching
