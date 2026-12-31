use crate::model::{Row, clean};
use anyhow::{Context, Result, ensure};
use std::{
    collections::HashMap,
    env, fs,
    io::{self, Read, Seek},
    os::unix::fs::OpenOptionsExt,
    path::Path,
    process::{Command, Stdio},
    sync::LazyLock,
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
                "--literal-pathspecs",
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
        Ok(String::from_utf8(buf)?)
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
fn repository(cwd: &str) -> Result<Repo<'_>> {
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
    Ok(repo)
}
// Only return the repository identity. A raw origin URL may carry credentials.
pub fn github_repo(cwd: &str) -> Option<String> {
    let repo = repository(cwd).ok()?;
    let url = repo
        .read(&["config", "--local", "--get-all", "remote.origin.url"])
        .ok()?;
    let path = [
        "https://github.com/",
        "git@github.com:",
        "ssh://git@github.com/",
    ]
    .into_iter()
    .find_map(|prefix| url.trim_end_matches('\n').strip_prefix(prefix))?
    .trim_end_matches('/');
    let path = path.strip_suffix(".git").unwrap_or(path);
    let (owner, name) = path.split_once('/')?;
    if ![owner, name].iter().all(|p| {
        !matches!(*p, "" | "." | "..")
            && p.bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c))
    }) {
        return None;
    }
    Some(path.to_string())
}

