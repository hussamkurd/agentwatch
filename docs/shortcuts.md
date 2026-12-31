# AgentWatch keyboard shortcuts

[User guide](guide.md) · [Overview](../README.md)

**Start here.** Press `?` for help or `m` for actions in the dashboard. A fresh launch starts in one window. Reopening the dashboard reconnects to a surviving shared window. Press `Shift+W` to change the layout.

## Index

[1. Platform and keyboard](#1-platform-and-keyboard) · [2. Windows and displays](#2-windows-and-displays) · [3. Navigation and search](#3-navigation-and-search) · [4. Filters and attention](#4-filters-and-attention) · [5. Inspect and organize](#5-inspect-and-organize) · [6. Inside an agent](#6-inside-an-agent) · [7. Menus and forms](#7-menus-and-forms) · [8. Delegation and remote control](#8-delegation-and-remote-control) · [9. Mouse and command line](#9-mouse-and-command-line)

## 1. Platform and keyboard

AgentWatch currently targets **macOS**. The computer running AgentWatch determines which integrations are available. A Windows or Linux keyboard connected to a Mac can send the same shortcuts. When using a remote terminal, the window opens on the host running AgentWatch.

| Keyboard or host | How to send keys | Availability |
| --- | --- | --- |
| macOS | Use Control (⌃), Shift (⇧) and Return (↩). Use Control for the tmux prefix, not Command (⌘). | Tested host. Terminal automation may require permission. |
| Windows | Use Ctrl, Shift and Enter. Send the actual character shown for punctuation. | Native PowerShell and Command Prompt are unsupported. WSL has no verified support in this release. |
| Linux | Use Ctrl, Shift and Enter. The terminal must forward the keys. | Linux is unverified. The macOS Terminal, display picker, notifications and system link opener require macOS. |

| Task | Mac keyboard | Windows keyboard | Linux keyboard |
| --- | --- | --- | --- |
| Confirm selection | `Return` | `Enter` | `Enter` |
| Change layout | `⇧ W` | `Shift+W` | `Shift+W` |
| Choose the agent display | `⇧ O` | `Shift+O` | `Shift+O` |
| Toggle Changes | `⌃ B` then `v` | `Ctrl+B` then `v` | `Ctrl+B` then `v` |
| Open Terminal in focused Changes | `t` | `t` | `t` |
| Focus Changes | `⌃ B` then `→` | `Ctrl+B` then `→` | `Ctrl+B` then `→` |
| Return to the dashboard | `⌃ B` then `h` | `Ctrl+B` then `h` | `Ctrl+B` then `h` |
| Clear a text field | `⌃ U` | `Ctrl+U` | `Ctrl+U` |
| Move one page | `Page Up` / `Page Down` or `Fn+↑` / `Fn+↓` | `Page Up` / `Page Down` | `Page Up` / `Page Down` |
| Erase a character | `Delete ⌫` | `Backspace` | `Backspace` |

These columns describe what to press on each keyboard when controlling a supported host. Use an English input layout for letter shortcuts. Hold keys joined by **+** together. Release them before the next step marked **then**. Capital letters in the dashboard mean **Shift** plus the letter. For example, `d` marks a reply reviewed and `Shift+D` delegates work. If the terminal intercepts page keys, use `j` and `k`.

## 2. Windows and displays

Use these keys with focus in the list. Two windows can share one physical screen. For different content on separate displays, use extended displays.

| Key | Action |
| --- | --- |
| `Enter` | Open the selection beside the list by default. In two-window mode, switch the reusable agent window to this conversation. |
| `Shift+W` | Toggle one or two windows for this run. Choose a screen if prompted. Press Enter to open an agent. Toggle back to move the open agent beside the list and focus it immediately. |
| `o` | Open or reuse a separate Terminal window for this and subsequent sessions. |
| `Shift+O` | Choose a display for this and subsequent agents. With one screen, use a separate window on it. |
| `n` | Start an agent in the current layout. |
| `Shift+N` | Open a separate Terminal window and choose a new agent there. |
| `b` | Hide the side pane from the list. |
| `q` | Quit the dashboard. Managed agent processes stay in tmux. |

Press **m** to see the current Enter action and layout options. After **o** or **Shift+O**, clicking another row or pressing **Enter** switches the same window. **Shift+W** returns to the side pane. **Shift+N** leaves the layout unchanged. Closing a standalone window detaches its client. Exiting the agent itself ends the process.

## 3. Navigation and search

| Key | Action |
| --- | --- |
| `?` / `m` | Open help / actions for the selection. |
| `↑` or `k` / `↓` or `j` | Move up / down. |
| `Page Up` / `Page Down` | Move one page. |
| `/` then type then `Enter` | Search titles, local names, projects and tickets. |
| `/` then `Ctrl+U` then `Enter` | Clear a search. |
| `Esc` | Cancel editing. In the list, clear the filter text or quit if no search is active. |
| `f` | Refresh now. |

## 4. Filters and attention

| Key | Action |
| --- | --- |
| `Tab` | Cycle provider and status filters, including Need Attention in the main list. |
| `a` / `c` / `l` / `Shift+P` / `i` | All / Codex / Claude (lowercase L) / OpenCode / Antigravity CLI. |
| `Shift+G` | Group by status, project, ticket or agent. |
| `t` | Show decisions and unread replies in [Need Attention](guide.md#need-attention). |
| `Shift+T` | Toggle Auto in that tab. Auto waits while the reusable second window is attached. |
| `Shift+A` | Toggle macOS desktop notifications. |
| `!` | Jump to the latest available alert. |

## 5. Inspect and organize

| Key | Action |
| --- | --- |
| `Space` | Preview the latest available reply. |
| `v` | Inspect [session branches](guide.md#agent-context), checkout changes and recorded tests. |
| `Shift+J` | Open the unique ticket on the configured Jira site. |
| `Shift+U` | Show daily usage across providers. |
| `p` | Pin or unpin the selected session. |
| `e` | Edit its local name. Save an empty name to reset. |
| `d` | Mark the current reply revision reviewed for this run. |
| `y` / `n` in a confirmation | Approve or cancel hiding, closing or quitting with live sessions. Enter defaults to Cancel. |
| `x` / `Shift+X` | Archive an agent and its loaded subagents / the visible section. In Hidden, restore one row / the visible section. |
| `Shift+H` / `u` | Toggle hidden view / undo the last visibility change. |

## 6. Inside an agent

These sequences apply to agent panes in AgentWatch’s private tmux server. Press **Ctrl+B**, release both keys, then press the second key. In a custom tmux server, use its bindings to focus the dashboard. Use **Ctrl+B** then **h** to raise the Apple Terminal dashboard from a separate agent window.

| Sequence | Action |
| --- | --- |
| `Ctrl+B` then `v` | Toggle [Changes](guide.md#review-changed-files) in a local session, including outside Git. In a narrow window, open the list full size. |
| Click **Terminal** or press `t` in Changes | Open the session folder in macOS Terminal or a new tmux window over SSH. Type `exit` to close the shell. |
| `Ctrl+B` then `→` or `←` | Focus the sidebar on the right or return to the agent on the left. |
| Click a file or press `↑` / `↓` then `Enter` | Open a separate read-only Mac window with code colors and +/- markers. |
| Wheel or trackpad | Scroll the open patch. Use **Cmd+C** to copy selected text. |
| **Explain file** or `e` in a terminal patch | Request an [optional explanation](guide.md#explain-an-open-file) of the selected eligible file from the session model. |
| **Explain change** or `e` in Changes, with or without a PR | Refresh the session overview. |
| **Review & merge** or `Shift+M` | Confirm opening the conversation’s recorded PR in your browser. Review and merge on GitHub. |
| Click **Overview** or press `r` in Changes | Rerun the cached summary with `session-overview` enabled. Automatic summaries cover changed ★ patches after a turn finishes. |
| Red close button, `Cmd+W`, `q` or `Esc` | Close the Mac viewer. |
| Terminal patch | Wheel scrolls three lines in private tmux. Arrows move two lines, `k` / `j` one, page keys one page. `←` / `→` pan. |
| `q` or `Esc` in Changes | Close the patch or list. From a full-size list, close both in turn. |
| `Ctrl+B` then `h` or `Shift+H` | Return to the dashboard, preserve the agent and pause Auto. |
| `Ctrl+B` then `Shift+O` | Move the active side conversation to the chosen display and focus it. |
| `Ctrl+B` then `Shift+N` | Open the new-agent picker in Terminal. |
| `Ctrl+B` then `Shift+D` | Delegate from the active side session. |
| `Ctrl+B` then `q` | Return to the original shell. |

## 7. Menus and forms

| Where | Keys |
| --- | --- |
| Actions and displays | `↑` `↓` or `k` `j`, then `Enter`. A listed action shortcut or a one-digit screen number selects directly. `m`, `q` or `Esc` closes. |
| Help, preview, Git and usage | Scroll with arrows, `j`, `k` or page keys. Return with `Esc`, `q`, `Space` or `Enter`. |
| Search and rename | Type, `Backspace` to edit, `Ctrl+U` to clear, `Enter` to save, `Esc` to cancel. |
| Local agent (`n` or `Shift+N`) | Type `@co` or `@agy`, choose with `↑` / `↓` and accept with `Tab` or `Enter`. |
| Local folder | Start with `/`, `~/`, `./` or `../`. Choose with `↑` / `↓`, complete with `Tab` and launch with `Enter`. |
| New agent or job | In an empty field, `Tab` or `→` selects the next agent. `Shift+Tab` or `←` selects the previous one. Type a project or path, edit with `Backspace` or `Ctrl+U`, choose with `↑` / `↓`, then press `Enter`. `Esc` cancels. |
| Locked handoff | Change the agent with Tab or horizontal arrows. The project stays fixed. `Enter` continues, `Esc` cancels. |

## 8. Delegation and remote control

| Key or prompt | Action |
| --- | --- |
| `Shift+D` / `F12` | Delegate the selected task / delegate from the active side session or selection. |
| `Shift+M` | Start a separate remote job. In the picker press `←` from Claude for OpenCode. |
| Instructions | Enter `.` alone on a line to finish. |
| Job mode | `1` or `Enter` sends a read-only prompt. `2` copies the project read-only. `3` allows edits on a copy and returns a patch. `q` cancels. |
| Destination and approval | A blank destination cancels when prompted. Review the project for secrets before copying. Only `y` confirms sending. |
| `r` or `Shift+R` | Review the selected local Claude or Codex task. Press `y` to continue or `n` or `Esc` to cancel. Cancel is selected by default. Codex remote control applies to the whole host. In the Codex prompt, `Enter` resumes, `y` enables remote control and `q` cancels. |

## 9. Mouse and command line

| Input | Action |
| --- | --- |
| Click the open session’s row or empty sidebar space | Restore the full list. |
| Click a ticket / elsewhere on a row | Open Jira / open the session in the current layout. |
| Drag across agent output and release | Copy the selection to the macOS clipboard and tmux buffer, even when you start on a link. Paste with `⌘ V` in Terminal. |
| Click an HTTP or HTTPS link | Open the destination in your browser when you release the button. |
| `agentwatch --version` or `agentwatch -V` | Show the release number and active runtime. |
| `agentwatch --help` | Show public command options. |
| `agentwatch --once` | Print a snapshot and exit. |
| `agentwatch --hours 48` | Set the activity window to 48 hours. The default is 24. |

[Back to index](#index)
