use regex::Regex;
use std::{
    env,
    path::{Path, PathBuf},
    sync::LazyLock,
    time::{SystemTime, UNIX_EPOCH},
};
use unicode_width::UnicodeWidthChar;

pub type Id = (String, String);

#[derive(Clone, Debug, Default)]
pub struct Row {
    pub app: String,
    pub status: String,
    pub stamp: f64,
    pub cwd: String,
    pub title: String,
    pub sid: String,
    pub detail: String,
    pub background: bool,
    pub key: String,
    pub source: String,
    pub tokens: Option<u64>,
    pub prompted: f64,
    pub mini: bool,
    pub work: String,
    pub preview: String,
    pub transcript: String,
    pub parent: Option<Id>,
    pub batch: bool,
    pub helper: bool,
    pub branches: Vec<String>,
}
impl Row {
    pub fn id(&self) -> Id {
        (self.app.clone(), self.sid.clone())
    }
}

pub fn now() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs_f64()
}
pub fn home() -> PathBuf {
    env::home_dir().expect("Cannot determine home directory")
}
pub fn state_dir() -> PathBuf {
    env::var_os("XDG_STATE_HOME")
        .filter(|x| !x.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| home().join(".local/state"))
        .join("agentwatch")
}
pub fn clean(s: &str) -> String {
    s.split(|c: char| c.is_control() || c.is_whitespace())
        .filter(|x| !x.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}
pub const GROUPS: [&str; 8] = [
    "ACTIVE",
    "NEEDS DECISION",
    "READY FOR REVIEW",
    "DONE",
    "IDLE",
    "STOPPED",
    "QUIET",
    "UNKNOWN",
];
pub fn group(status: &str) -> &'static str {
    GROUPS[match status {
        "Working" => 0,
        "Require input" => 1,
        "Review" => 2,
        "Done" => 3,
        "Idle" => 4,
        "Stopped" => 5,
        "Quiet" => 6,
        _ => 7,
    }]
}

pub fn ticket(title: &str, prompt: &str, cwd: &str, branch: &str) -> (String, String) {
    static KEY: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"[A-Z][A-Z0-9_]{1,14}-[1-9][0-9]*").unwrap());
    let folder = Path::new(cwd)
        .file_name()
        .and_then(|x| x.to_str())
        .unwrap_or_default();
    for (source, text) in [
        ("title", title),
        ("prompt", prompt),
        ("folder", folder),
        ("branch", branch),
    ] {
        let mut found = None;
        for hit in KEY.find_iter(text) {
            let key = hit.as_str();
            if text[..hit.start()].ends_with(|c: char| c.is_ascii_alphanumeric())
                || text[hit.end()..].starts_with(|c: char| c.is_ascii_alphanumeric())
                || ["UTF-", "ISO-", "RFC-", "SHA-", "GPT-", "HTTP-"]
                    .iter()
                    .any(|prefix| key.starts_with(prefix))
            {
                continue;
            }
            if found.is_some_and(|prev| prev != key) {
                return (String::new(), "multiple tickets".into());
            }
            found = Some(key);
        }
        if let Some(key) = found {
            return (key.into(), source.into());
        }
    }
    Default::default()
}
pub fn short_title(row: &Row) -> String {
    let title = clean(&row.title);
    if row.key.is_empty() {
        return title;
    }
    let start = title.strip_prefix('[').unwrap_or(&title);
    if let Some(rest) = start.strip_prefix(&row.key) {
        let rest = rest.strip_prefix(']').unwrap_or(rest);
        if let Some(s) = rest.trim_start().strip_prefix(['-', ':', '–', '—']) {
            return s.trim_start().into();
        }
        if rest.is_empty() || rest.starts_with(char::is_whitespace) {
            return rest.trim_start().into();
        }
    }
    title
}
pub fn project_name(row: &Row) -> &str {
    Path::new(&row.cwd)
        .file_name()
        .and_then(|x| x.to_str())
        .unwrap_or("/")
}
pub fn task(row: &Row) -> String {
    [row.key.as_str(), project_name(row), &short_title(row)]
        .into_iter()
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" - ")
}
pub fn clip(s: &str, mut width: usize) -> String {
    s.chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .take_while(|c| {
            if let Some(left) = width.checked_sub(c.width().unwrap_or(1)) {
                width = left;
                true
            } else {
                false
            }
        })
        .collect()
}
pub fn with_work(row: &mut Row, count: usize, reason: &str) {
    if count == 0 {
        return;
    }
    let plural = if count > 1 { "s" } else { "" };
    let input = if row.status == "Require input" {
        " · input needed"
    } else {
        ""
    };
    row.work = format!("{count} {reason}{plural}{input}");
    row.detail = row.work.clone();
    row.status = "Working".into();
}

pub fn folder(name: &str, default: &str) -> PathBuf {
    match std::env::var_os(name).map(PathBuf::from) {
        Some(path) => path
            .strip_prefix("~")
            .map(|p| home().join(p))
            .unwrap_or(path),
        None => home().join(default),
    }
}