fn checkout(cwd: &str, branches: &[String]) -> Result<Report> {
    let repo = repository(cwd)?;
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

#[derive(Clone, Debug)]
pub struct Changes {
    pub model: Option<String>,
    pub busy: bool,
    pub branch: String,
    pub origin: String,
    pub files: Vec<Change>,
}

#[derive(Clone, Debug, PartialEq, Hash)]
pub struct Change {
    pub path: String,
    pub status: String,
    pub added: Option<u64>,
    pub removed: Option<u64>,
    pub scope: String,
    pub touched: bool,
    root: String,
    revision: String,
    head: String,
}

impl Change {
    fn review_priority(&self) -> u8 {
        static TEST: LazyLock<regex::Regex> = LazyLock::new(|| {
            regex::Regex::new(r"(?i)(?:^|[./_-])(?:tests?|specs?|fixtures?|mocks?)(?:[./_-]|$)|(?-i:(?:^|/)Tests?[A-Z]|[a-z0-9](?:Tests?|Specs?)\.)").unwrap()
        });
        static SUPPORT: LazyLock<regex::Regex> = LazyLock::new(|| {
            regex::Regex::new(r"(?i)(?:^|/)(?:docs?|examples?|generated|vendor)/|(?:^|/)(?:readme|changelog|license)(?:\.|$)|\.(?:mdx?|rst|lock)$|(?:package-lock\.json|pnpm-lock\.yaml)$").unwrap()
        });
        static SENSITIVE: LazyLock<regex::Regex> = LazyLock::new(|| {
            regex::Regex::new(r"(?i)(?:^|[./_-])(?:auth[zn]?|authentication|authorization|permissions?|security|credentials?|secrets?|tokens?|billing|payments?|migrations?)(?:[./_-]|$)").unwrap()
        });
        if self.status == "??" {
            4
        } else if TEST.is_match(&self.path) {
            3
        } else if SUPPORT.is_match(&self.path) {
            2
        } else if SENSITIVE.is_match(&self.path) {
            0
        } else {
            1
        }
    }

    pub fn stamp(&self) -> (Option<std::time::SystemTime>, Option<std::time::SystemTime>) {
        let root = Path::new(&self.root);
        let modified = |path| fs::symlink_metadata(path).ok()?.modified().ok();
        (
            modified(root.join(&self.path)),
            modified(root.join(".git/index")),
        )
    }

    pub fn encode(&self) -> String {
        serde_json::json!([
            self.path,
            self.status,
            self.added,
            self.removed,
            self.scope,
            self.touched,
            self.root,
            self.revision,
            self.head
        ])
        .to_string()
    }
    pub fn decode(s: &str) -> Result<Self> {
        let (path, status, added, removed, scope, touched, root, revision, head) =
            serde_json::from_str(s)?;
        Ok(Self {
            path,
            status,
            added,
            removed,
            scope,
            touched,
            root,
            revision,
            head,
        })
    }
}

const DIFF: &[&str] = &[
    "diff",
    "--no-relative",
    "--no-renames",
    "--no-ext-diff",
    "--no-textconv",
    "--ignore-submodules=all",
    "--no-color",
];
impl Repo<'_> {
    fn origin(&self, branch: &str, oid: &str) -> Result<(String, Option<String>)> {
        if oid == "(initial)" {
            return Ok(("Unborn branch".into(), None));
        }
        if branch == "(detached)" {
            return Ok(("Detached HEAD".into(), None));
        }
        if !self.read(&["remote"])?.lines().any(|s| s == "origin") {
            return Ok(("No origin remote".into(), None));
        }
        let reference = format!("refs/remotes/origin/{branch}");
        let refs = self.read(&[
            "for-each-ref",
            "--format=%(refname)%09%(objectname)",
            &reference,
        ])?;
        let Some(remote) = refs
            .lines()
            .filter_map(|s| s.split_once('\t'))
            .find(|(name, _)| *name == reference)
            .map(|(_, id)| id)
        else {
            return Ok(("No cached origin branch".into(), None));
        };
        let distance = self.read(&[
            "rev-list",
            "--left-right",
            "--count",
            &format!("{oid}...{remote}"),
            "--",
        ])?;
        let (ahead, behind) = distance.trim().split_once('\t').context("Missing counts")?;
        let state = match (ahead, behind) {
            ("0", "0") => "matches".into(),
            ("0", _) => format!("behind {behind}"),
            (_, "0") => format!("ahead {ahead}"),
            _ => format!("diverged +{ahead} -{behind}"),
        };
        Ok((
            format!("Origin (cached) · {state}"),
            (ahead != "0").then(|| format!("{remote}...{oid}")),
        ))
    }
    fn session_span(&self, oid: &str, evidence: &super::Evidence) -> Result<String> {
        let base = if let Some(commit) = &evidence.base {
            commit.clone()
        } else {
            let since = evidence
                .since
                .filter(|n| *n > 0)
                .context("Missing session baseline")?;
            self.read(&[
                "rev-list",
                "--first-parent",
                "-1",
                &format!("--before=@{}", since - 1),
                oid,
                "--",
            ])?
            .trim()
            .to_string()
        };
        ensure!(
            base.len() == oid.len() && base.bytes().all(|b| b.is_ascii_hexdigit()),
            "Invalid baseline"
        );
        if base != oid {
            self.read(&["merge-base", "--is-ancestor", &base, oid])?;
        }
        Ok(format!("{base}..{oid}"))
    }

    fn stats(
        &self,
        args: &[&str],
        files: &mut HashMap<String, Change>,
        template: &Change,
    ) -> Result<()> {
        let result = self.read(&[DIFF, &["--numstat", "-z"], args, &["--"]].concat())?;
        for line in result.split_terminator('\0') {
            let mut fields = line.splitn(3, '\t');
            let (Some(a), Some(d), Some(path)) = (fields.next(), fields.next(), fields.next())
            else {
                anyhow::bail!("Invalid diff")
            };
            let file = files.entry(path.to_owned()).or_insert_with(|| Change {
                path: path.into(),
                ..template.clone()
            });
            file.added = file.added.zip(a.parse::<u64>().ok()).map(|(a, b)| a + b);
            file.removed = file.removed.zip(d.parse::<u64>().ok()).map(|(a, b)| a + b);
        }
        Ok(())
    }
}

