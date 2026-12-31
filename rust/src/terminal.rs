//! Ownership of live tmux panes, shared viewers and private server callbacks.
mod host;
mod server;
pub use host::{Bounds, displays, open_link};
pub use server::{callback, launch};

use crate::model::{Id, Row, clean, now, state_dir};
use anyhow::{Context, Result, anyhow, bail, ensure};
pub(crate) use host::tm;
use host::{focus, focus_terminal, terminal, which, window_name};
use server::private_tmux;
use std::{
    collections::{HashMap, HashSet},
    env,
    os::unix::process::CommandExt,
    path::Path,
    process::Command,
    sync::LazyLock,
    time::{Duration, Instant},
};
use uuid::Uuid;

const FOOTER: [&str; 4] = ["@aw_branch", "@aw_work", "@aw_more", "@aw_last"];
static JOB: LazyLock<regex::Regex> = LazyLock::new(|| {
    regex::Regex::new(r"^[0-9]{8}-[0-9]{6}-(claude|codex|opencode)-[0-9]+$").unwrap()
});
type Key = (Id, bool);
type Layout = HashMap<String, String>;

fn exe() -> Result<String> {
    Ok(env::current_exe()?.to_string_lossy().into_owned())
}

fn valid_uuid(sid: &str) -> bool {
    Uuid::parse_str(sid).is_ok_and(|id| id.to_string().eq_ignore_ascii_case(sid))
}

fn binary(app: &str) -> Result<String> {
    let name = match app {
        "Codex" => "codex",
        "Claude" => "claude",
        "OpenCode" => "opencode",
        "Antigravity" => "agy",
        _ => bail!("Unknown agent"),
    };
    which(name).with_context(|| format!("{app} CLI not found"))
}

fn command(row: &Row) -> Result<Vec<String>> {
    if row.mini {
        ensure!(JOB.is_match(&row.sid), "Bad job ID");
        return Ok(vec![exe()?, "--mini-job".into(), row.sid.clone()]);
    }
    if row.app == "OpenCode" {
        ensure!(
            crate::providers::valid_opencode_id(&row.sid),
            "Invalid OpenCode session ID"
        );
        return Ok(vec![binary(&row.app)?, "--session".into(), row.sid.clone()]);
    }
    ensure!(valid_uuid(&row.sid), "Invalid session UUID");
    let action = match row.app.as_str() {
        "Antigravity" => "--conversation",
        "Codex" => "resume",
        _ if row.background => "attach",
        _ => "--resume",
    };
    Ok(vec![binary(&row.app)?, action.into(), row.sid.clone()])
}

fn new_command(app: &str, sid: &str) -> Result<Vec<String>> {
    ensure!(valid_uuid(sid), "Invalid new session ID");
    let mut argv = vec![binary(app)?];
    if app == "Claude" {
        argv.extend(["--session-id".into(), sid.into()])
    }
    Ok(argv)
}

fn new_id(app: &str, sid: &str) -> String {
    if matches!(app, "Codex" | "Antigravity" | "OpenCode") {
        format!("live-{sid}")
    } else {
        sid.into()
    }
}

fn tag(pane: &str, key: &Key, cwd: &str) -> Result<()> {
    if private_tmux() {
        let mut parts = vec![key.0.0.as_str(), key.0.1.as_str()];
        if key.1 {
            parts.push("remote")
        }
        let tag = serde_json::to_string(&(parts, cwd, now()))?;
        tm(&["set-option", "-p", "-t", pane, "@aw_agent", &tag])?;
    }
    Ok(())
}

pub fn exec_picker(app: &str, sid: &str, cwd: &str) -> Result<()> {
    let argv = new_command(app, sid)?;
    env::set_current_dir(cwd)?;
    let pane = env::var("TMUX_PANE")?;
    tag(&pane, &((app.into(), new_id(app, sid)), false), cwd)?;
    focus(&pane, true);
    Err(Command::new(&argv[0])
        .args(&argv[1..])
        .env("PWD", env::current_dir()?)
        .exec()
        .into())
}

fn layout() -> Result<Layout> {
    Ok(tm(&["list-panes", "-a", "-F", "#{pane_id} #{window_id}"])?
        .lines()
        .filter_map(|line| line.split_once(' '))
        .map(|(k, v)| (k.to_owned(), v.to_owned()))
        .collect())
}

