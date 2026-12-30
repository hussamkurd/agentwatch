mod git;
#[cfg(test)]
mod tests;
mod usage;
use crate::{
    model::*,
    providers::{output_text, poll, running_handles},
};
pub use git::Git;
use regex::Regex;
use serde_json::Value;
use std::{
    collections::HashMap,
    fs::{self, File},
    io::{Read, Seek, SeekFrom},
    os::unix::fs::MetadataExt,
    process::{Command, Stdio},
    sync::LazyLock,
    time::{Duration, Instant},
};
pub use usage::usage_lines;

#[derive(Default)]
pub struct Alerts {
    pub latest: Option<Id>,
    previous: HashMap<Id, &'static str>,
}
impl Alerts {
    fn changes(
        &mut self,
        enabled: bool,
        rows: &[Row],
        reasons: &HashMap<Id, String>,
    ) -> Option<String> {
        if !enabled {
            self.previous.clear();
            return None;
        }
        let mut states = HashMap::new();
        let mut changes = Vec::new();
        for row in rows {
            let id = row.id();
            let state = if row.status == "Require input"
                || reasons.get(&id).is_some_and(|s| !s.is_empty())
            {
                "needs attention"
            } else if matches!(row.status.as_str(), "Review" | "Done") {
                "finished"
            } else {
                ""
            };
            if !state.is_empty() && self.previous.get(&id).is_some_and(|s| *s != state) {
                changes.push(row)
            }
            states.insert(id, state);
        }
        self.previous = states;
        let latest = changes
            .iter()
            .max_by(|a, b| a.stamp.total_cmp(&b.stamp))?
            .id();
        let message = if changes.len() == 1 {
            format!("A session {}.", self.previous[&latest])
        } else {
            format!("{} sessions need attention or finished.", changes.len())
        };
        self.latest = Some(latest);
        Some(message)
    }
    pub fn update(&mut self, enabled: bool, rows: &[Row], reasons: &HashMap<Id, String>) -> String {
        let Some(message) = self.changes(enabled, rows, reasons) else {
            return String::new();
        };
        let mut cmd = Command::new(if cfg!(feature = "test-tools") {
            "osascript"
        } else {
            "/usr/bin/osascript"
        });
        cmd.args([
            "-e",
            "on run argv\ndisplay notification (item 1 of argv) with title \"AgentWatch\"\nend run",
            &message,
        ])
        .stdout(Stdio::null());
        if git::run(&mut cmd, Instant::now() + Duration::from_secs(1)).is_err() {
            "Notification failed · check macOS permissions".into()
        } else {
            String::new()
        }
    }
}

#[derive(Clone, Default, Debug)]
pub struct Insight {
    pub activity: String,
    pub preview: String,
    pub attention: String,
    pub tests: String,
    pub branches: Vec<String>,
}

pub fn reply_lines(text: &str, width: usize) -> Vec<String> {
    if width == 0 {
        return vec![];
    }
    static EMPHASIS: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"\*\*(.+?)\*\*|\x60([^\x60]+)\x60").unwrap());
    let paragraphs = text
        .lines()
        .map(clean)
        .filter(|s| s.contains(|c| !matches!(c, '|' | ' ' | ':' | '-')))
        .map(|s| {
            let body = s.trim_start_matches('#');
            let s = if s.len() - body.len() <= 6 && body.starts_with(' ') {
                body.trim_start()
            } else {
                &s
            };
            let line = EMPHASIS.replace_all(s, "$1$2");
            if line.len() > 1 && line.starts_with('|') && line.ends_with('|') {
                line[1..line.len() - 1]
                    .split('|')
                    .map(str::trim)
                    .collect::<Vec<_>>()
                    .join(" · ")
            } else {
                line.into_owned()
            }
        })
        .collect::<Vec<_>>();
    let all = paragraphs.join(" ");
    let mut remaining = all.as_str();
    let mut lines = vec![];
    while !remaining.is_empty() && lines.len() < 2 {
        let mut part = clip(remaining, width);
        if part.len() < remaining.len()
            && !remaining[part.len()..].starts_with(char::is_whitespace)
            && let Some(pos) = part.rfind(' ')
        {
            part.truncate(pos)
        }
        remaining = remaining[part.len()..].trim_start();
        lines.push(part);
    }
    if !remaining.is_empty() {
        let mut tail = remaining.to_owned();
        if clip(&tail, width) != tail {
            if let Some(q) = paragraphs.last()
                && q.ends_with('?')
                && remaining.ends_with(q)
            {
                tail = format!("… {q}")
            }
            if clip(&tail, width) != tail {
                tail = format!("{}…", clip(&tail, width - 1).trim_end())
            }
        }
        lines.push(tail)
    }
    lines
}

