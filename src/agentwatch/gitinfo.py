"""Read checkout-level changes without blocking terminal input."""

import json
import os
import re
import stat
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple, Optional

from .insights import session_evidence
from .model import clean


def _repository(cwd):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", LC_ALL="C")
    git = [
        "/usr/bin/git",
        "--no-optional-locks", "--literal-pathspecs",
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
            return output.read().decode("utf-8")

    # Even status can invoke a checkout's configured clean/process filters.
    for key in read("config", "--list", "--name-only", "-z").split("\0"):
        if key.startswith("filter.") and key.endswith((".clean", ".process", ".required")):
            git.extend(["-c", key + ("=false" if key.endswith(".required") else "=")])
    return read


def github_repo(cwd):
    """Return only a local GitHub identity. Origin URLs can hold credentials."""
    try:
        read = _repository(cwd)
        url = read("config", "--local", "--get-all", "remote.origin.url").rstrip("\n").rstrip("/")
        path = url.removesuffix(".git")
        match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                             r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", path)
        if match and all(part not in (".", "..") for part in match.groups()):
            return "/".join(match.groups())
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def _checkout(cwd, branches=()):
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
        read = _repository(cwd)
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


class Change(NamedTuple):
    path: str
    status: str
    added: Optional[int]
    removed: Optional[int]
    scope: str
    touched: bool
    root: str
    revision: str
    head: str

    def encode(self):
        return json.dumps(self)

    @classmethod
    def decode(cls, s):
        return cls(*json.loads(s))


class Changes(NamedTuple):
    branch: str
    origin: str
    files: list


_DIFF = ("diff", "--no-relative", "--no-renames", "--no-ext-diff", "--no-textconv",
         "--ignore-submodules=all", "--no-color")


def _origin(read, name, oid):
    if oid == "(initial)":
        return "Unborn branch", ""
    if name == "(detached)":
        return "Detached HEAD", ""
    if "origin" not in read("remote").splitlines():
        return "No origin remote", ""
    ref = "refs/remotes/origin/" + name
    refs = read("for-each-ref", "--format=%(refname)%09%(objectname)", ref)
    remote = dict(line.split("\t") for line in refs.splitlines()).get(ref)
    if not remote:
        return "No cached origin branch", ""
    ahead, behind = map(int, read("rev-list", "--left-right", "--count", oid + "..." + remote, "--").split())
    if ahead and behind:
        state = f"diverged +{ahead} -{behind}"
    elif ahead:
        state = f"ahead {ahead}"
    elif behind:
        state = f"behind {behind}"
    else:
        state = "matches"
    return "Origin (cached) · " + state, (remote + "..." + oid if ahead else "")


def _untracked(root, path, budget=None):
    target = Path(root) / path
    meta = target.lstat()
    if not stat.S_ISREG(meta.st_mode):
        raise ValueError("Unsafe untracked file or link")
    if meta.st_size > 2_000_000:
        raise ValueError("Oversized untracked file")
    if budget is not None:
        if budget[0] <= 0:
            raise ValueError("Untracked file scan limit")
        budget[0] -= max(4096, meta.st_size)
    # Open each directory relative to the previous descriptor without following links.
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in Path(path).parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        with os.fdopen(os.open(target.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("Unsafe untracked file")
            data = stream.read(2_000_001)
    finally:
        os.close(fd)
    if len(data) > 2_000_000:
        raise ValueError("Oversized untracked file")
    if b"\0" in data:
        raise ValueError("Binary file")
    return data.decode()


def _session_span(read, oid, base, since):
    if base is None and since and since > 0:
        base = read("rev-list", "--first-parent", "-1", f"--before=@{since - 1}", oid, "--").strip()
    if not isinstance(base, str) or len(base) != len(oid) or not re.fullmatch("[a-f0-9]+", base):
        return None
    if base != oid:
        read("merge-base", "--is-ancestor", base, oid)
    return f"{base}..{oid}"


_TEST_PATH = re.compile(r"(?i)(?:^|[./_-])(?:tests?|specs?|fixtures?|mocks?)(?:[./_-]|$)|(?-i:(?:^|/)Tests?[A-Z]|[a-z0-9](?:Tests?|Specs?)\.)")
_SUPPORT_PATH = re.compile(r"(?i)(?:^|/)(?:docs?|examples?|generated|vendor)/|(?:^|/)(?:readme|changelog|license)(?:\.|$)|\.(?:mdx?|rst|lock)$|(?:package-lock\.json|pnpm-lock\.yaml)$")
_SENSITIVE_PATH = re.compile(r"(?i)(?:^|[./_-])(?:auth[zn]?|authentication|authorization|permissions?|security|credentials?|secrets?|tokens?|billing|payments?|migrations?)(?:[./_-]|$)")


def _review_priority(file):
    if file.status == "??":
        return 4
    if _TEST_PATH.search(file.path):
        return 3
    if _SUPPORT_PATH.search(file.path):
        return 2
    if _SENSITIVE_PATH.search(file.path):
        return 0
    return 1


def changes(row):
    if row.mini or not os.path.isabs(row.cwd):
        raise ValueError("No local checkout")
    edits, _, _, base, since = session_evidence(row)
    read = _repository(row.cwd)
    root = read("rev-parse", "--show-toplevel").removesuffix("\n")
    oid, name, *lines = read("status", "--porcelain=v2", "--branch", "-z", "--no-renames",
                             "--no-ahead-behind", "--untracked-files=all", "--ignore-submodules=all").split("\0")
    oid = oid.removeprefix("# branch.oid ")
    name = name.removeprefix("# branch.head ")
    branch = "detached " + oid[:8] if name == "(detached)" else name
    try:
        origin, span = _origin(read, name, oid)
    except (ValueError, subprocess.SubprocessError):
        origin, span = "Origin unavailable", ""
    if row.branches and row.branches[0] != branch:
        edits, base, since = set(), None, None
    session_root = Path(row.cwd)
    for _ in session_root.resolve().relative_to(root).parts:
        session_root = session_root.parent
    if session_root.resolve() != Path(root):
        session_root = Path(root)

    def file(path, status, revision=""):
        scope = "Committed · origin...HEAD" if revision else "Checkout"
        touched = Path(root) / path in edits or session_root / path in edits
        return Change(path, status, 0, 0, scope, touched, root, revision, name + " " + oid)

    def stats(files, *args, revision=""):
        for line in read(*_DIFF, "--numstat", "-z", *args, "--").split("\0"):
            if not line:
                continue
            a, d, path = line.split("\t", 2)
            entry = files.get(path) or file(path, "C" if revision else "M", revision)
            added = None if a == "-" or entry.added is None else entry.added + int(a)
            removed = None if d == "-" or entry.removed is None else entry.removed + int(d)
            files[path] = entry._replace(added=added, removed=removed)

    files = {}
    untracked_files = []
    budget = [8_000_000]
    deadline = time.monotonic() + 1
    for line in lines:
        if line.startswith("? "):
            path = line[2:]
            added = None
            if budget[0] > 0 and time.monotonic() < deadline:
                try:
                    data = _untracked(root, path, budget)
                    added = data.count("\n") + int(bool(data) and not data.endswith("\n"))
                except (OSError, ValueError):
                    pass
            untracked_files.append(file(path, "??")._replace(
                scope="Untracked", added=added, removed=0 if added is not None else None))
        elif line.startswith(("1 ", "u ")):
            path = line.split(" ", 8 if line.startswith("1 ") else 10)[-1]
            entry = file(path, line[2:4])
            files[path] = entry if line.startswith("1 ") else entry._replace(added=None, removed=None)
    if files:
        stats(files, "--cached")
        stats(files)
    result = [*files.values(), *untracked_files]
    history = {}
    if edits and oid != "(initial)":
        try:
            session = _session_span(read, oid, base, since)
            if session and base != oid:
                stats(history, session, revision=session)
                history = {path: f._replace(scope="Committed · session")
                           for path, f in history.items() if f.touched}
                result.extend(history.values())
            elif not session:
                origin += " · session history unavailable"
        except (ValueError, subprocess.SubprocessError):
            history.clear()
            origin += " · session history unavailable"
    if span:
        committed = {}
        try:
            stats(committed, span, revision=span)
            result.extend(f._replace(touched=False) for path, f in committed.items() if path not in history)
        except (ValueError, subprocess.SubprocessError):
            origin += " · diff unavailable"
    result.sort(key=lambda f: (not f.touched, _review_priority(f),
                               1 if f.added is None else -(f.added + f.removed),
                               bool(f.revision), f.path))
    return Changes(branch, origin, result)


def patch(row, file):
    if file not in changes(row).files:
        raise ValueError("Selection changed. Refresh and try again.")
    if file.status == "??":
        data = _untracked(file.root, file.path)
        return "".join("+" + line for line in data.splitlines(True)) or "Empty untracked file"
    read = _repository(file.root)
    ranges = [("Staged · HEAD → index", ("--cached",)), ("Unstaged · index → worktree", ())]
    if "U" in file.status or file.status in ("AA", "DD"):
        ranges[1] = ("Conflict · ours → worktree", ("--ours",))
    if file.revision:
        ranges = [(file.scope, (file.revision,))]
    result = []
    for label, args in ranges:
        # Literal paths can match descendants. Check the names from this same Git read.
        raw = read(*_DIFF, "--raw", "-z", "--patch", *args, "--", file.path)
        if not raw:
            continue
        names, _, diff = raw.partition("\0\0")
        fields = names.split("\0")
        # --ours can prepend an unmerged marker for the same path.
        if "--ours" in args and len(fields) == 4 and fields[0].endswith(" U") and fields[1] == file.path:
            fields = fields[2:]
        if len(fields) != 2 or not fields[0].startswith(":") or fields[1] != file.path or not diff:
            raise ValueError("Cannot isolate selected file")
        result.extend([label + "\n", diff])
    return "".join(result) or "No patch available"
