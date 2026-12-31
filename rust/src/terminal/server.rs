use super::*;
use host::{tool, which};
use std::{
    fs::{File, OpenOptions, TryLockError},
    io::{self, Write},
    os::unix::fs::DirBuilderExt,
};

const SERVER: &str = "agentwatch-live";

pub(super) fn private_tmux() -> bool {
    let tmux = env::var("TMUX").unwrap_or_default();
    let socket = tmux.rsplitn(3, ',').last().unwrap_or_default();
    Path::new(socket).file_name().is_some_and(|n| n == SERVER)
}

fn mouse_setup() -> Result<()> {
    let ui =
        "#{||:#{@aw_home},#{||:#{@aw_changes_owner},#{||:#{@aw_full_owner},#{@aw_diff_owner}}}}";
    tm(&["set-option", "-g", "mouse", "on"])?;
    tm(&["set-option", "-g", "word-separators", " "])?;
    tm(&["set-option", "-s", "copy-command", tool("/usr/bin/pbcopy")])?;
    tm(&[
        "bind-key",
        "-n",
        "MouseDown1Pane",
        "if-shell",
        "-F",
        "-t",
        "=",
        ui,
        "select-pane -t = ; send-keys -M",
        "select-pane -t =",
    ])?;
    tm(&[
        "bind-key",
        "-n",
        "MouseDrag1Pane",
        "if-shell",
        "-F",
        "-t",
        "=",
        &format!("#{{||:{ui},#{{pane_in_mode}}}}"),
        "send-keys -M",
        "copy-mode -M",
    ])?;
    // Some curses versions cannot report wheel-down. Send one key per tick in diffs.
    let wheel_up = r##"if-shell -F "#{||:#{alternate_on},#{pane_in_mode},#{mouse_any_flag}}" { send-keys -M } { copy-mode -e }"##;
    for (event, key, fallback) in [
        ("WheelUpPane", "F6", wheel_up),
        ("WheelDownPane", "F7", "send-keys -M"),
    ] {
        tm(&[
            "bind-key",
            "-n",
            event,
            "if-shell",
            "-F",
            "-t",
            "=",
            "#{&&:#{@aw_diff_owner},#{==:#{pane_in_mode},0}}",
            &format!("send-keys -t = {key}"),
            fallback,
        ])?;
    }
    // Keep the link in a pane option. Only the numeric pane ID reaches the shell.
    let command = format!(
        "{} --open-pane-link #{{pane_id}}",
        shell_words::quote(&exe()?)
    );
    let url = "#{?mouse_hyperlink,#{mouse_hyperlink},#{mouse_word}}";
    let action = format!(
        r##"if-shell -F "#{{m/ri:^https?://,{url}}}" {{ set-option -pF -t = @aw_link "{url}" ; run-shell -b {} }}"##,
        shell_words::quote(&command)
    );
    tm(&[
        "bind-key",
        "-n",
        "MouseUp1Pane",
        "if-shell",
        "-F",
        "-t",
        "=",
        ui,
        "send-keys -M",
        &action,
    ])?;
    Ok(())
}

