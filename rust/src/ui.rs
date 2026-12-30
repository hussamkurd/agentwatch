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
                return Ok((K::Enter, Some((m.column as usize, m.row as usize))));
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
            if y >= 3 && y - 3 + start < labels.len() {
                return Ok(Some(y - 3 + start));
            }
            continue;
        }
        match k {
            K::Esc | K::Char('q') => return Ok(None),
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
    if let Ok(bytes) = std::fs::read(home().join(".gemini/projects.json"))
        && let Ok(json) = serde_json::from_slice::<serde_json::Value>(&bytes)
        && let Some(obj) = json["projects"].as_object()
    {
        list.extend(obj.keys().cloned())
    }
    let db = env::var_os("CODEX_HOME")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| home().join(".codex"))
        .join("state_5.sqlite");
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
    let cl = env::var_os("CLAUDE_CONFIG_DIR")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| home().join(".claude"));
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
    let agents = [
        "Claude",
        "Codex",
        "Gemini",
        if kind.starts_with("DELEGATE") {
            "OpenCode"
        } else {
            "Antigravity"
        },
    ];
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
            K::Left | K::BackTab => app = (app + 3) % 4,
            K::Right | K::Tab => app = (app + 1) % 4,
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
