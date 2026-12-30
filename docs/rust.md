# Native AgentWatch on macOS

Build a separate executable to try the Rust dashboard alongside the default Python version. Both use the same [shortcuts](shortcuts.md#index), local session history, preferences and private tmux server. Run only one dashboard at a time.

## Build and launch

Use current stable Rust with Cargo, the Xcode command line tools, Git and tmux. Sign in to the agent CLIs you use. Run these commands from the repository root in a regular Terminal window outside tmux.

```sh
cargo build --release --locked --manifest-path rust/Cargo.toml --target-dir rust/target
./rust/target/release/agentwatch --once --hours 24
./rust/target/release/agentwatch
```

The executable runs without Python. Keep it in place while using the dashboard because tmux launches it again for agent windows and links. Terminal window placement and focus depend on macOS permissions. The native build targets macOS. Windows and Linux support is unverified.

## Switch back

Press **Ctrl+B**, then **h** in the agent pane to return to the list. Press **q** there, then start `./dist/agentwatch` or your usual Python launcher. Running agents remain in tmux. Both versions see changes to hidden sessions, pins and names. Switching versions preserves those changes.

The [Python build and updater](updating.md) remain separate. Rerun the Cargo build command to refresh the native executable after updating the source.

## Test the native build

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
