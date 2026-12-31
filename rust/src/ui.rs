use crate::model::*;
use anyhow::Result;
use crossterm::{
    event::{
        self, DisableMouseCapture, EnableMouseCapture, Event, KeyCode as K, KeyModifiers as Mod,
        MouseButton, MouseEventKind,
    },
    execute,
    terminal::{self, EnterAlternateScreen, LeaveAlternateScreen},
};
use ratatui::{prelude::*, widgets::Paragraph};
use std::{
    env,
    io::{self, Read, Seek, Stdout},
    path::Path,
    time::Duration,
};
pub type Screen = Terminal<CrosstermBackend<Stdout>>;
pub fn session<T>(body: impl FnOnce(&mut Screen) -> Result<T>) -> Result<T> {
    struct Guard;
    impl Drop for Guard {
        fn drop(&mut self) {
            let _ = execute!(
                io::stdout(),
                DisableMouseCapture,
                LeaveAlternateScreen,
                crossterm::cursor::Show
            );
            let _ = terminal::disable_raw_mode();
        }
    }
    terminal::enable_raw_mode()?;
    let _guard = Guard;
    execute!(io::stdout(), EnterAlternateScreen, EnableMouseCapture)?;
    let mut term = Terminal::new(CrosstermBackend::new(io::stdout()))?;
    term.clear()?;
    body(&mut term)
}
pub fn read(wait: bool) -> Result<(K, Option<(usize, usize)>)> {
    loop {
        if !wait && !event::poll(Duration::from_millis(300))? {
            return Ok((K::Null, None));
        }
        match event::read()? {
            Event::Key(k) if k.kind != event::KeyEventKind::Release => {
                let key = match k.code {
                    K::Char('u') if k.modifiers.contains(Mod::CONTROL) => K::Char('\x15'),
                    K::Char('c') if k.modifiers.contains(Mod::CONTROL) => K::Esc,
                    code => code,
                };
                return Ok((key, None));
            }
            Event::Mouse(m) if m.kind == MouseEventKind::Down(MouseButton::Left) => {
                return Ok((K::Null, Some((m.column as usize, m.row as usize))));
            }
            Event::Resize(..) => return Ok((K::Null, None)),
            _ => {}
        }
    }
}
pub fn put(f: &mut Frame, y: usize, text: impl Into<String>, style: Style) {
    let a = f.area();
    if y >= a.height as usize {
        return;
    }
    let s = text.into().replace(char::is_control, " ");
    f.render_widget(
        Paragraph::new(s).style(style),
        Rect::new(0, y as u16, a.width.saturating_sub(1), 1),
    );
}
pub fn title() -> Style {
    Style::new().bold().cyan()
}
pub fn selected() -> Style {
    Style::new().bg(Color::Cyan).fg(Color::Black).bold()
}
pub fn panel(t: &mut Screen, name: &str, mut lines: impl FnMut() -> Vec<String>) -> Result<()> {
    let mut start = 0usize;
    loop {
        let mut page = 1;
        let data = lines();
        t.draw(|f| {
            let w = f.area().width.saturating_sub(1).max(1) as usize;
            page = f.area().height.saturating_sub(3).max(1) as usize;
            let mut view = Vec::new();
            for line in &data {
                let mut text = line.as_str();
                while text.chars().count() > w {
                    let end = text.char_indices().nth(w).unwrap().0;
                    view.push(&text[..end]);
                    text = &text[end..]
                }
                view.push(text);
            }
            start = start.min(view.len().saturating_sub(page));
            put(f, 0, name, title());
            for (i, line) in view.iter().skip(start).take(page).enumerate() {
                put(f, i + 1, *line, Style::new())
            }
            put(
                f,
                page + 2,
                "↑↓ scroll · PgUp/PgDn · q or Esc back",
                title(),
            );
        })?;
        match read(false)?.0 {
            K::Up | K::Char('k') => start = start.saturating_sub(1),
            K::Down | K::Char('j') => start += 1,
            K::PageUp => start = start.saturating_sub(page),
            K::PageDown => start += page,
            K::Null => {}
            _ => break,
        }
    }
    Ok(())
}
pub fn choose(
    t: &mut Screen,
    name: &str,
    sub: &str,
    labels: &[String],
    keys: &[char],
    mut pos: usize,
) -> Result<Option<usize>> {
    loop {
        let mut start = 0;
        t.draw(|f| {
            let height = f.area().height.saturating_sub(4).max(1) as usize;
            start = (pos + 1).saturating_sub(height);
            put(f, 0, name, title());
            put(f, 1, sub, Style::new());
            for (i, s) in labels.iter().enumerate().skip(start).take(height) {
                let key = match keys[i] {
                    '\n' => "Enter".into(),
                    ' ' => "Space".into(),
                    c => c.to_string(),
                };
                put(
                    f,
                    3 + i - start,
                    format!("{key:6} {s}"),
                    if i == pos { selected() } else { Style::new() },
                );
            }
            put(
                f,
                height + 3,
                "↑↓ select · Enter choose · Esc cancel",
                title(),
            );
        })?;
        let (k, mouse) = read(true)?;
        if let Some((_, y)) = mouse {
            if y >= 3 && y + 1 < t.size()?.height as usize && y - 3 + start < labels.len() {
                return Ok(Some(y - 3 + start));
            }
            continue;
        }
        match k {
            K::Esc | K::Char('q' | 'm') => return Ok(None),
            K::Up => pos = (pos + labels.len() - 1) % labels.len(),
            K::Down => pos = (pos + 1) % labels.len(),
            K::Enter => return Ok(Some(pos)),
            K::Char(c) => {
                if let Some(i) = keys.iter().position(|&v| v == c) {
                    return Ok(Some(i));
                } else if c == 'j' {
                    pos = (pos + 1) % labels.len()
                } else if c == 'k' {
                    pos = (pos + labels.len() - 1) % labels.len()
                }
            }
            _ => {}
        }
    }
}
pub fn edit(s: &mut String, k: K) {
    match k {
        K::Char('\x15') => s.clear(),
        K::Char(c) if !c.is_control() => s.push(c),
        K::Backspace => {
            s.pop();
        }
        _ => {}
    }
}
fn projects(rows: &[Row], current: &str) -> Vec<String> {
    let mut list = vec![
        current.to_owned(),
        env::current_dir().unwrap_or_default().display().to_string(),
    ];
    let mut ordered = rows.iter().collect::<Vec<_>>();
    ordered.sort_by(|a, b| b.stamp.total_cmp(&a.stamp));
    list.extend(ordered.into_iter().map(|r| r.cwd.clone()));
    let db = folder("CODEX_HOME", ".codex").join("state_5.sqlite");
    if let Ok(conn) =
        rusqlite::Connection::open_with_flags(db, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)
    {
        let _ = conn.busy_timeout(Duration::from_millis(300));
        for sql in [
            "select cwd from threads group by cwd order by max(updated_at) desc",
            "select path from project_roots",
        ] {
            if let Ok(mut stmt) = conn.prepare(sql)
                && let Ok(rows) = stmt.query_map([], |r| r.get::<_, String>(0))
            {
                list.extend(rows.flatten())
            }
        }
    }
    let cl = folder("CLAUDE_CONFIG_DIR", ".claude");
    if let Ok(mut f) = std::fs::File::open(cl.join("history.jsonl")) {
        let _ = f.seek(std::io::SeekFrom::End(-2097152));
        let mut buf = Vec::new();
        let _ = f.take(2097152).read_to_end(&mut buf);
        for line in buf.split(|b| *b == b'\n').rev() {
            if let Ok(v) = serde_json::from_slice::<serde_json::Value>(line)
                && let Some(s) = v["project"].as_str()
            {
                list.push(s.into())
            }
        }
    }
    let mut seen = std::collections::HashSet::new();
    list.retain(|p| Path::new(p).is_absolute() && seen.insert(p.clone()) && Path::new(p).is_dir());
    list
}
fn path_tail(text: &str, mut width: usize) -> &str {
    use unicode_width::UnicodeWidthChar;
    for (i, c) in text.char_indices().rev() {
        let Some(left) = width.checked_sub(c.width().unwrap_or(1)) else {
            return &text[i + c.len_utf8()..];
        };
        width = left;
    }
    text
}

