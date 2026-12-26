import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from agentwatch.alerts import Alerts
from agentwatch.gitinfo import GitInfo
from agentwatch.model import Row


class CheckoutTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        env = patch.dict(os.environ, {"HOME": directory.name, "PATH": "/usr/bin:/bin"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.info = GitInfo()
        self.addCleanup(self.info.close)

    def lines(self, path, branches=()):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            lines = self.info.lines(path, branches)
            if lines[0] != "Checking Git…":
                return lines
            time.sleep(0.02)
        self.fail("Git scan did not finish")

    def test_checkout_includes_staged_unstaged_untracked_and_ignores_helpers(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

        git("init", "-b", "work")
        (self.root / "item").write_text("one\ntwo\n")
        (self.root / ".gitattributes").write_text("item filter=custom diff=custom\n")
        git("add", ".")
        git("-c", "user.name=Tester", "-c", "user.email=t@example.org", "commit", "-m", "base")
        (self.root / "item").write_text("one\nthree\nfour\n")
        (self.root / "staged").write_text("new\n")
        git("add", "staged")
        (self.root / "untracked").write_text("not tracked")
        for setting in (
            "diff.external",
            "diff.custom.textconv",
            "filter.custom.clean",
            "core.fsmonitor",
        ):
            git("config", setting, "touch unexpected")
        lines = self.lines(str(self.root))
        self.assertEqual(lines[0], "work · 3 files · +3 -1")
        self.assertIn("?? untracked", lines)
        self.assertFalse((self.root / "unexpected").exists())
        (self.root / "item").unlink()
        self.assertEqual(self.info.summary(str(self.root)), lines[0])

    def test_session_branch_is_independent_of_shared_checkout(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

        git("init", "-b", "main")
        git("config", "user.email", "test@example.com")
        git("config", "user.name", "Test")
        git("commit", "--allow-empty", "-m", "base")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        git("switch", "-c", "feature/one")
        (self.root / "receipt.py").write_text("one\n")
        git("add", ".")
        git("commit", "-m", "Add receipt")
        git("switch", "--orphan", "unrelated")
        git("commit", "--allow-empty", "-m", "unrelated")
        git("switch", "main")
        (self.root / "invoice.py").write_text("two\n")
        git("add", ".")
        git("commit", "-m", "Add invoice")
        cwd = str(self.root)
        lines = self.lines(cwd, ("unrelated", "feature/one"))
        self.assertEqual(lines[0], "main · 0 files · +0 -0")
        self.assertIn("Branch unrelated · comparison unavailable", lines)
        self.assertIn("Branch feature/one vs origin/main · 1 file +1 -0", lines)
        self.assertIn("Committed paths · receipt.py", lines)
        other = self.lines(cwd, ("main", "other"))
        self.assertIn("Branch main vs origin/main · 1 file +1 -0", other)
        self.assertIn("Committed paths · invoice.py", other)
        self.assertIn("Branch other · comparison unavailable", other)
        self.assertNotIn("receipt.py", str(other))

    def test_missing_and_slow_repositories(self):
        self.assertEqual(self.lines(str(self.root / "missing")), ["Git unavailable"])
        run = subprocess.run

        def stall(args, **kwargs):
            return run(["/bin/sleep", "8"], **kwargs)

        with patch("agentwatch.gitinfo.subprocess.run", stall):
            self.assertEqual(self.info.summary(str(self.root)), "Checking Git…")
            self.assertEqual(self.lines(str(self.root)), ["Git timed out"])


class AlertTests(unittest.TestCase):
    def test_opt_in_and_visible_transitions(self):
        sent = []
        alerts = Alerts(sender=sent.append)
        row = Row("Claude", "Working", 1, "/secret", "secret", "secret", "secret")
        ready = row._replace(status="Review")
        alerts.update([row], {})
        alerts.update([ready], {})
        alerts.enabled = True
        alerts.update([ready], {})
        alerts.update([ready._replace(status="Done")], {})
        alerts.update([], {})
        alerts.update([row._replace(status="Require input")], {})
        self.assertEqual(sent, [])
        alerts.update([row], {})
        alerts.update([ready], {})
        alerts.update([ready], {})
        alerts.update([row._replace(status="Require input")], {})
        alerts.update([row], {row.identity: "secret"})
        self.assertEqual(sent, ["A session finished.", "A session needs attention."])
        self.assertEqual(alerts.latest, row.identity)
        alerts.enabled = False
        alerts.update([ready], {})
        self.assertEqual(len(sent), 2)

    def test_alert_batch_and_sender_failure(self):
        def fail(message):
            raise OSError()

        alerts = Alerts(True, fail)
        a = Row("Claude", "Working", 1, "/", "one", "1", "")
        b = a._replace(sid="2", stamp=2)
        alerts.update([a, b], {})
        rows = [a._replace(status="Done"), b]
        reasons = {b.identity: "command failed"}
        self.assertIn("Notification failed", alerts.update(rows, reasons))
        self.assertEqual(alerts.latest, b.identity)
        self.assertEqual(alerts.update(rows, reasons), "")
