"""Compare one-shot snapshot latency and per-process peak RSS on macOS."""

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from scale import fixtures


def measure(binary, env):
    with tempfile.TemporaryFile() as output:
        start = time.perf_counter_ns()
        with subprocess.Popen([binary, "--once"], env=env, stdout=output) as process:
            _, status, usage = os.wait4(process.pid, 0)
            elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000
            process.returncode = os.waitstatus_to_exitcode(status)
            if process.returncode:
                raise SystemExit(f"{binary.name} exited with {process.returncode}")
        output.seek(0)
        lines = output.read().decode().splitlines()
    # Ages advance between launches and tied timestamps can change row order.
    content = sorted(re.sub(r"\d+s$", "<age>", line) for line in lines)
    return content, (elapsed_ms, usage.ru_maxrss / 2**20)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("python_build", type=Path)
    parser.add_argument("rust_build", type=Path)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("This benchmark uses macOS peak RSS units.")
    builds = [
        ("Python", args.python_build.resolve()),
        ("Rust", args.rust_build.resolve()),
    ]
    results = {name: [] for name, _ in builds}
    with tempfile.TemporaryDirectory() as temp:
        fixtures(Path(temp))
        env = dict.fromkeys(("HOME", "XDG_STATE_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "TMPDIR"), temp)
        env.update(PATH="/usr/bin:/bin", LANG="en_US.UTF-8")
        baseline = None
        for pair in range(11):
            order = builds if pair % 2 == 0 else reversed(builds)
            for name, binary in order:
                if not pair:
                    version = subprocess.check_output([binary, "--version"], text=True, env=env)
                    if not version.strip().endswith(f"({name})"):
                        parser.error(f"Expected the {name} executable")
                lines, sample = measure(binary, env)
                if baseline is None:
                    baseline = lines
                    if sum(line.startswith(("★ ", "● ")) for line in lines) != 400:
                        raise SystemExit("Expected 400 sessions")
                if lines != baseline:
                    raise SystemExit("Snapshot contents differ")
                if pair:
                    results[name].append(sample)
    for name, samples in results.items():
        times, peaks = zip(*samples)
        result = {
            "runtime": name,
            "runs": len(samples),
            "median_ms": round(statistics.median(times), 2),
            "median_peak_mib": round(statistics.median(peaks), 2),
        }
        print(json.dumps(result))


if __name__ == "__main__":
    main()
