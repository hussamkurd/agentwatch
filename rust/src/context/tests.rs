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
fn daily_usage() {
    let temp = Fixture::new();
    let stamp = chrono::Local::now().to_rfc3339();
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

#[test]
fn sidebar_separates_checkout_and_cached_commits() {
    let t = Fixture::new();
    t.git(&["init", "-b", "task"]);
    let row = t.row("Codex",&[
        json!({"type":"event_msg","payload":{"type":"patch_apply_end","success":true,"changes":{(t.0.join("a[1]").display().to_string()):{"type":"update"}}}}),
        json!({"type":"event_msg","payload":{"type":"patch_apply_end","success":false,"changes":{(t.0.join("a1").display().to_string()):{"type":"update"}}}}),
    ]);
    assert_eq!(changes(&row).unwrap().origin, "Unborn branch");
    for path in ["a[1]", "a1"] {
        fs::write(t.0.join(path), "start\n").unwrap();
    }
    t.git(&["add", "."]);
    t.git(&["commit", "-m", "first"]);
    assert_eq!(
        changes(&row).unwrap().origin,
        "No origin remote · session history unavailable"
    );
    t.git(&["remote", "add", "origin", "https://example.invalid/test"]);
    assert_eq!(
        changes(&row).unwrap().origin,
        "No cached origin branch · session history unavailable"
    );
    t.git(&["update-ref", "refs/remotes/origin/task", "HEAD"]);
    assert!(changes(&row).unwrap().origin.contains("matches"));
    fs::write(t.0.join("a1"), "committed\n").unwrap();
    t.git(&["commit", "-am", "second"]);
    fs::write(t.0.join("a[1]"), "selected\n").unwrap();
    t.git(&["add", "."]);
    fs::write(t.0.join("a[1]"), "start\n").unwrap();
    fs::write(t.0.join("a1"), "unrelated\n").unwrap();
    fs::create_dir(t.0.join("sub")).unwrap();
    let row = Row {
        cwd: t.0.join("sub").display().to_string(),
        ..row
    };
    let c = changes(&row).unwrap();
    assert!(c.origin.contains("ahead 1"));
    assert_eq!(c.files.len(), 3);
    let file = Change::decode(&c.files[0].encode()).unwrap();
    assert_eq!(
        (file.path.as_str(), file.added, file.removed),
        ("a[1]", Some(2), Some(2))
    );
    assert!(file.touched && !c.files[1].touched);
    let diff = patch(&row, &file).unwrap();
    assert!(
        diff.contains("Staged")
            && diff.contains("Unstaged")
            && diff.contains("+selected")
            && !diff.contains("unrelated")
    );
    assert!(patch(&row, &c.files[2]).unwrap().contains("+committed"));
    t.git(&["switch", "-c", "other"]);
    assert!(patch(&row, &file).is_err());
}

#[test]
fn review_order_across_session_and_checkout() {
    let t = Fixture::new();
    t.git(&["init", "-b", "work"]);
    t.git(&["commit", "--allow-empty", "-m", "base"]);
    let base = fs::read_to_string(t.0.join(".git/refs/heads/work")).unwrap();
    fs::write(t.0.join("engine.py"), "major\n".repeat(20)).unwrap();
    t.git(&["add", "."]);
    t.git(&["commit", "-m", "engine"]);
    for (path, lines) in [
        ("permissions.py", 1),
        ("api.py", 3),
        ("app.py", 3),
        ("README.md", 40),
        ("TestPermissions.java", 80),
        ("PaymentSpec.scala", 70),
        ("payments.spec.ts", 60),
        ("billing.py", 90),
    ] {
        fs::write(t.0.join(path), "line\n".repeat(lines)).unwrap();
    }
    t.git(&["add", "."]);
    fs::write(t.0.join("security.py"), "new\n".repeat(100)).unwrap();
    let log = Fixture::new();
    let mut row = log.row(
        "Codex",
        &[
            json!({"type":"session_meta","payload":{"git":{"commit_hash":base.trim()}}}),
            json!({"type":"event_msg","payload":{"type":"patch_apply_end","success":true,"changes":{
                "permissions.py":{}, "api.py":{}, "app.py":{}, "engine.py":{},
                "README.md":{}, "TestPermissions.java":{}, "PaymentSpec.scala":{},
                "payments.spec.ts":{}, "security.py":{}
            }}}),
        ],
    );
    row.cwd = t.0.display().to_string();
    let files = changes(&row).unwrap().files;
    assert_eq!(
        files.iter().map(|f| f.path.as_str()).collect::<Vec<_>>(),
        [
            "permissions.py",
            "engine.py",
            "api.py",
            "app.py",
            "README.md",
            "TestPermissions.java",
            "PaymentSpec.scala",
            "payments.spec.ts",
            "security.py",
            "billing.py",
        ]
    );
}

#[test]
fn sidebar_new_files_and_links() {
    let t = Fixture::new();
    t.git(&["init"]);
    fs::write(t.0.join("text"), "1\n2").unwrap();
    fs::write(t.0.join("binary"), [0, 1]).unwrap();
    std::os::unix::fs::symlink("text", t.0.join("link")).unwrap();
    let row = Row {
        cwd: t.0.display().to_string(),
        ..Default::default()
    };
    let c = changes(&row).unwrap();
    assert_eq!(c.files[0].added, Some(2));
    assert_eq!(patch(&row, &c.files[0]).unwrap(), "+1\n+2\n");
    for f in &c.files[1..] {
        assert_eq!(f.added, None);
        assert!(patch(&row, f).is_err());
    }
    assert!(changes(&Row { mini: true, ..row }).is_err());
}

#[test]
fn untracked_replacement_preserves_staged_deletion() {
    let t = Fixture::new();
    t.git(&["init"]);
    let path = t.0.join("invoice");
    fs::write(&path, "old\n").unwrap();
    t.git(&["add", "."]);
    t.git(&["commit", "-m", "base"]);
    t.git(&["rm", "--cached", "invoice"]);
    fs::write(&path, "new\n").unwrap();
    let row = Row {
        cwd: t.0.display().to_string(),
        ..Default::default()
    };
    let files = changes(&row).unwrap().files;
    assert_eq!(files.len(), 2);
    assert!(patch(&row, &files[0]).unwrap().contains("-old"));
    assert_eq!(patch(&row, &files[1]).unwrap(), "+new\n");
}

#[test]
fn patch_rejects_children_of_a_replaced_file() {
    let t = Fixture::new();
    t.git(&["init", "-b", "task"]);
    let path = t.0.join("settings");
    fs::write(&path, "original\n").unwrap();
    t.git(&["add", "."]);
    t.git(&["commit", "-m", "first"]);
    t.git(&["remote", "add", "origin", "https://example.invalid/test"]);
    t.git(&["update-ref", "refs/remotes/origin/task", "HEAD"]);
    fs::remove_file(&path).unwrap();
    fs::create_dir(&path).unwrap();
    fs::write(path.join(".env.test"), "private fixture\n").unwrap();
    t.git(&["add", "-f", "settings/.env.test"]);
    let row = Row {
        cwd: t.0.display().to_string(),
        ..Default::default()
    };
    for committed in [false, true] {
        if committed {
            t.git(&["commit", "-m", "replacement"]);
        }
        let files = changes(&row).unwrap().files;
        let selected = files.iter().find(|f| f.path == "settings").unwrap();
        assert_eq!(selected.scope.starts_with("Committed"), committed);
        assert!(
            patch(&row, selected)
                .unwrap_err()
                .to_string()
                .contains("selected file")
        );
    }
}

#[test]
fn pushed_edits_from_earlier_turns() {
    let t = Fixture::new();
    t.git(&["init", "-b", "work"]);
    t.git(&[
        "remote",
        "add",
        "origin",
        "git@github.com:sample/review.git",
    ]);
    let path = t.0.join("selected");
    fs::write(&path, "before\n").unwrap();
    t.git(&["add", "."]);
    t.git(&["commit", "-m", "base"]);
    fs::write(t.0.join(".git/info/exclude"), "Codex\n").unwrap();
    let cwd = t.0.to_str().unwrap();
    assert_eq!(github_repo(cwd).unwrap(), "sample/review");
    let base = fs::read_to_string(t.0.join(".git/refs/heads/work"))
        .unwrap()
        .trim()
        .to_string();
    let row = t.row("Codex",&[
        json!({"type":"session_meta","payload":{"git":{"commit_hash":base}}}),
        json!({"type":"turn_context","payload":{"model":"gpt-test"}}),
        json!({"type":"event_msg","payload":{"type":"patch_apply_end","success":true,"changes":{"selected":{}}}}),
        json!({"type":"response_item","payload":{"text":"x".repeat(2_100_000)}})
    ]);
    fs::write(&path, "committed\n").unwrap();
    fs::write(t.0.join("other"), "unrelated\n").unwrap();
    t.git(&["add", "selected", "other"]);
    t.git(&["commit", "-m", "commit both"]);
    t.git(&["update-ref", "refs/remotes/origin/work", "HEAD"]);
    let c = changes(&row).unwrap();
    assert_eq!(c.files.len(), 1);
    assert_eq!(c.model.as_deref(), Some("gpt-test"));
    let session = &c.files[0];
    assert!(
        session.touched && session.path == "selected" && session.scope == "Committed · session"
    );
    assert!(patch(&row, session).unwrap().contains("+committed"));
    fs::write(&path, "local\n").unwrap();
    let c = changes(&row).unwrap();
    assert_eq!(c.files.len(), 2);
    assert_eq!(c.files[1], *session);
    assert!(patch(&row, &c.files[0]).unwrap().contains("+local"));
    assert!(!patch(&row, session).unwrap().contains("+local"));
}
#[test]
fn session_pr_is_local_and_unambiguous() {
    let f = Fixture::new();
    let say = |s: &str| json!({"type":"assistant","gitBranch":"topic","message":{"content":[{"type":"text","text":s}]}});
    let mut events = vec![
        say("See unrelated PR: https://github.com/a/b/pull/3"),
        say("PR: https://github.com/a/b/pull/4/commits"),
        say("Created PR: https://github.com/a/b/pull/5"),
    ];
    let row = f.row("Claude", &events);
    assert_eq!(session_pr(&row, "A/B", "topic").as_deref(), Some("5"));
    assert_eq!(session_pr(&row, "a/b", "other"), None);
    assert_eq!(session_pr(&row, "a/c", "topic"), None);
    events.push(say("Current PR: https://github.com/a/b/pull/6"));
    assert_eq!(session_pr(&f.row("Claude", &events), "a/b", "topic"), None);
    events.push(say("PR #5 is not merged"));
    assert_eq!(session_pr(&f.row("Claude", &events), "a/b", "topic"), None);
    events.push(say("Merged PR #5"));
    assert_eq!(
        session_pr(&f.row("Claude", &events), "a/b", "topic").as_deref(),
        Some("6")
    );
    events.push(say("Closed PR: https://github.com/a/b/pull/6"));
    assert_eq!(session_pr(&f.row("Claude", &events), "a/b", "topic"), None);
    let row=f.row("Codex",&[
        json!({"type":"response_item","payload":{"type":"function_call","name":"exec_command","call_id":"a","arguments":"{\"cmd\":\"gh pr create --fill\"}"}}),
        json!({"type":"response_item","payload":{"type":"function_call_output","call_id":"b","output":"https://github.com/a/b/pull/9"}}),
        json!({"type":"response_item","payload":{"type":"function_call_output","call_id":"a","output":"Process exited with code 0\nOutput:\nhttps://github.com/a/b/pull/8"}}),
        json!({"type":"response_item","payload":{"type":"function_call","call_id":"c","arguments":json!({"cmd":"gh pr create --head other"}).to_string()}}),
        json!({"type":"response_item","payload":{"type":"function_call_output","call_id":"c","output":"https://github.com/a/b/pull/9"}}),
        json!({"type":"response_item","payload":{"type":"message","role":"assistant","content":[{"text":"Created PR: https://github.com/a/b/pull/9"}]}}),
    ]);
    assert_eq!(session_pr(&row, "a/b", "topic").as_deref(), Some("8"));
}
