import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentwatch import mini, state
from agentwatch.dashboard import Dashboard
from agentwatch.model import Row
from agentwatch.projection import project
from agentwatch.view import reply_lines, task


class FooterTest(unittest.TestCase):
    def test_reply_wraps_and_keeps_table_values(self):
        text = "Last reply · **Done**\n| Site | Up |\n|---|---|\n| East | 34 |"
        self.assertEqual(reply_lines(text, 20), ["Last reply · Done", "Site · Up East · 34"])
        self.assertEqual(reply_lines("短" * 30, 12), ["短" * 6, "短" * 6, "短" * 5 + "…"])


    def test_closing_question_would_be_cut_in_half(self):
        text = "First sentence. Second sentence. More results.\nShould I save it?"
        self.assertEqual(reply_lines(text, 20)[-1], "… Should I save it?")


class ProjectionTest(unittest.TestCase):
    def setUp(self):
        self.parent = Row("Codex", "Review", 42, "/tmp/catalog", "Stock", "1", "", key="AW-9")
        self.job = Row(
            "Claude",
            "Working",
            9,
            "/tmp/catalog",
            "Compile",
            "2",
            "",
            mini=True,
            parent=self.parent.identity,
        )
        self.other = Row("Claude", "Working", 65, "/tmp/payments", "Review", "1", "")

    def test_subagents_keep_decisions_orphans_and_search_visible(self):
        child = self.parent._replace(sid="child", parent=self.parent.identity)
        rows = [self.parent, child]
        self.assertEqual(project(rows, set(), {}).counts, {self.parent.identity: 1})
        hidden = {self.parent.identity}
        self.assertFalse(project(rows, hidden, {}).view)
        self.assertFalse(project([child], hidden, {}).view)
        self.assertEqual(project([child], set(), {}).view, [child])
        self.assertEqual(project(rows, hidden, {}, show_hidden=True).counts[self.parent.identity], 1)
        self.assertEqual(project(rows, hidden, {}, query="Stock").view, [child])
        decision = child._replace(status="Require input")
        self.assertEqual(project([self.parent, decision], hidden, {}).view, [decision])
        self.assertEqual(len(project(rows, set(), {}, query="Stock").view), 2)
        self.assertEqual(project(rows, set(), {}, selected_filter="Need Attention").view, [self.parent])
        queue = dict(selected_filter="Need Attention", query="Stock")
        self.assertEqual(project(rows, set(), {}, **queue).view, [self.parent])
        self.assertEqual(project([self.parent, decision], set(), {}, **queue).view, [decision, self.parent])
        rows[0] = self.parent._replace(parent=child.identity)
        self.assertEqual(len(project(rows, set(), {}).view), 2)
        rows = [self.parent, child._replace(status="Require input")]
        self.assertEqual(project(rows, set(), {}).view, rows[::-1])

    def test_antigravity_parent_with_short_fractional_timestamp(self):
        from agentwatch import antigravity

        with tempfile.TemporaryDirectory() as tmp, patch.object(antigravity, "GM", Path(tmp)):
            path = Path(tmp) / "antigravity-cli/conversation_summaries.db"
            path.parent.mkdir()
            with closing(sqlite3.connect(path)) as db:
                db.execute("""create table conversation_summaries
                    (conversation_id,title,last_modified_time,workspace_uris,status,killed,parent_conversation_id)""")
                db.execute("insert into conversation_summaries values(?,?,?,?,?,?,?)",
                           ("12345678-1234-1234-1234-123456789012", "Helper", "2026-01-01 12:00:00.12345+00:00",
                            '["file:///tmp/test"]', "CASCADE_RUN_STATUS_IDLE", 0, "parent"))
                db.commit()
            child, = antigravity.antigravity(0, 0)
            self.assertEqual(child.parent, ("Antigravity", "parent"))

    def test_archive_through_hidden_job_and_undo(self):
        grand = self.job._replace(sid="grand", parent=self.job.identity)
        parent = self.parent._replace(parent=grand.identity)
        with patch("agentwatch.dashboard.Panes") as panes:
            panes.return_value.recover_viewer.return_value = (False, None)
            dashboard = Dashboard(24)
        dashboard.sessions.rows = [parent, self.job, grand, self.other]
        dashboard.sessions.hidden = {self.job.identity}
        dashboard.view = [parent]
        with tempfile.TemporaryDirectory() as root, patch.object(state, "STATE", Path(root) / "db"):
            state.change_hidden([self.job.identity], True)
            with patch("agentwatch.dashboard.confirm_action", return_value=True):
                dashboard.visibility(None, ord("x"))
            self.assertEqual(state.hidden_sessions(), {parent.identity, self.job.identity, grand.identity})
            dashboard.visibility(None, ord("u"))
            self.assertEqual(state.hidden_sessions(), {self.job.identity})
            self.assertEqual(dashboard.selected, parent.identity)

    def test_cross_provider_job_uses_its_own_section(self):
        rows = [self.parent, self.job]
        for mode, heading in (("Agent", "Claude"), ("Ticket", "No ticket")):
            result = project(rows, set(), {}, mode=mode)
            sections = {name: [r.sid for _, r in items] for _, name, items in result.sections}
            self.assertEqual(sections.get(heading), [self.job.sid], sections)
            self.assertFalse(result.children)
            self.assertTrue(all(r.status == "Working" for r in result.view))
        self.assertIn(self.job.identity, project(rows, set(), {}, mode="Project").children)

    def test_attention_before_pins_and_recency(self):
        question = self.parent._replace(status="Require input")
        failed = self.other._replace(sid="3")
        blocked = self.other._replace(sid="4", status="Quiet")
        unknown = self.other._replace(sid="5", status="Unknown")
        quiet = self.other._replace(sid="6", status="Quiet")
        recent = self.other._replace(sid="7")
        result = project(
            [self.other, blocked, failed, unknown, quiet, question, recent],
            set(),
            {failed.identity: 70, recent.identity: 100},
            prefs=state.Preferences(pins={question.identity, self.other.identity}),
            insights={
                failed.identity: SimpleNamespace(attention="Command failed"),
                blocked.identity: SimpleNamespace(attention="Blocked"),
            },
        )
        self.assertEqual(
            result.view, [question, failed, blocked, self.other, recent, quiet, unknown]
        )
        self.assertEqual(result.sections[0][1], "NEEDS DECISION")
        self.assertEqual(
            set(result.reasons.values()), {"Input needed", "Command failed", "Blocked"}
        )

    def test_attention_queue(self):
        child = self.job._replace(status="Require input")
        reply = self.other._replace(status="Review")
        rows = [self.parent, child, reply, self.other._replace(sid="9")]
        queue = project(rows, set(), {}, selected_filter="Need Attention")
        self.assertEqual(queue.view, [child, reply, self.parent])
        filtered = project(
            rows, {child.identity}, {}, selected_filter="Need Attention",
            reviewed={reply.revision}, query="stock", mode="Project",
        )
        self.assertEqual(filtered.view, [self.parent])
        newer = reply._replace(stamp=99)
        updated = project(
            [self.parent, newer], set(), {}, selected_filter="Need Attention",
            reviewed={self.parent.revision, reply.revision},
        )
        self.assertEqual(updated.view, [newer])

    def test_linked_jobs_and_hidden_rollup(self):
        rows = [self.job, self.other, self.parent]
        result = project(rows, set(), {})
        self.assertEqual(
            [r.identity for r in result.view],
            [self.other.identity, self.parent.identity, self.job.identity],
        )
        self.assertEqual(result.children, {self.job.identity})
        filtered = project(rows, set(), {}, selected_filter="Mini")
        self.assertEqual(filtered.view, [self.job])
        self.assertFalse(filtered.children)
        archived = project(rows, {self.job.identity}, {}, selected_filter="Codex")
        self.assertEqual(archived.view[0].status, "Working")
        self.assertEqual(archived.view[0].work, "1 active delegation")
        failed = self.job._replace(status="Stopped")
        result = project([self.other, failed, self.parent], set(), {})
        self.assertEqual(result.view, [self.parent, failed, self.other])
        self.assertIn(failed.identity, result.reasons)

    def test_cycle_does_not_duplicate_jobs(self):
        other = self.parent._replace(mini=True, parent=self.job.identity)
        result = project([self.job, other], set(), {})
        self.assertCountEqual(
            [row.identity for row in result.view], [other.identity, self.job.identity]
        )

    def test_groups_and_search_preserve_action_targets(self):
        rows = [self.parent, self.other]
        for mode, labels in (
            ("Ticket", ["No ticket", "AW-9"]),
            ("Agent", ["Claude", "Codex"]),
            ("Project", ["payments", "catalog"]),
        ):
            result = project(rows, set(), {}, mode=mode)
            self.assertEqual([heading for _, heading, _ in result.sections], labels)
            self.assertEqual(
                [item for _, _, items in result.sections for item in items],
                [(0, self.other), (1, self.parent)],
            )
        same_name = self.other._replace(cwd="/work/catalog")
        grouped = project([self.parent, same_name], set(), {}, mode="Project")
        self.assertEqual(
            [heading for _, heading, _ in grouped.sections], ["/work/catalog", "/tmp/catalog"]
        )
        prefs = state.Preferences(aliases={self.parent.identity: "That fix"})
        for query in ("aw-9", "CATALOG", "stock", "THAT FIX"):
            result = project(rows, set(), {}, query=query, prefs=prefs)
            self.assertEqual([task(r) for r in result.view], ["AW-9 - catalog - Stock"])
        self.assertEqual(project(rows, set(), {}, query="stock", selected_filter="Claude").view, [])

    def test_load_job_source(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "mini"
            directory.mkdir()
            path = directory / "20261224-123456-claude-12.json"
            path.write_text(
                json.dumps(
                    dict(
                        app="Claude",
                        title="Compile",
                        status="Working",
                        started=1,
                        cwd=root,
                        mode="read",
                        source=dict(app="Codex", sid="1"),
                    )
                )
            )
            with patch.object(mini, "STATE", Path(root) / "state"):
                (job,) = mini.mini_jobs(0, 0)
            self.assertEqual(job.parent, self.parent.identity)


class PreferenceTest(unittest.TestCase):
    def test_independent_updates_and_lock(self):
        key = ("Claude", "a")
        with tempfile.TemporaryDirectory() as root, patch.object(state, "STATE", Path(root) / "db"):
            self.assertFalse(state.preferences().alerts)
            self.assertFalse(state.STATE.exists())
            state.change_hidden([key], True)
            state.set_alias(key, "Local")
            state.set_alerts(True)
            state.set_pin(key, True)
            self.assertEqual(state.preferences(), state.Preferences({key: "Local"}, {key}, True))
            with closing(sqlite3.connect(state.STATE)) as db:
                db.execute("begin immediate")
                with self.assertRaises(sqlite3.OperationalError):
                    state.set_alerts(False)
            self.assertTrue(state.preferences().alerts)
            state.set_alias(key, "")
            self.assertIn(key, state.preferences().pins)
            state.set_pin(key, False)
            state.set_alerts(False)
            self.assertEqual(state.preferences(), state.Preferences())
            self.assertEqual(state.hidden_sessions(), {key})
