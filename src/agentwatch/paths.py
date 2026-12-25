import os
import sys
from pathlib import Path

# __file__ names an archive member, not the file that can launch a new process.
EXECUTABLE = str(Path(sys.argv[0]).resolve())

CX = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()
CL = Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser()

GM = Path.home() / ".gemini"
DELEGATE = Path.home() / ".claude/skills/delegate-mac-mini/delegate.sh"

SSH_DELEGATE = Path.home() / ".agents/skills/delegate-ssh/delegate.sh"
if not SSH_DELEGATE.is_file():
    SSH_DELEGATE = Path.home() / ".claude/skills/delegate-ssh/delegate.sh"

STATE = (
    Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    / "agentwatch"
    / "hidden.sqlite"
)
