use crate::model::*;
use anyhow::Result;
use regex::Regex;
use rusqlite::{Connection, OpenFlags};
use serde_json::Value;
use std::{
    cell::RefCell,
    collections::{HashMap, HashSet},
    fs,
    io::{BufRead, BufReader},
    path::{Path, PathBuf},
    sync::LazyLock,
    time::{Duration, UNIX_EPOCH},
};

mod claude;
mod codex;
mod google;
mod opencode;
pub(crate) use claude::message_tokens;
pub(crate) use codex::{output_text, poll, running_handles};
pub(crate) use opencode::valid_opencode_id;

pub fn scan(hours: u64) -> (Vec<Row>, Vec<String>) {
    let now = now();
    let cut = now - hours as f64 * 3600.;
    let mut rows = Vec::new();
    let mut errors = Vec::new();
    match codex::sessions(&folder("CODEX_HOME", ".codex"), now, cut) {
        Ok(v) => rows.extend(v),
        Err(e) => errors.push(format!("codex unavailable: {e}")),
    }
    rows.extend(claude::sessions(
        &folder("CLAUDE_CONFIG_DIR", ".claude"),
        cut,
    ));
    let gm = home().join(".gemini");
    match opencode::sessions(cut) {
        Ok(v) => rows.extend(v),
        Err(e) => errors.push(format!("opencode unavailable: {e}")),
    }
    match google::antigravity(&gm, cut) {
        Ok(v) => rows.extend(v),
        Err(e) => errors.push(format!("antigravity unavailable: {e}")),
    }
    rows.extend(mini(&state_dir().join("mini"), cut));
    consultations(&mut rows);
    rows.sort_by(|a, b| {
        let rank = |r: &Row| GROUPS.iter().position(|g| *g == group(&r.status));
        rank(a)
            .cmp(&rank(b))
            .then_with(|| b.stamp.total_cmp(&a.stamp))
    });
    (rows, errors)
}

fn dispatches(path: &Path) -> Option<HashSet<String>> {
    use std::io::{Read, Seek, SeekFrom};
    static REPORT: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"(?m)^consult: \d+ of \d+ agents answered\. Files: (/[^\r\n]+)$").unwrap()
    });
    let mut file = fs::File::open(path).ok()?;
    let meta = file.metadata().ok()?;
    if !meta.is_file() {
        return None;
    }
    file.seek(SeekFrom::Start(meta.len().saturating_sub(4_000_000)))
        .ok()?;
    let mut bytes = Vec::new();
    file.take(4_000_000).read_to_end(&mut bytes).ok()?;
    let mut found = HashSet::new();
    let mut collect = |output: &str| {
        let wrapper = serde_json::from_str::<Value>(output).ok();
        let output = wrapper
            .as_ref()
            .and_then(|v| v["output"].as_str())
            .unwrap_or(output);
        for m in REPORT.captures_iter(output) {
            found.insert(
                Path::new(&m[1])
                    .join("empty-workdir")
                    .to_string_lossy()
                    .into_owned(),
            );
        }
    };
    for line in String::from_utf8_lossy(&bytes)
        .lines()
        .filter(|l| l.contains("consult:"))
    {
        let Ok(e) = serde_json::from_str::<Value>(line) else {
            continue;
        };
        if e["isSidechain"] == true {
            continue;
        }
        let p = &e["payload"];
        if e["type"] == "response_item"
            && matches!(
                text(&p["type"]),
                "function_call_output" | "custom_tool_call_output"
            )
        {
            if let Some(parts) = p["output"].as_array() {
                for part in parts {
                    collect(text(&part["text"]));
                }
            } else {
                collect(text(&p["output"]));
            }
        } else if e["type"] == "user" {
            for part in e["message"]["content"].as_array().into_iter().flatten() {
                if part["type"] == "tool_result" {
                    collect(text(&part["content"]));
                }
            }
        }
    }
    Some(found)
}

// The dispatcher can share an output directory or make one per provider for a round.
fn consultation_round(cwd: &str) -> (&str, bool) {
    let path = cwd.strip_suffix("/empty-workdir").unwrap_or(cwd);
    for suffix in [
        "-local-codex",
        "-local-claude",
        "-local-gemini",
        "-local-agy",
        "-local-antigravity",
    ] {
        if let Some(prefix) = path.strip_suffix(suffix) {
            return (prefix, true);
        }
    }
    (path, false)
}