fn folders(query: &str) -> Vec<String> {
    let (parent, prefix) = query.rsplit_once('/').unwrap_or(("~", ""));
    let parent = if parent == "~" {
        home()
    } else if let Some(sub) = parent.strip_prefix("~/") {
        home().join(sub)
    } else if parent.is_empty() {
        Path::new("/").to_owned()
    } else {
        Path::new(parent).to_owned()
    };
    let Ok(entries) = parent.read_dir() else {
        return vec![];
    };
    let mut found: Vec<_> = entries
        .flatten()
        .filter(|e| {
            e.file_name()
                .to_str()
                .is_some_and(|name| name.starts_with(prefix))
        })
        .filter(|e| e.path().is_dir())
        .filter_map(|e| e.path().into_os_string().into_string().ok())
        .collect();
    found.sort();
    if prefix.is_empty() {
        found.insert(0, parent.display().to_string());
    } else if matches!(prefix, "." | "..") {
        found.insert(0, parent.join(prefix).display().to_string());
    }
    found
}

pub fn picker(
    t: &mut Screen,
    rows: &[Row],
    current: &str,
    kind: &str,
    locked: Option<&Row>,
) -> Result<Option<(String, String)>> {
    let choices = if locked.is_some() {
        vec![current.into()]
    } else {
        projects(rows, current)
    };
    let local = !kind.starts_with("DELEGATE");
    let agents: &[&str] = if local {
        &["Claude", "Codex", "OpenCode", "Antigravity"]
    } else {
        &["Claude", "Codex", "OpenCode"]
    };
    let mut app = 0;
    let mut pos = 0usize;
    let mut q = String::new();
    loop {
        let query = q.to_lowercase();
        let agent = local && q.starts_with('@');
        let path = q == "~" || ["/", "~/", "./", "../"].iter().any(|s| q.starts_with(s));
        let found = if agent {
            let prefix = &query[1..];
            agents
                .iter()
                .filter(|name| {
                    name.to_lowercase().starts_with(prefix)
                        || (**name == "Antigravity" && "agy".starts_with(prefix))
                })
                .map(|name| name.to_string())
                .collect()
        } else if local && path {
            folders(&q)
        } else {
            let mut projects: Vec<_> = choices
                .iter()
                .filter(|p| p.to_lowercase().contains(&query))
                .cloned()
                .collect();
            if path {
                let p = if q == "~" {
                    home()
                } else if let Some(sub) = q.strip_prefix("~/") {
                    home().join(sub)
                } else {
                    env::current_dir()?.join(&q)
                };
                if p.is_dir() {
                    let p = p.display().to_string();
                    projects.retain(|x| x != &p);
                    projects.insert(0, p);
                } else {
                    projects.clear();
                }
            }
            projects
        };
        pos = pos.min(found.len().saturating_sub(1));
        t.draw(|f| {
            put(f, 0, kind, title());
            put(
                f,
                1,
                agents
                    .iter()
                    .enumerate()
                    .map(|(i, s)| {
                        if app == i {
                            format!("[{s}]")
                        } else {
                            s.to_string()
                        }
                    })
                    .collect::<Vec<_>>()
                    .join("  "),
                Style::new().bold(),
            );
            let hint = if agent {
                "↑↓ choose agent · Tab or Enter accept · Esc cancel"
            } else if local && path {
                "↑↓ folder · Tab complete · Enter start · Esc cancel"
            } else if local {
                "@ agent · Tab or ←/→ cycle · Enter start · Esc cancel"
            } else {
                "Tab or ←/→ agent · Esc cancel"
            };
            put(f, 2, hint, Style::new());
            if let Some(r) = locked {
                put(f, 4, format!("{} · {}", r.app, r.sid), title());
                put(f, 5, task(r), Style::new().bold());
                put(f, 6, &r.cwd, Style::new());
                put(f, 8, format!("Enter handoff to {}", agents[app]), title());
            } else {
                let width = f.area().width.saturating_sub(1) as usize;
                let query = path_tail(&q, width.saturating_sub(15));
                put(f, 4, format!("Find or path: {query}▏"), title());
                let size = f.area().height.saturating_sub(7) as usize;
                let offset = (pos + 1).saturating_sub(size);
                for (i, p) in found.iter().enumerate().skip(offset).take(size) {
                    put(
                        f,
                        i + 6 - offset,
                        path_tail(p, width),
                        if i == pos { selected() } else { Style::new() },
                    );
                }
                if found.is_empty() {
                    put(
                        f,
                        6,
                        if agent {
                            "No matching agents"
                        } else {
                            "No matching folders"
                        },
                        Style::new(),
                    );
                }
            }
        })?;
        match read(true)?.0 {
            K::Esc => return Ok(None),
            K::Tab | K::Enter if agent => {
                if let Some(choice) = found.get(pos) {
                    app = agents.iter().position(|name| name == choice).unwrap();
                    q.clear();
                    pos = 0;
                }
            }
            K::Tab if local && path => {
                if let Some(choice) = found.get(pos) {
                    q = format!("{}/", choice.trim_end_matches('/'));
                    pos = 0;
                }
            }
            K::Left | K::BackTab => app = (app + agents.len() - 1) % agents.len(),
            K::Right | K::Tab => app = (app + 1) % agents.len(),
            K::Enter if !found.is_empty() => {
                if !local {
                    return Ok(Some((agents[app].into(), found[pos].clone())));
                }
                let folder = env::current_dir()?.join(&found[pos]);
                if folder.join(".").is_dir() && folder.read_dir().is_ok() {
                    return Ok(Some((agents[app].into(), folder.display().to_string())));
                }
            }
            _ if locked.is_some() => {}
            K::Down => pos += 1,
            K::Up => pos = pos.saturating_sub(1),
            k => {
                edit(&mut q, k);
                pos = 0
            }
        }
    }
}

