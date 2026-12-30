use crate::{Args, model::*};
use anyhow::{Result, ensure};
use regex::Regex;
use serde_json::{Value, json};
use std::{
    env, fs,
    io::{self, Write},
    os::unix::fs::{DirBuilderExt, OpenOptionsExt},
    path::{Path, PathBuf},
    process::Command,
};
use uuid::Uuid;

fn input(label: &str) -> Result<String> {
    print!("{label}");
    io::stdout().flush()?;
    let mut s = String::new();
    if io::stdin().read_line(&mut s)? == 0 {
        anyhow::bail!("Input cancelled")
    }
    Ok(s.trim_end_matches(['\n', '\r']).into())
}

fn ssh() -> PathBuf {
    let p = home().join(".agents/skills/delegate-ssh/delegate.sh");
    if p.is_file() {
        p
    } else {
        home().join(".claude/skills/delegate-ssh/delegate.sh")
    }
}
fn legacy() -> PathBuf {
    home().join(".claude/skills/delegate-mac-mini/delegate.sh")
}
fn helper(host: &str) -> Result<Command> {
    if host.is_empty() {
        return Ok(Command::new(legacy()));
    }
    ensure!(
        Regex::new(r"^(?:[a-zA-Z0-9_][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9_:][a-zA-Z0-9_.:-]*$")?
            .is_match(host),
        "Invalid SSH destination"
    );
    let mut c = Command::new(ssh());
    c.args(["--host", host]);
    Ok(c)
}
struct Pending(PathBuf);
impl Drop for Pending {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}
fn temp(dir: &Path, data: &[u8]) -> Result<Pending> {
    let p = dir.join(format!("{}.md", Uuid::new_v4()));
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&p)?;
    let temp = Pending(p);
    file.write_all(data)?;
    Ok(temp)
}
fn save(path: &Path, data: &Value) -> Result<()> {
    let f = temp(path.parent().unwrap(), &serde_json::to_vec(data)?)?;
    fs::rename(&f.0, path)?;
    Ok(())
}
fn valid(job: &str) -> bool {
    Regex::new(r"^[0-9]{8}-[0-9]{6}-(claude|codex|gemini|opencode)-[0-9]+$")
        .unwrap()
        .is_match(job)
}
fn file(job: &str) -> PathBuf {
    state_dir().join("mini").join(format!("{job}.json"))
}
pub fn wait(job: &str) -> Result<()> {
    ensure!(valid(job), "Bad job ID");
    let path = file(job);
    let mut data: Value = serde_json::from_slice(&fs::read(&path)?)?;
    let mut host = data["host"].as_str().unwrap_or_default().to_owned();
    if host.is_empty() && !legacy().is_file() && ssh().is_file() {
        host = input("Original SSH destination for this job (blank cancels): ")?
            .trim()
            .into();
        if host.is_empty() {
            return Ok(());
        }
    }
    println!(
        "{} · {job}",
        if host.is_empty() { "Mac mini" } else { &host }
    );
    let result = helper(&host)?
        .args(["wait", job])
        .stderr(std::process::Stdio::inherit())
        .output()?;
    let text = String::from_utf8_lossy(&result.stdout);
    println!("{text}");
    let status = if Regex::new(r"^=== exit: [1-9][0-9]*$")?
        .is_match(text.lines().next().unwrap_or_default())
    {
        "Stopped"
    } else if !result.status.success() {
        println!("Check the connection and reopen this job to retry.");
        "Require input"
    } else if text.lines().any(|l| l == "=== exit: 0") {
        "Review"
    } else {
        "Stopped"
    };
    data["status"] = json!(status);
    save(&path, &data)?;
    input("Enter to close this result. Patches must be reviewed and applied separately.")?;
    Ok(())
}
pub fn form(a: &Args) -> Result<()> {
    let app = &a.delegate_form;
    let title = &a.context;
    ensure!(
        app != "OpenCode" || ssh().is_file(),
        "OpenCode requires the delegate-ssh skill with OpenCode support"
    );
    ensure!(
        ssh().is_file() || legacy().is_file(),
        "Install the delegate-ssh skill first"
    );
    let cwd = env::current_dir()?;
    println!(
        "DELEGATE TO MAC MINI · {app} \nProject: {} \nSelected: {}",
        cwd.display(),
        clean(title)
    );
    let linked = !a.source_app.is_empty() && !a.source_id.is_empty();
    let mut lines = Vec::new();
    if linked {
        println!(
            "Source: {} {}\nThe selected task above goes to the remote agent. Session history stays local.\nAdd instructions or enter a single dot to use the selected task.",
            a.source_app,
            clean(&a.source_id)
        );
        lines.push(format!("Selected task: {}\n", clean(title)));
    } else {
        println!(
            "This starts a new job. Only your handoff and any project copy you choose are sent."
        );
        println!(
            "Write the task, context and expected result. Finish with a single dot on a line."
        );
    }
    loop {
        let s = input("> ")?;
        if s == "." {
            break;
        }
        lines.push(s)
    }
    let prompt = lines.join("\n");
    let prompt = prompt.trim();
    if prompt.is_empty() {
        return Ok(());
    }
    println!(
        "1  Prompt only · read only (default)\n2  Copy project · read only\n3  Copy project · allow edits on the copy and return a patch\nCopies may include secrets such as .env files. Git-ignored files are excluded in Git repos."
    );
    let choice = input("Choose 1/2/3 or q to cancel: ")?;
    let mode = match choice.trim() {
        "" | "1" | "2" => "read",
        "3" => "edit",
        _ => return Ok(()),
    };
    let mut host = String::new();
    if ssh().is_file() {
        host = env::var("DELEGATE_HOST").unwrap_or_default();
        if host.is_empty() {
            host = input("SSH destination (blank cancels): ")?.trim().into()
        }
        if host.is_empty() {
            return Ok(());
        }
        println!("Destination: {}", clean(&host));
    }
    let mut check = helper(&host)?;
    check.arg("check");
    if app == "OpenCode" {
        check.args(["--agent", "opencode"]);
    }
    if mode == "edit" && app == "Claude" {
        println!("Claude edit mode can run unsandboxed commands on the mini.")
    }
    if !input(&format!("Send this job to {app} on the Mac mini? [y/N] "))?
        .trim()
        .eq_ignore_ascii_case("y")
    {
        return Ok(());
    }
    ensure!(
        check.status()?.success(),
        "Check delegate-ssh support and the {app} installation on the host"
    );
    let folder = state_dir().join("mini");
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&folder)?;
    let mut start = helper(&host)?;
    let agent = app.to_lowercase();
    start.args(["start", "--agent", &agent, "--mode", mode]);
    if matches!(choice.trim(), "2" | "3") {
        start.arg("--dir").arg(&cwd);
    }
    let f = temp(&env::temp_dir(), prompt.as_bytes())?;
    let out = start
        .arg("--prompt-file")
        .arg(&f.0)
        .stderr(std::process::Stdio::inherit())
        .output()?;
    drop(f);
    ensure!(out.status.success(), "Could not start remote job");
    let answer = String::from_utf8(out.stdout)?;
    let job = answer.trim().lines().last().unwrap_or_default();
    ensure!(
        valid(job) && job.split('-').nth(2) == Some(&agent),
        "Unexpected job ID"
    );
    let mut data = json!({"app":app,"cwd":cwd,"mode":mode,"title":clean(if title.is_empty(){prompt}else{title}).chars().take(100).collect::<String>(),"status":"Working","started":now()});
    if linked {
        data["source"] = json!({"app":a.source_app,"sid":a.source_id,"task":title});
    }
    if !host.is_empty() {
        data["host"] = json!(host);
    }
    save(&file(job), &data)?;
    wait(job)
}