fn consultations(rows: &mut [Row]) {
    thread_local! {static REPORTS:Cache<HashSet<String>>=RefCell::default();}
    let mut batches = HashMap::<(String, bool), HashSet<String>>::new();
    for row in rows
        .iter()
        .filter(|r| r.batch && r.cwd.ends_with("/empty-workdir"))
    {
        let (prefix, split) = consultation_round(&row.cwd);
        batches
            .entry((prefix.into(), split))
            .or_default()
            .insert(row.app.clone());
    }
    if batches.is_empty() {
        return;
    }
    let mut owners = HashMap::<String, HashSet<Id>>::new();
    for row in rows.iter().filter(|r| {
        matches!(r.app.as_str(), "Codex" | "Claude")
            && !r.transcript.is_empty()
            && !r.cwd.ends_with("/empty-workdir")
    }) {
        let path = Path::new(&row.transcript);
        if let Some(dirs) = cached(&REPORTS, path, || dispatches(path)) {
            for dir in dirs {
                owners.entry(dir).or_default().insert(row.id());
            }
        }
    }
    // Only corroborated batch runs qualify. Never fold an interactive peer by cwd.
    for row in rows
        .iter_mut()
        .filter(|r| (r.batch || r.app == "Antigravity") && r.cwd.ends_with("/empty-workdir"))
    {
        let (prefix, split) = consultation_round(&row.cwd);
        if let Some(apps) = batches.get(&(prefix.into(), split)) {
            let matches = owners.get(&row.cwd);
            if matches.is_some() || (row.batch && apps.len() > 1) {
                row.helper = true;
                if row.parent.is_none()
                    && let Some(ids) = matches
                    && ids.len() == 1
                {
                    row.parent = ids.iter().next().cloned();
                }
            }
        }
    }
}

fn readonly(path: &Path) -> Result<Connection> {
    let db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    db.busy_timeout(Duration::from_millis(300))?;
    Ok(db)
}

fn files(root: &Path, pattern: &str) -> Vec<PathBuf> {
    let root = glob::Pattern::escape(&root.to_string_lossy());
    glob::glob(&format!("{root}/{pattern}"))
        .into_iter()
        .flatten()
        .flatten()
        .collect()
}

fn stamp(path: &Path) -> Option<f64> {
    Some(
        path.metadata()
            .ok()?
            .modified()
            .ok()?
            .duration_since(UNIX_EPOCH)
            .ok()?
            .as_secs_f64(),
    )
}

fn timestamp(v: &Value) -> Option<f64> {
    let s = v.as_str()?;
    if let Ok(date) = chrono::DateTime::parse_from_rfc3339(s) {
        return Some(date.timestamp_micros() as f64 / 1e6);
    }
    use chrono::TimeZone;
    let local = chrono::NaiveDateTime::parse_from_str(s, "%Y-%m-%dT%H:%M:%S%.f").ok()?;
    Some(
        chrono::Local
            .from_local_datetime(&local)
            .earliest()?
            .timestamp_micros() as f64
            / 1e6,
    )
}

fn json(path: &Path) -> Option<Value> {
    serde_json::from_slice(&fs::read(path).ok()?).ok()
}

fn lines(path: &Path) -> std::io::Result<impl Iterator<Item = String>> {
    Ok(BufReader::new(fs::File::open(path)?)
        .lines()
        .map_while(Result::ok))
}

fn text(v: &Value) -> &str {
    v.as_str().unwrap_or_default()
}
fn nonempty(s: &str) -> Option<&str> {
    (!s.is_empty()).then_some(s)
}
fn title(s: &str, id: &str) -> String {
    nonempty(s)
        .map(str::to_string)
        .unwrap_or_else(|| id.chars().take(8).collect())
}
fn finished(s: &str) -> bool {
    matches!(
        s,
        "completed"
            | "complete"
            | "done"
            | "success"
            | "succeeded"
            | "failed"
            | "error"
            | "stopped"
            | "killed"
            | "cancelled"
            | "canceled"
            | "aborted"
            | "terminated"
    )
}

// Keep parsed summaries only. Replacing a transcript must invalidate its cache even at equal size.
#[derive(PartialEq, Eq)]
struct Version(u64, u64, std::time::SystemTime);
fn version(path: &Path) -> std::io::Result<Version> {
    let m = path.metadata()?;
    #[cfg(unix)]
    let ino = std::os::unix::fs::MetadataExt::ino(&m);
    #[cfg(not(unix))]
    let ino = 0;
    Ok(Version(ino, m.len(), m.modified()?))
}
type Cache<T> = RefCell<HashMap<PathBuf, (Version, T)>>;
fn cached<T: Clone + 'static>(
    cache: &'static std::thread::LocalKey<Cache<T>>,
    path: &Path,
    parse: impl FnOnce() -> Option<T>,
) -> Option<T> {
    let key = version(path).ok()?;
    cache.with_borrow_mut(|items| {
        if let Some((v, item)) = items.get(path)
            && *v == key
        {
            return Some(item.clone());
        }
        let item = parse()?;
        if items.len() >= 1024 {
            items.clear();
        }
        items.insert(path.to_owned(), (key, item.clone()));
        Some(item)
    })
}

