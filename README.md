# AgentWatch

A macOS terminal dashboard for **Claude Code, Codex, Gemini CLI and Google Antigravity CLI**. See which session needs an answer, preview finished work and return to a running agent without hunting through Terminal windows.

[Install](#quick-start) · [Native Rust build](docs/rust.md) · [User guide](docs/guide.md) · [Shortcut index](docs/shortcuts.md#index) · [Keyboard by platform](docs/shortcuts.md#1-platform-and-keyboard) · [400-session test](#how-it-handles-a-busy-day)

![AgentWatch separates a refund decision from active background work and two replies ready for review](docs/screenshots/dashboard.png)

## How developers keep their focus

Imagine you're reviewing a checkout change while three other consoles are busy. Claude needs a refund policy decision. Gemini is still running a ranking check. Codex has finished the discount fix.

1. **Unblock the right task.** Read the question on `PAY-42` with **Space**. Open the console with **Enter** if you need to reply. Leave the ranking check running.
2. **Get back to your review.** Press **Ctrl+B**, release, then **h**. Type `/SHOP-28` and press **Enter**. Press **v** to check the branch, files and recorded test result before opening your editor.
3. **Keep the next interruption optional.** Pin the session with **p**. Leave notifications off during focused work, or enable them with **A** and jump to the latest alert with **!**.

The dashboard keeps the ticket, project and task together. A recorded background check or linked job keeps the parent active, so an early reply doesn't send you straight into review.

## Quick start

Use macOS, Git, Python 3.9+, tmux and at least one signed-in agent CLI. If needed, install Python and tmux with `brew install python tmux`. Start in a regular terminal outside tmux for the built-in pane shortcuts.

```sh
git clone https://github.com/hussamkurd/agentwatch.git
cd agentwatch
python3 build.py
./dist/agentwatch
```

Press **n** to choose a project and start an agent. Claude is selected first. Press **Tab** to change it. Already have sessions? Press **c** for Codex, **l** for Claude, **g** for Gemini CLI, **i** for Antigravity CLI or **a** for all.

![Codex filter with four sessions across projects and the selected checkout task](docs/screenshots/codex.png)

See the [agent context](docs/guide.md#agent-context) below each open console for recorded branches, checkout changes and the latest activity or reply.

Press **t** for [Need Attention](docs/guide.md#need-attention). Press **T** there to open the next pending session automatically after handling the current one and returning to the list.

AgentWatch starts in **one window** unless it reconnects to a shared agent window you left open. Press **Shift+W** to use a second window for agents. Choose a display when prompted. **Enter** then switches the same second window between sessions. Press **Shift+W** again to move the active agent beside the list and resume typing immediately.

Press **Shift+O** to choose a display and open the selected agent there, or **o** to use a separate window without choosing a display. Click another row or press **Enter** to switch agents in that same window. The display choice survives a dashboard restart when the shared window stays open.

In one-window mode, **Enter** opens the selected session beside the list. A live AgentWatch pane reconnects to its running process. A history entry uses the provider's resume command when possible.

![A Codex session with the compact AgentWatch sidebar on the left and a sample console on the right](docs/screenshots/split.png)

[Drag to copy](docs/guide.md#copy-agent-output) in either agent window. Click a web link to open it in your browser.

Click the open session’s row or empty sidebar space or press **Ctrl+B** then **h** for the full list. Press **q** from the list to return to your shell. Running agents stay in tmux.

With a compatible SSH helper, [delegate to OpenCode](docs/guide.md#delegate-to-opencode) using **D** for the selected task or **M** for a new one.

## Update an existing checkout

From a clean `main` branch, run `sh update.sh`. This fetches `origin/main`, fast-forwards your checkout and runs the full test suite before replacing `dist/agentwatch`. Restart the dashboard to use the new build.

See [updates, rollback and publishing](docs/updating.md) for verification steps and what to do if a test fails.

## How it handles a busy day

[The load check](tests/scale.py) passed with **400 rows across five projects**. It created 120 sample sessions per provider, 40 linked jobs and 32 live tmux panes backed by stand-in processes. It verified provider counts, search, reply preview, reconnection to the selected pane, process preservation, grouping and automatic refresh.

![A 400-row test dashboard with four decisions above active work](docs/screenshots/scale.png)

Run `python3 tests/scale.py` after building. This checks dashboard behavior with simulated records. It makes no model calls and doesn't measure the resources needed to run hundreds of models.

## Learn more

- [Full user guide](docs/guide.md) covers installation, daily use, recovery, Jira, alerts, token estimates, remote access, delegation and troubleshooting.
- [Shortcut sheet](docs/shortcuts.md) lists keys by where you're typing. Press **?** in the dashboard for built-in help.
- [Verification](docs/guide.md#verify) explains how to run the test suites locally.

Screenshots throughout this repository are rendered from live tmux captures using sample records, a temporary Git checkout and a simulated agent console. All ticket IDs, tasks and prices are examples.
