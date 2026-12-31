"""Reconcile live Claude sessions with saved conversations and background work."""

import json
import os
import re
from functools import lru_cache

from .model import FINISHED, Row, clean, rollup, ticket, with_work
from .paths import CL


@lru_cache(maxsize=512)
def claude_meta(path, stamp):
    with path.open("rb") as f:
        head = f.read(131072).splitlines()
        f.seek(max(0, stamp[1] - 131072))
        tail_lines = f.readlines()
    prompt = branch = ""
    for raw in head:
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "user" and not event.get("isMeta"):
            content = (event.get("message") or {}).get("content")
            if isinstance(content, str):
                prompt = content
                break
    for raw in reversed(tail_lines):
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("gitBranch"):
            branch = event["gitBranch"]
            break
    completed = False
    for raw in reversed(tail_lines):
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "user":
            break
        if event.get("type") == "assistant":
            completed = (event.get("message") or {}).get("stop_reason") == "end_turn"
            break
    return prompt, branch, completed


def message_tokens(record):
    msg = record.get("message") or {}
    if not isinstance(msg, dict):
        return None, None
    usage = msg.get("usage")
    ident = msg.get("id") or record.get("requestId") or record.get("uuid")
    fields = (
        "input_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
        "output_tokens",
    )
    if (
        not isinstance(ident, str)
        or not isinstance(usage, dict)
        or not any(k in usage for k in fields)
    ):
        return None, None
    values = [usage.get(k, 0) for k in fields]
    if not all(type(v) is int and v >= 0 for v in values):
        return None, None
    return ident, sum(values)


@lru_cache(maxsize=256)
def claude_tokens(path, stamp):
    totals = {}
    with path.open("rb") as file:
        for raw in file:
            if b'"usage"' not in raw:
                continue
            try:
                record = json.loads(raw)
            except ValueError:
                continue
            if (
                not isinstance(record, dict)
                or record.get("type") != "assistant"
                or record.get("isSidechain")
            ):
                continue
            ident, count = message_tokens(record)
            if ident and count is not None:
                totals[ident] = max(totals.get(ident, 0), count)
    return sum(totals.values()) if totals else None


@lru_cache(maxsize=256)
def closed_meta(path, version):
    cwd = name = ""
    parent = None
    batch = False
    with path.open("rb") as f:
        for line in f:
            if cwd and b"customTitle" not in line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not cwd:
                cwd = event.get("cwd", "")
                parent = event.get("parentSessionId") or event.get("hostSessionId")
                batch = event.get("entrypoint") == "sdk-cli"
            name = event.get("customTitle") or name
    return cwd, name, batch, parent if isinstance(parent, str) else None


def _finished_notifications(event):
    msg = event.get("message") or {}
    text = event.get("content") or (msg.get("content") if isinstance(msg, dict) else "") or ""
    if isinstance(event.get("attachment"), dict):
        text = event["attachment"].get("prompt") or text
    if isinstance(text, list):
        text = "\n".join(
            x.get("text", "")
            for x in text
            if isinstance(x, dict) and isinstance(x.get("text"), str)
        )
    if isinstance(text, str):
        for block in re.findall(r"<task-notification>(.*?)</task-notification>", text, re.DOTALL):
            keys = re.findall(r"<task-id>\s*([\w-]+)\s*</task-id>", block)
            status = re.search(r"<status>\s*(\w+)\s*</status>", block)
            if status and status[1].lower() in FINISHED:
                yield from keys


@lru_cache(maxsize=512)
def claude_tasks(path, version):
    pending = set()
    ended = set()
    with path.open("rb") as stream:
        for raw in stream:
            if not any(
                k in raw
                for k in (
                    b'"toolUseResult"',
                    b"<task-notification>",
                    b'"task_status"',
                    b'"task_notification"',
                )
            ):
                continue
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            result = event.get("toolUseResult")
            if isinstance(result, dict):
                task = result.get("task") if isinstance(result.get("task"), dict) else result
                agent = task.get("agentId")
                ident = (
                    agent
                    or task.get("backgroundTaskId")
                    or task.get("taskId")
                    or task.get("task_id")
                )
                state = str(task.get("status", "")).lower()
                if isinstance(ident, str):
                    if (
                        state in FINISHED
                        or task.get("interrupted")
                        or str(task.get("message", "")).startswith("Successfully stopped task")
                    ):
                        pending.discard(ident)
                        ended.add(ident)
                    elif (
                        task.get("backgroundTaskId")
                        or task.get("isAsync")
                        or state in ("running", "async_launched", "pending", "in_progress")
                    ):
                        pending.add(ident)
                        ended.discard(ident)
            if event.get("type") not in (
                "user",
                "queue-operation",
                "attachment",
                "system",
                "task_notification",
                "task_status",
            ):
                continue
            for ident in _finished_notifications(event):
                ended.add(ident)
                pending.discard(ident)
            notification = event.get("attachment") or event
            if isinstance(notification, dict) and notification.get("type") in (
                "task_notification",
                "task_status",
            ):
                ident = notification.get("taskId") or notification.get("task_id")
                if isinstance(ident, str) and str(notification.get("status")).lower() in FINISHED:
                    ended.add(ident)
                    pending.discard(ident)
                elif (
                    isinstance(ident, str)
                    and str(notification.get("status")).lower()
                    in ("running", "pending", "in_progress")
                    and ident not in ended
                ):
                    pending.add(ident)
    return pending, ended


