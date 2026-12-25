"""Package only Python sources, with stable order and timestamps across checkouts."""

import os
import tempfile
from pathlib import Path
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "src"
TARGET = ROOT / "dist" / "agentwatch"


def build():
    TARGET.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=TARGET.parent) as tmp:
        archive = Path(tmp) / TARGET.name
        with archive.open("wb") as stream:
            stream.write(b"#!/usr/bin/env python3\n")
            with ZipFile(stream, "w") as bundle:
                for source in sorted(SOURCE.rglob("*.py")):
                    entry = ZipInfo(source.relative_to(SOURCE).as_posix())
                    bundle.writestr(entry, source.read_bytes())
        archive.chmod(0o755)
        os.replace(archive, TARGET)


if __name__ == "__main__":
    build()
