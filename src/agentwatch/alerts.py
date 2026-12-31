"""Notify only on changes to sessions visible to the dashboard."""

import subprocess


def _notify(message):
    subprocess.run(
        [
            "/usr/bin/osascript",
            "-e",
            'on run argv\ndisplay notification (item 1 of argv) with title "AgentWatch"\nend run',
            message,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=1,
        check=True,
    )


class Alerts:
    def __init__(self, enabled=False, sender=_notify):
        self.enabled = enabled
        self.sender = sender
        self.latest = None
        self.previous = {}

    def update(self, rows, reasons):
        if not self.enabled:
            self.previous.clear()
            return ""
        states = {}
        changes = []
        for row in rows:
            key = row.identity
            if row.status == "Require input" or reasons.get(key):
                state = "needs attention"
            elif row.status in ("Review", "Done") and (row.mini or not (row.helper or row.parent)):
                state = "finished"
            else:
                state = ""
            states[key] = state
            if state and key in self.previous and self.previous[key] != state:
                changes.append(row)
        self.previous = states
        if not changes:
            return ""
        self.latest = max(changes, key=lambda row: row.stamp).identity
        message = (
            "A session " + states[self.latest] + "."
            if len(changes) == 1
            else f"{len(changes)} sessions need attention or finished."
        )
        try:
            self.sender(message)
        except (OSError, subprocess.SubprocessError):
            return "Notification failed · check macOS permissions"
        return ""