fn configure(home: &str) -> Result<()> {
    mouse_setup()?;
    tm(&["set-option", "-g", "status", "3"])?;
    tm(&[
        "set-option",
        "-g",
        "status-format[1]",
        "#[bg=colour24,fg=white,bold] #{P:#{@aw_branch}}",
    ])?;
    for (index, name) in FOOTER.iter().enumerate().skip(1) {
        tm(&[
            "set-option",
            "-g",
            &format!("status-format[{}]", index + 1),
            &format!("#[bg=colour235,fg=white] #{{P:#{{{name}}}}}"),
        ])?;
    }
    let settings = " AGENTWATCH_USD_PER_MILLION AGENTWATCH_JIRA_URL DELEGATE_HOST DELEGATE_USER DELEGATE_SSH_KEY CODEX_HOME CLAUDE_CONFIG_DIR XDG_STATE_HOME PATH";
    if !tm(&["show-options", "-gv", "update-environment"])?.contains("AGENTWATCH_USD_PER_MILLION") {
        tm(&["set-option", "-ag", "update-environment", settings])?;
    }
    tm(&["set-option", "-p", "-t", home, "@aw_home", "1"])?;
    let window = tm(&["display-message", "-p", "-t", home, "#{window_id}"])?;
    for key in ["h", "H"] {
        tm(&[
            "bind-key",
            key,
            "select-window",
            "-t",
            &window,
            r"\;",
            "select-pane",
            "-t",
            home,
            r"\;",
            "send-keys",
            "-t",
            home,
            "F8",
        ])?;
    }
    tm(&[
        "bind-key",
        "v",
        "if-shell",
        "-F",
        "#{@aw_agent}",
        &format!("set-option -p @aw_changes_toggle 1 ; send-keys -t {home} F9"),
        r##"if-shell -F "#{||:#{@aw_changes_owner},#{@aw_full_owner}}" "send-keys q""##,
    ])?;
    for (key, action) in [("D", "F12"), ("O", "F11")] {
        tm(&[
            "bind-key",
            key,
            "if-shell",
            "-F",
            &format!("#{{==:#{{window_id}},{window}}}"),
            &format!("send-keys -t {home} {action}"),
            r#"display-message "Select this session in the AgentWatch list""#,
        ])?;
    }
    for key in ["N", "q"] {
        tm(&[
            "bind-key",
            key,
            "select-window",
            "-t",
            &window,
            r"\;",
            "select-pane",
            "-t",
            home,
            r"\;",
            "send-keys",
            "-t",
            home,
            "-l",
            key,
        ])?;
    }
    tm(&["set-option", "-g", "status-right-length", "75"])?;
    tm(&[
        "set-option",
        "-g",
        "status-right",
        " Ctrl+b then v changes · D delegate · N window · h dashboard · q quit ",
    ])?;
    Ok(())
}

fn dashboard_lock() -> Result<File> {
    let dir = state_dir();
    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&dir)?;
    let lock = OpenOptions::new()
        .append(true)
        .create(true)
        .open(dir.join("dashboard.lock"))?;
    match lock.try_lock() {
        Ok(()) => Ok(lock),
        Err(TryLockError::WouldBlock) => bail!("AgentWatch is already open."),
        Err(TryLockError::Error(err)) => Err(err.into()),
    }
}

fn private_dashboard(hours: u64) -> Result<()> {
    let lock = dashboard_lock()?;
    let server = ["-T", "hyperlinks", "-L", SERVER, "-f", "/dev/null"];
    let mut args = server.to_vec();
    args.extend([
        "list-panes",
        "-a",
        "-f",
        "#{@aw_home}",
        "-F",
        "#{session_id} #{session_attached}",
    ]);
    let existing = tm(&args);
    // Refresh config before the next session inherits a previous launcher's opt-in.
    if existing.is_ok() {
        let private = |command: &[&str]| tm(&[&server[..], command].concat());
        let settings = private(&["show-options", "-gv", "update-environment"])?;
        for name in [
            "XDG_CONFIG_HOME",
            "AGENTWATCH_DIFF_VIEWER",
            "SSH_CONNECTION",
        ] {
            if !settings.split_whitespace().any(|key| key == name) {
                private(&[
                    "set-option",
                    "-ag",
                    "update-environment",
                    &format!(" {name}"),
                ])?;
            }
        }
    }
    let found = existing.unwrap_or_default();
    let mut client = Command::new("tmux");
    client.args(server);
    if found.is_empty() {
        let name = format!("dashboard-{}", &Uuid::new_v4().simple().to_string()[..12]);
        client.args([
            "new-session",
            "-s",
            &name,
            "-n",
            "dashboard",
            &exe()?,
            "--hours",
            &hours.to_string(),
            "--private-server",
        ]);
    } else {
        let (session, count) = found.split_once(' ').context("Invalid dashboard session")?;
        ensure!(count == "0", "AgentWatch is already open.");
        client.args(["attach-session", "-t", session]);
    }
    // Serialize startup until tmux can enforce ownership via session_attached.
    // A detached client may still be draining its output after its dashboard exits.
    let mut child = client.spawn()?;
    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(5);
    while std::time::Instant::now() < deadline && child.try_wait()?.is_none() {
        if tm(&args).is_ok_and(|status| status.ends_with(" 1")) {
            drop(lock);
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(25));
    }
    ensure!(child.wait()?.success(), "tmux failed");
    Ok(())
}

