"""Read-only, bounded transcript evidence for the interactive dashboard."""

import json
import os
import re
import stat
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from .claude import message_tokens
from .codex import output_text, poll_target, running_handles
from .model import clean


class Insight(NamedTuple):
    activity: str = ""
    preview: str = ""
    attention: str = ""
    tests: str = ""
    branches: tuple = ()


def _records(path, size, limit):
    # Read the whole snapshot, bounding each JSON record independently.
    with path.open("rb") as stream:
        if size > limit:
            stream.seek(size - limit)
            size = limit - len(stream.readline(limit))
        limit = 8 * 1024 * 1024
        while size:
            line = stream.readline(min(size, limit))
            if not line:
                break
            size -= len(line)
            if not line.endswith(b"\n") and size:
                while size and line and not line.endswith(b"\n"):
                    line = stream.readline(min(size, limit))
                    size -= len(line)
                continue
            try:
                event = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(event, dict) and not event.get("isSidechain"):
                yield event


def _read(row, reader, default, *args):
    if not row.transcript or row.mini:
        return default
    try:
        path = Path(row.transcript)
        info = path.stat()
        if stat.S_ISREG(info.st_mode):
            return reader(path, row.app, info.st_size, info.st_ino, info.st_mtime_ns, *args)
    except (OSError, ValueError):
        pass
    return default


def _text(content):
    if isinstance(content, list):
        content = "\n".join(
            part["text"]
            for part in content
            if isinstance(part, dict)
            and part.get("type") in ("text", "output_text")
            and isinstance(part.get("text"), str)
        )
    if not isinstance(content, str):
        return ""
    return "\n".join(clean(line) for line in content[:8192].splitlines()).strip()


_TEST = re.compile(
    r"^(?:pytest|python[3.0-9]* -m (?:pytest|unittest)|(?:npm|yarn|pnpm|cargo|go) test|"
    r"node --test|bundle exec rspec)(?:\s|$)"
)


def _tool(name, args):
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (ValueError, RecursionError):
            args = {}
    if isinstance(args, dict):
        args = args.get("cmd") or args.get("command")
    if isinstance(args, list):
        args = args[-1] if len(args) == 3 and args[1] in ("-c", "-lc") else " ".join(map(str, args))
    if isinstance(args, str) and _TEST.match(args.strip()) and not re.search(r"[;&|\n]", args):
        return "tests"
    return clean(name or "command")[:48]


def inspect_row(row):
    if row.preview:
        return Insight(preview=row.preview)
    return _read(row, _inspect, Insight())


