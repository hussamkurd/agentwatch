use super::*;
use serde_json::json;
use std::{path::PathBuf, thread};
struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        let dir = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }
    fn row(&self, app: &str, events: &[Value]) -> Row {
        let path = self.0.join(app);
        fs::write(
            &path,
            events
                .iter()
                .map(Value::to_string)
                .collect::<Vec<_>>()
                .join("\n"),
        )
        .unwrap();
        Row {
            app: app.into(),
            transcript: path.display().to_string(),
            cwd: self.0.display().to_string(),
            ..Default::default()
        }
    }
    fn git(&self, args: &[&str]) {
        let result = Command::new("/usr/bin/git")
            .env_clear()
            .env("HOME", &self.0)
            .env("PATH", "/usr/bin:/bin")
            .current_dir(&self.0)
            .args([
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.org",
                "-c",
                "commit.gpgsign=false",
            ])
            .args(args)
            .output()
            .unwrap();
        assert!(
            result.status.success(),
            "{}",
            String::from_utf8_lossy(&result.stderr)
        )
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}
#[test]
fn footer() {
    assert_eq!(
        reply_lines(
            "Last reply · **Done**\n| Site | Up |\n|---|---|\n| East | 34 |",
            20
        ),
        ["Last reply · Done", "Site · Up East · 34"]
    );
    assert_eq!(
        reply_lines(&"短".repeat(30), 12),
        ["短短短短短短", "短短短短短短", "短短短短短…"]
    );
    assert_eq!(
        reply_lines(
            "First sentence. Second sentence. More results.\nShould I save it?",
            20
        )[2],
        "… Should I save it?"
    );
}
#[test]
fn codex_rerun_and_reply() {
    let temp = Fixture::new();
    let mut events = vec![
        json!({"type":"session_meta","payload":{"git":{"branch":"main"}}}),
        json!({"payload":{"type":"function_call_output","output":"Switched to a new branch 'feature/cart'"}}),
        json!({"payload":{"type":"message","role":"assistant","content":[{"type":"output_text","text":"Last reply"}]}}),
        json!({"payload":{"type":"agent_message","phase":"commentary","message":"planning"}}),
        json!({"payload":{"type":"exec_command_begin","command":["sh","-lc","pytest -q"],"call_id":"a"}}),
        json!({"payload":{"type":"exec_command_end","exit_code":0,"call_id":"a"}}),
    ];
    let info = inspect(&temp.row("Codex", &events));
    assert_eq!(info.branches, ["feature/cart", "main"]);
    assert_eq!(info.preview, "Last reply");
    assert_eq!(info.tests, "Tests passed");
    events.extend([
 json!({"payload":{"type":"function_call","name":"exec_command","arguments":{"cmd":"pytest"},"call_id":"b"}}),
 json!({"payload":{"type":"function_call_output","output":"Process running with session ID 45","call_id":"b"}}),
 json!({"payload":{"type":"function_call","name":"write_stdin","arguments":"{\"session_id\":45}","call_id":"c"}}),
 json!({"payload":{"type":"function_call_output","output":[{"text":"Script running with cell ID 9"}],"call_id":"c"}})]);
    let running = inspect(&temp.row("Codex", &events));
    assert_eq!(running.activity, "Running tests");
    assert!(running.tests.is_empty());
    events.extend([
 json!({"payload":{"type":"function_call","name":"wait","arguments":{"cell_id":9},"call_id":"d"}}),
 json!({"payload":{"type":"function_call_output","output":"Process exited with code 1","call_id":"d"}})]);
    let failed = inspect(&temp.row("Codex", &events));
    assert_eq!(failed.attention, "Command failed");
    assert_eq!(failed.tests, "Tests failed");
}
#[test]
fn claude_private_and_tool_messages() {
    let temp = Fixture::new();
    let row=temp.row("Claude",&[
 json!({"type":"assistant","message":{"content":[{"type":"thinking","text":"private"},{"type":"text","text":"Hello\u{1b}!"},{"type":"tool_use","id":"x","name":"Bash","input":{"command":"npm test"}}]}}),
 json!({"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"x","is_error":false,"content":"private"}]}}),
 json!({"type":"assistant","isSidechain":true,"message":{"content":"private"}})]);
    let info = inspect(&row);
    assert_eq!(info.preview, "Hello !");
    assert_eq!(info.tests, "Tests passed");
}
#[test]
fn gemini_and_usage() {
    let temp = Fixture::new();
    let stamp = chrono::Local::now().to_rfc3339();
    let mut msg = json!({"id":"a","timestamp":stamp,"type":"gemini","tokens":{"total":40},"content":"Reply","toolCalls":[{"name":"run_shell_command","args":{"command":"pytest"},"status":"success"}]});
    let mut gemini = temp.row("Gemini", &[]);
    gemini.transcript = temp.0.join("chat.json").display().to_string();
    fs::write(
        &gemini.transcript,
        json!({"messages":[msg,msg]}).to_string(),
    )
    .unwrap();
    let info = inspect(&gemini);
    assert_eq!(info.tests, "Tests passed");
    assert_eq!(info.preview, "Reply");
    assert_eq!(
        usage::report(&[gemini], &json!({"Gemini":10}))
            .last()
            .unwrap(),
        "Total · 40 tokens · ~USD 0.0004"
    );
    let before = msg.clone();
    msg["toolCalls"][0]["status"] = json!("executing");
    assert!(
        inspect(&temp.row("Gemini", &[before, msg]))
            .tests
            .is_empty()
    );
    let yesterday = (chrono::Local::now() - chrono::Duration::days(1)).to_rfc3339();
    let events=[100,120,120,110,140].map(|n|json!({"timestamp":if n==100{&yesterday}else{&stamp},"payload":{"type":"token_count","info":{"total_token_usage":{"total_tokens":n}}}}));
    let codex = temp.row("Codex", &events);
    let claude=temp.row("Claude",&[40,80].map(|n|json!({"type":"assistant","timestamp":stamp,"message":{"id":"same","usage":{"output_tokens":n}}})));
    let lines = usage::report(&[codex, claude.clone(), claude], &json!({"Claude":5}));
    assert_eq!(
        lines[2..],
        [
            "Claude · 80 tokens · ~USD 0.0004",
            "Codex · 20 tokens · cost unknown",
            "Total · 100 tokens · cost unknown"
        ]
    );
}
#[test]
fn notifications_only_for_visible_transitions() {
    let mut alerts = Alerts::default();
    let reasons = HashMap::new();
    let mut row = Row {
        status: "Working".into(),
        title: "Private".into(),
        ..Default::default()
    };
    let mut observe = |enabled: bool, rows: &[Row]| alerts.changes(enabled, rows, &reasons);
    assert_eq!(observe(false, &[row.clone()]), None);
    assert_eq!(observe(true, &[row.clone()]), None);
    row.status = "Review".into();
    assert_eq!(
        observe(true, &[row.clone()]).unwrap(),
        "A session finished."
    );
    row.status = "Done".into();
    assert_eq!(observe(true, &[row.clone()]), None);
    assert_eq!(observe(true, &[]), None);
    row.status = "Require input".into();
    assert_eq!(observe(true, &[row.clone()]), None);
    let other = Row {
        sid: "b".into(),
        status: "Working".into(),
        stamp: 2.,
        ..Default::default()
    };
    assert_eq!(observe(true, &[row.clone(), other.clone()]), None);
    row.status = "Done".into();
    assert_eq!(
        alerts
            .changes(
                true,
                &[row, other.clone()],
                &HashMap::from([(other.id(), "private".into())])
            )
            .unwrap(),
        "2 sessions need attention or finished."
    );
    assert_eq!(alerts.latest, Some(other.id()));
}
#[test]
fn checkout_is_separate_from_session_and_ignores_helpers() {
    let t = Fixture::new();
    t.git(&["init", "-b", "main"]);
    fs::write(t.0.join("item"), "one\ntwo\n").unwrap();
    fs::write(
        t.0.join(".gitattributes"),
        "item filter=custom diff=custom\n",
    )
    .unwrap();
    t.git(&["add", "."]);
    t.git(&["commit", "-m", "base"]);
    t.git(&["switch", "-c", "feature/one"]);
    fs::write(t.0.join("receipt"), "one\n").unwrap();
    t.git(&["add", "."]);
    t.git(&["commit", "-m", "receipt"]);
    t.git(&["switch", "main"]);
    fs::write(t.0.join("item"), "one\nthree\nfour\n").unwrap();
    fs::write(t.0.join("staged"), "line\n").unwrap();
    t.git(&["add", "staged"]);
    fs::write(t.0.join("untracked"), "line").unwrap();
    for key in [
        "diff.external",
        "diff.custom.textconv",
        "filter.custom.clean",
        "core.fsmonitor",
    ] {
        t.git(&["config", key, "touch unexpected"])
    }
    let row = Row {
        cwd: t.0.display().to_string(),
        branches: vec!["feature/one".into(), "missing".into()],
        ..Default::default()
    };
    let mut git = Git::default();
    assert_eq!(git.lines(&row), ["Checking Git…"]);
    let deadline = Instant::now() + Duration::from_secs(4);
    let lines = loop {
        let report = git.lines(&row);
        if report[0] != "Checking Git…" {
            break report;
        }
        assert!(Instant::now() < deadline);
        thread::sleep(Duration::from_millis(25))
    };
    assert_eq!(lines[0], "main · 3 files · +3 -1");
    assert!(lines.contains(&"Committed paths · receipt".into()));
    assert!(lines.contains(&"Branch feature/one vs main · 1 file +1 -0".into()));
    assert!(lines.contains(&"Branch missing · comparison unavailable".into()));
    assert!(lines.contains(&"?? untracked".into()));
    assert!(!t.0.join("unexpected").exists());
    assert!(
        git.context(&row)
            .starts_with("Session feature/one, missing · Checkout main")
    );
    let err = git::run(
        Command::new("/bin/sleep").arg("8"),
        Instant::now() + Duration::from_millis(25),
    )
    .unwrap_err();
    assert_eq!(
        err.downcast_ref::<std::io::Error>().unwrap().kind(),
        std::io::ErrorKind::TimedOut
    );
}