use crate::{context, terminal::tm};
use std::{
    io::{BufRead, BufReader, Write},
    process::{Command, Stdio},
    time::Instant,
};

fn native_viewer() -> bool {
    cfg!(target_os = "macos")
        && env::var_os("SSH_CONNECTION").is_none()
        && env::var("AGENTWATCH_DIFF_VIEWER").as_deref() != Ok("terminal")
}

// Keep user-supplied paths inside one JSON argument. tmux treats a trailing
// semicolon on a bare argument as a command separator even without a shell.
fn launch_diff(owner: &str, row: &Row, branch: &str, file: &context::Change) -> Result<()> {
    let payload = serde_json::to_string(&(
        &row.app,
        &row.cwd,
        &row.transcript,
        branch,
        &row.branches,
        file.encode(),
    ))?;
    tm(&["select-pane", "-t", owner])?;
    let session = tm(&["display-message", "-p", "-t", owner, "#{session_id}:"])?;
    let exe = env::current_exe()?.to_string_lossy().into_owned();
    let mut args = vec!["new-window"];
    if native_viewer() {
        args.push("-d");
    }
    args.extend([
        "-t",
        &session,
        "-n",
        "Diff",
        &exe,
        "--changes-diff",
        owner,
        &payload,
    ]);
    tm(&args)?;
    Ok(())
}

fn scroll(key: K, pos: usize, page: usize, len: usize) -> usize {
    match key {
        K::Up | K::Char('k') => pos.saturating_sub(1),
        K::Down | K::Char('j') => pos + 1,
        K::PageUp => pos.saturating_sub(page),
        K::PageDown => pos + page,
        K::Home => 0,
        K::End => len,
        _ => pos,
    }
    .min(len.saturating_sub(1))
}

fn visible_path(path: &str) -> String {
    path.chars()
        .map(|c| {
            if c.is_control() || c == '\\' {
                c.escape_default().to_string()
            } else {
                c.to_string()
            }
        })
        .collect()
}

fn wrapped(mut text: &str, width: usize, limit: usize) -> Vec<String> {
    let mut lines = vec![];
    while !text.is_empty() && lines.len() < limit {
        let line = clip(text, width);
        if line.is_empty() {
            break;
        }
        text = &text[text
            .char_indices()
            .nth(line.chars().count())
            .map_or(text.len(), |(i, _)| i)..];
        lines.push(line);
    }
    lines
}

const EXPLAIN: &str = include_str!("../../src/agentwatch/explain.json");

struct Explanation {
    unavailable: String,
    child: std::process::Child,
    output: Option<std::thread::JoinHandle<io::Result<String>>>,
    started: std::time::Instant,
}

fn explain_enabled(app: &str, overview: bool) -> bool {
    let config = env::var_os("XDG_CONFIG_HOME")
        .map(std::path::PathBuf::from)
        .filter(|p| p.is_absolute())
        .unwrap_or_else(|| home().join(".config"));
    std::fs::read_to_string(config.join("agentwatch/explain-change")).is_ok_and(|s| {
        match s.trim() {
            "session-overview" => matches!(app, "Claude" | "Codex"),
            "session" => !overview && matches!(app, "Claude" | "Codex"),
            "codex-overview" => app == "Codex",
            "codex" => !overview && app == "Codex",
            _ => false,
        }
    })
}

