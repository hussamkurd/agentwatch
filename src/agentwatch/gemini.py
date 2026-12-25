"""Read Gemini snapshots and incremental chat updates."""

import json
from datetime import datetime
from functools import lru_cache

from .model import Row, clean, ticket, with_work
from .paths import GM


def gem_projects():
    try:
        projects = json.loads((GM / "projects.json").read_text())["projects"]
        return {key: folder for folder, key in projects.items()}
    except (ValueError, KeyError, OSError, TypeError, AttributeError):
        return {}


def _chat(path):
    data = {}
    messages = {}
    with path.open("rb") as stream:
        for raw in stream:
            try:
                item = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            if "id" in item and "type" in item:
                messages[item["id"]] = item
            else:
                meta = item.get("$set", item)
                data.update(meta)
                if "messages" in meta:
                    messages = {message["id"]: message for message in meta["messages"]}
    if not data.get("sessionId"):
        data = json.loads(path.read_text())
        messages = {message["id"]: message for message in data["messages"]}
    return data, messages


@lru_cache(maxsize=128)
def gem_record(path, version):
    data, messages = _chat(path)
    users = [message for message in messages.values() if message.get("type") == "user"]
    if not users:
        return None
    content = users[0].get("content", "")
    if isinstance(content, list):
        content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    counts = [(message.get("tokens") or {}).get("total") for message in messages.values()]
    counts = [v for v in counts if isinstance(v, int)]
    last = next(
        (
            message
            for message in reversed(messages.values())
            if message.get("type") in ("user", "gemini", "error")
        ),
        {},
    )
    status = {"error": "Stopped", "user": "Working", "gemini": "Review"}.get(
        last.get("type"), "Idle"
    )
    calls = {}
    for message in messages.values():
        for call in message.get("toolCalls") or []:
            calls[call.get("id") or (message.get("id"), call.get("name"))] = str(
                call.get("status", "")
            ).lower()
    active = {
        "executing",
        "scheduled",
        "validating",
        "running",
        "pending",
        "in_progress",
    }
    pending = sum(state in active for state in calls.values())
    if pending:
        status = "Working"
    elif "awaiting_approval" in calls.values():
        status = "Require input"
    try:
        prompted = datetime.fromisoformat(users[-1]["timestamp"].replace("Z", "+00:00")).timestamp()
    except (ValueError, KeyError, AttributeError):
        prompted = 0
    return (
        data["sessionId"],
        clean(data.get("summary") or content)[:100],
        content,
        status,
        sum(counts) if counts else None,
        prompted,
        pending,
    )


def gemini(now, cut):
    projects = gem_projects()
    seen = set()
    for path in (GM / "tmp").glob("*/chats/session-*.json*"):
        if path.suffix not in (".json", ".jsonl"):
            continue
        try:
            st = path.stat()
            if st.st_mtime < cut:
                continue
            record = gem_record(path, (st.st_mtime_ns, st.st_size))
            if not record:
                continue
            sid, title, prompt, status, tokens, stamp, pending = record
            if sid in seen:
                continue
            folder = path.parent.parent
            cwd = projects.get(folder.name) or (folder / ".project_root").read_text().strip()
            if status == "Working" and not pending and now - st.st_mtime > 180:
                status = "Quiet"
            seen.add(sid)
            yield with_work(
                Row(
                    "Gemini",
                    status,
                    st.st_mtime,
                    cwd,
                    title or sid[:8],
                    sid,
                    "Gemini transcript",
                    False,
                    *ticket(title, prompt, cwd, ""),
                    tokens,
                    stamp,
                    transcript=str(path),
                ),
                pending,
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
