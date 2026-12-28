import time
import unittest
from unittest.mock import patch

from agentwatch import terminal


class ViewerTest(unittest.TestCase):
    def test_attach_completes_as_pending_token_clears(self):
        with patch.object(terminal.Panes, "live_rows"):
            panes = terminal.Panes()
        panes.viewer = ("/dev/demo", "aw-test")
        panes.windows = {"%1": "aw-test"}
        panes.attaching_until = time.monotonic() + 3
        connected = False

        def tm(command, *args):
            nonlocal connected
            if command == "show-options":
                connected = True
                return ""
            self.assertEqual(command, "list-clients")
            return "/dev/demo aw-test /dev/demo aw-test" if connected else ""

        with patch.object(terminal, "private_tmux", return_value=True), patch.object(terminal, "tm", tm):
            self.assertTrue(panes.viewer_attached())
