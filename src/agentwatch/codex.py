"""Read Codex thread metadata and reconcile it with rollout events."""

import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from .model import FINISHED, Row, rollup, ticket, with_work
from .paths import CX

_tail_cache = {}


def tail(path, stat):
    key = (stat.st_mtime_ns, stat.st_size)
    if path in _tail_cache and _tail_cache[path][0] == key:
        return _tail_cache[path][1]
    result = ("Unknown", "No recent turn event")
    with path.open("rb") as f:
        f.seek(max(0, stat.st_size - 262144))
        for line in reversed(f.readlines()):
            try:
                event = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if not isinstance(event, dict):
                continue
            payload = event.get("payload")
            if not isinstance(payload, dict):
                continue
            kind = payload.get("type")
            if event.get("type") == "event_msg":
                if kind == "thread_settings_applied":
                    result = ("Quiet", "Settings updated")
                    continue
                if kind in ("task_complete", "turn_complete"):
                    result = ("Done", "Turn completed")
                elif kind in (
                    "request_user_input",
                    "exec_approval_request",
                    "apply_patch_approval_request",
                ):
                    result = ("Require input", kind)
                elif kind in ("turn_aborted", "task_aborted", "turn_failed", "error"):
                    result = ("Stopped", kind)
                elif kind in (
                    "task_started",
                    "turn_started",
                    "user_message",
                    "agent_message",
                ):
                    result = ("Working", kind)
                else:
                    continue
                break
            if event.get("type") == "response_item":
                if kind == "message" and payload.get("phase") == "final_answer":
                    result = ("Done", "Final answer recorded")
                elif (
                    kind in ("function_call", "custom_tool_call")
                    and str(payload.get("name", "")).split(".")[-1] == "request_user_input"
                ):
                    result = ("Require input", "Question pending")
                elif kind in (
                    "function_call",
                    "custom_tool_call",
                    "function_call_output",
                    "custom_tool_call_output",
                    "reasoning",
                    "message",
                ):
                    result = ("Working", payload.get("name") or kind)
                else:
                    continue
                break
    if len(_tail_cache) > 1000:
        _tail_cache.clear()
    _tail_cache[path] = (key, result)
    return result


prompt_cache = {}


def desktop_prompt(path, st):
    previous = prompt_cache.get(path)
    tag = (st.st_ino, st.st_size, st.st_mtime_ns)
    if previous and previous[0] == tag:
        return previous[1]
    offset = latest = 0
    if previous and previous[0][0] == st.st_ino and previous[0][1] < st.st_size:
        offset, latest = previous[2], previous[1]
    with path.open("rb") as stream:
        stream.seek(offset)
        for raw in stream:
            if not raw.endswith(b"\n"):
                break
            offset += len(raw)
            if b'"user"' not in raw and b'"user_message"' not in raw:
                continue
            try:
                event = json.loads(raw)
                payload = event["payload"]
                if payload.get("type") != "user_message" and payload.get("role") != "user":
                    continue
                text = payload.get("message") or (payload.get("content") or [{}])[0].get("text", "")
                if not text or text.startswith(
                    (
                        "<environment_context>",
                        "<permissions instructions>",
                        "# AGENTS.md",
                        "<turn_aborted>",
                    )
                ):
                    continue
                latest = max(
                    latest,
                    datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00")).timestamp(),
                )
            except (AttributeError, ValueError, TypeError, KeyError, OverflowError):
                continue
    prompt_cache[path] = (tag, latest, offset)
    return latest


def poll_target(payload):
    name = str(payload.get("name", "")).split(".")[-1]
    if name not in ("wait", "write_stdin"):
        return None
    arg = payload.get("arguments", payload.get("input", {}))
    if isinstance(arg, str):
        arg = json.loads(arg)
    if "cell_id" in arg:
        return "cell", str(arg["cell_id"])
    if "session_id" in arg:
        return "session", str(arg["session_id"])
    return None


def output_text(payload):
    out = payload.get("output")
    if isinstance(out, list):
        return "\n".join(
            x["text"] for x in out if isinstance(x, dict) and isinstance(x.get("text"), str)
        )
    return out if isinstance(out, str) else None


def running_handles(out):
    for match in re.finditer(
        r"^(?:Script running with cell ID|Process running with session ID) (\d+)\s*$",
        out[:400],
        re.MULTILINE,
    ):
        yield ("cell" if match[0].startswith("Script") else "session", match[1])


@lru_cache(maxsize=256)
def codex_checks(path, version):
    pending = set()
    polls = {}
    with path.open("rb") as stream:
        for raw in stream:
            if not (
                b"call_output" in raw
                or b"write_stdin" in raw
                or b"cell_id" in raw
                or b"exec_command_" in raw
            ):
                continue
            try:
                event = json.loads(raw)
                payload = event["payload"]
                if not isinstance(payload, dict):
                    continue
                kind = payload.get("type")
                ident = payload.get("call_id")
                if event.get("type") == "event_msg" and ident:
                    if kind == "exec_command_begin":
                        pending.add(("exec", ident))
                    if kind == "exec_command_end":
                        pending.discard(("exec", ident))
                if event.get("type") != "response_item":
                    continue
                if kind in ("function_call", "custom_tool_call") and ident:
                    target = poll_target(payload)
                    if target:
                        polls[ident] = target
                if kind not in ("custom_tool_call_output", "function_call_output"):
                    continue
                out = output_text(payload)
                if out is None:
                    continue
                if ident in polls:
                    pending.discard(polls.pop(ident))
                pending.update(running_handles(out))
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
    return len(pending)


