# Native AgentWatch on macOS

Rust is the recommended runtime for AgentWatch 2.5.0. The Python build remains available for rollback. Both builds use the same [shortcuts](shortcuts.md#index), local session history, preferences and private tmux server. Run only one dashboard at a time.

## Build and launch

Use current stable Rust with Cargo, the Xcode command line tools, Git and tmux. Sign in to the agent CLIs you use. Run these commands from the repository root in a regular Terminal window outside tmux.

```sh
cargo build --release --locked --manifest-path rust/Cargo.toml --target-dir rust/target
./rust/target/release/agentwatch --once --hours 24
./rust/target/release/agentwatch
```

The executable runs without Python. Keep it in place while using the dashboard because tmux launches it again for agent windows and links. Terminal window placement and focus depend on macOS permissions. The native build targets macOS. Windows and Linux support is unverified.

## Python fallback

With Python 3.9 or later installed, build the fallback and optionally give it a distinct command. Check for an existing wrapper before installing.

```sh
python3 build.py
./dist/agentwatch --version
mkdir -p "$HOME/.local/bin"
if [ ! -e "$HOME/.local/bin/agentwatch-python" ] && [ ! -L "$HOME/.local/bin/agentwatch-python" ]; then
    install -m 755 dist/agentwatch "$HOME/.local/bin/agentwatch-python"
fi
```

### Switch back

Press **Ctrl+B**, then **h** in the agent pane to return to the list. Press **q** there, then start `./dist/agentwatch` or your usual Python launcher. Running agents remain in tmux. Both versions see changes to hidden sessions, pins and names. Switching versions preserves those changes.

The [Python build and updater](updating.md) remain separate. Rerun the Cargo build command to refresh the native executable after updating the source.

## Verify the native build

The test harness needs Python 3.9+ and tmux. Run the release build above first. These commands run Rust unit tests and exercise the release executable with synthetic sessions.

```sh
cargo test --locked --manifest-path rust/Cargo.toml --target-dir rust/target
AW_TEST_BINARY="$PWD/rust/target/release/agentwatch" python3 tests/snapshots.py
AW_TEST_BINARY="$PWD/rust/target/release/agentwatch" python3 tests/scale.py
```

For a direct comparison, append `dist/agentwatch` to the snapshots command after building the Python version from the same checkout.

Build a separate test executable for the interactive suites. The `test-tools` feature lets the harness replace the browser, clipboard and AppleScript commands with local stubs. Use this binary only for tests.

```sh
cargo build --locked --features test-tools --manifest-path rust/Cargo.toml --target-dir rust/target
AW_TEST_NATIVE="$PWD/rust/target/debug/agentwatch" python3 tests/run.py
```

The interactive tests run in temporary homes and isolated tmux servers. They simulate display selection and focus. Verify real window placement separately on the intended displays using **Shift+O**, **Enter** and **Shift+W**.

## Reproduce the benchmark

![AgentWatch 2.0.0 snapshot speed and memory comparison](performance.svg)

| Median across ten launches | Python 2.0.0 | Rust 2.0.0 | Reduction |
| --- | ---: | ---: | ---: |
| Time to print a snapshot | 136.32 ms | 15.80 ms | 88.4% |
| Peak resident memory per process | 20.66 MiB | 11.19 MiB | 45.8% |

The Rust release completed this workload **8.63× faster**. It starts as a compiled executable and loads the provider readers without starting a Python interpreter. This comparison measures the full command. It does not isolate the contribution of individual optimizations.

Run on macOS from the repository root with both toolchains available.

```sh
python3 build.py
cargo build --release --locked --manifest-path rust/Cargo.toml --target-dir rust/target
python3 tests/benchmark.py dist/agentwatch rust/target/release/agentwatch
```

The [benchmark](../tests/benchmark.py) creates the same 400 synthetic rows for both builds across five projects. It warms each build once, alternates the launch order for ten pairs, and checks snapshot content after normalizing seconds and sorting lines. Each `--once` runs in a fresh process. Elapsed time includes startup and output. Peak resident set size comes from macOS `wait4` for each process and is shown in MiB.

The chart reports the v2.0.0 run on one Apple Silicon Mac. The current fixture uses local OpenCode sessions in place of the former third provider. Hardware, storage, background activity and transcript sizes affect results. The benchmark excludes display rendering, agent processes and model inference. The separate [scale check](../tests/scale.py) exercises live navigation with 32 stand-in panes.
