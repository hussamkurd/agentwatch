"""Exercise the installed SSH helper contract without contacting a host."""

import json
import os
import subprocess
import uuid

from support import app, root, stub

job = "20261224-123456-codex-321"
sid = str(uuid.uuid4())
stub(
    ".agents/skills/delegate-ssh/delegate.sh",
    f"""
echo "$@" >> "$HOME/calls"
[ "$1" = --host ] && [ "$2" = worker ] || exit 1
shift 2
case "$1" in
    check) echo ready ;;
    start) cat "$7" > "$HOME/prompt"; echo {job} ;;
    wait) echo "=== exit: 0" ;;
esac
""",
)
args = [
    app,
    "--delegate-form",
    "Codex",
    "--source-app",
    "Claude",
    "--source-id",
    sid,
    "--context",
    "AW-42 - project - Review changes",
]
calls = root / "calls"
for answer in ("n", "y"):
    result = subprocess.run(
        args,
        input=f".\n1\nworker\n{answer}\n\n",
        text=True,
        capture_output=True,
        check=True,
        timeout=10,
    )
    assert sid in result.stdout and "Destination: worker" in result.stdout
    if answer == "n":
        assert not calls.exists()
record = json.loads((root / "agentwatch/mini" / (job + ".json")).read_text())
assert record["source"] == {"app": "Claude", "sid": sid, "task": args[-1]}
assert record["host"] == "worker"
assert (root / "prompt").read_text() == "Selected task: " + args[-1]
subprocess.run(
    [app, "--mini-job", job],
    env=dict(os.environ, DELEGATE_HOST="other"),
    input="\n",
    text=True,
    capture_output=True,
    check=True,
    timeout=10,
)
commands = calls.read_text().splitlines()
assert commands[0] == "--host worker check"
assert commands[1].startswith("--host worker start --agent codex --mode read --prompt-file ")
assert commands[2:] == [f"--host worker wait {job}"] * 2
