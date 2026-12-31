import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from agentwatch.insights import inspect_row, usage_lines
from agentwatch.model import Row


class InsightsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = datetime.now().astimezone()

    def row(self, app):
        return Row(
            app, "Working", 0, str(self.root), "Title", "id", "", transcript=str(self.root / app)
        )

    def append(self, row, event, days=0):
        with open(row.transcript, "a") as stream:
            print(
                json.dumps(dict(event, timestamp=(self.now - timedelta(days=days)).isoformat())),
                file=stream,
            )

    def test_session_pr(self):
        from agentwatch.insights import session_pr
        row = self.row("Claude")
        url = "https://github.com/demo/app/pull/"
        def say(text, branch="topic"):
            self.append(row, dict(type="assistant", gitBranch=branch, message=dict(content=text)))

        self.append(row, dict(type="user", message=dict(content="PR: " + url + "1")))
        say("See unrelated PR: " + url + "2")
        say("PR: " + url + "3", "other")
        say("PR: " + url + "4/commits")
        self.assertIsNone(session_pr(row, "demo/app", "topic"))
        say("Created PR: " + url + "5")
        self.assertEqual(session_pr(row, "Demo/App", "topic"), "5")
        self.assertIsNone(session_pr(row, "demo/another", "topic"))
        say("Current PR: " + url + "6")
        self.assertIsNone(session_pr(row, "demo/app", "topic"))
        say("PR #5 is not merged")
        self.assertIsNone(session_pr(row, "demo/app", "topic"))
        say("Merged PR #5")
        self.assertEqual(session_pr(row, "demo/app", "topic"), "6")
        say("Closed PR: " + url + "6")
        self.assertIsNone(session_pr(row, "demo/app", "topic"))

    def test_session_pr_creation_receipt(self):
        from agentwatch.insights import session_pr
        row = self.row("Codex")
        def record(kind, call_id, **kwargs):
            self.append(row, dict(type="response_item", payload=dict(type=kind, call_id=call_id, **kwargs)))
        url = "https://github.com/demo/app/pull/8"
        record("function_call", "a", name="exec_command", arguments=json.dumps(dict(cmd="gh pr create --fill")))
        record("function_call_output", "b", output=url)
        self.assertIsNone(session_pr(row, "demo/app", "topic"))
        record("function_call_output", "a", output="Process exited with code 0\nOutput:\n" + url)
        self.assertEqual(session_pr(row, "demo/app", "topic"), "8")
        record("function_call", "c", name="exec_command",
               arguments=json.dumps(dict(cmd="gh pr create --head another --fill")))
        record("function_call_output", "c", output=url.replace("/8", "/9"))
        record("message", "d", role="assistant", content=[dict(text="Created PR: " + url.replace("/8", "/9"))])
        self.assertEqual(session_pr(row, "demo/app", "topic"), "8")

    def test_consultation_link_requires_unique_dispatch(self):
        from agentwatch.sessions import _consultations
        from agentwatch.projection import project

        owner = self.row("Codex")
        cwd = str(self.root / "empty-workdir")
        first = owner._replace(sid="1", cwd=cwd, status="Review", batch=True)
        second = first._replace(app="Claude")
        third = first._replace(app="Antigravity", batch=False)
        peer = first._replace(sid="peer", batch=False)
        helpers = [first, second, third]
        self.assertFalse(_consultations([first])[0].helper)
        split = [r._replace(cwd=f"/tmp/round-local-{name}/empty-workdir")
                 for r, name in zip(helpers, ("codex", "claude", "gemini"))]
        self.assertEqual(project(_consultations(split), set(), {}).unlinked, 2)
        report = f"consult: 3 of 3 agents answered. Files: {self.root}"
        self.append(owner, dict(type="user", message={"content": report}))
        rows = _consultations([owner, peer, *helpers])
        view = project(rows, set(), {})
        self.assertEqual(view.unlinked, 2)
        self.assertEqual(set(view.view), {owner, peer, third})
        self.assertEqual(project(rows, set(), {}, selected_filter="Need Attention").view, [peer, third])
        self.assertEqual(len(project(rows, set(), {}, query="empty-workdir").view), 4)
        record = dict(type="response_item", payload=dict(type="custom_tool_call_output",
                      output=[dict(text=json.dumps(dict(exit_code=0, output=report)))]))
        self.append(owner, record)
        rows = _consultations([owner, peer, *helpers])
        self.assertEqual(project(rows, set(), {}).counts, {owner.identity: 3})
        self.assertEqual(project(rows, {owner.identity}, {}).view, [peer])
        other = self.row("Claude")
        self.append(other, record)
        self.assertEqual(project(_consultations([owner, other, *helpers]), set(), {}).unlinked, 3)
        blocked = first._replace(status="Require input")
        rows = _consultations([owner, blocked, second, third])
        self.assertEqual(project(rows, set(), {}, selected_filter="Need Attention").view, [rows[1]])

    def test_recent_branches_exclude_suggestions(self):
        row = self.row("Codex")
        self.append(row, dict(type="session_meta", payload={"git": {"branch": "main"}}))
        self.append(row, dict(payload=dict(type="function_call_output",
                                           output="Switched to a new branch 'feature/cart'")))
        self.append(row, dict(payload=dict(type="agent_message", message="Try feature/next")))
        self.assertEqual(inspect_row(row).branches, ("feature/cart", "main"))

    def test_codex_tool_and_answer_refresh(self):
        row = self.row("Codex")
        self.assertFalse(inspect_row(row).preview)
        Path(row.transcript).write_text('broken\n{"payload":null}\n')
        self.append(
            row,
            dict(
                type="event_msg",
                payload=dict(
                    type="exec_command_begin", command=["sh", "-lc", "pytest -q"], call_id="a"
                ),
            ),
        )
        self.assertEqual(inspect_row(row).activity, "Running tests")
        self.append(
            row,
            dict(type="event_msg", payload=dict(type="exec_command_end", call_id="a", exit_code=1)),
        )
        self.append(
            row,
            dict(
                type="response_item",
                payload=dict(
                    type="message",
                    role="assistant",
                    content=[dict(type="output_text", text="Last reply")],
                ),
            ),
        )
        self.append(
            row, dict(type="response_item", payload=dict(type="reasoning", content="private"))
        )
        self.append(
            row,
            dict(
                type="event_msg",
                payload=dict(type="agent_message", phase="commentary", message="planning"),
            ),
        )
        info = inspect_row(row)
        self.assertEqual(info.preview, "Last reply")
        self.assertEqual(info.tests, "Tests failed")
        self.assertEqual(info.attention, "Command failed")
        self.append(row, dict(type="event_msg", payload=dict(type="task_blocked")))
        self.assertEqual(inspect_row(row).attention, "Task blocked")
        self.append(row, dict(type="event_msg", payload=dict(type="task_started")))
        self.assertFalse(inspect_row(row).attention)

    def test_codex_test_rerun_waits_for_poll_result(self):
        row = self.row("Codex")

        def emit(kind, call_id, **kwargs):
            payload = dict(type=kind, call_id=call_id, **kwargs)
            self.append(row, dict(type="response_item", payload=payload))

        emit("function_call", "a", name="exec_command", arguments={"cmd": "pytest"})
        emit("function_call_output", "a", output="Process exited with code 0")
        self.assertEqual(inspect_row(row).tests, "Tests passed")
        emit("function_call", "b", name="exec_command", arguments={"cmd": "pytest"})
        emit("function_call_output", "b", output="Process running with session ID 45")
        self.assertEqual(inspect_row(row).activity, "Running tests")
        self.assertFalse(inspect_row(row).tests)
        emit("function_call", "c", name="write_stdin", arguments='{"session_id":45}')
        emit("function_call_output", "c", output=[{"text": "Script running with cell ID 9"}])
        self.assertEqual(inspect_row(row).activity, "Running tests")
        emit("function_call", "d", name="wait", arguments={"cell_id": 9})
        emit("function_call_output", "d", output="Process exited with code 1")
        self.assertEqual(inspect_row(row).tests, "Tests failed")

    def test_claude_text_only_and_tool_result(self):
        row = self.row("Claude")
        self.append(
            row,
            dict(
                type="assistant",
                message=dict(
                    content=[
                        dict(type="thinking", text="private"),
                        dict(type="text", text="Hello\x1b!"),
                        dict(type="tool_use", id="x", name="Bash", input=dict(command="npm test")),
                    ]
                ),
            ),
        )
        self.append(
            row,
            dict(
                type="user",
                message=dict(
                    content=[
                        dict(type="tool_result", tool_use_id="x", is_error=False, content="private")
                    ]
                ),
            ),
        )
        self.append(row, dict(type="assistant", isSidechain=True, message=dict(content="private")))
        self.assertEqual(inspect_row(row).preview, "Hello !")
        self.assertEqual(inspect_row(row).tests, "Tests passed")
        rerun = dict(type="tool_use", id="y", name="Bash", input=dict(command="npm test"))
        self.append(row, dict(type="assistant", message=dict(content=[rerun])))
        self.assertFalse(inspect_row(row).tests)

    def test_local_day_excludes_overnight_deltas_and_duplicate_streams(self):
        codex, claude = self.row("Codex"), self.row("Claude")
        for days, total in [(1, 100), (0, 120), (0, 120), (0, 110), (0, 140)]:
            self.append(
                codex,
                dict(
                    type="event_msg",
                    payload=dict(
                        type="token_count", info=dict(total_token_usage=dict(total_tokens=total))
                    ),
                ),
                days,
            )
        for days, ident, tokens in [(1, "old", 500), (0, "new", 40), (0, "new", 80)]:
            self.append(
                claude,
                dict(type="assistant", message=dict(id=ident, usage=dict(output_tokens=tokens))),
                days,
            )
        with patch.dict(os.environ, AGENTWATCH_USD_PER_MILLION='{"Claude":5}'):
            lines = usage_lines([codex, claude, claude])
            self.assertIn("Claude · 80 tokens · ~USD 0.0004", lines)
            self.assertIn("Codex · 20 tokens · cost unknown", lines)
            self.assertIn("Total · 100 tokens · cost unknown", lines)
            self.assertIn("Partial", lines[1])
        self.assertIn(
            "Daily usage unavailable", usage_lines([self.row("OpenCode")._replace(tokens=900)])
        )
