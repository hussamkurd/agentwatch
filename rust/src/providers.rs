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
pub(crate) use claude::message_tokens;
pub(crate) use codex::{output_text, poll, running_handles};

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
    rows.extend(google::gemini(&gm, now, cut));
    match google::antigravity(&gm, cut) {
        Ok(v) => rows.extend(v),
        Err(e) => errors.push(format!("antigravity unavailable: {e}")),
    }
    rows.extend(mini(&state_dir().join("mini"), cut));
    rows.sort_by(|a, b| {
        let rank = |r: &Row| GROUPS.iter().position(|g| *g == group(&r.status));
        rank(a)
            .cmp(&rank(b))
            .then_with(|| b.stamp.total_cmp(&a.stamp))
    });
    (rows, errors)
}

fn folder(name: &str, default: &str) -> PathBuf {
    match std::env::var_os(name).map(PathBuf::from) {
        Some(path) => path
            .strip_prefix("~")
            .map(|p| home().join(p))
            .unwrap_or(path),
        None => home().join(default),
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
        LazyLock::new(|| Regex::new(r"^\d{8}-\d{6}-(claude|codex|gemini|opencode)-\d+$").unwrap());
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