@lru_cache(maxsize=512)
def _inspect(path, app, size, inode, modified):
    activity = preview = attention = tests = ""
    branches = {}
    calls = {}
    for event in _records(path, size, 256 * 1024):
        try:
            kind = event.get("type")
            branch = event.get("gitBranch")
            if app == "Codex" and kind == "session_meta":
                branch = ((event.get("payload") or {}).get("git") or {}).get("branch")
            if isinstance(branch, str) and branch:
                branches.pop(branch, None)
                branches[branch] = None
            if app == "Codex":
                payload = event.get("payload") or {}
                kind = payload.get("type")
                if kind in ("message", "agent_message") and payload.get("phase") not in (
                    None,
                    "final_answer",
                ):
                    continue
                if kind == "message" and payload.get("role") == "assistant":
                    preview = _text(payload.get("content")) or preview
                elif kind == "agent_message":
                    preview = _text(payload.get("message")) or preview
                elif kind in ("task_complete", "turn_complete"):
                    preview = _text(payload.get("last_agent_message")) or preview
                    activity = ""
                    if attention == "Approval needed":
                        attention = ""
                elif kind in ("task_started", "turn_started", "user_message"):
                    activity = attention = ""
                elif kind in ("exec_approval_request", "apply_patch_approval_request"):
                    attention = "Approval needed"
                elif kind in ("blocked", "task_blocked") or payload.get("status") == "blocked":
                    attention = "Task blocked"
                elif kind in ("error", "turn_failed"):
                    attention = "Turn failed"
                elif kind in ("function_call", "custom_tool_call", "exec_command_begin"):
                    target = poll_target(payload)
                    label = (calls.get(target) if target else None) or _tool(
                        payload.get("name"),
                        payload.get("arguments") or payload.get("command") or payload.get("input"),
                    )
                    if label == "tests":
                        tests = ""
                    calls[payload.get("call_id")] = label
                    activity = "Running " + label
                elif kind in (
                    "function_call_output",
                    "custom_tool_call_output",
                    "exec_command_end",
                ):
                    label = calls.get(payload.get("call_id")) or _tool(None, payload.get("command"))
                    out = output_text(payload) or ""
                    for match in re.finditer(r"^Switched to (?:a new )?branch '([^'\n]+)'$", out, re.M):
                        name = match[1]
                        branches.pop(name, None)
                        branches[name] = None
                    handles = list(running_handles(out))
                    if handles:
                        for handle in handles:
                            calls[handle] = label
                        activity = "Running " + label
                        continue
                    code = payload.get("exit_code")
                    if code is None:
                        match = re.search(r"^Process exited with code (\d+)\s*$", out[:300], re.M)
                        if match:
                            code = int(match[1])
                    if type(code) is int:
                        attention = "Command failed" if code else ""
                        if label == "tests":
                            tests = "Tests failed" if code else "Tests passed"
                    activity = "Finished " + label
            elif app == "Claude":
                content = (event.get("message") or {}).get("content")
                if kind == "assistant":
                    text = _text(content)
                    if text:
                        preview, activity = text, ""
                if kind == "user" and isinstance(content, str):
                    attention = activity = ""
                if not isinstance(content, list):
                    continue
                for part in content:
                    if kind == "assistant" and part.get("type") == "tool_use":
                        label = _tool(part.get("name"), part.get("input"))
                        if label == "tests":
                            tests = ""
                        calls[part.get("id")] = label
                        activity = "Running " + label
                    elif kind == "user" and part.get("type") == "tool_result":
                        label = calls.get(part.get("tool_use_id"), "tool")
                        if part.get("status") == "blocked":
                            attention = "Tool blocked"
                            continue
                        failed = part.get("is_error")
                        attention = "Tool failed" if failed else ""
                        if label == "tests" and isinstance(failed, bool):
                            tests = "Tests failed" if failed else "Tests passed"
                        activity = "Finished " + label
        except (AttributeError, TypeError, KeyError, ValueError, RecursionError):
            continue
    return Insight(activity, preview, attention, tests, tuple(reversed(branches))[:3])


def _today(event, day):
    stamp = event.get("timestamp")
    if not isinstance(stamp, str):
        return False
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().date() == day
    except (OverflowError, OSError, ValueError):
        return False


@lru_cache(maxsize=512)
def _daily(path, app, size, inode, modified, day):
    counts = {}
    high = None
    previous = 0
    for event in _records(path, size, 8 * 1024 * 1024):
        try:
            if app == "Codex":
                payload = event["payload"]
                if payload["type"] != "token_count":
                    continue
                info = payload["info"]
                total = info["total_token_usage"]["total_tokens"]
                if type(total) is not int or total < 0:
                    continue
                if not _today(event, day):
                    previous = max(previous, total)
                    continue
                if high is not None and total > high:
                    counts[total] = total - high
                elif high is None and total > previous:
                    last = (info.get("last_token_usage") or {}).get("total_tokens")
                    if type(last) is int and 0 <= last <= total:
                        counts[total] = last
                high = max(previous, total, high or 0)
                continue
            if not _today(event, day):
                continue
            if app == "Claude" and event.get("type") == "assistant":
                ident, total = message_tokens(event)
            else:
                continue
            if ident and type(total) is int and total >= 0:
                counts[ident] = max(counts.get(ident, 0), total)
        except (AttributeError, TypeError, KeyError):
            continue
    return sum(counts.values()) if counts else None