type Links = HashSet<(String, String)>;
fn rollup(rows: &mut [Row], links: &Links) {
    let states: HashMap<_, _> = rows
        .iter()
        .map(|r| (r.sid.clone(), r.status.clone()))
        .collect();
    let mut children = HashMap::<_, Vec<_>>::new();
    for (parent, child) in links {
        if states.contains_key(child) {
            children
                .entry(parent.as_str())
                .or_default()
                .push(child.as_str());
        }
    }
    for row in rows {
        let Some(subs) = children.get(row.sid.as_str()) else {
            continue;
        };
        let mut pending = subs.clone();
        let mut seen = HashSet::from([row.sid.as_str()]);
        let (mut active, mut blocked, mut uncertain) = (0, false, false);
        while let Some(child) = pending.pop() {
            if !seen.insert(child) {
                continue;
            }
            match states[child].as_str() {
                "Working" => active += 1,
                "Require input" => blocked = true,
                "Quiet" | "Unknown" => uncertain = true,
                _ => (),
            }
            if let Some(next) = children.get(child) {
                pending.extend(next);
            }
        }
        if active > 0 {
            with_work(row, active, "active subagent");
        } else if row.status != "Working" {
            if blocked {
                row.status = "Require input".into();
                row.detail = "Child needs input".into();
            } else if uncertain && matches!(row.status.as_str(), "Review" | "Done") {
                row.status = "Quiet".into();
                row.detail = "Child completion unconfirmed".into();
            }
        }
    }
}

fn mini(dir: &Path, cut: f64) -> Vec<Row> {
    static JOB: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"^\d{8}-\d{6}-(claude|codex|opencode)-\d+$").unwrap());
    files(dir, "*.json")
        .into_iter()
        .filter_map(|path| {
            let sid = path.file_stem()?.to_str()?;
            if !JOB.is_match(sid) {
                return None;
            }
            let d = json(&path)?;
            let stamp = stamp(&path)?;
            let status = d["status"].as_str()?;
            if (stamp < cut && status != "Working")
                || !matches!(
                    status,
                    "Working"
                        | "Require input"
                        | "Review"
                        | "Done"
                        | "Idle"
                        | "Stopped"
                        | "Quiet"
                        | "Unknown"
                )
            {
                return None;
            }
            let parent = nonempty(text(&d["source"]["app"]))
                .zip(nonempty(text(&d["source"]["sid"])))
                .map(|(a, s)| (a.into(), s.into()));
            let title = d["title"].as_str()?;
            let cwd = d["cwd"].as_str()?;
            let (key, source) = ticket(title, "", cwd, "");
            Some(Row {
                app: d["app"].as_str()?.into(),
                sid: sid.into(),
                status: status.into(),
                stamp,
                cwd: cwd.into(),
                title: format!("Mini · {title}"),
                detail: format!("Mac mini · {}", d["mode"].as_str()?),
                key,
                source,
                prompted: d["started"].as_f64()?,
                mini: true,
                parent,
                ..Row::default()
            })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn consultation_uses_recorded_output_and_respects_interactive_peers() {
        let dir = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        let report = format!("consult: 3 of 3 agents answered. Files: {}", dir.display());
        let wrapper = serde_json::json!({"output":report,"exit_code":0});
        let event = serde_json::json!({"type":"response_item","payload":{"type":"custom_tool_call_output","output":[{"text":wrapper.to_string()}]}});
        fs::write(&dir, event.to_string()).unwrap();
        let mut rows = [
            Row {
                app: "Codex".into(),
                sid: "root".into(),
                transcript: dir.to_string_lossy().into_owned(),
                ..Default::default()
            },
            Row {
                app: "Claude".into(),
                batch: true,
                cwd: dir.join("empty-workdir").to_string_lossy().into_owned(),
                ..Default::default()
            },
            Row {
                app: "Codex".into(),
                sid: "peer".into(),
                cwd: dir.join("empty-workdir").to_string_lossy().into_owned(),
                ..Default::default()
            },
        ];
        let mut mixed = [rows[1].clone(), rows[2].clone(), rows[2].clone()];
        mixed[1].batch = true;
        mixed[2].app = "Antigravity".into();
        consultations(&mut mixed);
        assert!(mixed[0].helper && mixed[1].helper && !mixed[2].helper);
        consultations(&mut rows);
        fs::remove_file(dir).unwrap();
        assert_eq!(rows[1].parent, Some(rows[0].id()));
        assert!(!rows[2].helper);
    }

    #[test]
    fn nested_status_counts_original_workers_once() {
        let mut rows = ["a", "b", "c"].map(|id| Row {
            sid: id.into(),
            status: if id == "c" { "Working" } else { "Done" }.into(),
            ..Row::default()
        });
        let links = [("a", "b"), ("b", "c"), ("c", "a")]
            .into_iter()
            .map(|(p, c)| (p.into(), c.into()))
            .collect();
        rollup(&mut rows, &links);
        assert_eq!(rows[0].work, "1 active subagent");
        assert_eq!(rows[1].work, "1 active subagent");
        assert!(rows[2].work.is_empty());
    }
}