// tmux tokenizes a trailing semicolon even when argv bypasses the shell.
fn literal_args(args: &[&str]) -> Result<String> {
    let escaped: Vec<_> = args
        .iter()
        .map(|arg| match arg.strip_suffix(';') {
            Some(prefix) => format!("{prefix}\\;"),
            None => (*arg).to_owned(),
        })
        .collect();
    tm(&escaped.iter().map(String::as_str).collect::<Vec<_>>())
}

fn session_command(args: Vec<&str>, cwd: &str, argv: &[String]) -> Result<String> {
    let executable = exe()?;
    let mut cmd = Vec::with_capacity(args.len() + 3 + argv.len());
    cmd.extend(args);
    cmd.extend([executable.as_str(), "--run-session", cwd]);
    cmd.extend(argv.iter().map(String::as_str));
    literal_args(&cmd)
}

pub(crate) fn open_terminal(owner: &str, cwd: &str) -> Result<()> {
    let folder = Path::new(cwd);
    ensure!(
        folder.is_absolute() && folder.join(".").is_dir() && folder.read_dir().is_ok(),
        "Folder unavailable"
    );
    let target = tm(&[
        "display-message",
        "-p",
        "-t",
        owner,
        "#{pane_id} #{pane_dead} #{session_id}: #{?SSH_CONNECTION,1,0}",
    ])
    .context("Agent unavailable")?;
    let fields = target.split_whitespace().collect::<Vec<_>>();
    let [pane, "0", session, ssh] = fields.as_slice() else {
        bail!("Agent unavailable")
    };
    ensure!(*pane == owner, "Agent unavailable");
    if cfg!(target_os = "macos") && *ssh == "0" && env::var_os("SSH_CONNECTION").is_none() {
        return host::open_folder(cwd);
    }
    let shell = env::var("SHELL")
        .ok()
        .filter(|s| Path::new(s).is_absolute())
        .unwrap_or_else(|| "/bin/sh".into());
    session_command(
        vec!["new-window", "-t", session, "-n", "Terminal"],
        cwd,
        &[shell, "-i".into()],
    )
    .context("Cannot open Terminal")?;
    Ok(())
}

// Only tagged companions may be removed when an agent moves between windows.
fn close_sidebar(owner: &str) -> Result<()> {
    if private_tmux() {
        let helpers = tm(&[
            "list-panes",
            "-s",
            "-t",
            owner,
            "-F",
            "#{pane_id} #{@aw_changes_owner} #{@aw_full_owner} #{@aw_diff_owner}",
        ])?;
        for line in helpers.lines() {
            let mut fields = line.split_whitespace();
            if let Some(pane) = fields.next()
                && fields.any(|id| id == owner)
            {
                let _ = tm(&["kill-pane", "-t", pane]);
            }
        }
    }
    Ok(())
}

fn sync_sidebar(owner: &str, row: &Row, previous: Option<&(String, String, String)>) -> Result<()> {
    let layout = tm(&[
        "list-panes",
        "-t",
        owner,
        "-F",
        "#{pane_id} #{pane_width} #{session_attached} #{?@aw_changes_toggle,1,0} #{?@aw_changes_off,1,0} #{@aw_changes_owner}",
    ])?;
    let mut width = 0;
    let mut toggle = false;
    let mut enabled = false;
    let mut sidebar = None;
    for line in layout.lines() {
        let parts = line.split_whitespace().collect::<Vec<_>>();
        if parts[0] == owner {
            width += parts[1].parse::<usize>()?;
            toggle = parts[3] == "1";
            enabled = parts[2] != "0" && parts[4] != "1";
        } else if parts.get(5) == Some(&owner) {
            width += parts[1].parse::<usize>()? + 1;
            sidebar = Some(parts[0]);
        }
    }
    if toggle {
        tm(&["set-option", "-pu", "-t", owner, "@aw_changes_toggle"])?;
        enabled = sidebar.is_none();
        tm(&[
            "set-option",
            "-p",
            "-t",
            owner,
            "@aw_changes_off",
            if enabled { "0" } else { "1" },
        ])?;
    }
    let branch = row.branches.first().map_or("", String::as_str);
    let wide = width >= 112;
    if let Some(pane) = sidebar {
        if enabled
            && wide
            && previous.is_some_and(|(log, b, cwd)| {
                log == &row.transcript && b == branch && cwd == &row.cwd
            })
        {
            return Ok(());
        }
        tm(&["kill-pane", "-t", pane])?;
    }
    if !enabled
        || (!wide && !toggle)
        || (!toggle
            && !Path::new(&row.cwd)
                .ancestors()
                .any(|d| d.join(".git").exists()))
    {
        return Ok(());
    }
    let executable = exe()?;
    let session;
    let mut cmd = if wide {
        vec!["split-window", "-dh", "-l", "40", "-t", owner]
    } else {
        session = tm(&["display-message", "-p", "-t", owner, "#{session_id}:"])?;
        vec!["new-window", "-t", &session, "-n", "Changes"]
    };
    cmd.extend([
        "-P",
        "-F",
        "#{pane_id}",
        &executable,
        "--changes",
        owner,
        &row.app,
        &row.cwd,
        &row.transcript,
        branch,
    ]);
    if !wide {
        cmd.push("full");
    }
    let pane = literal_args(&cmd)?;
    let tag = if wide {
        "@aw_changes_owner"
    } else {
        "@aw_full_owner"
    };
    tm(&["set-option", "-p", "-t", &pane, tag, owner])?;
    Ok(())
}