const PATCH_LIMIT: usize = 65536;
fn unavailable(app: &str) -> String {
    format!("{app} unavailable · local only")
}

impl Explanation {
    fn start(policy: &serde_json::Value, app: &str, model: &str, prompt: String) -> Option<Self> {
        use std::os::unix::process::CommandExt;
        let provider = &policy[app];
        let environment = policy["environment"]
            .as_array()?
            .iter()
            .chain(provider["environment"].as_array()?)
            .filter_map(|key| {
                let name = key.as_str()?;
                Some((name, env::var_os(name)?))
            });
        let mut child = Command::new(provider["command"].as_str()?)
            .env_clear()
            .envs(environment)
            .args(
                provider["args"]
                    .as_array()?
                    .iter()
                    .filter_map(|v| v.as_str())
                    .map(|arg| if arg == "{model}" { model } else { arg }),
            )
            .current_dir("/")
            .process_group(0)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .ok()?;
        let mut input = child.stdin.take()?;
        let output = child.stdout.take()?;
        // Even a blocked CLI must not interrupt scrolling or closing the viewer.
        let worker = std::thread::Builder::new().spawn(move || {
            input.write_all(prompt.as_bytes())?;
            drop(input);
            let mut text = String::new();
            output.take(4097).read_to_string(&mut text)?;
            Ok(text)
        });
        let Ok(output) = worker else {
            let _ = child.kill();
            let _ = child.wait();
            return None;
        };
        Some(Self {
            unavailable: unavailable(app),
            child,
            output: Some(output),
            started: std::time::Instant::now(),
        })
    }

    fn poll(&mut self) -> Option<Vec<String>> {
        let status = self.child.try_wait();
        let ready = self.output.as_ref().is_some_and(|h| h.is_finished());
        if self.started.elapsed() < Duration::from_secs(45)
            && (matches!(status, Ok(None)) || !ready)
        {
            return None;
        }
        if let Ok(Some(status)) = status
            && ready
            && status.success()
            && let Some(output) = self.output.take().and_then(|h| h.join().ok()?.ok())
            && output.len() <= 4096
            && !output.trim().is_empty()
        {
            return Some(
                output
                    .lines()
                    .map(clean)
                    .filter(|s| !s.is_empty())
                    .take(3)
                    .collect(),
            );
        }
        Some(vec![self.unavailable.clone()])
    }
}

impl Drop for Explanation {
    fn drop(&mut self) {
        if matches!(self.child.try_wait(), Ok(None)) {
            // The CLI can be a launcher with its own subprocess.
            unsafe {
                libc::killpg(self.child.id() as i32, libc::SIGKILL);
            }
            let _ = self.child.wait();
        }
    }
}

fn show_native(
    row: &Row,
    headers: &mut Vec<String>,
    patch: &str,
    untracked: bool,
    prompt: Option<&str>,
    policy: &serde_json::Value,
) -> Result<bool> {
    let mut viewer = Command::new("/usr/bin/swift")
        .args(["-e", include_str!("../../src/agentwatch/viewer.swift")])
        .current_dir("/")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()?;
    let mut input = viewer.stdin.take().unwrap();
    let mut output = BufReader::new(viewer.stdout.take().unwrap());
    let initial = serde_json::json!({"headers":headers,"patch":patch,"untracked":untracked,"enabled":prompt.is_some()});
    let mut event = String::new();
    if writeln!(input, "{initial}").is_ok()
        && output.read_line(&mut event).is_ok()
        && event.trim() == "explain"
        && let Some(prompt) = prompt
    {
        if explain_enabled(&row.app, false)
            && let Some(model) = context::session_edits(row).1
            && let Some(mut job) = Explanation::start(policy, &row.app, &model, prompt.to_owned())
        {
            loop {
                if let Some(status) = viewer.try_wait()? {
                    return Ok(status.success());
                }
                if let Some(answer) = job.poll() {
                    headers.extend(answer);
                    break;
                }
                std::thread::sleep(Duration::from_millis(100));
            }
        } else {
            headers.push(unavailable(&row.app));
        }
        let _ = writeln!(input, "{}", serde_json::to_string(headers)?);
    }
    Ok(viewer.wait()?.success())
}

