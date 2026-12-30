# AgentWatch 2.0.0

Monitor **Claude Code, Codex, OpenCode and Google Antigravity CLI** from one macOS terminal. Find the agent waiting for you, read its last reply, and press **Enter** to pick up the conversation.

[Quick start](#quick-start) · [Performance](#performance) · [User guide](docs/guide.md) · [Shortcut index](docs/shortcuts.md#index) · [Updates and rollback](docs/updating.md)

![AgentWatch separates a decision about a refund from active background work and two replies ready for review](docs/screenshots/dashboard.png)

## What you can do

| Goal | From the agent list |
| --- | --- |
| **Find what needs you** | Press **t** for Need Attention. Press **T** there to opt into automatic switching. Press **Space** to preview a reply. |
| **Resume without losing your draft** | Press **Enter** to focus the selected agent. AgentWatch reconnects to its live pane when available. |
| **Keep the list on one display** | Press **Shift+O** to choose the agent display. **Enter** switches the shared window. **Shift+W** returns the active pane to the list. |
| **Review a file while the agent works** | [Changes](docs/guide.md#review-changed-files) opens on the right in wide Git sessions. Click a file for its diff. **Ctrl+B** then **v** toggles the list. |
| **Understand the changes** | Read the branch and summary beneath the agent. Press **v** for Git changes and recorded test results. |
| **Organize related work** | Search with **/**, group with **Shift+G**, pin with **p**. **x** archives an agent and its loaded subagents. **u** undoes that batch. |
| **Copy output and open links** | Drag to copy in the agent console. Click an HTTP or HTTPS link to open it in your browser. |
| **Review remote access** | Press **r** on a local Claude or Codex session. Check the task, then press **y** to continue or **Esc** to cancel. Codex asks separately for host-wide access. |
| **Hand off work** | With a configured SSH helper, **Shift+D** delegates the selected task and **Shift+M** starts a separate job. [Review what gets sent](docs/guide.md#delegate-to-opencode). |

## Performance

The recommended build is now **native Rust**. It runs without Python and reads the same saved sessions, names, pins and hidden rows as the Python fallback.

![400-session snapshot benchmark. Rust took 15.80 ms versus 136.32 ms for Python and used 11.19 MiB versus 20.66 MiB of median peak resident memory.](docs/performance.svg)

On one Apple Silicon Mac, the Rust release printed a 400-session snapshot **8.63× faster** and used **45.8% less peak memory**. These are medians from ten runs per build after warm-up. The test measures the dashboard’s one-shot report, excluding live models and their memory. [Method and reproduction steps](docs/rust.md#reproduce-the-benchmark)

## Quick start

Use macOS with the Xcode command line tools, a current stable Rust toolchain, Git, tmux and at least one signed-in agent CLI. With Homebrew, install missing tools using `brew install rust tmux`.

```sh
git clone https://github.com/hussamkurd/agentwatch.git
cd agentwatch
cargo build --release --locked --manifest-path rust/Cargo.toml --target-dir rust/target
./rust/target/release/agentwatch --version
./rust/target/release/agentwatch
```

Start in a regular Terminal window outside tmux. Press **n** to choose a project and **Tab** to change agents. To filter existing sessions, use **c** for Codex, **l** for Claude, **Shift+P** for OpenCode, **i** for Antigravity or **a** for all. Press **?** for help.

[Install the shell command](docs/guide.md#optional-shell-installation) or [keep a Python fallback](docs/rust.md#python-fallback). Check `agentwatch --version` to see which build your shell runs.

## One window or two

One window is the default. **Enter** opens the selected agent beside the list. To return to the full list, release **Ctrl+B**, then press **h**. Press **q** from the list to exit. Running agents stay in tmux.

![A Codex session with the compact AgentWatch sidebar and a sample console](docs/screenshots/split.png)

Press **Shift+W** to use a second window, or **Shift+O** to choose its display and open the current session immediately. **Shift+N** creates an independent window without changing your usual layout. [Window controls by keyboard](docs/shortcuts.md#1-platform-and-keyboard)

## How it handles a busy day

The [interactive scale test](tests/scale.py) creates 360 synthetic provider sessions and 40 linked jobs across five projects. It checks searches, grouping, previews and refreshes, then reconnects to an existing pane and verifies that all 32 stand-in processes survived.

![A 400-row dashboard with four decisions above active work](docs/screenshots/scale.png)

[Run the native tests](docs/rust.md#verify-the-native-build) · [Update or roll back](docs/updating.md) · [Configure alerts, Jira and remote access](docs/guide.md)

Screenshots use sample sessions, a temporary Git checkout and simulated agent consoles.