#[derive(Default)]
pub struct Panes {
    home: String,
    viewer: Option<(String, String)>,
    shared_pane: Option<String>,
    attaching_until: Option<Instant>,
    opened: HashMap<Key, String>,
    windows: Layout,
    visible: HashMap<String, usize>,
    sources: HashMap<String, (String, String, String)>,
    contexts: HashMap<String, (bool, Vec<String>)>,
    status_height: Option<usize>,
}

impl Panes {
    pub fn new() -> Self {
        let mut panes = Self {
            home: env::var("TMUX_PANE").unwrap_or_default(),
            ..Self::default()
        };
        panes.live_rows(&mut Vec::new());
        panes
    }

    pub fn focus_host(&self) -> bool {
        focus(&self.home, false)
    }
    pub fn is_live(&self, row: &Row) -> bool {
        [false, true]
            .iter()
            .any(|remote| self.opened.contains_key(&(row.id(), *remote)))
    }

    pub fn live_rows(&mut self, rows: &mut Vec<Row>) {
        if !private_tmux() {
            return;
        }
        let Ok(records) = tm(&[
            "list-panes",
            "-a",
            "-f",
            "#{@aw_agent}",
            "-F",
            "#{pane_id} #{session_name} #{window_active} #{window_width} #{@aw_agent}",
        ]) else {
            return;
        };
        self.opened.clear();
        self.windows.clear();
        self.visible.clear();
        let mut known: HashSet<Id> = rows.iter().map(Row::id).collect();
        for line in records.lines() {
            let mut fields = line.splitn(5, ' ');
            let (Some(pane), Some(name), Some(active), Some(width), Some(record)) = (
                fields.next(),
                fields.next(),
                fields.next(),
                fields.next(),
                fields.next(),
            ) else {
                continue;
            };
            let Ok((fields, cwd, stamp)) =
                serde_json::from_str::<(Vec<String>, String, f64)>(record)
            else {
                continue;
            };
            let [app, sid, tail @ ..] = fields.as_slice() else {
                continue;
            };
            if !(tail.is_empty() || tail == ["remote"]) {
                continue;
            }
            let mini = JOB.is_match(sid);
            if !matches!(
                app.as_str(),
                "Claude" | "Codex" | "OpenCode" | "Antigravity"
            ) {
                continue;
            }
            let id = (app.clone(), sid.clone());
            self.opened
                .insert((id.clone(), !tail.is_empty()), pane.into());
            if active == "1" {
                self.visible.insert(
                    pane.into(),
                    width
                        .parse::<usize>()
                        .unwrap_or_default()
                        .saturating_sub(2)
                        .max(12),
                );
            }
            if window_name(name) {
                self.windows.insert(pane.into(), name.into());
            }
            if known.insert(id) {
                let end = sid
                    .chars()
                    .skip(sid.chars().count().saturating_sub(8))
                    .collect::<String>();
                rows.push(Row {
                    app: app.clone(),
                    status: "Unknown".into(),
                    stamp,
                    cwd,
                    title: format!("Live {app} · {end}"),
                    sid: sid.clone(),
                    detail: "Running pane · no matching session record".into(),
                    mini,
                    ..Default::default()
                });
            }
        }
    }