fn show_patch(owner: &str, payload: &str) -> Result<()> {
    let (app, cwd, transcript, branch, branches, encoded): (
        String,
        String,
        String,
        String,
        Vec<String>,
        String,
    ) = serde_json::from_str(payload)?;
    let file = context::Change::decode(&encoded)?;
    tm(&[
        "set-option",
        "-pt",
        &env::var("TMUX_PANE")?,
        "@aw_diff_owner",
        owner,
    ])?;
    let row = Row {
        app,
        cwd,
        transcript,
        branches,
        ..Row::default()
    };
    let policy: serde_json::Value = serde_json::from_str(EXPLAIN)?;
    let patch = if regex::Regex::new(policy["hidden"].as_str().unwrap())?.is_match(&file.path) {
        "Content hidden · this file may hold secrets".into()
    } else {
        context::patch(&row, &file).unwrap_or_else(|e| format!("Diff unavailable · {e}"))
    };
    let mut headers = vec![
        format!("DIFF · {}", visible_path(&file.path)),
        format!("{branch} · {}", file.scope),
    ];
    let mut in_hunk = file.status == "??";
    let (mut added, mut removed, mut blocks) = (0, 0, 0);
    let mut lines = Vec::new();
    for line in patch.lines() {
        if line.starts_with("diff --") {
            in_hunk = false;
        }
        let style = if line.starts_with("@@") {
            in_hunk = true;
            blocks += 1;
            Style::new().cyan()
        } else if in_hunk && line.starts_with('+') {
            added += 1;
            Style::new().green()
        } else if in_hunk && line.starts_with('-') {
            removed += 1;
            Style::new().red()
        } else {
            Style::new()
        };
        lines.push((line.replace('\t', "    "), style));
    }
    if added + removed > 0 {
        let mut summary = format!("Summary · +{added} −{removed}");
        if blocks != 0 {
            summary.push_str(&format!(
                " · {blocks} changed block{}",
                if blocks == 1 { "" } else { "s" }
            ));
        }
        headers.push(summary);
    } else {
        headers.push(format!(
            "Summary · {}",
            patch
                .lines()
                .find(|s| s.starts_with("Binary files") || s.starts_with("Diff unavailable"))
                .unwrap_or_else(|| if patch.contains("diff --") {
                    "No text lines changed"
                } else {
                    patch.trim()
                })
        ));
    }
    let sensitive = regex::Regex::new(policy["sensitive"].as_str().unwrap())?;
    let blocked = if added + removed == 0 {
        Some("no text changes")
    } else if !explain_enabled(&row.app, false) {
        Some("explanations disabled for this agent")
    } else if patch.len() > PATCH_LIMIT
        || sensitive.is_match(&file.path)
        || sensitive.is_match(&patch)
    {
        Some("large or sensitive patch")
    } else if context::session_edits(&row).1.is_none() {
        Some("no recorded session model")
    } else {
        None
    };
    if let Some(reason) = blocked {
        headers.push(format!("Local only · {reason}"));
    }
    let prompt = blocked.is_none().then(|| {
        format!(
            "{}\nFile: {}\n{patch}",
            policy["prompt"].as_str().unwrap(),
            visible_path(&file.path)
        )
    });
    if native_viewer() {
        if show_native(
            &row,
            &mut headers,
            &patch,
            file.status == "??",
            prompt.as_deref(),
            &policy,
        )
        .unwrap_or(false)
        {
            return Ok(());
        }
        tm(&["select-window", "-t", &env::var("TMUX_PANE")?])?;
    }
    let mut explanation: Option<Explanation> = None;
    session(|t| {
        let (mut start, mut left) = (0, 0usize);
        loop {
            let h = t.size()?.height as usize;
            if let Some(answer) = explanation.as_mut().and_then(Explanation::poll) {
                headers.truncate(3);
                headers.extend(answer);
                explanation = None;
            }
            let top = headers.len().min(h.saturating_sub(2));
            let page = h.saturating_sub(top + 1).max(1);
            start = start.min(lines.len().saturating_sub(page));
            t.draw(|f| {
                for (y, line) in headers.iter().take(top).enumerate() {
                    let style = match y {
                        0 => title(),
                        2 => Style::new().yellow().bold(),
                        _ => Style::new(),
                    };
                    put(
                        f,
                        y,
                        line.chars()
                            .skip(if y == 2 { 0 } else { left })
                            .collect::<String>(),
                        style,
                    );
                }
                for (i, (text, style)) in lines.iter().skip(start).take(page).enumerate() {
                    put(
                        f,
                        top + i,
                        text.chars().skip(left).collect::<String>(),
                        Style::new(),
                    );
                    if left == 0 && style.fg.is_some() {
                        let width = if text.starts_with("@@") { 2 } else { 1 };
                        f.buffer_mut()
                            .set_style(Rect::new(0, (top + i) as u16, width, 1), *style);
                    }
                }
                put(
                    f,
                    top + page,
                    format!(
                        "{}Wheel/↑↓ scroll · j/k line · ←→ pan · q close   {}/{}",
                        if prompt.is_some() {
                            "e explain · "
                        } else {
                            ""
                        },
                        (start + page).min(lines.len()),
                        lines.len()
                    ),
                    title(),
                );
            })?;
            match read(explanation.is_none())?.0 {
                K::Esc | K::Char('q') => return Ok(()),
                K::Char('e') if explanation.is_none() => {
                    headers.truncate(3);
                    let status = if !explain_enabled(&row.app, false) {
                        "Local only · session explanation unavailable".to_string()
                    } else if let Some(prompt) = &prompt {
                        explanation = context::session_edits(&row).1.and_then(|model| {
                            Explanation::start(&policy, &row.app, &model, prompt.clone())
                        });
                        if explanation.is_some() {
                            format!("{} · explaining this file…", row.app)
                        } else {
                            unavailable(&row.app)
                        }
                    } else {
                        "Local only · large or sensitive patch".to_string()
                    };
                    headers.push(status);
                }
                K::Right => {
                    left = (left + 16).min(
                        lines
                            .iter()
                            .map(|(s, _)| s.chars().count())
                            .chain(headers.iter().map(|s| s.chars().count()))
                            .max()
                            .unwrap_or_default()
                            .saturating_sub(1),
                    )
                }
                K::Left => left = left.saturating_sub(16),
                K::F(6) => start = start.saturating_sub(3),
                K::F(7) => start += 3,
                K::Up => start = start.saturating_sub(2),
                K::Down => start += 2,
                k => start = scroll(k, start, page, lines.len()),
            }
        }
    })
}

fn change_line(file: &context::Change, selected: bool) -> (String, Style) {
    let (count, style) = match (file.added, file.removed) {
        (Some(a), Some(d)) => (
            format!("+{a} -{d}"),
            match a.saturating_add(d) {
                0..=9 => Style::new().green(),
                10..=99 => Style::new().yellow(),
                _ => Style::new().light_red().bold(),
            },
        ),
        _ => ("?".to_owned(), Style::new().gray()),
    };
    let mark = if file.touched { "★" } else { " " };
    let status = if file.scope.starts_with("Committed") {
        "C".to_owned()
    } else {
        format!("W {}", file.status.replace('.', ""))
    };
    let text = format!("{status:<3}{mark} {count} {}", visible_path(&file.path));
    (text, if selected { style.reversed() } else { style })
}