fn untracked(root: &str, path: &str, budget: &mut u64) -> Result<String> {
    let path = Path::new(root).join(path);
    let meta = path.symlink_metadata()?;
    ensure!(meta.is_file(), "Unsafe untracked file or link");
    ensure!(meta.len() <= 2_000_000, "Oversized untracked file");
    *budget = budget.saturating_sub(meta.len().max(4096));
    let file = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW_ANY | libc::O_NONBLOCK)
        .open(path)?;
    ensure!(file.metadata()?.is_file(), "Unsafe untracked file");
    let mut bytes = vec![];
    file.take(2_000_001).read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= 2_000_000, "Oversized untracked file");
    ensure!(!bytes.contains(&0), "Binary file");
    String::from_utf8(bytes).context("Binary or non-UTF-8 file")
}

pub fn changes(row: &Row) -> Result<Changes> {
    ensure!(
        !row.mini && Path::new(&row.cwd).is_absolute(),
        "No local checkout"
    );
    let mut evidence = super::session_evidence(row);
    let repo = repository(&row.cwd)?;
    let root = repo.read(&["rev-parse", "--show-toplevel"])?;
    let root = root.strip_suffix('\n').context("Missing root")?;
    let status = repo.read(&[
        "status",
        "--porcelain=v2",
        "--branch",
        "-z",
        "--no-renames",
        "--no-ahead-behind",
        "--untracked-files=all",
        "--ignore-submodules=all",
    ])?;
    let mut lines = status.split_terminator('\0');
    let oid = lines
        .next()
        .and_then(|s| s.strip_prefix("# branch.oid "))
        .context("Missing HEAD")?;
    let name = lines
        .next()
        .and_then(|s| s.strip_prefix("# branch.head "))
        .context("Missing branch")?;
    let branch = if name == "(detached)" {
        format!("detached {}", &oid[..8])
    } else {
        name.to_owned()
    };
    let (mut origin, revision) = repo
        .origin(name, oid)
        .unwrap_or_else(|_| ("Origin unavailable".into(), None));
    let mut template = Change {
        path: String::new(),
        status: "M".into(),
        added: Some(0),
        removed: Some(0),
        scope: "Checkout".into(),
        touched: false,
        root: root.into(),
        revision: String::new(),
        head: format!("{name} {oid}"),
    };
    let mut files = HashMap::new();
    let mut untracked_files = Vec::new();
    let mut budget = 8_000_000;
    let scan_deadline = Instant::now() + Duration::from_secs(1);
    for line in lines {
        let (status, path) = if let Some(path) = line.strip_prefix("? ") {
            ("??", path)
        } else if line.starts_with("1 ") || line.starts_with("u ") {
            (
                &line[2..4],
                line.splitn(if line.starts_with("1 ") { 9 } else { 11 }, ' ')
                    .last()
                    .context("Missing path")?,
            )
        } else {
            continue;
        };
        let mut f = Change {
            path: path.into(),
            status: status.into(),
            ..template.clone()
        };
        if status == "??" || line.starts_with("u ") {
            f.added = if status == "??" && budget > 0 && Instant::now() < scan_deadline {
                untracked(root, path, &mut budget)
                    .ok()
                    .map(|s| s.lines().count() as u64)
            } else {
                None
            };
            f.removed = f.added.map(|_| 0);
        }
        // A staged deletion and its untracked replacement can share a path.
        if status == "??" {
            f.scope = "Untracked".into();
            untracked_files.push(f);
        } else {
            files.insert(path.into(), f);
        }
    }
    if !files.is_empty() {
        repo.stats(&["--cached"], &mut files, &template)?;
        repo.stats(&[], &mut files, &template)?;
    }
    // Git reports a physical root even when the session opened a symlinked checkout.
    let mut session_root = Path::new(&row.cwd);
    if let Ok(cwd) = session_root.canonicalize()
        && let Ok(relative) = cwd.strip_prefix(root)
    {
        for _ in relative.components() {
            session_root = session_root.parent().unwrap_or(Path::new(root));
        }
    }
    if !session_root
        .canonicalize()
        .is_ok_and(|p| p == Path::new(root))
    {
        session_root = Path::new(root);
    }
    if row
        .branches
        .first()
        .is_some_and(|recorded| recorded != &branch)
    {
        evidence.paths.clear();
        evidence.base = None;
    }
    let touched = |path: &str| {
        evidence.paths.contains(&Path::new(root).join(path))
            || evidence.paths.contains(&session_root.join(path))
    };
    let mut result: Vec<_> = files.into_values().chain(untracked_files).collect();
    for file in &mut result {
        file.touched = touched(&file.path);
    }
    let mut history = HashMap::new();
    if !evidence.paths.is_empty() && oid != "(initial)" {
        let session = repo.session_span(oid, &evidence).and_then(|span| {
            template.scope = "Committed · session".into();
            template.status = "C".into();
            template.revision = span.clone();
            repo.stats(&[&span], &mut history, &template)
        });
        if session.is_ok() {
            history.retain(|path, f| {
                f.touched = touched(path);
                f.touched
            });
        } else {
            history.clear();
            origin.push_str(" · session history unavailable");
        }
    }
    if let Some(span) = revision {
        template.scope = "Committed · origin...HEAD".into();
        template.status = "C".into();
        template.revision = span.clone();
        let mut committed = HashMap::new();
        if repo.stats(&[&span], &mut committed, &template).is_ok() {
            result.extend(
                committed
                    .into_values()
                    .filter(|f| !history.contains_key(&f.path)),
            );
        } else {
            origin.push_str(" · diff unavailable")
        }
    }
    result.extend(history.into_values());
    result.sort_by_cached_key(|f| {
        (
            !f.touched,
            f.review_priority(),
            std::cmp::Reverse(f.added.zip(f.removed).map(|(x, y)| x + y)),
            !f.revision.is_empty(),
            f.path.clone(),
        )
    });
    Ok(Changes {
        model: evidence.model,
        busy: evidence.busy,
        branch,
        origin,
        files: result,
    })
}

