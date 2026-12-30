mod context;
mod dashboard;
mod delegate;
mod model;
mod projection;
mod providers;
mod state;
mod terminal;
mod ui;

mod snapshot;
use std::{
    env,
    io::{self, IsTerminal},
};

const HELP: &str = "usage: agentwatch [-h] [-V] [--once] [--hours HOURS]

Terminal dashboard for Claude, Codex, OpenCode, Antigravity and Mac mini jobs.

options:
  -h, --help     show this help message and exit
  -V, --version  show the version and runtime
  --once         print a snapshot
  --hours HOURS  recent activity window (default 24)";

#[derive(Default, Debug)]
struct Args {
    hours: u64,
    once: bool,
    private_server: bool,
    show_hidden: bool,
    open_pane_link: String,
    delegate_form: String,
    source_app: String,
    source_id: String,
    context: String,
    mini_job: String,
    window_picker: String,
}
impl Args {
    fn parse(argv: impl IntoIterator<Item = String>) -> Result<Option<Self>, String> {
        let mut a = Self {
            hours: 24,
            ..Default::default()
        };
        let mut args = argv.into_iter();
        while let Some(arg) = args.next() {
            let (name, inline) = arg
                .split_once('=')
                .map_or((arg.as_str(), None), |(key, v)| (key, Some(v)));
            let mut value = || {
                inline
                    .map(String::from)
                    .or_else(|| args.next())
                    .ok_or_else(|| format!("argument {name}: expected one argument"))
            };
            match name {
                "-h" | "--help" if inline.is_none() => return Ok(None),
                "--once" if inline.is_none() => a.once = true,
                "--private-server" if inline.is_none() => a.private_server = true,
                "--show-hidden" if inline.is_none() => a.show_hidden = true,
                "--hours" => {
                    let v = value()?;
                    let n = v
                        .parse::<i64>()
                        .map_err(|_| format!("argument --hours: invalid int value: '{v}'"))?;
                    if n < 1 {
                        return Err("hours must be positive".into());
                    }
                    a.hours = n as u64;
                }
                "--open-pane-link" => a.open_pane_link = value()?,
                "--delegate-form" | "--source-app" => {
                    let app = value()?;
                    if !matches!(app.as_str(), "Claude" | "Codex" | "OpenCode")
                        && !(name == "--source-app" && app == "Antigravity")
                    {
                        return Err(format!("argument {name}: invalid choice: {app}"));
                    }
                    if name == "--delegate-form" {
                        a.delegate_form = app
                    } else {
                        a.source_app = app
                    }
                }
                "--source-id" => a.source_id = value()?,
                "--context" => a.context = value()?,
                "--mini-job" => a.mini_job = value()?,
                "--window-picker" => a.window_picker = value()?,
                _ => return Err(format!("unrecognized arguments: {arg}")),
            }
        }
        Ok(Some(a))
    }
}

fn run(a: Args) -> anyhow::Result<()> {
    if !a.window_picker.is_empty() {
        anyhow::ensure!(
            uuid::Uuid::parse_str(&a.window_picker)
                .is_ok_and(|id| id.to_string() == a.window_picker),
            "Invalid new session ID"
        );
        let (mut rows, mut errors) = providers::scan(a.hours);
        let state = state::State::load(&mut errors);
        rows.retain(|r| state.hidden.contains(&r.id()) == a.show_hidden);
        if let Some((app, cwd)) =
            ui::session(|t| ui::picker(t, &rows, &a.context, "NEW WINDOW", None))?
        {
            terminal::exec_picker(&app, &a.window_picker, &cwd)?;
        }
    } else if !a.delegate_form.is_empty() {
        delegate::form(&a)?
    } else if !a.mini_job.is_empty() {
        delegate::wait(&a.mini_job)?
    } else if !a.open_pane_link.is_empty() {
        terminal::callback(&["--open-pane-link".into(), a.open_pane_link])?;
    } else if a.once || !io::stdin().is_terminal() || !io::stdout().is_terminal() {
        let (rows, errors) = providers::scan(a.hours);
        snapshot::snapshot(a.hours, rows, errors)?;
    } else {
        terminal::launch(a.hours, a.private_server, dashboard::run)?;
    }
    Ok(())
}
fn main() {
    if matches!(env::args().nth(1).as_deref(), Some("-V" | "--version")) {
        println!("agentwatch {} (Rust)", env!("CARGO_PKG_VERSION"));
        return;
    }
    if matches!(
        env::args().nth(1).as_deref(),
        Some("--changes" | "--changes-diff")
    ) {
        if let Err(e) = ui::changes_view(&env::args().skip(1).collect::<Vec<_>>()) {
            eprintln!("{}", model::clean(&e.to_string()));
            std::process::exit(1)
        }
        return;
    }
    #[cfg(feature = "test-tools")]
    if env::args().nth(1).as_deref() == Some("--test-scan") {
        let (rows, errors) = providers::scan(
            env::args()
                .nth(3)
                .and_then(|v| v.parse().ok())
                .unwrap_or(24),
        );
        println!(
            "{}",
            serde_json::json!([
                rows.iter().map(|r| (&r.sid, &r.status)).collect::<Vec<_>>(),
                errors
            ])
        );
        return;
    }
    match terminal::callback(&env::args().skip(1).collect::<Vec<_>>()) {
        Ok(true) => return,
        Ok(false) => {}
        Err(e) => {
            if env::args().nth(1).as_deref() != Some("--open-pane-link") {
                eprintln!("{e}");
            }
            std::process::exit(1)
        }
    }
    let a = match Args::parse(env::args().skip(1)) {
        Ok(Some(a)) => a,
        Ok(None) => {
            println!("{HELP}");
            return;
        }
        Err(e) => {
            eprintln!(
                "usage: agentwatch [-h] [-V] [--once] [--hours HOURS]\nagentwatch: error: {e}"
            );
            std::process::exit(2)
        }
    };
    if let Err(e) = run(a) {
        if e.downcast_ref::<io::Error>()
            .is_some_and(|e| e.kind() == io::ErrorKind::BrokenPipe)
        {
            return;
        }
        eprintln!("{e}");
        std::process::exit(1)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn options() {
        let parse = |args: &[&str]| Args::parse(args.iter().copied().map(str::to_owned));
        assert_eq!(parse(&[]).unwrap().unwrap().hours, 24);
        assert!(parse(&["--help"]).unwrap().is_none());
        assert!(parse(&["--hours", "0"]).is_err());
        assert!(parse(&["--hours", "-1"]).is_err());
        let args = parse(&[
            "--hours=48",
            "--context",
            "a b",
            "--delegate-form",
            "OpenCode",
        ])
        .unwrap()
        .unwrap();
        assert_eq!(
            (
                args.hours,
                args.context.as_str(),
                args.delegate_form.as_str()
            ),
            (48, "a b", "OpenCode")
        );
    }
}