// Git supplies the same content identifier to both builds. No object is written.
fn fingerprint(bytes: &[u8]) -> Result<String> {
    let mut child = Command::new("/usr/bin/git")
        .env_clear()
        .current_dir("/")
        .args(["hash-object", "--stdin"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let sent = child.stdin.take().unwrap().write_all(bytes);
    let output = child.wait_with_output()?;
    sent?;
    anyhow::ensure!(output.status.success(), "Cannot identify patch");
    Ok(String::from_utf8(output.stdout)?.trim().to_owned())
}

#[derive(Default)]
struct Overview {
    label: String,
    text: Vec<String>,
    signature: Option<u64>,
    pending: bool,
    force: bool,
    cache: std::path::PathBuf,
    preparing: Option<std::thread::JoinHandle<(usize, String)>>,
    running: Option<Explanation>,
    lock: Option<std::fs::File>,
    key: String,
    count: usize,
    total: usize,
}

impl Overview {
    fn load(&mut self, row: &Row) -> Result<()> {
        use std::os::unix::fs::DirBuilderExt;
        if self.cache.as_os_str().is_empty() {
            let dir = state_dir().join("overviews");
            std::fs::DirBuilder::new()
                .recursive(true)
                .mode(0o700)
                .create(&dir)?;
            let id =
                fingerprint(format!("{}\0{}\0{}", row.app, row.cwd, row.transcript).as_bytes())?;
            self.cache = dir.join(id).with_extension("json");
        }
        if let Ok(data) = std::fs::read(&self.cache)
            && let Ok(value) = serde_json::from_slice::<serde_json::Value>(&data)
        {
            self.text = value["lines"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|line| line.as_str().map(clean))
                .take(3)
                .collect();
            self.key = value["key"].as_str().unwrap_or_default().into();
            if value["failed"] == true {
                self.label = format!("Overview · {} unavailable · r retry", row.app);
            }
        }
        Ok(())
    }

    fn finish(&mut self, row: &Row, answer: Option<Vec<String>>) {
        use std::os::unix::fs::OpenOptionsExt;
        let failed = answer
            .as_ref()
            .is_none_or(|a| a.is_empty() || a[0] == unavailable(&row.app));
        if failed {
            self.label = format!("Overview · {} unavailable · r retry", row.app);
        } else if let Some(lines) = answer {
            self.text = lines;
        }
        let data = serde_json::json!({"key": self.key, "lines": self.text, "count": self.count, "total":self.total, "failed":failed});
        let tmp = self.cache.with_extension(uuid::Uuid::new_v4().to_string());
        let saved = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&tmp)
            .and_then(|mut out| write!(out, "{data}"))
            .and_then(|_| std::fs::rename(&tmp, &self.cache));
        if saved.is_err() {
            let _ = std::fs::remove_file(tmp);
            self.label = "Overview · cache unavailable".into();
        }
        self.running = None;
        self.lock = None;
    }

    fn refresh(
        &mut self,
        row: &Row,
        report: &context::Changes,
        policy: &serde_json::Value,
    ) -> Result<()> {
        use std::hash::{Hash, Hasher};
        if !explain_enabled(&row.app, true) {
            *self = Self::default();
            return Ok(());
        }
        let selected: Vec<_> = report.files.iter().filter(|f| f.touched).collect();
        if selected.is_empty() {
            *self = Self::default();
            if !report.files.is_empty() {
                self.label = "Overview · local Git".into();
                let checkout = report.files.iter().filter(|f| f.status != "C").count();
                self.text.push(format!(
                    "{checkout} checkout · {} committed. No confirmed session edits.",
                    report.files.len() - checkout
                ));
                self.text.push(
                    if report.model.is_some() {
                        "Open a file to request an explanation."
                    } else {
                        "No recorded session model."
                    }
                    .into(),
                );
            }
            return Ok(());
        }
        let mut hash = std::hash::DefaultHasher::new();
        for file in &selected {
            file.hash(&mut hash);
            file.stamp().hash(&mut hash);
        }
        let signature = hash.finish();
        let first = self.signature.is_none();
        let changed = self.signature.replace(signature) != Some(signature);
        if first {
            self.load(row)?;
        }
        if changed || (report.busy && !self.force) {
            self.pending = true;
            self.preparing = None;
        }
        if self.running.is_some() || self.preparing.is_some() {
            return Ok(());
        }
        if !self.force && (report.busy || (changed && !first)) {
            self.label = "Overview · waiting for edits".into();
            return Ok(());
        }
        if !self.pending && !self.force {
            return Ok(());
        }
        if report.model.is_none() {
            self.force = false;
            self.label = "Overview · no session model".into();
            return Ok(());
        }
        self.total = selected.len();
        self.pending = false;
        let hidden = regex::Regex::new(policy["hidden"].as_str().unwrap())?;
        let sensitive = regex::Regex::new(policy["sensitive"].as_str().unwrap())?;
        let row = row.clone();
        let selected: Vec<_> = selected
            .into_iter()
            .filter(|f| !hidden.is_match(&f.path))
            .take(24)
            .cloned()
            .collect();
        self.label = "Overview · checking changes…".into();
        self.preparing = Some(std::thread::Builder::new().spawn(move || {
            let deadline = Instant::now() + Duration::from_secs(5);
            let mut evidence = String::new();
            let mut n = 0;
            for file in selected {
                if Instant::now() >= deadline {
                    break;
                }
                let Ok(patch) = context::patch(&row, &file) else {
                    continue;
                };
                if patch.len() > PATCH_LIMIT
                    || sensitive.is_match(&file.path)
                    || sensitive.is_match(&patch)
                    || !(patch.starts_with('+') || patch.lines().any(|l| l.starts_with("@@")))
                {
                    continue;
                }
                let section = format!(
                    "File: {} · {}\n{patch}\n",
                    visible_path(&file.path),
                    file.scope
                );
                if evidence.len() + section.len() <= PATCH_LIMIT {
                    evidence.push_str(&section);
                    n += 1;
                }
            }
            (n, evidence)
        })?);
        Ok(())
    }

    fn poll(&mut self, row: &Row, policy: &serde_json::Value) -> Result<()> {
        use std::os::unix::fs::OpenOptionsExt;
        if self.preparing.as_ref().is_some_and(|job| job.is_finished()) {
            let (count, evidence) = self.preparing.take().unwrap().join().unwrap_or_default();
            self.count = count;
            let force = std::mem::take(&mut self.force);
            if count == 0 || !explain_enabled(&row.app, true) {
                self.label = "Overview · no eligible patches".into();
                self.text.clear();
                return Ok(());
            }
            let lock = std::fs::OpenOptions::new()
                .create(true)
                .truncate(false)
                .write(true)
                .mode(0o600)
                .custom_flags(libc::O_NOFOLLOW)
                .open(self.cache.with_extension("lock"))?;
            if lock.try_lock().is_err() {
                self.pending = true;
                self.label = "Overview · another view is updating".into();
                return Ok(());
            }
            self.label = format!(
                "Overview · {count}/{} · {} · r refresh",
                self.total, row.app
            );
            self.load(row)?;
            let key = fingerprint(evidence.as_bytes())?;
            if !force && self.key == key {
                return Ok(());
            }
            let (_, model, busy) = context::session_edits(row);
            if busy && !force {
                self.pending = true;
                return Ok(());
            }
            let Some(model) = model else {
                self.label = "Overview · no session model".into();
                return Ok(());
            };
            self.key = key;
            self.lock = Some(lock);
            let prompt = format!("{}\n{evidence}", policy["overview"].as_str().unwrap());
            self.running = Explanation::start(policy, &row.app, &model, prompt);
            if self.running.is_none() {
                self.finish(row, None);
            } else if self.text.is_empty() {
                self.label = format!("Overview · {} working…", row.app);
            }
        }
        if let Some(answer) = self.running.as_mut().and_then(Explanation::poll) {
            self.label = format!(
                "Overview · {}/{} · {} · r refresh",
                self.count, self.total, row.app
            );
            self.finish(row, Some(answer));
        }
        Ok(())
    }
}

fn current_pr(row: &Row, branch: &str, recorded: &str) -> Option<(String, String)> {
    if row.transcript.is_empty()
        || (!recorded.is_empty() && recorded != branch)
        || branch.starts_with("detached ")
    {
        return None;
    }
    let repo = context::github_repo(&row.cwd)?;
    let number = context::session_pr(row, &repo, branch)?;
    Some((repo, number))
}

pub fn changes_view(args: &[String]) -> Result<()> {
    let owner = args
        .get(1)
        .filter(|id| {
            id.strip_prefix('%')
                .is_some_and(|n| n.parse::<u32>().is_ok())
        })
        .ok_or_else(|| anyhow::anyhow!("Invalid owner"))?;
    if let [mode, _, payload] = args
        && mode == "--changes-diff"
    {
        return show_patch(owner, payload);
    }
    let [_, _, app, cwd, transcript, recorded, rest @ ..] = args else {
        anyhow::bail!("Invalid changes arguments")
    };
    let full = rest == ["full"];
    let row = Row {
        app: app.clone(),
        cwd: cwd.clone(),
        transcript: transcript.clone(),
        branches: if recorded.is_empty() {
            vec![]
        } else {
            vec![recorded.clone()]
        },
        ..Row::default()
    };
    let folder = std::path::Path::new(cwd)
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or(cwd);
    let terminal = format!("[Terminal] t · {}", visible_path(folder));
    let pane = env::var("TMUX_PANE")?;
    let policy: serde_json::Value = serde_json::from_str(EXPLAIN)?;
    let mut overview = Overview::default();
    let window = tm(&["display-message", "-p", "-t", &pane, "#{window_id}"])?;
    session(|t| {
        let (mut pos, mut start) = (0, 0);
        let mut next = Instant::now();
        let mut pr = None;
        let mut review_count = 0;
        let mut files: Vec<context::Change> = vec![];
        let (mut branch, mut origin, mut error) = (String::new(), String::new(), String::new());
        loop {
            if Instant::now() >= next {
                if !full && tm(&["display-message", "-p", "-t", owner, "#{window_id}"])? != window {
                    return Ok(());
                }
                match context::changes(&row) {
                    Ok(report) => {
                        let selected = files.get(pos);
                        pos = selected
                            .and_then(|old| {
                                report
                                    .files
                                    .iter()
                                    .position(|x| x.path == old.path && x.scope == old.scope)
                            })
                            .unwrap_or_default();
                        if overview.refresh(&row, &report, &policy).is_err() {
                            overview.label = "Overview · cache unavailable".into();
                        }
                        files = report.files;
                        branch = report.branch;
                        origin = report.origin;
                        pr = current_pr(&row, &branch, recorded);
                        error.clear();
                    }
                    Err(e) => {
                        pr = None;
                        files.clear();
                        overview.preparing = None;
                        overview.pending = true;
                        branch.clear();
                        origin.clear();
                        error = format!("Git unavailable · {e}");
                        pos = 0;
                    }
                }
                review_count = files
                    .iter()
                    .filter(|f| f.touched)
                    .map(|f| &f.path)
                    .collect::<std::collections::HashSet<_>>()
                    .len();
                next = Instant::now() + Duration::from_secs(3)
            }
            if overview.poll(&row, &policy).is_err() {
                overview.label = "Overview · cache unavailable".into();
            }
            let mut buttons = None;
            let mut overview_row = None;
            let (mut top, mut page) = (0, 0);
            t.draw(|f| {
                let h = f.area().height as usize;
                let w = (f.area().width as usize).saturating_sub(1).max(1);
                put(f, 0, &terminal, selected());
                top = 1;
                let session = if recorded.is_empty() || recorded == &branch {
                    String::new()
                } else {
                    format!("Session · {recorded}")
                };
                for label in [format!("CHANGES · {branch}"), origin.clone(), session] {
                    for chunk in wrapped(&label, w, h.saturating_sub(top + 4)) {
                        put(f, top, chunk, if top == 1 { title() } else { Style::new() });
                        top += 1;
                    }
                }
                if let Some((repo, number)) = &pr
                    && top + 6 < h
                {
                    put(f, top, format!("PR #{number} · recorded · {repo}"), title());
                    buttons = Some(top + 1);
                    put(f, top + 1, "[Explain change] [Review & merge]", selected());
                    top += 2;
                }
                if top + 5 < h && review_count > 0 {
                    if pr.is_none() && !overview.label.is_empty() {
                        buttons = Some(top);
                        put(
                            f,
                            top,
                            format!("[Explain change] · Review {review_count} ★"),
                            selected(),
                        );
                    } else {
                        put(
                            f,
                            top,
                            format!("Session files to review · {review_count}"),
                            title(),
                        );
                    }
                    top += 1;
                }
                if !overview.label.is_empty() && top + 4 < h {
                    overview_row = Some(top);
                    put(f, top, &overview.label, title());
                    top += 1;
                    let available = h.saturating_sub(top + 4).min(6);
                    f.render_widget(
                        Paragraph::new(overview.text.join(" "))
                            .wrap(ratatui::widgets::Wrap { trim: true }),
                        Rect::new(0, top as u16, w as u16, available as u16),
                    );
                    // Keep click targets stationary as the summary arrives.
                    top += available;
                }
                put(
                    f,
                    top,
                    "W checkout · C commits · ★ session edit",
                    Style::new().dim(),
                );
                top += 1;
                let detail = if !error.is_empty() {
                    error.clone()
                } else {
                    files
                        .get(pos)
                        .map(|x| visible_path(&x.path))
                        .unwrap_or_default()
                };
                let chunks = wrapped(&detail, w, h.saturating_sub(top + 2).min(4));
                let rows = chunks.len();
                for (i, chunk) in chunks.into_iter().enumerate() {
                    put(f, h - 1 - rows + i, chunk, Style::new().yellow());
                }
                page = h.saturating_sub(top + 1 + rows).max(1);
                start = start.min(pos).max((pos + 1).saturating_sub(page));
                for (i, file) in files.iter().enumerate().skip(start).take(page) {
                    let (text, style) = change_line(file, i == pos);
                    put(f, top + i - start, text, style)
                }
                if files.is_empty() {
                    put(f, top, "No files to display", Style::new().dim())
                }
                put(
                    f,
                    h.saturating_sub(1),
                    format!(
                        "{}/{} ↑↓ · Enter diff · q close",
                        (pos + 1).min(files.len()),
                        files.len()
                    ),
                    title(),
                );
            })?;
            let (key, mouse) = read(false)?;
            if key == K::Char('t') || mouse.is_some_and(|(x, y)| y == 0 && x < 12) {
                if let Err(e) = crate::terminal::open_terminal(owner, cwd) {
                    error = e.to_string();
                    next = Instant::now() + Duration::from_secs(3);
                }
                continue;
            }
            if let Some((repo, number)) = &pr
                && (key == K::Char('M')
                    || mouse.is_some_and(|(x, y)| Some(y) == buttons && (17..33).contains(&x)))
            {
                if choose(
                    t,
                    &format!("Open PR #{number} in browser?"),
                    repo,
                    &["Cancel".into(), "Review and merge on GitHub".into()],
                    &['n', 'y'],
                    0,
                )? == Some(1)
                {
                    if current_pr(&row, &branch, recorded) == pr
                        && context::changes(&row).is_ok_and(|r| r.branch == branch)
                    {
                        if let Err(e) = crate::terminal::open_link(&format!(
                            "https://github.com/{repo}/pull/{number}"
                        )) {
                            error = e.to_string();
                        }
                    } else {
                        error = "PR changed · refresh first".into();
                    }
                }
                continue;
            }
            let explain =
                key == K::Char('e') || mouse.is_some_and(|(x, y)| Some(y) == buttons && x < 16);
            if explain && (!explain_enabled(&row.app, true) || !files.iter().any(|f| f.touched)) {
                error = if explain_enabled(&row.app, true) {
                    "No eligible session edits"
                } else {
                    "Session overview disabled"
                }
                .into();
                continue;
            }
            if explain || key == K::Char('r') || mouse.is_some_and(|(_, y)| Some(y) == overview_row)
            {
                if overview.running.is_none() {
                    overview.force = true;
                    next = Instant::now();
                }
                continue;
            }
            if let Some((_, y)) = mouse {
                if y < top || y >= top + page || start + y - top >= files.len() {
                    continue;
                }
                pos = start + y - top;
            }
            if mouse.is_some() || key == K::Enter {
                if let Some(file) = files.get(pos)
                    && let Err(e) = launch_diff(owner, &row, &branch, file)
                {
                    error = format!("Cannot open diff · {e}")
                }
            } else if matches!(key, K::Esc | K::Char('q')) {
                if !full {
                    tm(&["set-option", "-pt", owner, "@aw_changes_off", "1"])?;
                    tm(&["select-pane", "-t", owner])?;
                }
                return Ok(());
            } else {
                pos = scroll(key, pos, page, files.len())
            }
        }
    })
}