fn records(row: &Row, limit: u64, mut visit: impl FnMut(&Value)) -> std::io::Result<()> {
    let mut file = File::open(&row.transcript)?;
    let len = file.metadata()?.len();
    file.seek(SeekFrom::Start(len.saturating_sub(limit)))?;
    let mut bytes = vec![];
    file.take(limit).read_to_end(&mut bytes)?;
    let mut raw = bytes.as_slice();
    if len > limit {
        raw = raw.splitn(2, |&c| c == b'\n').nth(1).unwrap_or_default()
    }
    let gem = row.app == "Gemini";
    let snapshot = gem && row.transcript.ends_with(".json");
    for line in raw.split(|&c| !snapshot && c == b'\n') {
        let Ok(event) = serde_json::from_slice::<Value>(line) else {
            continue;
        };
        if !event.is_object() || event["isSidechain"] == true {
            continue;
        }
        if gem && let Some(messages) = event.get("$set").unwrap_or(&event)["messages"].as_array() {
            for m in messages.iter().filter(|m| m.is_object()) {
                visit(m)
            }
        } else if !snapshot {
            visit(&event)
        }
    }
    Ok(())
}
fn text(v: &Value) -> &str {
    v.as_str().unwrap_or_default()
}
fn tool(name: &str, raw: &Value) -> String {
    static TEST: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"^(?:pytest|python[3.0-9]* -m (?:pytest|unittest)|(?:npm|yarn|pnpm|cargo|go) test|node --test|bundle exec rspec)(?:\s|$)").unwrap()
    });
    let parsed = raw
        .as_str()
        .and_then(|s| serde_json::from_str::<Value>(s).ok());
    let arg = parsed.as_ref().unwrap_or(raw);
    let cmd = arg.get("cmd").or_else(|| arg.get("command")).unwrap_or(arg);
    let joined = if let Some(parts) = cmd.as_array() {
        if parts.len() == 3 && matches!(text(&parts[1]), "-c" | "-lc") {
            text(&parts[2]).to_owned()
        } else {
            parts.iter().map(text).collect::<Vec<_>>().join(" ")
        }
    } else {
        text(cmd).into()
    };
    if TEST.is_match(joined.trim()) && !joined.contains([';', '&', '|', '\n']) {
        "tests".into()
    } else if name.is_empty() {
        "command".into()
    } else {
        clean(name).chars().take(48).collect()
    }
}
impl Insight {
    fn branch(&mut self, s: &str) {
        if s.is_empty() {
            return;
        }
        self.branches.retain(|b| b != s);
        self.branches.insert(0, s.into());
        self.branches.truncate(3);
    }
    fn reply(&mut self, v: &Value) {
        let words = if let Some(parts) = v.as_array() {
            parts
                .iter()
                .filter(|p| matches!(text(&p["type"]), "text" | "output_text"))
                .filter_map(|p| p["text"].as_str())
                .collect::<Vec<_>>()
                .join("\n")
        } else {
            text(v).into()
        };
        let reply = words
            .chars()
            .take(8192)
            .collect::<String>()
            .lines()
            .map(clean)
            .collect::<Vec<_>>()
            .join("\n");
        let reply = reply.trim();
        if !reply.is_empty() {
            self.preview = reply.into()
        }
    }
    fn start(&mut self, label: &str) {
        if label == "tests" {
            self.tests.clear()
        }
        self.activity = format!("Running {label}")
    }
    fn finish(&mut self, label: &str, failed: Option<bool>, error: &str) {
        if let Some(failed) = failed {
            self.attention = if failed { error } else { "" }.into();
            if label == "tests" {
                self.tests = if failed {
                    "Tests failed"
                } else {
                    "Tests passed"
                }
                .into()
            }
        }
        self.activity = format!("Finished {label}");
    }
    fn codex(&mut self, p: &Value, calls: &mut HashMap<String, String>) {
        let call = text(&p["call_id"]);
        let kind = text(&p["type"]);
        match kind {
            "message" | "agent_message"
                if !p["phase"].is_null() && p["phase"] != "final_answer" => {}
            "message" if p["role"] == "assistant" => self.reply(&p["content"]),
            "agent_message" => self.reply(&p["message"]),
            "task_complete" | "turn_complete" => {
                self.reply(&p["last_agent_message"]);
                self.activity.clear();
                if self.attention == "Approval needed" {
                    self.attention.clear()
                }
            }
            "task_started" | "turn_started" | "user_message" => {
                self.activity.clear();
                self.attention.clear()
            }
            "exec_approval_request" | "apply_patch_approval_request" => {
                self.attention = "Approval needed".into()
            }
            "blocked" | "task_blocked" => self.attention = "Task blocked".into(),
            _ if p["status"] == "blocked" => self.attention = "Task blocked".into(),
            "error" | "turn_failed" => self.attention = "Turn failed".into(),
            "function_call" | "custom_tool_call" | "exec_command_begin" => {
                let label = poll(p)
                    .and_then(|id| calls.get(&id).cloned())
                    .unwrap_or_else(|| {
                        tool(
                            text(&p["name"]),
                            p.get("arguments")
                                .or_else(|| p.get("command"))
                                .unwrap_or(&p["input"]),
                        )
                    });
                self.start(&label);
                calls.insert(call.into(), label);
            }
            "function_call_output" | "custom_tool_call_output" | "exec_command_end" => {
                static BRANCH: LazyLock<Regex> = LazyLock::new(|| {
                    Regex::new(r"(?m)^Switched to (?:a new )?branch '([^'\n]+)'$").unwrap()
                });
                let label = calls
                    .get(call)
                    .cloned()
                    .unwrap_or_else(|| tool("", &p["command"]));
                let out = output_text(p);
                for m in BRANCH.captures_iter(&out) {
                    self.branch(&m[1])
                }
                let handles = running_handles(&out);
                if !handles.is_empty() {
                    for h in handles {
                        calls.insert(h, label.clone());
                    }
                    self.activity = format!("Running {label}");
                    return;
                }
                let code = p["exit_code"].as_i64().or_else(|| {
                    out.chars()
                        .take(300)
                        .collect::<String>()
                        .lines()
                        .find_map(|line| {
                            line.strip_prefix("Process exited with code ")?
                                .trim_end()
                                .parse()
                                .ok()
                        })
                });
                self.finish(&label, code.map(|c| c != 0), "Command failed");
            }
            _ => {}
        }
    }
    fn event(&mut self, app: &str, e: &Value, calls: &mut HashMap<String, String>) {
        let kind = text(&e["type"]);
        let branch = if app == "Codex" && kind == "session_meta" {
            &e["payload"]["git"]["branch"]
        } else {
            &e["gitBranch"]
        };
        self.branch(text(branch));
        if app == "Codex" {
            self.codex(&e["payload"], calls);
            return;
        }
        let content = if app == "Claude" {
            &e["message"]["content"]
        } else {
            &e["content"]
        };
        if kind == "user" && (app == "Gemini" || content.is_string()) {
            self.attention.clear();
            self.activity.clear()
        }
        if (app == "Claude" && kind == "assistant") || (app == "Gemini" && kind == "gemini") {
            let old = std::mem::take(&mut self.preview);
            self.reply(content);
            if self.preview.is_empty() {
                self.preview = old
            } else {
                self.activity.clear()
            }
        }
        if app == "Claude" {
            for part in content.as_array().into_iter().flatten() {
                match (kind, text(&part["type"])) {
                    ("assistant", "tool_use") => {
                        let label = tool(text(&part["name"]), &part["input"]);
                        self.start(&label);
                        calls.insert(text(&part["id"]).into(), label);
                    }
                    ("user", "tool_result") if part["status"] == "blocked" => {
                        self.attention = "Tool blocked".into()
                    }
                    ("user", "tool_result") => {
                        let label = calls
                            .get(text(&part["tool_use_id"]))
                            .map(String::as_str)
                            .unwrap_or("tool");
                        if part["is_error"].is_null() {
                            self.attention.clear()
                        }
                        self.finish(label, part["is_error"].as_bool(), "Tool failed")
                    }
                    _ => {}
                }
            }
        } else if app == "Gemini" && kind == "error" {
            self.attention = "Turn failed".into()
        } else if app == "Gemini" && kind == "gemini" {
            for c in e["toolCalls"].as_array().into_iter().flatten() {
                let label = tool(text(&c["name"]), &c["args"]);
                if label == "tests" {
                    self.tests.clear()
                }
                match text(&c["status"]) {
                    "error" | "failed" | "success" => {
                        self.finish(&label, Some(c["status"] != "success"), "Tool failed")
                    }
                    "blocked" => self.attention = "Tool blocked".into(),
                    "awaiting_approval" => self.attention = "Approval needed".into(),
                    "running" | "executing" | "in_progress" | "pending" => self.start(&label),
                    _ => {}
                }
            }
        }
    }
}
type Cached = HashMap<(String, String), (u64, u64, i64, i64, Insight)>;
thread_local! {static CACHE:std::cell::RefCell<Cached>=std::cell::RefCell::new(HashMap::new());}
pub fn inspect(row: &Row) -> Insight {
    if row.mini || row.transcript.is_empty() {
        return Insight::default();
    }
    let Ok(m) = fs::metadata(&row.transcript) else {
        return Insight::default();
    };
    if !m.is_file() {
        return Insight::default();
    }
    let key = (row.app.clone(), row.transcript.clone());
    let version = (m.ino(), m.len(), m.mtime(), m.mtime_nsec());
    CACHE.with_borrow_mut(|cache| {
        if let Some((ino, len, sec, ns, info)) = cache.get(&key)
            && (*ino, *len, *sec, *ns) == version
        {
            return info.clone();
        }
        let mut info = Insight::default();
        let mut calls = HashMap::new();
        if records(row, 256 * 1024, |e| info.event(&row.app, e, &mut calls)).is_ok() {
            if cache.len() >= 512 {
                cache.clear()
            }
            cache.insert(
                key,
                (version.0, version.1, version.2, version.3, info.clone()),
            );
        }
        info
    })
}
