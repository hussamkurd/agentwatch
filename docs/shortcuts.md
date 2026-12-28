# AgentWatch keyboard shortcuts

[User guide](guide.md) · [Overview](../README.md)

Uppercase letters mean **Shift** plus the letter. For example, **d** marks a review and **D** starts a handoff. Plain keys below assume focus is in the list. If the cursor is in an agent prompt, use the [side console shortcuts](#side-console) first.

## List

| Key | Action |
| --- | --- |
| `?` / `m` | Show help / open actions for the highlighted session |
| `↑` `↓` or `k` `j` | Move up or down |
| `Page Up` / `Page Down` | Move one page |
| `/` | Search title, local name, project or ticket. Type the query, then press Enter |
| `/` → `Ctrl+U` → `Enter` | Clear the search |
| `Tab` | Cycle filters, including Need Attention |
| `t` | Show decisions and unread replies in [Need Attention](guide.md#need-attention) |
| `T` | Toggle Auto in Need Attention. Return to the list after handling a request to advance |
| `a` / `c` / `l` / `g` | All / Codex / Claude (lowercase L) / Gemini |
| `G` | Cycle status → project → ticket → agent |
| `r` | Refresh immediately |
| `Enter` / `o` | Open the highlighted session beside the list / in a standalone Terminal window |
| `O` (Shift+O) | Choose a connected display for the agent and keep monitoring here |
| `n` / `N` | Start a new agent beside the list / in a new Terminal window |
| `b` | Hide the side console when the list has focus |
| `Space` | Preview the latest recorded answer |
| `v` | View [session branch comparisons](guide.md#agent-context). Inspect the checkout and recorded test evidence |
| `J` | Open the unique ticket on your configured Jira site |
| `U` | Open daily token usage across providers |
| `A` / `!` | Toggle macOS alerts / jump to the latest alert |
| `p` / `e` | Toggle pin / edit local name. Save an empty name to reset |
| `d` | Mark a review row reviewed for this revision during this dashboard run |
| `x` / `X` | Archive one row / its visible section. In hidden view, restore instead |
| `H` / `u` | Toggle hidden view / undo the last visibility change |
| `D` / `M` | Delegate this session's task / create a separate remote job. Press ← from Claude for OpenCode |
| `R` | Open the remote control flow for Claude or Codex on this Mac |
| `Esc` | Clear a search. With no search, exit the list |
| `q` | Quit the dashboard and return to the original shell |

## Side console

On the private AgentWatch server, hold **Control**, tap **B**, release both keys, then press the second key. Do not type a plus sign. Inside an existing tmux server, use its bindings to focus the list first.

| Prefix | Then | Action |
| --- | --- | --- |
| `Ctrl+B` | `h` | Hide the side pane and expand the list |
| `Ctrl+B` | `N` | Open the new-agent picker in Terminal |
| `Ctrl+B` | `D` | Delegate from the side session |
| `Ctrl+B` | `q` | Return to your original shell |

Clicking the sidebar also restores the list. In the full list click a ticket to open Jira or click elsewhere on a row to open the session. In a managed agent pane click a supported web link to open it. Close a standalone window to detach. Exiting the agent itself ends its process.

## Menus and forms

| Where | Keys |
| --- | --- |
| Actions | `↑` `↓` or `k` `j`, then `Enter`. A listed shortcut also works. `m`, `q` or `Esc` closes |
| Help, preview, Git, usage | Scroll with arrows, `j` `k` or page keys. Return with `Esc`, `q`, `Space` or `Enter` |
| Search or rename | Type, `Backspace` to edit, `Ctrl+U` to clear, `Enter` to save or `Esc` to cancel |
| New agent or new job | `Tab` or `→` for next agent, `Shift+Tab` or `←` for previous. Type a project or path, use `↑` `↓`, then `Enter`. `Esc` cancels |
| Locked handoff | Change only the agent with Tab or arrows. `Enter` continues, `Esc` cancels |
| Remote instructions | Enter a single `.` on its own line to finish writing instructions |

![Session actions menu with keyboard hints](screenshots/actions.png)
