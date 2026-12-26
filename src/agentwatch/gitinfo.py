"""Read checkout-level changes without blocking terminal input."""

import os
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

from .model import clean


def _checkout(cwd, branches=()):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", LC_ALL="C")
    git = [
        "/usr/bin/git",
        "--no-optional-locks",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "protocol.allow=never",
    ]
    deadline = time.monotonic() + 2

    def read(*args):
        with tempfile.TemporaryFile() as output:
            subprocess.run(
                [*git, *args],
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=max(0, deadline - time.monotonic()),
            )
            if output.tell() > 2_000_000:
                raise ValueError("Oversized Git output")
            output.seek(0)
            return output.read().decode("utf-8", "replace")

    def delta(*revisions):
        diff = read(
            "diff", "--numstat", "-z", "--no-relative", "--no-renames",
            "--no-ext-diff", "--no-textconv", "--ignore-submodules=all", *revisions, "--",
        )
        added = removed = 0
        paths = []
        for item in diff.split("\0"):
            if item:
                plus, minus, path = item.split("\t", 2)
                paths.append(clean(path))
                if plus != "-":
                    added += int(plus)
                    removed += int(minus)
        return paths, added, removed

    def comparisons():
        refs = read("for-each-ref", "--format=%(refname)%09%(objectname)%09%(symref)",
                    "refs/heads", "refs/remotes/origin/HEAD")
        heads = {}
        default = ""
        for line in refs.splitlines():
            ref, sha, target = line.split("\t")
            if ref == "refs/remotes/origin/HEAD" and target:
                default = target.removeprefix("refs/remotes/")
                base = sha
            elif ref.startswith("refs/heads/"):
                heads[ref.removeprefix("refs/heads/")] = sha
        if not default:
            default = next((b for b in ("main", "master") if b in heads), "")
            base = heads.get(default)
        for name in branches:
            label = "Branch " + clean(name)
            if name not in heads or not base:
                yield label + " · comparison unavailable"
                continue
            if name == default and heads[name] == base:
                yield label + " · default branch"
                continue
            span = base + "..." + heads[name]
            try:
                paths, added, removed = delta(span)
            except subprocess.CalledProcessError:
                yield label + " · comparison unavailable"
                continue
            count = "1 file" if len(paths) == 1 else f"{len(paths)} files"
            stat = f"{count} +{added} -{removed}" if paths else "no unique changes"
            yield f"{label} vs {clean(default)} · {stat}"
            if paths:
                yield "Committed paths · " + ", ".join(paths[:20])

    try:
        # Even status can invoke a checkout's configured clean/process filters.
        for key in read("config", "--list", "--name-only", "-z").split("\0"):
            if key.startswith("filter.") and key.endswith((".clean", ".process", ".required")):
                git.extend(["-c", key + ("=false" if key.endswith(".required") else "=")])
        status = read(
            "status",
            "--branch",
            "--porcelain=v2",
            "--no-renames",
            "--untracked-files=all",
            "--ignore-submodules=all",
            "--no-ahead-behind",
            "-z",
        ).split("\0")
        oid = status[0].removeprefix("# branch.oid ")
        branch = status[1].removeprefix("# branch.head ")
        if branch == "(detached)":
            branch = "detached " + oid[:8]
        if oid == "(initial)":
            oid = read("hash-object", "-t", "tree", "--stdin").strip()
        files = []
        for record in status:
            if record.startswith("? "):
                files.append("?? " + clean(record[2:]))
            elif record.startswith(("1 ", "u ")):
                path = record.split(" ", 8 if record.startswith("1 ") else 10)[-1]
                files.append(record[2:4] + " " + clean(path))
        added = removed = 0
        if files:
            _, added, removed = delta(oid)
        count = "1 file" if len(files) == 1 else f"{len(files)} files"
        summary = f"{clean(branch)} · {count} · +{added} -{removed}"
        comparisons_text = []
        if branches:
            try:
                comparisons_text.extend(comparisons())
            except (OSError, ValueError, subprocess.SubprocessError):
                comparisons_text.append("Branch comparison unavailable")
        lines = [
            summary,
            "Checkout · line counts cover tracked text changes against HEAD",
            *comparisons_text,
            *files[:200],
        ]
        if len(files) > 200:
            lines.append(f"… {len(files) - 200} more files")
        local = " · " + files[0][3:] if files else ""
        compact = "Checkout " + summary + local
        if comparisons_text:
            compact += " · " + " · ".join(comparisons_text[:2])
        return lines, compact
    except subprocess.TimeoutExpired:
        return ["Git timed out"], "Git timed out"
    except (OSError, ValueError, subprocess.CalledProcessError, IndexError):
        return ["Git unavailable"], "Git unavailable"


class GitInfo:
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.pending = {}
        self.cache = {}

    def _report(self, cwd, branches):
        if not cwd or not os.path.isabs(cwd):
            return ["Git unavailable"], "Git unavailable"
        now = time.monotonic()
        for key, future in list(self.pending.items()):
            if future.done():
                self.cache[key] = (now, future.result())
                del self.pending[key]
        if len(self.cache) > 128:
            self.cache.pop(min(self.cache, key=lambda path: self.cache[path][0]))
        key = (cwd, branches)
        stamp, report = self.cache.get(key, (None, (["Checking Git…"], "Checking Git…")))
        if (
            (stamp is None or now - stamp >= 10)
            and key not in self.pending
            and len(self.pending) < 6
        ):
            self.pending[key] = self.pool.submit(_checkout, cwd, branches)
        return report

    def lines(self, cwd, branches=()):
        return self._report(cwd, branches)[0]

    def context(self, row):
        _, checkout = self._report(row.cwd, row.branches)
        if row.branches:
            return "Session " + ", ".join(row.branches) + " · " + checkout
        return checkout

    def summary(self, cwd):
        return self.lines(cwd)[0]

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