pub fn patch(row: &Row, file: &Change) -> Result<String> {
    ensure!(
        changes(row)?.files.contains(file),
        "Selection changed. Refresh and try again."
    );
    if file.status == "??" {
        let s = untracked(&file.root, &file.path, &mut 2_000_000)?;
        if s.is_empty() {
            return Ok("Empty untracked file".into());
        }
        return Ok(s.lines().map(|l| format!("+{l}\n")).collect());
    }
    let repo = repository(&file.root)?;
    let mut result = String::new();
    let ranges = if file.revision.is_empty() {
        let unstaged = if file.status.contains('U') || matches!(file.status.as_str(), "AA" | "DD") {
            ("Conflict · ours → worktree", vec!["--ours"])
        } else {
            ("Unstaged · index → worktree", vec![])
        };
        vec![("Staged · HEAD → index", vec!["--cached"]), unstaged]
    } else {
        vec![(file.scope.as_str(), vec![file.revision.as_str()])]
    };
    for (label, args) in ranges {
        // Literal paths can match descendants. Check the names from this same Git read.
        let raw = repo
            .read(
                &[
                    DIFF,
                    &["--raw", "-z", "--patch"],
                    &args,
                    &["--", &file.path],
                ]
                .concat(),
            )
            .context("Diff unavailable or oversized")?;
        if raw.is_empty() {
            continue;
        }
        let error = "Cannot isolate selected file";
        let (names, diff) = raw.split_once("\0\0").context(error)?;
        let fields = names.split('\0').collect::<Vec<_>>();
        let valid = match fields.as_slice() {
            [info, path] => info.starts_with(':') && *path == file.path,
            // --ours can prepend an unmerged marker for the same path.
            [marker, first, info, path] => {
                args == ["--ours"]
                    && marker.ends_with(" U")
                    && *first == file.path
                    && info.starts_with(':')
                    && *path == file.path
            }
            _ => false,
        };
        ensure!(valid && !diff.is_empty(), error);
        result.push_str(&format!("{label}\n{diff}"));
    }
    if result.is_empty() {
        result.push_str("No patch available")
    }
    Ok(result)
}