def _threads(cut):
    links = set()
    parents = {}
    db = CX / "state_5.sqlite"
    if not db.is_file():
        raise FileNotFoundError(db)
    with closing(
        sqlite3.connect(db.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.3)
    ) as conn:
        cols = {r[1] for r in conn.execute("pragma table_info(threads)")}
        name = "coalesce(nullif(name,''),title)" if "name" in cols else "title"
        extra = ",".join(
            col if col in cols else "''" for col in ("first_user_message", "git_branch")
        )
        usage = "tokens_used" if "tokens_used" in cols else "NULL"
        unread = "0"
        if "first_unread_turn" in {
            r[1] for r in conn.execute("pragma table_info(thread_read_receipts)")
        }:
            unread = "exists(select 1 from thread_read_receipts where thread_id=threads.id and first_unread_turn is not null)"
        if conn.execute("pragma table_info(thread_spawn_edges)").fetchone():
            for parent, child, status in conn.execute(
                "select parent_thread_id,child_thread_id,status from thread_spawn_edges"
            ):
                parents[child] = ("Codex", parent)
                if str(status).lower() not in FINISHED | {"closed", "deleted"}:
                    links.add((parent, child))
        if "attached_thread_parent_id" in cols:
            links.update(
                conn.execute(
                    "select attached_thread_parent_id,id from threads where attached_thread_parent_id is not null and archived=0"
                )
            )
        query = f"""select id,cwd,{name},updated_at,rollout_path,source,{extra},{unread},{usage}
                  from threads where archived=0 and """
        data = conn.execute(query + "updated_at>=? order by updated_at desc", (cut,)).fetchall()
        recent = {thread[0] for thread in data}
        for thread in data:
            sid, source = thread[0], thread[5]
            if "thread_spawn" in (source or "") and sid not in parents:
                try:
                    spawn = json.loads(source)["subagent"]["thread_spawn"]
                    links.add((spawn["parent_thread_id"], sid))
                except (ValueError, KeyError, TypeError):
                    pass
        # Include older relatives until rollup has resolved the whole tree.
        related = set(recent)
        while True:
            more = {parent for parent, child in links if child in related} | {
                child for parent, child in links if parent in related
            }
            if more <= related:
                break
            related.update(more)
        missing = list(related - recent)
        for i in range(0, len(missing), 400):
            ids = missing[i : i + 400]
            data.extend(conn.execute(query + "id in (" + ",".join("?" * len(ids)) + ")", ids))
    # Finished spawns still belong to their parent but no longer affect activity.
    for parent, child in links:
        parents.setdefault(child, ("Codex", parent))
    return data, links, parents


@lru_cache(maxsize=1024)
def _recorded_parent(path, sid, inode, modified):
    with path.open("rb") as stream:
        try:
            event = json.loads(stream.readline(524288))
            meta = event["payload"]
            parent = meta["parent_thread_id"]
            if (event["type"] == "session_meta" and meta["id"] == sid
                    and isinstance(parent, str) and parent and parent != sid):
                return ("Codex", parent)
        except (KeyError, ValueError, TypeError, RecursionError):
            pass


def codex(now, cut):
    data, links, parents = _threads(cut)
    rows = []
    child_ids = {child for _, child in links}
    for sid, cwd, title, stamp, file, source, prompt, branch, unread, tokens in data:
        path = Path(file)
        prompted = checks = 0
        try:
            st = path.stat()
            stamp = st.st_mtime
            if sid not in parents and "subagent" in (source or ""):
                parents[sid] = _recorded_parent(path, sid, st.st_ino, st.st_mtime_ns)
            status, detail = tail(path, st)
            checks = codex_checks(path, (st.st_ino, st.st_mtime_ns, st.st_size))
            if source in ("vscode", "cli") and stamp >= cut:
                prompted = desktop_prompt(path, st)
            if status == "Working" and now - stamp > 180 and sid not in child_ids:
                status = "Quiet"
        except OSError:
            status, detail = "Unknown", "Transcript unavailable"
        if status == "Done" and unread:
            status = "Review"
        rows.append(
            with_work(
                Row(
                    "Codex",
                    status,
                    stamp,
                    cwd,
                    ("↳ " if "subagent" in source else "") + (title or sid[:8]),
                    sid,
                    detail,
                    False,
                    *ticket(title, prompt, cwd, branch),
                    tokens,
                    prompted,
                    branches=(branch,) if isinstance(branch, str) and branch else (),
                    transcript=str(path),
                    parent=parents.get(sid),
                    batch=source == "exec",
                ),
                checks,
            )
        )
    for row in rollup(rows, links):
        if row.stamp >= cut or row.work:
            yield row
