use super::*;
use std::{io::Read, os::unix::fs::PermissionsExt, process::Stdio, thread};
use wait_timeout::ChildExt;

pub type Bounds = [i64; 4];

pub(super) fn tool(name: &'static str) -> &'static str {
    if cfg!(feature = "test-tools") {
        name.rsplit('/').next().unwrap()
    } else {
        name
    }
}

pub(super) fn which(name: &str) -> Option<String> {
    env::split_paths(&env::var_os("PATH")?)
        .map(|dir| dir.join(name))
        .find(|file| {
            file.metadata()
                .is_ok_and(|meta| meta.is_file() && meta.permissions().mode() & 0o111 != 0)
        })
        .and_then(|file| std::path::absolute(file).ok())
        .map(|file| file.to_string_lossy().into_owned())
}

fn capture(program: &str, args: &[&str], seconds: u64) -> Result<String> {
    let mut child = Command::new(program)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()?;
    // Drain both pipes while waiting so large pane lists cannot block tmux.
    fn drain(
        mut stream: impl Read + Send + 'static,
    ) -> thread::JoinHandle<std::io::Result<Vec<u8>>> {
        thread::spawn(move || {
            let mut bytes = Vec::new();
            stream.read_to_end(&mut bytes)?;
            Ok(bytes)
        })
    }
    let stdout = drain(child.stdout.take().unwrap());
    let stderr = drain(child.stderr.take().unwrap());
    let Some(status) = child.wait_timeout(Duration::from_secs(seconds))? else {
        let _ = child.kill();
        let _ = child.wait();
        bail!("{program} timed out");
    };
    let bytes = if status.success() { stdout } else { stderr }
        .join()
        .map_err(|_| anyhow!("Cannot read output"))??;
    let text = String::from_utf8_lossy(&bytes).trim().to_owned();
    if !status.success() {
        if text.is_empty() {
            bail!("{program} failed")
        }
        bail!("{text}")
    }
    Ok(text)
}

pub(crate) fn tm(args: &[&str]) -> Result<String> {
    capture("tmux", args, 5)
}
fn osa(args: &[&str], seconds: u64) -> Result<String> {
    capture(tool("/usr/bin/osascript"), args, seconds)
}
const SCREENS: &str = r#"
ObjC.import("AppKit")
const screens = $.NSScreen.screens
const top = screens.objectAtIndex(0).frame.size.height
const result = []
for (let i = 0; i < screens.count; i++) {
    const screen = screens.objectAtIndex(i)
    const id = ObjC.unwrap(screen.deviceDescription.objectForKey("NSScreenNumber"))
    const frame = screen.visibleFrame
    const x = frame.origin.x, y = top - frame.origin.y
    result.push([id, ObjC.unwrap(screen.localizedName),
                 ...[x, y - frame.size.height, x + frame.size.width, y].map(Math.round)])
}
JSON.stringify(result)
"#;
const TERMINAL_SCRIPT: &str = r#"on run argv
    tell application "Terminal"
        if (count argv) is 5 then set previousIDs to id of every window
        set agentTab to do script (item 1 of argv)
        activate
        if (count argv) is 5 then
            try
                set agentTTY to tty of agentTab
                repeat with candidate in windows
                    if (id of candidate) is not in previousIDs and (count tabs of candidate) is 1 then
                        if tty of selected tab of candidate is agentTTY then
                            set {x1, y1, x2, y2} to items 2 thru 5 of argv
                            set bounds of candidate to {x1 as integer, y1 as integer, x2 as integer, y2 as integer}
                            return "placed " & agentTTY
                        end if
                    end if
                end repeat
            end try
        end if
        return "opened " & (tty of agentTab)
    end tell
end run"#;
const FOCUS_SCRIPT: &str = r#"on run argv
    set targetTTY to item 1 of argv
    tell application "Terminal"
        repeat with candidate in windows
            repeat with agentTab in tabs of candidate
                if tty of agentTab is targetTTY then
                    if miniaturized of candidate then set miniaturized of candidate to false
                    set selected of agentTab to true
                    set frontmost of candidate to true
                    activate
                    repeat 8 times
                        if frontmost and (tty of selected tab of front window is targetTTY) then return "focused"
                        delay 0.05
                    end repeat
                    return "unfocused"
                end if
            end repeat
        end repeat
    end tell
end run"#;

pub fn displays() -> Vec<(i64, String, Bounds)> {
    let Ok(raw) = osa(&["-l", "JavaScript", "-e", SCREENS], 5) else {
        return vec![];
    };
    let rows: Vec<serde_json::Value> = serde_json::from_str(&raw).unwrap_or_default();
    rows.into_iter()
        .filter_map(|row| {
            let (id, name, x, y, r, b): (i64, String, i64, i64, i64, i64) =
                serde_json::from_value(row).ok()?;
            (r > x && b > y).then(|| (id, clean(&name), [x, y, r, b]))
        })
        .collect()
}

pub(super) fn focus_terminal(tty: &str) -> bool {
    osa(&["-e", FOCUS_SCRIPT, tty], 3).is_ok_and(|s| s == "focused")
}

pub(super) fn focus(pane: &str, picker: bool) -> bool {
    if !picker {
        let Ok(program) = tm(&["display-message", "-p", "-t", pane, "#{TERM_PROGRAM}"]) else {
            return false;
        };
        if program != "Apple_Terminal" {
            return true;
        }
    }
    tm(&["list-clients", "-t", pane, "-F", "#{client_tty}"])
        .is_ok_and(|tty| tty.is_empty() || (!tty.contains('\n') && focus_terminal(&tty)))
}

pub(super) fn window_name(name: &str) -> bool {
    name.strip_prefix("aw-").is_some_and(|id| {
        id.len() == 14
            && id
                .bytes()
                .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
    })
}

pub(super) fn terminal(name: &str, bounds: Option<Bounds>, shared: bool) -> Result<(bool, String)> {
    ensure!(window_name(name), "Invalid window ID");
    let socket = tm(&["display-message", "-p", "#{socket_path}"])?;
    let mux = which("tmux").context("tmux unavailable")?;
    let prefix = shell_words::join([mux.as_str(), "-S", &socket]);
    let command = if shared && private_tmux() {
        // Invalidate a late launch after cancellation. exec preserves the client PID.
        let token = Uuid::new_v4().simple().to_string();
        tm(&["set-option", "-g", "@aw_pending", &token])?;
        let condition = format!("#{{==:#{{@aw_pending}},{token}}}");
        format!(
            "exec {prefix} if-shell -F '{}' \"set-option -g @aw_viewer_pid $$ ; set-option -gu @aw_pending ; attach-session -t ={name}\"",
            condition
        )
    } else {
        format!("exec {prefix} attach-session -t '={name}'")
    };
    let coords = bounds
        .into_iter()
        .flatten()
        .map(|n| n.to_string())
        .collect::<Vec<_>>();
    let mut args = vec!["-e", TERMINAL_SCRIPT, &command];
    args.extend(coords.iter().map(String::as_str));
    let response = osa(&args, 60).map_err(|e| anyhow!("Terminal failed: {e}"))?;
    let (action, tty) = response.split_once(' ').unwrap_or((&response, ""));
    Ok((action == "placed", tty.into()))
}

fn web_link(text: &str) -> Option<&str> {
    let mut url = text.trim_end_matches(['.', ',', ';', '!', '>']);
    for (left, right) in [('(', ')'), ('[', ']'), ('{', '}')] {
        let excess = url
            .matches(right)
            .count()
            .saturating_sub(url.matches(left).count());
        for _ in 0..excess {
            let Some(shorter) = url.strip_suffix(right) else {
                break;
            };
            url = shorter;
        }
    }
    let (scheme, rest) = url.split_once("://")?;
    if !(scheme.eq_ignore_ascii_case("https") || scheme.eq_ignore_ascii_case("http"))
        || url
            .chars()
            .any(|c| c.is_whitespace() || c.is_control() || c == '\\')
    {
        return None;
    }
    let authority = rest.split(['/', '?', '#']).next()?.rsplit('@').next()?;
    let (host, port) = if authority.starts_with('[') {
        let (host, tail) = authority.strip_prefix('[')?.split_once(']')?;
        host.parse::<std::net::Ipv6Addr>().ok()?;
        (
            host,
            if tail.is_empty() {
                None
            } else {
                Some(tail.strip_prefix(':')?)
            },
        )
    } else {
        if authority.contains(['[', ']']) {
            return None;
        }
        authority
            .split_once(':')
            .map_or((authority, None), |(h, p)| (h, Some(p)))
    };
    if host.is_empty() || port.is_some_and(|p| p.parse::<u16>().is_err()) {
        return None;
    }
    Some(url)
}

pub(super) fn open_folder(cwd: &str) -> Result<()> {
    capture(tool("/usr/bin/open"), &["-b", "com.apple.Terminal", cwd], 5)
        .map_err(|_| anyhow!("Cannot open Terminal"))?;
    Ok(())
}

pub fn open_link(url: &str) -> Result<()> {
    let link = web_link(url).context("Invalid web link")?;
    capture(tool("/usr/bin/open"), &[link], 5).map_err(|_| anyhow!("Could not open link"))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_web_destinations() {
        for invalid in [
            "file:///tmp/test",
            "http:///path",
            "https://:80",
            "https://[bad]",
            "https://example.org/\nother",
            "javascript:open()",
        ] {
            assert!(web_link(invalid).is_none(), "{invalid}");
        }
        assert_eq!(
            web_link("https://example.org/a(b))."),
            Some("https://example.org/a(b)")
        );
        assert_eq!(
            web_link("HTTP://[::1]:3000/a?x=1&y=2"),
            Some("HTTP://[::1]:3000/a?x=1&y=2")
        );
    }

    #[test]
    fn window_ownership() {
        assert!(window_name("aw-0123ab6789ffff"));
        assert!(!window_name("aw-0123ab6789fff;"));
        assert!(!window_name("work"));
    }
}