pub fn launch(
    hours: u64,
    private_server: bool,
    dashboard: impl FnOnce(u64) -> Result<()>,
) -> Result<()> {
    if env::var("TMUX").unwrap_or_default().is_empty() && which("tmux").is_some() {
        return private_dashboard(hours);
    }
    if !private_server || !private_tmux() {
        return dashboard(hours);
    }
    let home = env::var("TMUX_PANE")?;
    let result = configure(&home).and_then(|()| dashboard(hours));
    let _ = tm(&["set-option", "-pu", "-t", &home, "@aw_home"]);
    if let Ok(session) = tm(&["display-message", "-p", "-t", &home, "#{session_id}"]) {
        let _ = tm(&["detach-client", "-s", &session]);
    }
    result
}

fn prompt(text: &str) -> Result<String> {
    print!("{text} ");
    io::stdout().flush()?;
    let mut buf = String::new();
    ensure!(io::stdin().read_line(&mut buf)? > 0, "Input closed");
    Ok(buf.trim().to_lowercase())
}

fn codex_remote(sid: &str) -> Result<()> {
    let codex = binary("Codex")?;
    ensure!(valid_uuid(sid), "Invalid session UUID");
    println!("Codex Remote · {sid}");
    println!("Pairing gives access to this Mac’s Codex host, including other sessions.");
    println!(
        "Closing the pane leaves the daemon running. To stop it run codex remote-control stop."
    );
    println!("If already connected, press Enter to resume without changing host settings.");
    match prompt("Enable host remote control? [y / Enter to resume / q to cancel]")?.as_str() {
        "y" => {
            ensure!(
                Command::new(&codex)
                    .args(["remote-control", "start"])
                    .status()?
                    .success(),
                "Could not start remote control"
            );
            if prompt("Need a new pairing code for ChatGPT mobile? [y/N]")? == "y" {
                ensure!(
                    Command::new(&codex)
                        .args(["remote-control", "pair"])
                        .status()?
                        .success(),
                    "Pairing failed"
                );
                prompt("Keep the pairing code private. Press Enter when paired.")?;
            }
        }
        "" => (),
        _ => return Ok(()),
    }
    ensure!(
        Command::new(codex)
            .args(["resume", sid])
            .status()?
            .success(),
        "Resume failed"
    );
    Ok(())
}

pub fn callback(args: &[String]) -> Result<bool> {
    match args.first().map(String::as_str) {
        Some("--open-pane-link") => {
            ensure!(
                args.len() == 2
                    && args[1]
                        .strip_prefix('%')
                        .is_some_and(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())),
                "Invalid pane ID"
            );
            open_link(&tm(&["show-options", "-pvt", &args[1], "@aw_link"])?)?;
        }
        Some("--codex-remote") if args.len() == 2 => codex_remote(&args[1])?,
        Some("--run-session") if args.len() >= 3 => {
            let status = Command::new(&args[2])
                .args(&args[3..])
                .current_dir(&args[1])
                .env("PWD", &args[1])
                .status();
            let message = match status {
                Ok(status) if status.success() => return Ok(true),
                Ok(status) => format!("Session command exited ({}).", status.code().unwrap_or(-1)),
                Err(err) => err.to_string(),
            };
            prompt(&format!("{message} Enter to close."))?;
        }
        _ => return Ok(false),
    }
    Ok(true)
}
