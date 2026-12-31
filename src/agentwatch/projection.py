"""One ordered dashboard view shared by rendering, navigation and section actions."""

from collections import Counter, defaultdict
from pathlib import Path
from typing import NamedTuple

from .model import GROUP, GROUPS, with_work
from .state import Preferences
from .view import last_touch, visible_rows

ATTENTION = "Need Attention"
MODES = ("Status", "Project", "Ticket", "Agent")


class Projection(NamedTuple):
    rows: list
    visible: list
    view: list
    sections: list
    children: set
    reasons: dict
    counts: dict
    unlinked: int


def _reason(row, insight):
    if insight and insight.attention:
        return insight.attention
    if row.status == "Require input" or "input needed" in row.work:
        return "Retry remote job" if row.mini else "Input needed"
    if row.status == "Stopped" and row.mini:
        return "Remote job stopped"
    if row.detail in ("error", "turn_failed"):
        return "Turn failed"
    return ""


def _ancestors(key, parents):
    while key in parents:
        key = parents[key]
        yield key


def _links(rows):
    parents = {r.identity: r.parent for r in rows if r.mini and r.parent}
    checked = set()
    for key in list(parents):
        path = set()
        while key in parents and key not in checked:
            if key in path:
                del parents[key]
                break
            path.add(key)
            key = parents[key]
        checked.update(path)
    return parents


def project(
    rows,
    hidden,
    times,
    *,
    show_hidden=False,
    selected_filter="All",
    reviewed=(),
    query="",
    mode="Status",
    prefs=None,
    insights=None,
):
    prefs = prefs or Preferences()
    insights = insights or {}
    reasons = {}
    parents = _links(rows)
    active = defaultdict(int)
    for row in rows:
        key = row.identity
        reason = _reason(row, insights.get(key))
        if reason:
            reasons[key] = reason
        if row.mini and row.status == "Working":
            for ancestor in _ancestors(key, parents):
                active[ancestor] += 1

    # A running remote child matters even when hidden or outside the current search.
    rows = [
        with_work(r, active[r.identity], "active delegation") if r.identity in active else r
        for r in rows
    ]
    visible, matching = visible_rows(
        rows,
        hidden,
        None,
        show_hidden=show_hidden,
        selected_filter=selected_filter,
        reviewed=reviewed,
    )
    if selected_filter == "NEEDS DECISION":
        matching = [r for r in visible if r.identity in reasons]
    if selected_filter == ATTENTION:
        matching = [r for r in visible if r.identity in reasons or r.status == "Review"]
        parents = {}
    query = query.strip().casefold()
    if query:
        matching = [
            r
            for r in matching
            if any(
                query in field.casefold()
                for field in (r.title, r.cwd, r.key, prefs.aliases.get(r.identity, ""))
            )
        ]

    def group_key(row):
        if mode == "Project":
            return row.cwd or "No project"
        if mode == "Ticket":
            return row.key or "No ticket"
        if mode == "Agent":
            return row.app
        return None

    labels = {row.identity: group_key(row) for row in matching}
    parents = {
        child: parent
        for child, parent in parents.items()
        if child in labels and parent in labels and labels[child] == labels[parent]
    }
    counts, folded = Counter(), set()
    unlinked = 0
    if (not query or selected_filter == ATTENTION) and selected_filter != "Mini":
        # Include hidden ancestors so later spawns stay with the archived session.
        links = {r.identity: r.parent for r in rows if not r.mini}
        orphaned = {r.identity for r in rows if r.helper and not r.parent}
        for key in links:
            root, seen = key, set()
            while root in links and root not in reasons and (links[root] in links or links[root] in hidden):
                if root in seen:
                    root = key
                    break
                seen.add(root)
                root = links[root]
            if root in orphaned and root not in reasons and not show_hidden:
                unlinked += int(key in labels)
                folded.add(key)
            elif root != key and (root in hidden or key not in hidden):
                counts[root] += 1
                folded.add(key)
        matching = [r for r in matching if r.identity not in folded]
        parents = {k: v for k, v in parents.items() if v not in folded}
    urgent = set(reasons)
    for key in reasons:
        urgent.update(_ancestors(key, parents))

    def rank(row):
        key = row.identity
        level = -1 if key in urgent else GROUPS.index(GROUP[row.status])
        return level, key not in prefs.pins, -last_touch(row, times), -row.stamp

    groups = defaultdict(list)
    children = defaultdict(list)
    for row in sorted(matching, key=rank):
        if row.identity in parents:
            children[parents[row.identity]].append(row)
            continue
        heading = labels[row.identity] or (
            "NEEDS DECISION" if row.identity in urgent else GROUP[row.status]
        )
        groups[heading].append(row)

    view = []
    sections = []
    if mode == "Project":
        names = Counter(Path(path).name for path in groups)
    for heading, roots in groups.items():
        items = []
        todo = roots[::-1]
        while todo:
            row = todo.pop()
            items.append((len(view), row))
            view.append(row)
            todo.extend(reversed(children.get(row.identity, ())))
        color = GROUPS.index(heading) if mode == "Status" else 0
        if mode == "Project" and names[Path(heading).name] == 1:
            heading = Path(heading).name or "/"
        sections.append((color, heading, items))
    return Projection(rows, visible, view, sections, set(parents), reasons, counts, unlinked)
