# AgentWatch 2.5.0 user guide

[Overview](../README.md) · [Shortcut index](shortcuts.md#index) · [Mac, Windows and Linux keyboards](shortcuts.md#1-platform-and-keyboard) · [Install](#build-and-run) · [Walkthrough](#review-a-codex-task) · [Remote access](#access-and-storage) · [Troubleshooting](#troubleshooting)

Track local Claude Code, Codex, OpenCode, Antigravity CLI and Mac mini jobs from a terminal on macOS. Sessions refresh every three seconds. The recommended Rust build needs tmux for interactive controls. Only the fallback and test harness require Python. Use the same CLI accounts and project directories you normally use. Only the agent you launch needs to be installed.

## Build and run

Use a current stable Rust toolchain, the Xcode command line tools, Git and tmux. With Homebrew, install missing dependencies using `brew install rust tmux`. Run your chosen agent CLI once to sign in. Start in macOS Terminal outside tmux.

```sh
git clone https://github.com/hussamkurd/agentwatch.git
cd agentwatch
cargo build --release --locked --manifest-path rust/Cargo.toml --target-dir rust/target
./rust/target/release/agentwatch --version
./rust/target/release/agentwatch
```

Expect `agentwatch 2.5.0 (Rust)`. Keep the executable in place while the dashboard runs. It starts itself again for agent windows, links and remote jobs. For a one-time report, add `--once --hours 48`. Use `--hours 48` alone for a longer interactive window. The default is 24 hours.

### Optional shell installation

Run these commands from the checkout after building. First check `command -v agentwatch`. If you already have a wrapper or symlink, [update its target](updating.md#update-the-native-build) to preserve local settings. The commands below install a new standalone copy.

```sh
mkdir -p "$HOME/.local/bin"
if [ ! -e "$HOME/.local/bin/agentwatch" ] && [ ! -L "$HOME/.local/bin/agentwatch" ]; then
    install -m 755 rust/target/release/agentwatch "$HOME/.local/bin/agentwatch"
fi
export PATH="$HOME/.local/bin:$PATH"
agentwatch --version
```

Keep the export line in your shell profile if needed. Examples below use `agentwatch`. Substitute `./rust/target/release/agentwatch` when running from the checkout. The [Python fallback](rust.md#python-fallback) can coexist under `agentwatch-python`. Quit the current list before switching versions.

## Local OpenCode and Antigravity

Press **Shift+P** for OpenCode. Select a local session and press **Enter** to resume it in its project using `opencode --session`. For a new session press **n** or **Shift+N**, then **Tab** twice from Claude. Install `opencode` on your PATH to launch it.

AgentWatch opens the local OpenCode database read-only. It skips archived sessions and shows the project, task and last update. Archiving a parent also hides its loaded subagents. **Space** previews up to 4,096 characters from the last visible text part when the latest message is an assistant reply. A completed reply marked `stop` appears as Review. Quiet means the stored message does not confirm completion. Where available, the row shows cumulative input and output tokens. Daily usage excludes these totals.

Press **i** for Google Antigravity CLI. To start Antigravity, press **n**, then **←** from Claude and choose a project. Click a saved conversation or press **Enter** to reopen it with `agy --conversation` in the selected layout.

AgentWatch reads Antigravity’s local CLI summary database for recent conversations with a local workspace. It displays the title, project, activity time and reported status. Idle does not imply an unread reply. Antigravity IDE history, full transcript previews and token counts are outside this integration. Install `agy` on your PATH to open conversations.

## Review a Codex task

The screenshots use fictional local sessions from an earlier version. See the shortcut index for current provider names and keys. To follow along, substitute a ticket or project of your own. If the list is empty, press **n**, choose an agent with **Tab**, type an existing project path and press **Enter**. Send a task in the agent prompt. Use **Ctrl+B** then **h** to see the list again.

![Dashboard showing a decision, active checks and ready replies](screenshots/dashboard.png)

### Agent context

On a wide dashboard, **@branch** appears beside the ticket when the conversation records a branch. The selected row shows recent session branches and the current checkout. Press **v** for file details and **Space** for the full available reply.

Open an agent with **Enter** or **o**. In the private AgentWatch terminal, a read-only strip follows the open agent even if you highlight another ticket. The first shows the ticket or provider, recorded branches and the checkout. The next one to three lines wrap the latest reply to the terminal width, keeping current activity visible. An ellipsis marks omitted text. Return with **Ctrl+B**, then **h**, and press **Space** to read the available reply. Without a reply, the strip shows activity or the task title. The dashboard refreshes the strip while it runs. Existing user-managed tmux sessions keep their own status bar.

**Session** lists up to three recent branches found in provider metadata or recorded Codex branch switches. **Checkout** covers shared files, including untracked names. Its line totals compare tracked text with HEAD. For each locally available session branch, **v** also compares committed changes from its common ancestor with the cached origin default branch, falling back to local main or master. It lists up to 20 committed paths per branch. A clean checkout can still have branch commits. Other people or agents may have changed the same files. AgentWatch never fetches a branch or attributes shared edits to one author.

### Review changed files

Open a local Git session in AgentWatch’s private terminal. **Changes** opens on the right when the agent has at least 112 columns available. You can keep typing in the conversation. **Ctrl+B** then **v** hides or shows Changes. In a narrower window the same shortcut opens a full-width list. The list refreshes about every three seconds. Outside Git, use **Ctrl+B** then **v** to open the panel manually. Delegated jobs have no sidebar.

**Click Terminal** or focus Changes with **Ctrl+B** then **→** and press **t**. A separate macOS Terminal opens in the session’s working folder, including a nested project folder. Over SSH, a new tmux window opens on the same host. Type `exit` to close the shell. The agent keeps running and both processes share the files. The shortcut works even when the file list is empty.

**Click a file** to open a separate Mac window while the agent stays visible. To use the keyboard, focus Changes with **Ctrl+B** then **→**, select a file with **↑** or **↓** and press **Enter**. The window shows the patch with context lines. A green **+** marks added lines and a red **−** marks removed lines. Code uses lightweight syntax highlighting. Scroll with the wheel or trackpad, select text and press **Cmd+C** to copy. Close with the red window button, **Cmd+W**, **q** or **Esc**.

The desktop viewer uses Swift from the Xcode command line tools. Over SSH or when Swift cannot launch, AgentWatch uses a tmux window. To request this view, launch with `AGENTWATCH_DIFF_VIEWER=terminal`. In AgentWatch’s private tmux, each wheel tick moves three lines. Arrows move two lines, **j** or **k** moves one and **←** or **→** pans horizontally.

| Indicator | How to read it |
| --- | --- |
| **CHANGES** | The branch currently checked out. A different branch recorded in the conversation appears under **Session**. |
| **Origin (cached)** | Compares commits with the last locally recorded `origin/<branch>`. Ahead means local commits, behind means origin has additional commits, and diverged means both have commits. A match can still have uncommitted edits. A missing reference leaves push status unknown. AgentWatch never fetches or pushes. |
| **W** | Working changes. Counts add the staged and unstaged edits, even when an edit reverses an earlier one. Open the diff to see each step. |
| **C** | Starred commits show the net change to confirmed session paths, even after a push. Other commits compare with cached origin. A file can have separate committed and working patches. |
| **★** | The session log contains a successful Claude edit or Codex patch for this file. Other agents may have changed the same file. An unmarked file has no confirmed edit in the available records. |
| **+ / −** | Within a priority group, files with more added and removed lines appear first. Green means fewer than 10 lines, yellow means 10–99 and red means at least 100. A question mark means the count is unavailable. |

**Review order.** Confirmed session files come first. Within each group, paths related to authentication, permissions, payments or migrations rank above ordinary implementation files. Documentation and support files follow, then tests and untracked files. A major committed edit can rank above a small working edit. Priority comes from file names and paths, so check the diff to judge actual risk.

Patches describe the shared checkout or the indicated commit range. A preview may be unavailable for a binary file, a link, an oversized file or a selection that changed before it opened.

### Review a conversation and its pull request

AgentWatch checks the conversation for successful file edits. It compares committed files with the recorded starting commit, or with the first-parent commit before the first confirmed write when a timestamp is available. Git must verify the baseline as an ancestor. Shell commands without recorded writes can leave files unattributed. Other people’s changes to a confirmed path can appear in its diff. If history is unavailable the sidebar says so. Individual log entries larger than 8 MiB are skipped.

A **recorded PR** comes from a creation result or explicit PR announcement in this conversation. The local GitHub origin must match. A conflicting branch, multiple candidates or a recorded closure can suppress the link. AgentWatch never queries GitHub for status. A recorded PR may have closed since the last message.

- **Explain change** or **e** in Changes reruns the overview for eligible session edits. It works with or without a PR. The first line asks what to check before merging and names the priority file. The fraction shows how many confirmed patches were included. Review skipped patches separately. A file with both committed and working changes counts once in the file count and twice in patch coverage. Existing cached summaries keep their wording until refreshed.
- **Review & merge** or **Shift+M** asks before opening the recorded link. Confirm with **y**. Review the current base, head and checks on GitHub. Only GitHub performs a merge you choose there.

### Explain an open file

The sidebar uses the session’s recorded model. Claude sessions use Claude Code and Codex sessions use Codex. The CLI receives a separate, tool-free request containing only the explanation instructions and eligible patches. It never resumes the conversation. An unknown model or unsupported agent leaves the viewer local. Automatic explanations only include **★** entries. If there are no confirmed edits, a local Git overview counts checkout and committed entries without sending a request. AgentWatch never switches providers on failure.

**Overview** keeps the last summary visible while the agent works. After a turn completes, AgentWatch checks the actual patches and requests a new summary only when the evidence changes. Reopening the same sidebar or editing unrelated files reuses the saved result. Click the **Overview** heading or press **r** in Changes to rerun it manually. In the dashboard, **r** still controls remote access.

**Explain file** is optional. Opening a file displays its code. Click the button or press **e** in a terminal patch for a one-file explanation. Closing the viewer cancels a pending request. This explicit action can send an unmarked file’s patch to the session provider even when the author is unknown. The same size and secret checks apply.

Sign in to the corresponding CLI and set one value in `~/.config/agentwatch/explain-change`. An absolute `XDG_CONFIG_HOME` replaces `~/.config`.

| Setting | Behavior |
| --- | --- |
| `off` or missing | Local viewing only |
| `session` | Manual file explanations for Claude and Codex |
| `session-overview` | Also summarize completed changes automatically |
| `codex` or `codex-overview` | Legacy equivalents restricted to Codex sessions |

The overview shows how many session entries it included. It checks up to 24 candidate entries, with a five-second collection budget and a 64 KiB patch limit. AgentWatch stores the last overview and a change fingerprint in `$XDG_STATE_HOME/agentwatch/overviews` (normally `~/.local/state/agentwatch/overviews`). The cache contains no raw patch or transcript. Its summary can mention code and filenames. If a request fails, use **r** to retry.

**Privacy.** This setting applies across projects. A star identifies a file the session edited. Git can include edits made by others in that same file. Patches may include staged and unstaged edits, local commits or the entire contents of new files. Common secret paths, likely credentials and oversized patches are skipped. Filters can miss secrets. Use `off` for material that must stay local.

### Need Attention

Press **t** or cycle with **Tab** to see decisions and unread replies together. Each session appears once. Decisions come first, including blocked tools and failed turns. Hidden sessions stay out. Use **/** to narrow the queue, **Space** to preview and **Enter** to open the selected session.

**T** turns Auto on or off in this tab. Auto starts off. When enabled, it opens the selected session in the current layout. Respond there, then return with **Ctrl+B**, then **h**. Returning with this shortcut turns Auto off so the list keeps focus. Press **T** to resume. Returning alone leaves a pending request in the queue. For a finished reply, return and press **d** to mark that revision reviewed.

Auto waits when the queue is empty. It never types or approves a request. Switch it off with **T** to choose manually. Searching, leaving the tab or a failed open also turns it off.

### Example

**1. Decide what needs attention.** In this example, the refund question can block another task. Highlight `PAY-42` and press **Space** to read it. Close the preview with **Esc**. Press **Enter** to answer in the session. Leave `API-87` running while its check finishes. The indented verification job under `CAT-13` is still working too.

**2. Narrow the list.** Press **c** to see Codex only. In this example the checkout fix has a completed turn and the other three sessions are quiet. Quiet means there is no clear current activity signal. Treat it as a reason to check the session if its state matters.

![Four Codex sessions, with SHOP-28 selected](screenshots/codex.png)

Press **a** to include all providers. Press **/**, type `SHOP-28` and press **Enter** to apply the search. Check that the selected row says `storefront`. The footer shows the session ID and branch so you can distinguish similar tasks.

![Search results for SHOP-28 with branch and token count](screenshots/search.png)

**3. Read the reply.** Press **Space**. The sample answer says that a large discount cannot make the order total negative. Look for that specific edge case during review.

![Codex reply about checkout discounts and two passing tests](screenshots/preview.png)

**4. Check the files.** Press **Esc**, then **v**. The first status column shows staged changes and the second shows working tree changes. Here `.M` means an unstaged edit to `checkout.py` and `A.` means a staged addition of `test_checkout.py`. If multiple agents share a directory, verify who changed each file before committing.

![Git panel showing feature/storefront and two changed files](screenshots/git.png)

**5. Follow up or finish.** Close the panel and press **Enter** to ask Codex a follow-up. Click the open session’s row or empty sidebar space to return. For extra room use **o** from the list. After reviewing a ready reply, press **d**. This changes your local review state without merging code or changing Jira.

![Compact sidebar beside the simulated Codex console](screenshots/split.png)

Clear the query with **/**, **Ctrl+U**, **Enter**. Use **G** to group by project when reviewing work across repositories. Press **q** from the list to leave.

## Find the next session

In All and provider tabs, **[3]** beside a session title means three linked subagents are folded into that row. Subagents created after you hide a session stay folded under it in Hidden. Passive helper completions stay out of Need Attention and Auto. Search can still find individual helpers. Sessions awaiting input stay visible. The unlinked count covers verified consultation batches without a unique recorded parent. A shared folder or title alone never groups sessions.

Press **m** for actions on the highlighted row or **?** for help. Use the arrow keys and Enter in the menu, or press a listed shortcut. Escape cancels.

| Key | Action |
| --- | --- |
| Space | Preview the last recorded assistant reply. Use the arrow keys to scroll. |
| `/` | Search by title, local name, project or ticket. Clear with Ctrl+U and Enter. |
| `G` | Cycle through status, project, ticket and agent groups. |
| `e` and `p` | Rename locally or toggle a pin. Clear the name to restore the original label. |
| `v` | Inspect Git changes in the selected checkout. |
| `U` | View today's recorded token usage and configured estimates. |
| `A` and `!` | Toggle desktop alerts or jump to the latest alerted session. |

![Actions available for the selected checkout task](screenshots/actions.png)

Requests for input, blocked tools and reported failures come first. Within a priority, pins precede recent interactions. Linked jobs appear beneath their source in status view. Other groupings nest them only when they share the same group. When a filter removes the parent, matching jobs remain visible. A running job keeps its parent active even when the job is hidden. Open the job to retrieve results. Refreshing the list never contacts the SSH host.

Alerts are off by default. When enabled, AgentWatch sends generic macOS notifications for new attention and completion transitions while monitoring the list. The first refresh sets a baseline. Hidden sessions do not trigger alerts. macOS notification settings may prevent delivery.

## Start work

| In the list | Action |
| --- | --- |
| `n` | Pick an agent and project for the current layout |
| `N` | Open Terminal immediately and choose an agent and project there |
| `D` | Delegate the selected session’s task with its project locked |
| `M` | Choose a project for a separate new remote job |
| Enter or click a row | Open that session in the current layout |
| `o` | Use a separate Terminal window for the selected and subsequent sessions |
| `W` | Switch between one window and a reusable second window |
| `O` | Choose a display for the selected and subsequent sessions |
| `r` or `R` | Confirm remote control for local Claude or Codex |
| `f` | Refresh the list now |

**A fresh launch starts in one window.** If you quit the dashboard while its shared agent window is open, relaunching on the private server reconnects to that window. Independent windows stay separate. Press **Shift+W** in the list to enable two windows, choosing a display if prompted. On a single screen you can use both windows on the same desktop. Press **Enter** to open a session or **n** to start one. Subsequent choices reuse the second window. Press **Enter** on a row to bring its Terminal tab forward for typing, even when that conversation is already open. Moving the highlight or refreshing the list leaves keyboard focus alone. If macOS cannot confirm focus, click the agent window before typing. While it is attached, Auto waits to avoid replacing a conversation while you type. You can still switch manually.

Closing the agent window leaves the dashboard in two-window mode. Click another row or press **Enter** to reopen it on the chosen display if available. Press **Shift+W** to return to one window, even while the second window is opening or after it closes. The dashboard moves the open conversation beside the list and focuses it immediately, preserving your draft. The **Return to side pane** action in the **m** menu does the same. Both **o** and **Shift+O** enable two windows immediately. Click another agent’s name or press **Enter** to switch that window to the new conversation. Press **m** to see the current Enter action and change the layout. **Shift+N** opens an independent picker without changing the layout.

To watch the list on one screen and work on another, highlight a session and press **Shift+O**. Pick a display with the arrow keys and press **Enter**. Press **Esc** to cancel. The picker shows usable sizes and coordinates so you can distinguish displays with identical names. The display choice survives a dashboard restart when the shared window stays open.

AgentWatch moves only the newly opened Terminal window. The list stays in place and continues refreshing. With one display or a disconnected target, the session opens in a regular window. macOS may adjust window bounds to fit the menu bar, Dock and Terminal character grid. Use extended displays to see different content on each screen. Screen names and positions are read from macOS on demand and never saved in the project.

The **n** and **Shift+N** pickers start with Claude. Type `@` and part of a name, such as `@co` for Codex or `@agy` for Antigravity. Use **↑** or **↓** and accept with **Tab** or **Enter**. You can still cycle agents with **←** or **→**, or **Tab** in an empty field.

Type a project name to filter known folders. Start a path with `/`, `~/`, `./` or `../` to see matching folders. Select a folder and press **Tab** to complete it. Press **Enter** to start in the selected folder or **Esc** to cancel. Allow macOS Terminal automation when prompted if you want standalone windows.

To move the active side pane to a display, press **Ctrl+B**, release, then **Shift+O**. From the list use **Shift+O** directly. When typing in the agent pane, press **Ctrl+B**, release, then **Shift+N** for a new window or **Shift+D** for delegation. Ordinary letters stay in your prompt. Click the open session’s row or empty sidebar space or press Ctrl+B then h to return to the full list. Closing a standalone Terminal window detaches its tmux client. Exiting the agent ends the process. AgentWatch sets its bindings only when it creates a private tmux server. In an existing tmux session, use its pane navigation to focus the dashboard first.

## Return to your shell

Press **q** from the list to return to your original shell. **Escape** clears an active search first and quits when search is clear. From the side agent, press **Ctrl+B**, release, then **q**. Running agents stay in tmux. **Ctrl+B** then **h** returns to the list instead. These prefix shortcuts apply to the private AgentWatch dashboard. When you start inside your own tmux session, quit from the list.

## Recover running work

Launch outside tmux to use AgentWatch’s private `agentwatch-live` server. Only one private dashboard can be attached at once. Quit with q, launch again and select a live row to reconnect to the same process. A history row resumes a saved conversation when possible. Closing a standalone window detaches its client. For a window opened before this update, close that Terminal window first so its session can move into the sidebar.

Only tagged panes on the private server can be recovered. An older untagged server, an external tmux server or a process that has exited cannot be matched this way. New Codex and Antigravity agents assign their own conversation IDs. A live pane without a confirmed ID may appear separately from the saved thread. Use the live row to return to its terminal and the saved thread to delegate its original task.

## Review and organize

Hiding a tree or section, closing a side pane and quitting with live sessions open a confirmation. **Enter** defaults to Cancel. Use **y** to proceed or **Esc** to cancel. Returning to the list with **Ctrl+B** then **h** preserves running agents, raises the dashboard in Apple Terminal and pauses Auto. In other terminals you may need to raise the dashboard window yourself.

- Use arrows or j/k to move, Tab to filter, and a/c/l/P/i for all, Codex, Claude, OpenCode or Antigravity CLI. Use f to refresh and q to quit.
- ★ marks recent interactions within the selected time window, 24 hours by default. Token counts are cumulative when available and include cached input. Recorded pending checks and nested agents keep parents active. Missing completion records can leave stale activity.
- Use d to mark the displayed revision reviewed until the dashboard closes. Press **x** to hide the selected agent and all its loaded subagents, including nested agents and linked jobs outside the current search or filter. **Shift+X** hides the visible section. **Shift+H** shows hidden rows, where **x** restores one row. Press **u** once to undo the whole action. Previously hidden agents stay hidden. These actions leave the conversation and running agent alone.

### Copy agent output

In the side pane or separate agent window, drag across the text and release to copy it. Paste with **Command+V** in macOS Terminal. The selection also remains in the tmux paste buffer. Selecting a link copies its displayed text. Click without dragging to open an HTTP or HTTPS link, including a labeled hyperlink.

Start AgentWatch outside tmux for these gestures. Its private server reserves the primary mouse button for selection and links, including when the agent requests mouse input. Use the keyboard for agent controls. If you launch inside your own tmux session, your existing mouse and clipboard bindings apply.

### Jira and links

Set your own Jira site before launching. Use the site base URL without a ticket path.

```sh
export AGENTWATCH_JIRA_URL="https://jira.example.org"
agentwatch
```

Press **J** or click a ticket to open its browse page. AgentWatch infers the key from the title, prompt, folder or branch. It needs one unambiguous key. The dashboard status describes agent activity independently of the Jira workflow. Click another session’s name to switch directly. Click the open session’s row or empty sidebar space to restore the full list.

## Interpret the evidence

Activity, preview and test results use the last 256 KiB of a supported local session log. A long answer or a missing log can make the preview unavailable. Tool output and reasoning are excluded. Test labels reflect recorded commands and outcomes. AgentWatch does not run your tests. Git reports the shared checkout, including untracked file names. Line totals cover tracked text changes against HEAD.

Usage covers local calendar days. It uses up to 8 MiB per log and excludes unsupported or untimed events. Treat totals as partial. The daily view is independent of list filters. Row totals remain cumulative. To see estimates, set a blended USD price per million tokens for each provider you use. For example, with **illustrative rates only**, you could run the following command.

```sh
export AGENTWATCH_USD_PER_MILLION='{"Claude":3.5,"Codex":2}'
agentwatch
```

![Daily usage with partial coverage and example rates](screenshots/usage.png)

The example records 68,770 tokens across three providers. A dash on a session means usage is unavailable. Rates are local estimates. They do not model per-model tiers, actual invoices or subscription limits. Missing rates leave costs unknown.

## Access and storage

### Control a local session

Select a local Claude or Codex session and press **r** or **Shift+R**, or choose **Remote control** from **m**. Check the task and provider. Press **y** to continue or **n** or **Esc** to cancel. **Enter** selects the highlighted option, which starts on **Cancel**. OpenCode, Antigravity and Mac mini jobs do not support this action. Follow the provider's pairing or sign-in instructions for your phone or browser. Keep pairing codes private. Remote Control runs on this Mac. Codex requires a separate host-wide decision and optional pairing. Closing the pane leaves an enabled daemon running. Use `codex remote-control stop` to stop it. A Claude session resumes with Remote Control enabled.

### Hand work to another machine

This optional integration needs a separately installed compatible delegation helper and a trusted SSH host with the chosen agent available. The helper is outside this repository. Local monitoring works without it.

![Handoff from the selected Codex task to OpenCode with the project locked](screenshots/handoff.png)

Press **D** to see the source session, project and task. Tab changes only the remote agent. Enter opens a handoff in that project. Add instructions and enter a single dot on its own line, or enter just the dot to use the displayed task. The remote prompt includes the displayed task and your additions. The source session ID and transcript stay local. The remote result is a separate job linked to that session.

AgentWatch looks for the `delegate-ssh` skill in `~/.agents/skills` or `~/.claude/skills` and falls back to the older `delegate-mac-mini` helper. Use `DELEGATE_HOST` or enter a trusted SSH destination when asked. Check the destination before confirming. New SSH jobs remember it for retries. A project copy is optional and may include secrets. Edit mode returns a patch for manual review. Check the form warnings before allowing access.

For a separate task, press **M** and select the project yourself. For example, use **D** to review the selected checkout fix on a second machine and **M** to investigate an unrelated build failure.

#### Delegate to OpenCode

Install a version of `delegate-ssh` that supports `check --agent opencode` and `start --agent opencode`. The older Mac mini helper cannot run these jobs. On the trusted destination, install OpenCode, configure its default provider and confirm `opencode` is on the SSH session's PATH. The helper checks the executable before transferring files. Provider authentication happens when the job runs.

1. Press **D** on a session or **M** for an independent task. From the default Claude selection, press **←** once for OpenCode. With **M**, choose your project too.
2. Press **Enter**, add your instructions and finish with a single dot on its own line.
3. Choose **1** for the prompt alone, **2** to let OpenCode read a copy, or **3** for edits to a copy. The compatible helper disables project configuration and shell access. Tool permissions depend on the trusted host's configuration. Check the files and destination before answering **y**.
4. Find the job under **All** or **Mini**. Reopen it to collect results or retry a connection failure on the original host. A failed run shows **Stopped**. Review any patch manually.

Local OpenCode sessions use the installed CLI directly. Only delegated jobs require the SSH helper.

### Local data

AgentWatch checks `~/.codex`, `~/.claude` and `~/.gemini/antigravity-cli`. OpenCode uses `$XDG_DATA_HOME/opencode/opencode.db`, defaulting to `~/.local/share/opencode/opencode.db`. Set `CODEX_HOME` or `CLAUDE_CONFIG_DIR` before launch for custom locations. AgentWatch reads local CLI metadata and logs. It stores local names, pins, alert settings, visibility and interaction times in `$XDG_STATE_HOME/agentwatch/hidden.sqlite` and job summaries under `mini/`, defaulting to `~/.local/state/agentwatch`. Keep this directory private.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Missing session | Press **a**, clear search, check **H** for hidden rows and refresh with **f**. Check the CLI account, log directory and `--hours` setting. |
| Side pane stays open | Release Control and B before typing lowercase **h**. Click the open session’s row or empty sidebar space, or press **b** with focus in the list. Inside custom tmux, use your own pane navigation. |
| **N** or **D** types a letter | The agent has focus. Use **Ctrl+B** then **Shift+N** or **Shift+D** on the private server. |
| No standalone window | Check macOS Automation permission for the calling app to control Terminal. Verify that the executable still exists at the launch path. |
| Delegation cannot start | Select a source with a task and valid project directory. Verify the external helper and SSH destination. Use the saved thread if the live pane lacks an ID. |
| A job appears stuck | Check the actual console for an unfinished tool or missing completion event. Refresh with **f**. Archiving only changes visibility. |
| A second dashboard cannot attach | Return to the first dashboard and quit with **q**. Relaunch from a regular shell. |
| Git or preview is empty | Confirm the directory is a Git checkout and the local session log has a recent answer. Some provider events lack this information. |

## Update or uninstall

Quit the dashboard with **q** from the list. Follow the [update and rollback guide](updating.md) for your runtime. Confirm the result with `agentwatch --version`. To uninstall, remove only the executable you installed and any shell configuration you added for it. Local state remains in the directory described above. End any running agents and remote services separately when finished.

## Verify

For Rust, follow the [native verification instructions](rust.md#verify-the-native-build). The [snapshot benchmark](rust.md#reproduce-the-benchmark) compares time and memory across both builds.

To test the Python fallback separately, run the following from the repository root.

```sh
python3 build.py
PYTHONPATH=src python3 -m unittest discover -s tests
python3 tests/snapshots.py
python3 tests/run.py
python3 tests/scale.py
```

Run the tests on macOS with tmux available. The snapshot test accepts a reference executable as an optional argument. The integration suites use temporary homes, private tmux servers and simulated agents, browser, Terminal automation and delegation. They never require a provider login.


The scale test creates 360 synthetic provider sessions and 40 linked jobs across five projects. It checks all four provider filters, searches for one reply, opens an existing pane, compares the 32 stand-in process IDs before and after, cycles through all groupings and waits for a new decision to appear automatically.

![Large test fixture with 400 rows](screenshots/scale.png)