def claude_work(path, live):
    pending = set()
    ended = set()
    if path.is_file():
        st = path.stat()
        active, ended = claude_tasks(path, (st.st_ino, st.st_mtime_ns, st.st_size))
        pending.update(active)
    folder = path.with_suffix("") / "subagents"
    for meta in folder.glob("agent-*.meta.json"):
        ident = meta.name[6:-10]
        try:
            data = json.loads(meta.read_bytes())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        finished = data.get("finished") or str(data.get("status", "")).lower() in FINISHED
        transcript = folder / ("agent-" + ident + ".jsonl")
        if finished or ident in ended:
            pending.discard(ident)
        elif live or ident in pending:
            if transcript.exists() and "finished" not in data:
                st = transcript.stat()
                if claude_meta(transcript, (st.st_mtime_ns, st.st_size))[2]:
                    pending.discard(ident)
                    continue
            pending.add(ident)
    return len(pending)


def claude_jobs():
    counts = {}
    for path in (CL / "jobs").glob("*/state.json"):
        try:
            job = json.loads(path.read_bytes())
            if str(job.get("state")).lower() in FINISHED:
                continue
            flight = job.get("inFlight") or {}
            count = sum(int(flight.get(k) or 0) for k in ("tasks", "queued"))
            for sid in (job.get("sessionId"), job.get("resumeSessionId")):
                if sid:
                    counts[sid] = max(count, counts.get(sid, 0))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return counts


def _live_priority(row):
    return row.status == "Working", row.status == "Require input", row.stamp


def claude(now, cut):
    folder = CL / "sessions"
    jobs = claude_jobs()
    links = set()
    live_rows = {}

    files = {p.stem: p for p in (CL / "projects").glob("*/*.jsonl")}
    seen = set()
    for path in sorted(folder.glob("*.json"), key=lambda p: p.name):
        try:
            session = json.loads(path.read_bytes())
            pid = int(session["pid"])
            if pid <= 0:
                continue
            try:
                os.kill(pid, 0)
            except PermissionError:
                pass
            sid = session["sessionId"]
            parent = session.get("parentSessionId") or session.get("hostSessionId")
            if parent:
                links.add((parent, sid))
            stamp = path.stat().st_mtime
            raw = session.get("status", "unknown")
            status = {
                "idle": "Idle",
                "waiting": "Require input",
                "busy": "Working",
                "running": "Working",
                "working": "Working",
                "active": "Working",
                "thinking": "Working",
            }.get(raw, "Unknown")
            count = jobs.get(sid, 0)
            if (
                stamp < cut
                and not count
                and status not in ("Require input", "Working")
                and sid not in files
            ):
                continue
            prompt = branch = ""
            tokens = None
            batch = False
            if sid in files:
                try:
                    st = files[sid].stat()
                    _, _, batch, recorded = closed_meta(files[sid], st.st_mtime_ns)
                    parent = parent or recorded
                    tokens = claude_tokens(files[sid], (st.st_ino, st.st_mtime_ns, st.st_size))
                    prompt, branch, completed = claude_meta(
                        files[sid], (st.st_mtime_ns, st.st_size)
                    )
                    if status == "Idle" and completed:
                        status = "Review"
                    count = max(count, claude_work(files[sid], True))
                    if count:
                        stamp = max(stamp, st.st_mtime)
                except OSError:
                    pass
            seen.add(sid)
            cwd = session.get("cwd") or ""
            name = session.get("name")
            row = Row(
                "Claude",
                status,
                stamp,
                cwd,
                name or sid[:8],
                sid,
                f"PID {pid} · {raw} · {session.get('kind', 'session')}",
                session.get("kind") == "bg",
                *ticket(name, prompt, cwd, branch),
                tokens,
                float(session.get("promptedAt") or 0) / 1000,
                branches=(branch,) if isinstance(branch, str) and branch else (),
                transcript=str(files.get(sid, "")),
                batch=batch,
                parent=("Claude", parent) if parent else None,
            )
            row = with_work(row, count)
            prev = live_rows.get(sid)
            if not prev or _live_priority(row) > _live_priority(prev):
                live_rows[sid] = row
        except (OSError, ValueError, KeyError, TypeError):
            continue
    for row in rollup(list(live_rows.values()), links):
        if row.stamp >= cut or row.status in ("Require input", "Working"):
            yield row

    # A Claude session may outlive its process registry entry.
    for sid, path in files.items():
        if sid in seen:
            continue
        try:
            st = path.stat()
            if st.st_mtime < cut:
                continue
            prompt, branch, done = claude_meta(path, (st.st_mtime_ns, st.st_size))
            cwd, name, batch, parent = closed_meta(path, st.st_mtime_ns)
            if not cwd or not prompt:
                continue
            row = Row(
                "Claude",
                "Done" if done else "Idle",
                st.st_mtime,
                cwd,
                name or clean(prompt)[:100],
                sid,
                "Saved conversation",
                False,
                *ticket(name, prompt, cwd, branch),
                claude_tokens(path, (st.st_ino, st.st_mtime_ns, st.st_size)),
                branches=(branch,) if isinstance(branch, str) and branch else (),
                transcript=str(path),
                parent=("Claude", parent) if parent else None,
                batch=batch,
            )
            yield with_work(row, max(jobs.get(sid, 0), claude_work(path, False)))
        except (ValueError, TypeError, OSError, AttributeError):
            continue
