import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from .model import DELEGATES, GROUP, Row, clean, ticket
from .paths import DELEGATE, SSH_DELEGATE, STATE

JOB_ID = re.compile(r"\d{8}-\d{6}-(" + "|".join(DELEGATES).lower() + r")-\d+")


def mini_jobs(now, cut):
    for file in (STATE.parent / "mini").glob("*.json"):
        try:
            t = file.stat().st_mtime
            d = json.loads(file.read_text())
            if t < cut and d["status"] != "Working":
                continue
            if not JOB_ID.fullmatch(file.stem) or d["status"] not in GROUP:
                continue
            source = d.get("source")
            parent = None
            if isinstance(source, dict) and all(
                isinstance(source.get(k), str) and source[k] for k in ("app", "sid")
            ):
                parent = source["app"], source["sid"]
            yield Row(
                d["app"],
                d["status"],
                t,
                d["cwd"],
                "Mini · " + d["title"],
                file.stem,
                "Mac mini · " + d["mode"],
                False,
                *ticket(d["title"], "", d["cwd"], ""),
                None,
                d["started"],
                True,
                parent=parent,
            )
        except (OSError, ValueError, KeyError, TypeError):
            continue


def helper(host):
    if host:
        if not re.fullmatch(
            r"(?:[a-zA-Z0-9_][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9_:][a-zA-Z0-9_.:-]*", host
        ):
            raise ValueError("Invalid SSH destination")
        return [SSH_DELEGATE, "--host", host]
    return [DELEGATE]


def _save_job(path, data):
    # A refresh during a partial write would lose the job and its notification baseline.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        pending = Path(tmp) / path.name
        pending.write_text(json.dumps(data))
        pending.replace(path)


def mini_wait(job):
    if not JOB_ID.fullmatch(job):
        raise ValueError("Bad job ID")
    path = STATE.parent / "mini" / (job + ".json")
    data = json.loads(path.read_text())
    host = data.get("host", "")
    if not host and not DELEGATE.is_file() and SSH_DELEGATE.is_file():
        host = input("Original SSH destination for this job (blank cancels): ").strip()
        if not host:
            return
    print(host or "Mac mini", "·", job, flush=True)
    result = subprocess.run(
        [*helper(host), "wait", job],
        stdout=subprocess.PIPE,
        text=True,
        errors="replace",
        check=False,
    )
    print(result.stdout)
    first = result.stdout.partition("\n")[0]
    if re.fullmatch(r"=== exit: [1-9][0-9]*", first):
        data["status"] = "Stopped"
    elif result.returncode:
        data["status"] = "Require input"
        print("Check the connection and reopen this job to retry.")
    else:
        data["status"] = "Review" if "=== exit: 0" in result.stdout.splitlines() else "Stopped"
    _save_job(path, data)
    input("Enter to close this result. Patches must be reviewed and applied separately.")


def delegate_form(app, title, source_app=None, source_id=None):
    if app == "OpenCode" and not SSH_DELEGATE.is_file():
        raise ValueError("OpenCode requires the delegate-ssh skill with OpenCode support")
    if not (SSH_DELEGATE.is_file() or DELEGATE.is_file()):
        raise ValueError("Install the delegate-ssh skill first")
    print(
        "DELEGATE TO MAC MINI ·",
        app,
        "\nProject:",
        os.getcwd(),
        "\nSelected:",
        clean(title),
    )
    if source_app and source_id:
        print("Source:", source_app, clean(source_id))
        print("The selected task above goes to the remote agent. Session history stays local.")
        print("Add instructions or enter a single dot to use the selected task.")
    else:
        print("This starts a new job. Only your handoff and any project copy you choose are sent.")
        print("Write the task, context and expected result. Finish with a single dot on a line.")
    lines = []
    while True:
        line = input("> ")
        if line == ".":
            break
        lines.append(line)
    prompt = "\n".join(lines).strip()
    if source_app and source_id:
        prompt = ("Selected task: " + clean(title) + "\n\n" + prompt).strip()
    if not prompt:
        return
    print("1  Prompt only · read only (default)")
    print("2  Copy project · read only")
    print("3  Copy project · allow edits on the copy and return a patch")
    print(
        "Copies may include secrets such as .env files. Git-ignored files are excluded in Git repos."
    )
    choice = input("Choose 1/2/3 or q to cancel: ").strip() or "1"
    if choice not in ("1", "2", "3"):
        return
    mode = "edit" if choice == "3" else "read"
    host = ""
    if SSH_DELEGATE.is_file():
        host = os.environ.get("DELEGATE_HOST") or input("SSH destination (blank cancels): ").strip()
        if not host:
            return
        print("Destination:", clean(host))
    command = helper(host)
    args = [*command, "start", "--agent", app.lower(), "--mode", mode]
    if choice != "1":
        args += ["--dir", os.getcwd()]
    if mode == "edit" and app == "Claude":
        print("Claude edit mode can run unsandboxed commands on the mini.")
    if input("Send this job to " + app + " on the Mac mini? [y/N] ").lower().strip() != "y":
        return
    if app == "OpenCode":
        if subprocess.run([*command, "check", "--agent", "opencode"]).returncode:
            raise ValueError("Check delegate-ssh support and the OpenCode installation on the host")
    else:
        subprocess.run([*command, "check"], check=True)
    folder = STATE.parent / "mini"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".md") as f:
        f.write(prompt)
        f.flush()
        job = (
            subprocess.check_output(args + ["--prompt-file", f.name], text=True)
            .strip()
            .splitlines()[-1]
        )
    match = JOB_ID.fullmatch(job)
    if not match or match[1] != app.lower():
        raise ValueError("Unexpected job ID")
    data = {
        "app": app,
        "cwd": os.getcwd(),
        "mode": mode,
        "title": clean(title or prompt)[:100],
        "status": "Working",
        "started": time.time(),
    }
    if source_app and source_id:
        data["source"] = {"app": source_app, "sid": source_id, "task": title}
    if host:
        data["host"] = host
    _save_job(folder / (job + ".json"), data)
    mini_wait(job)