def usage_lines(rows):
    day = date.today()
    try:
        rates = json.loads(os.getenv("AGENTWATCH_USD_PER_MILLION", "{}"))
    except (ValueError, RecursionError):
        rates = {}
    totals = {}
    seen = set()
    for row in rows:
        if row.identity in seen or row.mini:
            continue
        seen.add(row.identity)
        tokens = _read(row, _daily, None, day)
        if tokens is not None:
            totals[row.app] = totals.get(row.app, 0) + tokens
    lines = [f"Today · {day} · local time", "Partial coverage · recorded usage only"]
    if not totals:
        return lines + ["Daily usage unavailable"]
    costs = []
    for app, tokens in sorted(totals.items()):
        rate = rates.get(app) if isinstance(rates, dict) else None
        price = "cost unknown"
        if type(rate) in (float, int) and 0 <= rate < 1e12 and tokens < 10**100:
            costs.append(tokens * rate / 1_000_000)
            price = f"~USD {costs[-1]:,.4f}"
        lines.append(f"{app} · {tokens:,} tokens · {price}")
    estimate = f"~USD {sum(costs):,.4f}" if len(costs) == len(totals) else "cost unknown"
    lines.append(f"Total · {sum(totals.values()):,} tokens · {estimate}")
    return lines


def session_edits(row):
    return session_evidence(row)[:3]


_PR_URL = re.compile(r"(?i)https://github\.com/([a-z0-9_.-]+/[a-z0-9_.-]+)/pull/([1-9][0-9]{0,9})(?:[\s)\]>]|$)")
_PR_LABEL = re.compile(r"(?i)^(?:[-•] )?(?:(?:I )?(?:created|opened|current|submitted|updated) (?:a |the )?)?\[?(?:PR|pull request)(?: #?[0-9]+)?(?: (?:created|opened|updated))?[: ·\-\](]*$")
_PR_END = re.compile(r"(?i)^(?:[-•] )?(?:(?:I |We )?(?:merged|closed)\b|(?:PR|pull request) #\d+ (?:is |was |has been )?(?:merged|closed)\b)")
_PR_ID = re.compile(r"(?i)\b(?:PR|pull request) #([1-9][0-9]{0,9})\b")


def _record_pr(event, app, creates, pulls):
    branch = event.get("gitBranch", "")
    if not isinstance(branch, str):
        return
    kind = event.get("type")
    if app == "Codex":
        if kind != "response_item":
            return
        parts = [event.get("payload")]
    else:
        parts = event.get("message", {}).get("content", [])
        if isinstance(parts, str):
            parts = [dict(type="text", text=parts)]
    for part in parts:
        if not isinstance(part, dict):
            continue
        tag = part.get("type")
        receipt = False
        if (tag == "tool_use" and kind == "assistant") or (tag == "function_call" and app == "Codex"):
            cmd = part.get("input", part.get("arguments"))
            if isinstance(cmd, str):
                try:
                    cmd = json.loads(cmd)
                except (ValueError, RecursionError):
                    continue
            call = part.get("call_id", part.get("id"))
            if isinstance(cmd, dict) and isinstance(call, str) and call:
                command = cmd.get("command", cmd.get("cmd"))
                if isinstance(command, str) and re.match(r"^gh\s+pr\s+create\b", command.strip()):
                    head = re.search(r"\s(?:--head|-H)[=\s]+([^\s]+)", command)
                    creates[call] = head[1].strip("\"'") if head else branch
            continue
        if tag in ("tool_result", "function_call_output"):
            call = part.get("call_id", part.get("tool_use_id"))
            if not isinstance(call, str) or call not in creates:
                continue
            branch = creates.pop(call) or branch
            content = _text(part.get("output", part.get("content")))
            if part.get("is_error") or re.search(r"exited with code [1-9]", content):
                continue
            receipt = True
        elif kind == "assistant" and tag == "text":
            content = _text(part.get("text"))
        elif app == "Codex" and tag == "message" and part.get("role") == "assistant":
            content = _text(part.get("content"))
        else:
            continue
        for line in content.splitlines():
            line = line.strip().replace("*", "")
            links = list(_PR_URL.finditer(line))
            if _PR_END.search(line):
                if links:
                    gone = {(link[1].lower(), link[2]) for link in links}
                    pulls.difference_update({p for p in pulls if p[:2] in gone})
                elif number := _PR_ID.search(line):
                    pulls.difference_update({p for p in pulls if p[1] == number[1]})
            elif links:
                prefix = line[:links[0].start()]
                if (receipt and not prefix) or _PR_LABEL.fullmatch(prefix):
                    pulls.update((link[1].lower(), link[2], branch) for link in links)