    pub fn update_context(
        &mut self,
        rows: &[Row],
        mut footer: impl FnMut(&Row, usize) -> Vec<String>,
    ) {
        if !private_tmux() {
            return;
        }
        let lookup: HashMap<_, _> = rows.iter().map(|r| (r.id(), r)).collect();
        let mut sources = HashMap::new();
        let mut height = 1;
        let mut current = HashMap::new();
        for ((id, _), pane) in &self.opened {
            let (Some(width), Some(row)) = (self.visible.get(pane), lookup.get(id)) else {
                // A standalone diff temporarily makes its owning window inactive.
                if let Some(previous) = self.sources.get(pane) {
                    sources.insert(pane.clone(), previous.clone());
                }
                continue;
            };
            if !row.mini && !JOB.is_match(&row.sid) {
                let _ = sync_sidebar(pane, row, self.sources.get(pane));
                sources.insert(
                    pane.clone(),
                    (
                        row.transcript.clone(),
                        row.branches.first().cloned().unwrap_or_default(),
                        row.cwd.clone(),
                    ),
                );
            }
            let lines: Vec<_> = footer(row, *width)
                .iter()
                .take(4)
                .map(|s| clean(s).replace("#[", "＃["))
                .collect();
            let count = lines.len() + 1;
            let standalone = self.windows.contains_key(pane);
            if !standalone {
                height = count
            }
            let state = (standalone, lines);
            if self.contexts.get(pane) != Some(&state) {
                let mut args = Vec::new();
                for (i, name) in FOOTER.iter().enumerate() {
                    args.extend([
                        "set-option",
                        "-p",
                        "-t",
                        pane,
                        name,
                        state.1.get(i).map_or("", String::as_str),
                        ";",
                    ]);
                }
                let count = count.to_string();
                if standalone {
                    args.extend(["set-option", "-t", pane, "status", &count, ";"])
                }
                args.pop();
                if tm(&args).is_err() {
                    continue;
                }
            }
            current.insert(pane.clone(), state);
        }
        self.sources = sources;
        self.contexts = current;
        if self.status_height != Some(height)
            && !self.home.is_empty()
            && tm(&[
                "set-option",
                "-t",
                &self.home,
                "status",
                &height.to_string(),
            ])
            .is_ok()
        {
            self.status_height = Some(height)
        }
    }

    fn key(&mut self, row: &Row, layout: &Layout, remote: bool, prefer_remote: bool) -> Key {
        let id = row.id();
        if let Some(pane) = self
            .opened
            .remove(&(("New".into(), row.sid.clone()), false))
        {
            self.opened.insert((id.clone(), false), pane);
        }
        let active = prefer_remote
            && self
                .opened
                .get(&(id.clone(), true))
                .is_some_and(|p| layout.contains_key(p));
        (id, remote || active)
    }

    pub fn dashboard_active(&self) -> Result<bool> {
        ensure!(!self.home.is_empty(), "Restart agentwatch in tmux to split");
        Ok(tm(&[
            "display-message",
            "-p",
            "-t",
            &self.home,
            "#{window_active} #{pane_active}",
        ])? == "1 1")
    }

    pub fn open_count(&self) -> usize {
        self.opened.len()
    }

    pub fn hide_side(&self, identity: Option<&Id>) -> Result<bool> {
        self.hide_side_if(identity, |_| Ok(true))
    }

    pub fn hide_side_if(
        &self,
        identity: Option<&Id>,
        confirm: impl FnOnce(&Id) -> Result<bool>,
    ) -> Result<bool> {
        if self.home.is_empty() || self.opened.is_empty() {
            return Ok(false);
        }
        let visible = tm(&["list-panes", "-t", &self.home, "-F", "#{pane_id}"])?;
        for ((id, _), pane) in &self.opened {
            if identity.is_none_or(|i| id == i) && visible.lines().any(|v| v == pane) {
                if !confirm(id)? {
                    return Ok(true); // Consume the click even when the user cancels.
                }
                close_sidebar(pane)?;
                tm(&["break-pane", "-d", "-s", pane])?;
                tm(&["select-pane", "-t", &self.home])?;
                return Ok(true);
            }
        }
        Ok(false)
    }

    fn managed_client(&self) -> Result<Option<(String, String)>> {
        let clients = tm(&[
            "list-clients",
            "-f",
            "#{==:#{client_pid},#{@aw_viewer_pid}}",
            "-F",
            "#{client_tty} #{session_name} #{@aw_target}",
        ])?;
        for line in clients.lines() {
            let fields: Vec<_> = line.split_whitespace().collect();
            if let [tty, name, target, session] = fields.as_slice()
                && tty == target
                && name == session
                && self.windows.values().any(|n| n == *name)
            {
                return Ok(Some(((*tty).into(), (*name).into())));
            }
        }
        Ok(None)
    }

