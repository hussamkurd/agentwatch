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
    let agents: &[&str] = if kind.starts_with("DELEGATE") {
        &["Claude", "Codex", "OpenCode"]
    } else {
        &["Claude", "Codex", "OpenCode", "Antigravity"]
    };
    let mut app = 0;
    let mut pos = 0usize;
    let mut q = String::new();
    loop {
        let mut found = choices
            .iter()
            .filter(|p| p.to_lowercase().contains(&q.to_lowercase()))
            .cloned()
            .collect::<Vec<_>>();
        if ["/", "~", "./", "../"].iter().any(|s| q.starts_with(s)) {
            let p = if let Some(sub) = q.strip_prefix("~/") {
                home().join(sub)
            } else if q == "~" {
                home()
            } else {
                env::current_dir()?.join(&q)
            };
            if p.is_dir() {
                let p = p.display().to_string();
                found.retain(|x| x != &p);
                found.insert(0, p)
            } else {
                found.clear()
            }
        }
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
            put(f, 2, "Tab or ←/→ agent · Esc cancel", Style::new());
            if let Some(r) = locked {
                put(f, 4, format!("{} · {}", r.app, r.sid), title());
                put(f, 5, task(r), Style::new().bold());
                put(f, 6, &r.cwd, Style::new());
                put(f, 8, format!("Enter handoff to {}", agents[app]), title());
            } else {
                put(f, 4, format!("Find or path: {q}▏"), title());
                let size = f.area().height.saturating_sub(7) as usize;
                let offset = (pos + 1).saturating_sub(size);
                for (i, p) in found.iter().enumerate().skip(offset).take(size) {
                    put(
                        f,
                        i + 6 - offset,
                        p,
                        if i == pos { selected() } else { Style::new() },
                    );
                }
                if found.is_empty() {
                    put(f, 6, "No matching folders", Style::new());
                }
            }
        })?;
        match read(true)?.0 {
            K::Esc => return Ok(None),
            K::Left | K::BackTab => app = (app + agents.len() - 1) % agents.len(),
            K::Right | K::Tab => app = (app + 1) % agents.len(),
            K::Enter if !found.is_empty() => {
                return Ok(Some((agents[app].into(), found[pos].clone())));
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
use std::time::Instant;

// Keep user-supplied paths inside one JSON argument. tmux treats a trailing
// semicolon on a bare argument as a command separator even without a shell.
fn launch_diff(owner: &str, row: &Row, branch: &str, file: &context::Change) -> Result<()> {
    let payload =
        serde_json::to_string(&(&row.app, &row.cwd, &row.transcript, branch, file.encode()))?;
    tm(&["select-pane", "-t", owner])?;
    tm(&[
        "new-window",
        "-t",
        &tm(&["display-message", "-p", "-t", owner, "#{session_id}:"])?,
        "-n",
        "Diff",
        &env::current_exe()?.to_string_lossy(),
        "--changes-diff",
        owner,
        &payload,
    ])?;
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

fn show_patch(owner: &str, payload: &str) -> Result<()> {
    let (app, cwd, transcript, branch, encoded): (String, String, String, String, String) =
        serde_json::from_str(payload)?;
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
        ..Row::default()
    };
    let patch = context::patch(&row, &file).unwrap_or_else(|e| format!("Diff unavailable · {e}"));
    let mut lines = vec![
        format!("DIFF · {}", visible_path(&file.path)),
        format!("{branch} · {}", file.scope),
    ];
    lines.extend(patch.lines().map(|l| l.replace('\t', "    ")));
    session(|t| {
        let (mut start, mut left) = (0, 0usize);
        loop {
            let page = (t.size()?.height as usize).saturating_sub(3).max(1);
            start = start.min(lines.len().saturating_sub(page + 2));
            t.draw(|f| {
                for (y, line) in lines[..2]
                    .iter()
                    .chain(lines[2..].iter().skip(start).take(page))
                    .enumerate()
                {
                    let style = if y < 2 || line.starts_with("@@") {
                        title()
                    } else if line.starts_with('+') {
                        Style::new().green()
                    } else if line.starts_with('-') {
                        Style::new().red()
                    } else {
                        Style::new()
                    };
                    put(f, y, line.chars().skip(left).collect::<String>(), style)
                }
                put(
                    f,
                    page + 2,
                    format!(
                        "↑↓ scroll · ←→ pan · q close   {}/{}",
                        (start + page).min(lines.len() - 2),
                        lines.len() - 2
                    ),
                    title(),
                );
            })?;
            match read(true)?.0 {
                K::Esc | K::Char('q') => return Ok(()),
                K::Right => {
                    left = (left + 16).min(
                        lines
                            .iter()
                            .map(|s| s.chars().count())
                            .max()
                            .unwrap_or_default()
                            .saturating_sub(1),
                    )
                }
                K::Left => left = left.saturating_sub(16),
                k => start = scroll(k, start, page, lines.len() - 2),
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
        ..Row::default()
    };
    let pane = env::var("TMUX_PANE")?;
    let window = tm(&["display-message", "-p", "-t", &pane, "#{window_id}"])?;
    session(|t| {
        let (mut pos, mut start) = (0, 0);
        let mut next = Instant::now();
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
                        files = report.files;
                        branch = report.branch;
                        origin = report.origin;
                        error.clear();
                    }
                    Err(e) => {
                        files.clear();
                        branch.clear();
                        origin.clear();
                        error = format!("Git unavailable · {e}");
                        pos = 0;
                    }
                }
                next = Instant::now() + Duration::from_secs(3)
            }
            let (mut top, mut page) = (0, 0);
            t.draw(|f| {
                let h = f.area().height as usize;
                let w = (f.area().width as usize).saturating_sub(1).max(1);
                top = 0;
                let session = if recorded.is_empty() || recorded == &branch {
                    String::new()
                } else {
                    format!("Session · {recorded}")
                };
                for label in [format!("CHANGES · {branch}"), origin.clone(), session] {
                    for chunk in wrapped(&label, w, h.saturating_sub(top + 4)) {
                        put(f, top, chunk, if top == 0 { title() } else { Style::new() });
                        top += 1;
                    }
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