def session_pr(row, repo, branch):
    numbers, conflicts = set(), set()
    for project, number, ref in _session_evidence(row)[5]:
        if project == repo.lower():
            (conflicts if ref and ref != branch else numbers).add(number)
    numbers.difference_update(conflicts)
    return next(iter(numbers)) if len(numbers) == 1 else None


def session_evidence(row):
    return _session_evidence(row)[:5]


def _session_evidence(row):
    empty = (set(), None, False, None, None, set())
    if row.app not in ("Claude", "Codex"):
        return empty
    return _read(row, _edits, empty, Path(row.cwd))


@lru_cache(maxsize=8)
def _edits(path, app, size, inode, modified, cwd):
    paths, calls = set(), {}
    model, busy = None, False
    base = since = None
    creates, pulls = {}, set()
    for e in _records(path, size, size):
        before = len(paths)
        try:
            _record_pr(e, app, creates, pulls)
            kind = e.get("type")
            if (app, kind) in (("Claude", "assistant"), ("Codex", "turn_context")):
                record = e.get("message" if app == "Claude" else "payload", {})
                name = record.get("model")
                if isinstance(name, str) and name and name != "<synthetic>":
                    model = name
                if app == "Claude" and record.get("stop_reason") in (
                        "end_turn", "tool_use", "stop_sequence", "max_tokens"):
                    busy = record["stop_reason"] == "tool_use"
            if app == "Codex":
                if kind == "session_meta" and not base:
                    base = e["payload"]["git"]["commit_hash"]
                if kind != "event_msg":
                    continue
                p = e.get("payload", {})
                if p.get("type") in ("task_started", "turn_started"):
                    busy = True
                if p.get("type") in ("task_complete", "turn_complete", "task_aborted", "turn_aborted", "turn_failed"):
                    busy = False
                if p.get("type") == "patch_apply_end" and p.get("success") is True:
                    for name, change in p["changes"].items():
                        paths.add(cwd / name)
                        if change.get("move_path"):
                            paths.add(cwd / change["move_path"])
                continue
            if kind == "system" and e.get("subtype") == "turn_duration":
                busy = False
            for part in e["message"]["content"]:
                if (e["type"] == "assistant" and part["type"] == "tool_use"
                        and part["name"] in ("Edit", "Write", "MultiEdit")):
                    calls[part["id"]] = cwd / part["input"]["file_path"]
                if e["type"] == "user" and part["type"] == "tool_result":
                    name = calls.pop(part["tool_use_id"], None)
                    result = e.get("toolUseResult")
                    confirmed = (isinstance(result, dict) and isinstance(result.get("filePath"), str)
                                 and cwd / result["filePath"] == name
                                 and (isinstance(result.get("structuredPatch"), list)
                                      or result.get("type") == "create"))
                    if (name and (part.get("is_error") is False or ("is_error" not in part and confirmed))
                            and part.get("status") in (None, "success")):
                        paths.add(name)
        except (KeyError, TypeError, AttributeError):
            continue
        finally:
            if not before and paths:
                try:
                    stamp = datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00"))
                    if stamp.tzinfo:
                        since = int(stamp.timestamp())
                except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
                    pass
    if not model or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", model):
        model = None
    return paths, model, busy, base, since, pulls