    pub fn recover_viewer(&mut self) -> Result<(bool, Option<i64>)> {
        if private_tmux() {
            tm(&["set-option", "-gu", "@aw_pending"])?;
            self.viewer = self.managed_client()?;
        }
        if let Some((_, name)) = &self.viewer {
            self.shared_pane = self
                .windows
                .iter()
                .find_map(|(p, n)| (n == name).then(|| p.clone()));
            return Ok((
                true,
                tm(&["show-options", "-gqv", "@aw_display"])?.parse().ok(),
            ));
        }
        Ok((false, None))
    }

    pub fn remember_display(&self, display: Option<i64>) -> Result<()> {
        if private_tmux() {
            tm(&[
                "set-option",
                "-g",
                "@aw_display",
                &display.map(|n| n.to_string()).unwrap_or_default(),
            ])?;
        }
        Ok(())
    }

    fn attached(&mut self, closing: bool) -> Result<bool> {
        let Some((tty, name)) = &self.viewer else {
            return Ok(false);
        };
        let connecting = !closing && self.attaching_until.is_some_and(|t| Instant::now() < t);
        let attached = if private_tmux() {
            if connecting {
                ensure!(
                    tm(&["show-options", "-gqv", "@aw_pending"])?.is_empty(),
                    "Agent window is connecting · try again shortly"
                )
            } else if self.attaching_until.is_some() {
                tm(&["set-option", "-gu", "@aw_pending"])?;
            }
            self.managed_client()? == self.viewer
        } else {
            let target = format!("{tty} {name}");
            let active = tm(&["list-clients", "-F", "#{client_tty} #{session_name}"])?
                .lines()
                .any(|line| line == target);
            ensure!(
                !connecting || active,
                "Agent window is connecting · try again shortly"
            );
            active
        };
        self.attaching_until = None;
        if !attached {
            self.viewer = None
        }
        Ok(attached)
    }

    pub fn viewer_attached(&mut self) -> Result<bool> {
        self.attached(false)
    }

    pub fn close_viewer(&mut self) -> Result<()> {
        if private_tmux() {
            tm(&["set-option", "-gu", "@aw_pending"])?;
        }
        if self.attached(true)?
            && let Some((tty, _)) = &self.viewer
        {
            tm(&["detach-client", "-t", tty])?;
            self.viewer = None;
        }
        Ok(())
    }

    fn set_viewer(&mut self, tty: &str, name: &str) -> Result<()> {
        if private_tmux() {
            tm(&["set-option", "-g", "@aw_target", &format!("{tty} {name}")])?;
        }
        self.viewer = Some((tty.into(), name.into()));
        Ok(())
    }

    pub fn return_to_side(&mut self) -> Result<Option<Id>> {
        self.close_viewer()?;
        let Some(pane) = self
            .shared_pane
            .take()
            .filter(|p| self.windows.contains_key(p))
        else {
            return Ok(None);
        };
        let layout = layout()?;
        if !layout.contains_key(&pane)
            || tm(&["display-message", "-p", "-t", &pane, "#{session_attached}"])? != "0"
        {
            return Ok(None);
        }
        self.dock(&layout, Some(pane.clone()), None)?;
        Ok(self
            .opened
            .iter()
            .find_map(|((id, _), p)| (p == &pane).then(|| id.clone())))
    }

    fn attach(&mut self, pane: &str, bounds: Option<Bounds>, shared: bool) -> Result<Option<bool>> {
        let name = self
            .windows
            .get(pane)
            .context("Window unavailable")?
            .clone();
        tm(&["select-pane", "-t", pane])?;
        let (placed, tty) = if shared && self.viewer_attached()? {
            let (tty, previous) = self.viewer.clone().unwrap();
            if previous != name {
                tm(&["switch-client", "-c", &tty, "-t", &format!("={name}")])?;
                self.set_viewer(&tty, &name)?;
            }
            (true, tty)
        } else {
            let (placed, tty) = terminal(&name, bounds, shared)?;
            if shared && tty.starts_with("/dev/") {
                self.set_viewer(&tty, &name)?;
                self.attaching_until = Some(Instant::now() + Duration::from_secs(3));
            }
            (placed, tty)
        };
        if shared {
            self.shared_pane = Some(pane.into())
        }
        if tty.starts_with("/dev/") && !focus_terminal(&tty) {
            return Ok(None);
        }
        Ok(Some(placed))
    }

