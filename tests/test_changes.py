import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from agentwatch.gitinfo import Change, changes, patch
from agentwatch.model import Row


class ChangesTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.log = self.root / "log"
        self.row = Row("Claude", "Idle", 0, str(self.repo), "", "", "", transcript=str(self.log))
        self.git("init", "-b", "work")

    def git(self, *args):
        subprocess.run(["/usr/bin/git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
                       cwd=self.repo, env={"HOME": str(self.root)}, check=True, capture_output=True)

    def test_exact_file_and_edit_evidence(self):
        events = []
        for index, name in enumerate(("a[1]", "a1", "notes")):
            (self.repo / name).write_text("original\n")
            events.append(dict(type="assistant", message=dict(content=[
                dict(type="tool_use", name="Edit", id=str(index), input=dict(file_path=name))])))
            if index < 2:
                events.append(dict(type="user", message=dict(content=[
                    dict(type="tool_result", tool_use_id=str(index), is_error=bool(index))])))
        self.log.write_text("\n".join(map(json.dumps, events)))
        self.git("add", ".")
        self.git("commit", "-m", "first")
        (self.repo / "a[1]").write_text("selected\n")
        self.git("add", ".")
        (self.repo / "a[1]").write_text("original\n")
        (self.repo / "a1").write_text("other\n")
        (self.repo / "notes").unlink()
        result = changes(self.row)
        self.assertEqual([f.touched for f in result.files], [True, False, False])
        file = Change.decode(result.files[0].encode())
        self.assertEqual((file.added, file.removed), (2, 2))
        diff = patch(self.row, file)
        self.assertIn("+selected", diff)
        self.assertIn("-selected", diff)
        self.assertNotIn("other", diff)
        self.git("switch", "-c", "different")
        with self.assertRaises(ValueError):
            patch(self.row, file)

    def test_review_order_across_session_and_checkout(self):
        self.git("commit", "--allow-empty", "-m", "base")
        base = (self.repo / ".git/refs/heads/work").read_text().strip()
        (self.repo / "engine.py").write_text("major\n" * 20)
        self.git("add", ".")
        self.git("commit", "-m", "engine")
        for path, lines in (("permissions.py", 1), ("api.py", 3), ("app.py", 3),
                            ("README.md", 40), ("TestPermissions.java", 80),
                            ("PaymentSpec.scala", 70), ("payments.spec.ts", 60), ("billing.py", 90)):
            (self.repo / path).write_text("line\n" * lines)
        self.git("add", ".")
        (self.repo / "security.py").write_text("new\n" * 100)
        expected = ["permissions.py", "engine.py", "api.py", "app.py", "README.md",
                    "TestPermissions.java", "PaymentSpec.scala", "payments.spec.ts", "security.py", "billing.py"]
        self.log.write_text("\n".join(map(json.dumps, [
            dict(type="session_meta", payload=dict(git=dict(commit_hash=base))),
            dict(type="event_msg", payload=dict(type="patch_apply_end", success=True,
                                                changes={path: {} for path in expected[:-1]})),
        ])))
        files = changes(self.row._replace(app="Codex")).files
        self.assertEqual([f.path for f in files], expected)

    def test_origin_and_unsafe_files(self):
        self.assertIn("Unborn", changes(self.row).origin)
        self.git("commit", "--allow-empty", "-m", "first")
        self.assertIn("No origin", changes(self.row).origin)
        self.git("remote", "add", "origin", "https://example.invalid/project")
        self.assertIn("No cached", changes(self.row).origin)
        self.git("update-ref", "refs/remotes/origin/work", "HEAD")
        self.assertIn("matches", changes(self.row).origin)
        (self.repo / "file").write_text("new\n")
        self.git("add", ".")
        self.git("commit", "-m", "second")
        self.assertIn("ahead 1", changes(self.row).origin)
        self.assertIn("+new", patch(self.row, changes(self.row).files[0]))
        self.git("update-ref", "refs/remotes/origin/work", "HEAD")
        self.git("switch", "-c", "old", "HEAD~")
        self.git("update-ref", "refs/remotes/origin/old", "work")
        self.assertIn("behind 1", changes(self.row).origin)
        self.git("commit", "--allow-empty", "-m", "diverged")
        self.assertIn("diverged +1 -1", changes(self.row).origin)
        self.git("switch", "--detach")
        self.assertIn("Detached", changes(self.row).origin)
        (self.repo / "link").symlink_to(self.log)
        (self.repo / "binary").write_bytes(b"x\0y")
        result = changes(self.row)
        self.assertEqual(len(result.files), 2)
        for f in result.files:
            self.assertIsNone(f.added)
            with self.assertRaises(ValueError):
                patch(self.row, f)
        with self.assertRaises(ValueError):
            changes(self.row._replace(mini=True))

    def test_untracked_replacement_preserves_staged_deletion(self):
        path = self.repo / "invoice"
        path.write_text("old\n")
        self.git("add", ".")
        self.git("commit", "-m", "base")
        self.git("rm", "--cached", "invoice")
        path.write_text("new\n")
        deleted, added = changes(self.row).files
        self.assertEqual((deleted.status, added.status), ("D.", "??"))
        self.assertIn("-old", patch(self.row, deleted))
        self.assertEqual(patch(self.row, added), "+new\n")

    def test_patch_rejects_children_of_a_replaced_file(self):
        path = self.repo / "settings"
        path.write_text("original\n")
        self.git("add", ".")
        self.git("commit", "-m", "first")
        self.git("remote", "add", "origin", "https://example.invalid/test")
        self.git("update-ref", "refs/remotes/origin/work", "HEAD")
        path.unlink()
        path.mkdir()
        (path / ".env.test").write_text("private fixture\n")
        self.git("add", "-f", "settings/.env.test")
        for committed in (False, True):
            if committed:
                self.git("commit", "-m", "replacement")
            selected = next(f for f in changes(self.row).files if f.path == "settings")
            self.assertEqual(bool(selected.revision), committed)
            with self.assertRaisesRegex(ValueError, "selected file"):
                patch(self.row, selected)

    def test_conflict_remains_selectable(self):
        name = self.repo / "conflict"
        name.write_text("base\n")
        self.git("add", ".")
        self.git("commit", "-m", "base")
        self.git("switch", "-c", "parallel")
        name.write_text("other\n")
        self.git("commit", "-am", "other")
        self.git("switch", "work")
        name.write_text("local\n")
        self.git("commit", "-am", "local")
        with self.assertRaises(subprocess.CalledProcessError):
            self.git("merge", "parallel")
        conflict, = changes(self.row).files
        self.assertEqual(conflict.status, "UU")
        self.assertIsNone(conflict.added)
        self.assertIn("<<<<<<<", patch(self.row, conflict))

    def test_pushed_edits_from_earlier_turns(self):
        selected = self.repo / "selected"
        selected.write_text("before\n")
        self.git("add", ".")
        subprocess.run(["/usr/bin/git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                        "commit", "-m", "base"], cwd=self.repo, capture_output=True, check=True,
                       env={"HOME": str(self.root), "GIT_COMMITTER_DATE": "2022-01-01T00:00:00Z"})
        self.git("remote", "add", "origin", "git@github.com:sample/review.git")
        self.log.write_text("\n".join(map(json.dumps, [
            dict(type="assistant", message=dict(model="claude-test", content=[
                dict(type="tool_use", name="Edit", id="a", input=dict(file_path="selected"))])),
            dict(type="user", timestamp="2023-01-01T00:00:00Z", message=dict(content=[
                dict(type="tool_result", tool_use_id="a", is_error=False)])),
            dict(type="system", text="x" * 2_100_000),
        ])))
        selected.write_text("committed\n")
        (self.repo / "other").write_text("unrelated\n")
        self.git("add", ".")
        self.git("commit", "-m", "commit both")
        self.git("update-ref", "refs/remotes/origin/work", "HEAD")
        session, = changes(self.row).files
        self.assertTrue(session.touched)
        self.assertEqual((session.path, session.scope), ("selected", "Committed · session"))
        self.assertIn("+committed", patch(self.row, session))
        selected.write_text("local\n")
        dirty, committed = changes(self.row).files
        self.assertEqual(committed, session)
        self.assertIn("+local", patch(self.row, dirty))
        self.assertNotIn("+local", patch(self.row, committed))

    def test_origin_identity_rejects_credentials_and_multiple_urls(self):
        from agentwatch.gitinfo import github_repo
        self.git("commit", "--allow-empty", "-m", "base")
        self.git("remote", "add", "origin", "https://user@github.com/sample/review")
        self.assertIsNone(github_repo(self.repo))
        self.git("remote", "set-url", "origin", "https://github.com/sample/review.git")
        self.assertEqual(github_repo(self.repo), "sample/review")
        self.git("remote", "set-url", "--add", "origin", "git@github.com:sample/different")
        self.assertIsNone(github_repo(self.repo))
