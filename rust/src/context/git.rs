use crate::model::{Row, clean};
use anyhow::{Context, Result, ensure};
use std::{
    collections::HashMap,
    env, fs,
    io::{self, Read, Seek},
    os::unix::fs::OpenOptionsExt,
    path::Path,
    process::{Command, Stdio},
    thread,
    time::{Duration, Instant},
};
use wait_timeout::ChildExt;

#[derive(Clone)]
struct Report {
    lines: Vec<String>,
    compact: String,
}
impl Report {
    fn message(s: &str) -> Self {
        Self {
            lines: vec![s.to_owned()],
            compact: s.to_owned(),
        }
    }
}
type Key = (String, Vec<String>);
#[derive(Default)]
pub struct Git {
    cache: HashMap<Key, (Instant, Report)>,
    pending: HashMap<Key, thread::JoinHandle<Report>>,
}
impl Git {
    fn report(&mut self, row: &Row) -> Report {
        if !Path::new(&row.cwd).is_absolute() {
            return Report::message("Git unavailable");
        }
        let now = Instant::now();
        let done: Vec<_> = self
            .pending
            .iter()
            .filter(|(_, h)| h.is_finished())
            .map(|(k, _)| k.clone())
            .collect();
        for key in done {
            if let Some(handle) = self.pending.remove(&key)
                && let Ok(report) = handle.join()
            {
                self.cache.insert(key, (now, report));
            }
        }
        while self.cache.len() > 128 {
            if let Some(key) = self
                .cache
                .iter()
                .min_by_key(|(_, v)| v.0)
                .map(|(k, _)| k.clone())
            {
                self.cache.remove(&key);
            }
        }
        let key = (row.cwd.clone(), row.branches.clone());
        let hit = self.cache.get(&key);
        if hit.is_none_or(|v| v.0.elapsed() >= Duration::from_secs(10))
            && !self.pending.contains_key(&key)
            && self.pending.len() < 2
        {
            let (cwd, branches) = key.clone();
            if let Ok(worker) =
                thread::Builder::new().spawn(move || match checkout(&cwd, &branches) {
                    Ok(report) => report,
                    Err(e)
                        if e.downcast_ref::<io::Error>()
                            .is_some_and(|e| e.kind() == io::ErrorKind::TimedOut) =>
                    {
                        Report::message("Git timed out")
                    }
                    Err(_) => Report::message("Git unavailable"),
                })
            {
                self.pending.insert(key, worker);
            }
        }
        hit.map(|v| v.1.clone())
            .unwrap_or_else(|| Report::message("Checking Git…"))
    }
    pub fn context(&mut self, row: &Row) -> String {
        let checkout = self.report(row).compact;
        if row.branches.is_empty() {
            checkout
        } else {
            format!("Session {} · {checkout}", row.branches.join(", "))
        }
    }
    pub fn lines(&mut self, row: &Row) -> Vec<String> {
        self.report(row).lines
    }
}
pub(super) fn run(cmd: &mut Command, deadline: Instant) -> Result<()> {
    let mut child = cmd.stdin(Stdio::null()).stderr(Stdio::null()).spawn()?;
    match child.wait_timeout(deadline.saturating_duration_since(Instant::now())) {
        Ok(Some(status)) => ensure!(status.success(), "command failed"),
        result => {
            let _ = child.kill();
            let _ = child.wait();
            result?;
            return Err(io::Error::from(io::ErrorKind::TimedOut).into());
        }
    }
    Ok(())
}
struct Repo<'a> {
    cwd: &'a str,
    deadline: Instant,
    config: Vec<String>,
}
impl Repo<'_> {
    fn read(&self, args: &[&str]) -> Result<String> {
        let path = env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        let mut output = fs::OpenOptions::new()
            .create_new(true)
            .read(true)
            .write(true)
            .mode(0o600)
            .open(&path)?;
        fs::remove_file(path)?;
        let mut cmd = Command::new("/usr/bin/git");
        for (key, _) in env::vars_os() {
            if key.to_string_lossy().starts_with("GIT_") {
                cmd.env_remove(key);
            }
        }
        cmd.env("LC_ALL", "C")
            .env("GIT_TERMINAL_PROMPT", "0")
            .env("GIT_NO_LAZY_FETCH", "1")
            .current_dir(self.cwd)
            .args([
                "--no-optional-locks",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "protocol.allow=never",
            ])
            .args(&self.config)
            .args(args)
            .stdout(output.try_clone()?);
        run(&mut cmd, self.deadline)?;
        ensure!(
            output.metadata()?.len() <= 2_000_000,
            "oversized git output"
        );
        output.rewind()?;
        let mut buf = Vec::new();
        output.read_to_end(&mut buf)?;
        Ok(String::from_utf8_lossy(&buf).into_owned())
    }
    fn delta(&self, span: &str) -> Result<(Vec<String>, u64, u64)> {
        let diff = self.read(&[
            "diff",
            "--numstat",
            "-z",
            "--no-relative",
            "--no-renames",
            "--no-ext-diff",
            "--no-textconv",
            "--ignore-submodules=all",
            span,
            "--",
        ])?;
        let (mut paths, mut added, mut removed) = (vec![], 0, 0);
        for record in diff.split_terminator('\0') {
            let mut fields = record.splitn(3, '\t');
            let (Some(p), Some(m), Some(path)) = (fields.next(), fields.next(), fields.next())
            else {
                anyhow::bail!("invalid diff")
            };
            paths.push(clean(path));
            if p != "-" {
                added += p.parse::<u64>()?;
                removed += m.parse::<u64>()?
            }
        }
        Ok((paths, added, removed))
    }
    fn comparisons(&self, branches: &[String]) -> Result<Vec<String>> {
        let refs = self.read(&[
            "for-each-ref",
            "--format=%(refname)%09%(objectname)%09%(symref)",
            "refs/heads",
            "refs/remotes/origin/HEAD",
        ])?;
        let mut heads = HashMap::new();
        let mut base = None;
        for line in refs.lines() {
            let mut fields = line.split('\t');
            if let (Some(name), Some(sha), Some(target)) =
                (fields.next(), fields.next(), fields.next())
            {
                if name == "refs/remotes/origin/HEAD" && !target.is_empty() {
                    base = Some((target.trim_start_matches("refs/remotes/"), sha))
                } else if let Some(local) = name.strip_prefix("refs/heads/") {
                    heads.insert(local, sha);
                }
            }
        }
        let default = base.or_else(|| {
            ["main", "master"]
                .into_iter()
                .find_map(|b| heads.get(b).map(|head| (b, *head)))
        });
        let mut lines = vec![];
        for name in branches {
            let label = format!("Branch {}", clean(name));
            if let (Some((branch, base)), Some(&head)) = (default, heads.get(name.as_str())) {
                if name == branch && head == base {
                    lines.push(format!("{label} · default branch"));
                    continue;
                }
                if let Ok((paths, added, removed)) = self.delta(&format!("{base}...{head}")) {
                    let summary = if paths.is_empty() {
                        "no unique changes".to_string()
                    } else {
                        format!("{} +{added} -{removed}", count(paths.len()))
                    };
                    lines.push(format!("{label} vs {} · {summary}", clean(branch)));
                    if !paths.is_empty() {
                        lines.push(format!(
                            "Committed paths · {}",
                            paths[..paths.len().min(20)].join(", ")
                        ))
                    }
                    continue;
                }
            }
            lines.push(format!("{label} · comparison unavailable"))
        }
        Ok(lines)
    }
}
fn count(n: usize) -> String {
    format!("{n} file{}", if n == 1 { "" } else { "s" })
}
fn checkout(cwd: &str, branches: &[String]) -> Result<Report> {
    let mut repo = Repo {
        cwd,
        deadline: Instant::now() + Duration::from_secs(2),
        config: vec![],
    };
    for key in repo
        .read(&["config", "--list", "--name-only", "-z"])?
        .split_terminator('\0')
    {
        if key.starts_with("filter.")
            && [".clean", ".process", ".required"]
                .iter()
                .any(|s| key.ends_with(s))
        {
            repo.config.extend([
                "-c".to_string(),
                format!(
                    "{key}={}",
                    if key.ends_with(".required") {
                        "false"
                    } else {
                        ""
                    }
                ),
            ]);
        }
    }
    let status = repo.read(&[
        "status",
        "--branch",
        "--porcelain=v2",
        "--no-renames",
        "--untracked-files=all",
        "--ignore-submodules=all",
        "--no-ahead-behind",
        "-z",
    ])?;
    let mut records = status.split_terminator('\0');
    let oid = records
        .next()
        .and_then(|s| s.strip_prefix("# branch.oid "))
        .context("missing head")?;
    let name = records
        .next()
        .and_then(|s| s.strip_prefix("# branch.head "))
        .context("missing branch")?;
    let branch = if name == "(detached)" {
        format!("detached {}", oid.chars().take(8).collect::<String>())
    } else {
        clean(name)
    };
    let mut files = vec![];
    for line in records {
        if let Some(path) = line.strip_prefix("? ") {
            files.push(format!("?? {}", clean(path)))
        } else if line.starts_with("1 ") || line.starts_with("u ") {
            let name = line
                .splitn(if line.starts_with("1 ") { 9 } else { 11 }, ' ')
                .last()
                .unwrap_or_default();
            files.push(format!(
                "{} {}",
                line.get(2..4).unwrap_or("??"),
                clean(name)
            ))
        }
    }
    let mut added = 0;
    let mut removed = 0;
    if !files.is_empty() {
        let tree = if oid == "(initial)" {
            repo.read(&["hash-object", "-t", "tree", "--stdin"])?
        } else {
            oid.to_owned()
        };
        (_, added, removed) = repo.delta(tree.trim())?;
    }
    let summary = format!("{branch} · {} · +{added} -{removed}", count(files.len()));
    let mut compact = format!("Checkout {summary}");
    if let Some(first) = files.first() {
        compact.push_str(&format!(" · {}", &first[3..]))
    }
    let mut lines = vec![
        summary,
        "Checkout · line counts cover tracked text changes against HEAD".into(),
    ];
    if !branches.is_empty() {
        let comparisons = repo
            .comparisons(branches)
            .unwrap_or_else(|_| vec!["Branch comparison unavailable".into()]);
        for line in comparisons.iter().take(2) {
            compact.push_str(" · ");
            compact.push_str(line)
        }
        lines.extend(comparisons)
    }
    if files.len() > 200 {
        let left = files.len() - 200;
        files.truncate(200);
        files.push(format!("… {left} more files"));
    }
    lines.extend(files);
    Ok(Report { lines, compact })
}