    pub fn standalone(&mut self, row: &Row, bounds: Option<Bounds>) -> Result<Option<bool>> {
        self.window(row, None, bounds, true)
    }

    fn window(
        &mut self,
        row: &Row,
        argv: Option<Vec<String>>,
        bounds: Option<Bounds>,
        shared: bool,
    ) -> Result<Option<bool>> {
        ensure!(!self.home.is_empty(), "Start AgentWatch in tmux");
        let active = layout()?;
        let key = self.key(row, &active, false, true);
        let name = format!("aw-{}", &Uuid::new_v4().simple().to_string()[..14]);
        let mut create = vec!["new-session", "-d", "-P", "-F", "#{pane_id}", "-s", &name];
        let pane = if let Some(pane) = self
            .opened
            .get(&key)
            .filter(|p| active.contains_key(*p))
            .cloned()
        {
            if let Some(previous) = self.windows.get(&pane)
                && tm(&["display-message", "-p", "-t", &pane, "#{session_name}"])? == *previous
            {
                return self.attach(&pane, bounds, shared);
            }
            close_sidebar(&pane)?;
            create.extend(["/bin/sleep", "120"]);
            let empty = tm(&create)?;
            let joined = tm(&["join-pane", "-d", "-s", &pane, "-t", &empty]);
            let cleanup = tm(&["kill-pane", "-t", &empty]);
            joined?;
            cleanup?;
            pane
        } else {
            ensure!(Path::new(&row.cwd).is_dir(), "Project folder missing");
            let reusable = argv.is_none() || shared;
            let argv = match argv {
                Some(argv) => argv,
                None => command(row)?,
            };
            let pane = session_command(create, &row.cwd, &argv)?;
            if reusable {
                tag(&pane, &key, &row.cwd)?
            }
            self.opened.insert(key.clone(), pane.clone());
            pane
        };
        self.windows.insert(pane.clone(), name);
        let result = self.attach(&pane, bounds, shared);
        if result.is_err()
            && row.app == "New"
            && tm(&["display-message", "-p", "-t", &pane, "#{session_attached}"])
                .is_ok_and(|n| n == "0")
            && tm(&["kill-pane", "-t", &pane]).is_ok()
        {
            self.opened.remove(&key);
            self.windows.remove(&pane);
        }
        result
    }

    pub fn active_source(&self, rows: &[Row], selected: Option<&Row>) -> Result<Option<Row>> {
        let active = tm(&[
            "list-panes",
            "-t",
            &self.home,
            "-f",
            "#{pane_active}",
            "-F",
            "#{?@aw_changes_owner,#{@aw_changes_owner},#{pane_id}}",
        ])?;
        if active == self.home {
            return Ok(selected.cloned());
        }
        tm(&["select-pane", "-t", &self.home])?;
        let id = self
            .opened
            .iter()
            .find_map(|((id, _), pane)| (pane == &active).then_some(id));
        let row = rows
            .iter()
            .find(|row| Some(&row.id()) == id)
            .context("Session unavailable · select it in the list")?;
        Ok(Some(row.clone()))
    }

    pub fn delegate(
        &mut self,
        app: &str,
        cwd: &str,
        title: &str,
        source: Option<&Row>,
    ) -> Result<()> {
        let row = Row {
            app: app.into(),
            cwd: cwd.into(),
            sid: Uuid::new_v4().to_string(),
            ..Default::default()
        };
        let mut argv = vec![
            exe()?,
            "--delegate-form".into(),
            app.into(),
            format!("--context={}", clean(title)),
        ];
        if let Some(source) = source {
            argv.extend([
                "--source-app".into(),
                source.app.clone(),
                format!("--source-id={}", source.sid),
            ])
        }
        self.window(&row, Some(argv), None, false)?;
        Ok(())
    }

    pub fn create(
        &mut self,
        app: &str,
        cwd: &str,
        shared: bool,
        bounds: Option<Bounds>,
    ) -> Result<(Id, bool)> {
        let sid = Uuid::new_v4().to_string();
        let row = Row {
            app: app.into(),
            cwd: cwd.into(),
            sid: new_id(app, &sid),
            ..Default::default()
        };
        let argv = new_command(app, &sid)?;
        let focused = if shared {
            self.window(&row, Some(argv), bounds, true)?.is_some()
        } else {
            self.show_command(&row, Some(argv), false)?;
            self.focus_host()
        };
        Ok((row.id(), focused))
    }

