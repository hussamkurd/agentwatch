import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from agentwatch.opencode import opencode
from oc_fixture import session


class OpenCodeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, XDG_DATA_HOME=str(self.root / ".local/share"))
        env.start()
        self.addCleanup(env.stop)
        self.db = session(self.root, "ses_demo", self.root, "Example", "Visible reply")

    def test_private_parts_excluded(self):
        with sqlite3.connect(self.db) as db:
            for kind in ("reasoning", "tool", "synthetic", "ignored"):
                data = dict(type="text", text="Private")
                if kind in ("synthetic", "ignored"):
                    data[kind] = True
                else:
                    data["type"] = kind
                db.execute("INSERT INTO part VALUES(?, 'ses_demo', 'ses_demo', ?)",
                           ("z_" + kind, json.dumps(data)))
        before = self.db.read_bytes()
        row, = opencode(time.time(), 0)
        self.assertEqual(row.preview, "Visible reply")
        self.assertEqual(self.db.read_bytes(), before)

    def test_invalid_id_and_old_sessions_excluded(self):
        session(self.root, "ses_invalid id", self.root, "Invalid")
        self.assertEqual([r.sid for r in opencode(time.time(), 0)], ["ses_demo"])
        self.assertEqual(list(opencode(time.time(), time.time() + 60)), [])
