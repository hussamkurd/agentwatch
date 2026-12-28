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


def _records(path, app, size, limit):
    with path.open("rb") as stream:
        stream.seek(max(0, size - limit))
        raw = stream.read(limit)
    if size > limit:
        raw = raw.partition(b"\n")[2]
    if app == "Gemini" and path.suffix == ".json":
        try:
            snapshot = json.loads(raw)
        except (ValueError, RecursionError):
            return
        if isinstance(snapshot, dict) and isinstance(snapshot.get("messages"), list):
            yield from (m for m in snapshot["messages"] if isinstance(m, dict))
        return
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(event, dict) or event.get("isSidechain"):
            continue
        if app == "Gemini":
            initial = event.get("$set", event)
            if isinstance(initial, dict) and isinstance(initial.get("messages"), list):
                yield from (m for m in initial["messages"] if isinstance(m, dict))
                continue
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
    return _read(row, _inspect, Insight())


@lru_cache(maxsize=512)
def _inspect(path, app, size, inode, modified):
    activity = preview = attention = tests = ""
    branches = {}
    calls = {}
    for event in _records(path, app, size, 256 * 1024):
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
            elif app == "Gemini":
                if kind == "user":
                    activity = attention = ""
                elif kind == "error":
                    attention = "Turn failed"
                elif kind == "gemini":
                    text = _text(event.get("content"))
                    if text:
                        preview, activity = text, ""
                    for call in event.get("toolCalls") or ():
                        label = _tool(call.get("name"), call.get("args"))
                        if label == "tests":
                            tests = ""
                        status = call.get("status")
                        if status in ("error", "failed", "success"):
                            attention = "" if status == "success" else "Tool failed"
                            activity = "Finished " + label
                            if label == "tests":
                                tests = "Tests failed" if attention else "Tests passed"
                        elif status == "blocked":
                            attention = "Tool blocked"
                        elif status == "awaiting_approval":
                            attention = "Approval needed"
                        elif status in ("running", "executing", "in_progress", "pending"):
                            activity = "Running " + label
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
    for event in _records(path, app, size, 8 * 1024 * 1024):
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
            elif app == "Gemini" and event.get("type") == "gemini":
                ident = event["id"]
                total = event["tokens"]["total"]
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
