#!/bin/sh
# Update a main checkout and install only the tested archive.
set -eu
cd "$(dirname "$0")"

clean_main() {
    if [ "$(git branch --show-current)" != main ] || [ -n "$(git status --porcelain)" ]; then
        echo "Switch to a clean main branch first." >&2
        exit 1
    fi
}

clean_main
git fetch origin
rev=$(git rev-parse origin/main)
if ! git merge-base --is-ancestor HEAD "$rev"; then
    echo "Local commits differ from origin/main. Review them before updating." >&2
    exit 1
fi
git merge --ff-only "$rev"

stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
git archive "$rev" > "$stage/source.tar"
tar -xf "$stage/source.tar" -C "$stage"
(
    cd "$stage"
    python3 build.py
    PYTHONPATH=src python3 -m unittest discover -s tests
    python3 tests/snapshots.py
    python3 tests/run.py
    python3 tests/scale.py
    ./dist/agentwatch --help >/dev/null
)

clean_main
remote=$(git ls-remote --exit-code origin refs/heads/main)
if [ "$rev" != "$(git rev-parse HEAD)" ] || [ "$rev" != "$(printf '%s' "$remote" | cut -f1)" ]; then
    echo "The local or remote revision changed during testing. Run the update again." >&2
    exit 1
fi

python3 - "$stage" <<'PY'
import os
import shutil
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile
from build import SOURCE, sources

candidate = Path(sys.argv[1]) / "dist/agentwatch"
files = {p.relative_to(SOURCE).as_posix(): p.read_bytes() for p in sources()}
with ZipFile(candidate) as archive:
    if files != {name: archive.read(name) for name in archive.namelist()}:
        sys.exit("Local package files differ from the tested build")

dest = Path("dist/agentwatch")
dest.parent.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
    new = Path(tmp) / "agentwatch"
    shutil.copy2(candidate, new)
    if dest.is_file() and dest.read_bytes() != new.read_bytes():
        backup = Path(tmp) / "previous"
        shutil.copy2(dest, backup)
        os.replace(backup, dest.with_name("agentwatch.previous"))
    os.replace(new, dest)
PY
cmp "$stage/dist/agentwatch" dist/agentwatch
./dist/agentwatch --help >/dev/null
echo "Verified $rev"