    pub fn new_window(&mut self, current: &str, hours: u64, hidden: bool) -> Result<Option<bool>> {
        let row = Row {
            app: "New".into(),
            cwd: env::current_dir()?.to_string_lossy().into_owned(),
            sid: Uuid::new_v4().to_string(),
            ..Default::default()
        };
        let mut argv = vec![
            exe()?,
            "--window-picker".into(),
            row.sid.clone(),
            format!("--context={current}"),
            "--hours".into(),
            hours.to_string(),
        ];
        if hidden {
            argv.push("--show-hidden".into())
        }
        self.window(&row, Some(argv), None, false)
    }

    pub fn remote(&mut self, row: &Row) -> Result<()> {
        ensure!(
            !row.mini && matches!(row.app.as_str(), "Claude" | "Codex"),
            "Remote control only supports local Claude and Codex"
        );
        let mut argv = command(row)?;
        if row.app == "Claude" {
            argv[1] = "--resume".into();
            argv.push("--remote-control".into());
        } else {
            argv = vec![exe()?, "--codex-remote".into(), row.sid.clone()];
        }
        self.show_command(row, Some(argv), true)
    }

    pub fn show(&mut self, row: &Row) -> Result<()> {
        self.show_command(row, None, false)
    }

    fn show_command(&mut self, row: &Row, argv: Option<Vec<String>>, remote: bool) -> Result<()> {
        ensure!(!self.home.is_empty(), "Restart agentwatch in tmux to split");
        let layout = layout()?;
        let home = layout
            .get(&self.home)
            .context("Dashboard pane unavailable")?;
        let key = self.key(row, &layout, remote, argv.is_none());
        if let Some(pane) = self
            .opened
            .get(&key)
            .filter(|p| layout.contains_key(*p))
            .cloned()
        {
            if layout.get(&pane) == Some(home) {
                tm(&["select-pane", "-t", &pane])?;
                return Ok(());
            }
            if self.windows.contains_key(&pane) {
                ensure!(
                    tm(&["display-message", "-p", "-t", &pane, "#{session_attached}"])? == "0",
                    "Already open in Terminal · detach that window to move it here"
                )
            }
            self.dock(&layout, Some(pane), None)
        } else {
            let cwd = Path::new(&row.cwd);
            ensure!(
                cwd.is_absolute() && cwd.is_dir(),
                "Folder unavailable: {}",
                row.cwd
            );
            let argv = match argv {
                Some(argv) => argv,
                None => command(row)?,
            };
            self.dock(&layout, None, Some((key, &row.cwd, &argv)))
        }
    }

    fn dock(
        &mut self,
        layout: &Layout,
        target: Option<String>,
        new: Option<(Key, &str, &[String])>,
    ) -> Result<()> {
        let window = layout
            .get(&self.home)
            .context("Dashboard pane unavailable")?;
        for pane in self.opened.values() {
            if layout.get(pane) == Some(window) {
                close_sidebar(pane)?;
                tm(&["break-pane", "-d", "-s", pane])?;
            }
        }
        let width =
            tm(&["display-message", "-p", "-t", &self.home, "#{pane_width}"])?.parse::<i64>()?;
        let side = ((width as f64 * 0.30).round_ties_even() as i64).clamp(26, 52);
        let size = (width - side - 1).max(12).to_string();
        let pane = if let Some(target) = target {
            close_sidebar(&target)?;
            tm(&[
                "join-pane",
                "-h",
                "-l",
                &size,
                "-s",
                &target,
                "-t",
                &self.home,
            ])?;
            self.windows.remove(&target);
            target
        } else {
            let (key, cwd, argv) = new.context("Session unavailable")?;
            let target = session_command(
                vec![
                    "split-window",
                    "-h",
                    "-l",
                    &size,
                    "-t",
                    &self.home,
                    "-P",
                    "-F",
                    "#{pane_id}",
                ],
                cwd,
                argv,
            )?;
            tag(&target, &key, cwd)?;
            self.opened.insert(key, target.clone());
            target
        };
        tm(&["select-pane", "-t", &pane])?;
        Ok(())
    }
}
