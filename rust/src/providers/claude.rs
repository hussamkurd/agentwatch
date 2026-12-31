use super::*;

#[derive(Clone, Default)]
struct Transcript {
    prompt: String,
    branch: String,
    completed: bool,
    batch: bool,
    parent: Option<Id>,
    cwd: String,
    name: String,
    tokens: Option<u64>,
    pending: HashSet<String>,
    ended: HashSet<String>,
}

fn string_id<'a>(v: &'a Value, keys: &[&str]) -> Option<&'a str> {
    keys.iter().find_map(|k| nonempty(text(&v[*k])))
}

pub(crate) fn message_tokens(record: &Value) -> Option<(&str, u64)> {
    let msg = &record["message"];
    let id = nonempty(text(&msg["id"])).or_else(|| string_id(record, &["requestId", "uuid"]))?;
    let usage = msg["usage"].as_object()?;
    let mut count = None;
    for key in [
        "input_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
        "output_tokens",
    ] {
        if let Some(v) = usage.get(key) {
            count = Some(v.as_u64()?.checked_add(count.unwrap_or(0))?);
        }
    }
    Some((id, count?))
}

fn active(s: &str) -> bool {
    matches!(s, "running" | "pending" | "in_progress")
}

impl Transcript {
    fn end(&mut self, id: &str) {
        self.pending.remove(id);
        self.ended.insert(id.into());
    }
    fn task(&mut self, event: &Value) {
        let result = &event["toolUseResult"];
        let task = result
            .get("task")
            .filter(|v| v.is_object())
            .unwrap_or(result);
        if let Some(id) = string_id(task, &["agentId", "backgroundTaskId", "taskId", "task_id"]) {
            let state = text(&task["status"]).to_ascii_lowercase();
            if finished(&state)
                || task["interrupted"] == true
                || text(&task["message"]).starts_with("Successfully stopped task")
            {
                self.end(id);
            } else if !text(&task["backgroundTaskId"]).is_empty()
                || task["isAsync"] == true
                || active(&state)
                || state == "async_launched"
            {
                self.pending.insert(id.into());
                self.ended.remove(id);
            }
        }
        if !matches!(
            text(&event["type"]),
            "user"
                | "queue-operation"
                | "attachment"
                | "system"
                | "task_notification"
                | "task_status"
        ) {
            return;
        }
        let notice = event
            .get("attachment")
            .filter(|v| v.is_object())
            .unwrap_or(event);
        let content = notice
            .get("prompt")
            .or_else(|| event.get("content"))
            .unwrap_or(&event["message"]["content"]);
        if let Some(items) = content.as_array() {
            self.notifications(
                &items
                    .iter()
                    .map(|v| text(&v["text"]))
                    .collect::<Vec<_>>()
                    .join("\n"),
            );
        } else {
            self.notifications(text(content));
        }
        if matches!(text(&notice["type"]), "task_notification" | "task_status")
            && let Some(id) = string_id(notice, &["taskId", "task_id"])
        {
            let state = text(&notice["status"]).to_ascii_lowercase();
            if finished(&state) {
                self.end(id);
            } else if active(&state) && !self.ended.contains(id) {
                self.pending.insert(id.into());
            }
        }
    }
    fn notifications(&mut self, s: &str) {
        static STATUS: LazyLock<Regex> =
            LazyLock::new(|| Regex::new(r"<status>\s*(\w+)\s*</status>").unwrap());
        static ID: LazyLock<Regex> =
            LazyLock::new(|| Regex::new(r"<task-id>\s*([\w-]+)\s*</task-id>").unwrap());
        for chunk in s.split("<task-notification>").skip(1) {
            if let Some((block, _)) = chunk.split_once("</task-notification>")
                && let Some(state) = STATUS.captures(block)
                && finished(&state[1].to_ascii_lowercase())
            {
                for id in ID.captures_iter(block) {
                    self.end(&id[1]);
                }
            }
        }
    }

    fn read(path: &Path) -> Option<Self> {
        thread_local! {static CACHE:Cache<Transcript>=RefCell::default();}
        cached(&CACHE, path, || {
            let mut data = Self::default();
            let mut totals = HashMap::<String, u64>::new();
            let tail = path.metadata().ok()?.len().saturating_sub(131072);
            let mut offset = 0;
            for line in lines(path).ok()? {
                let recent = offset >= tail;
                offset += line.len() as u64 + 1;
                if !recent
                    && offset > 131072
                    && !data.cwd.is_empty()
                    && ![
                        "customTitle",
                        "\"usage\"",
                        "\"toolUseResult\"",
                        "<task-notification>",
                        "\"task_status\"",
                        "\"task_notification\"",
                    ]
                    .iter()
                    .any(|s| line.contains(s))
                {
                    continue;
                }
                let Ok(v) = serde_json::from_str::<Value>(&line) else {
                    continue;
                };
                if data.cwd.is_empty() {
                    data.cwd = text(&v["cwd"]).into();
                    data.batch = v["entrypoint"] == "sdk-cli";
                    data.parent = string_id(&v, &["parentSessionId", "hostSessionId"])
                        .map(|p| ("Claude".into(), p.into()));
                }
                if let Some(name) = nonempty(text(&v["customTitle"])) {
                    data.name = name.into();
                }
                let kind = text(&v["type"]);
                if kind == "user"
                    && offset <= 131073
                    && data.prompt.is_empty()
                    && v["isMeta"] != true
                {
                    data.prompt = text(&v["message"]["content"]).into();
                }
                if recent {
                    if let Some(branch) = nonempty(text(&v["gitBranch"])) {
                        data.branch = branch.into();
                    }
                    if matches!(kind, "user" | "assistant") {
                        data.completed =
                            kind == "assistant" && v["message"]["stop_reason"] == "end_turn";
                    }
                }
                if kind == "assistant"
                    && v["isSidechain"] != true
                    && let Some((id, count)) = message_tokens(&v)
                {
                    let total = totals.entry(id.to_owned()).or_default();
                    *total = (*total).max(count);
                }
                data.task(&v);
            }
            data.tokens = totals.into_values().reduce(u64::saturating_add);
            Some(data)
        })
    }

    fn work(&self, path: &Path, live: bool) -> usize {
        let mut pending = self.pending.clone();
        let dir = path.with_extension("").join("subagents");
        for meta in files(&dir, "agent-*.meta.json") {
            let Some(id) = meta
                .file_name()
                .and_then(|s| s.to_str())
                .and_then(|s| s.strip_prefix("agent-"))
                .and_then(|s| s.strip_suffix(".meta.json"))
            else {
                continue;
            };
            let Some(v) = json(&meta).filter(|v| v.is_object()) else {
                continue;
            };
            if v["finished"] == true
                || finished(&text(&v["status"]).to_ascii_lowercase())
                || self.ended.contains(id)
            {
                pending.remove(id);
            } else if live || pending.contains(id) {
                let sub = dir.join(format!("agent-{id}.jsonl"));
                if v.get("finished").is_none() && Self::read(&sub).is_some_and(|s| s.completed) {
                    pending.remove(id);
                } else {
                    pending.insert(id.into());
                }
            }
        }
        pending.len()
    }
}

fn jobs(folder: &Path) -> HashMap<String, usize> {
    let mut jobs = HashMap::<String, usize>::new();
    for path in files(folder, "jobs/*/state.json") {
        let Some(job) = json(&path) else { continue };
        if finished(&text(&job["state"]).to_ascii_lowercase()) {
            continue;
        }
        let count = |key: &str| {
            let v = &job["inFlight"][key];
            v.as_u64()
                .or_else(|| text(v).parse().ok())
                .unwrap_or_default() as usize
        };
        let busy = count("tasks").saturating_add(count("queued"));
        for key in ["sessionId", "resumeSessionId"] {
            if let Some(sid) = nonempty(text(&job[key])) {
                let n = jobs.entry(sid.to_owned()).or_default();
                *n = (*n).max(busy);
            }
        }
    }
    jobs
}

fn running(pid: i32) -> bool {
    if pid <= 0 {
        return false;
    }
    #[cfg(unix)]
    {
        // Signal zero checks existence without delivering a signal.
        unsafe {
            libc::kill(pid, 0) == 0
                || std::io::Error::last_os_error().kind() == std::io::ErrorKind::PermissionDenied
        }
    }
    #[cfg(not(unix))]
    {
        true
    }
}

fn priority(row: &Row) -> (bool, bool, f64) {
    (
        row.status == "Working",
        row.status == "Require input",
        row.stamp,
    )
}

pub(super) fn sessions(root: &Path, cut: f64) -> Vec<Row> {
    let jobs = jobs(root);
    let mut links = Links::new();
    let mut rows = Vec::<Row>::new();
    let mut seen = HashMap::<String, usize>::new();
    let transcripts: HashMap<_, _> = files(root, "projects/*/*.jsonl")
        .into_iter()
        .filter_map(|p| Some((p.file_stem()?.to_str()?.to_owned(), p)))
        .collect();
    for path in files(root, "sessions/*.json") {
        let Some(v) = json(&path) else {
            continue;
        };
        let Some(pid) = v["pid"]
            .as_i64()
            .and_then(|n| i32::try_from(n).ok())
            .or_else(|| text(&v["pid"]).parse().ok())
            .filter(|n| running(*n))
        else {
            continue;
        };
        let Some(sid) = nonempty(text(&v["sessionId"])) else {
            continue;
        };
        let parent = string_id(&v, &["parentSessionId", "hostSessionId"]).map(|p| {
            links.insert((p.to_owned(), sid.to_owned()));
            ("Claude".into(), p.into())
        });
        let Some(mut stamp) = super::stamp(&path) else {
            continue;
        };
        let raw = v["status"].as_str().unwrap_or("unknown");
        let mut status = match raw {
            "idle" => "Idle",
            "waiting" => "Require input",
            "busy" | "running" | "working" | "active" | "thinking" => "Working",
            _ => "Unknown",
        };
        let mut count = jobs.get(sid).copied().unwrap_or_default();
        let file = transcripts.get(sid);
        if stamp < cut
            && count == 0
            && !matches!(status, "Require input" | "Working")
            && file.is_none()
        {
            continue;
        }
        let data = file.and_then(|p| Transcript::read(p)).unwrap_or_default();
        if status == "Idle" && data.completed {
            status = "Review";
        }
        if let Some(path) = file {
            count = count.max(data.work(path, true));
            if count > 0 {
                stamp = stamp.max(super::stamp(path).unwrap_or_default());
            }
        }
        let name = text(&v["name"]);
        let cwd = text(&v["cwd"]);
        let kind = v["kind"].as_str().unwrap_or("session");
        let (key, source) = ticket(name, &data.prompt, cwd, &data.branch);
        let mut row = Row {
            app: "Claude".into(),
            sid: sid.into(),
            status: status.into(),
            stamp,
            cwd: cwd.into(),
            title: title(name, sid),
            detail: format!("PID {pid} · {raw} · {kind}"),
            background: kind == "bg",
            key,
            source,
            tokens: data.tokens,
            prompted: v["promptedAt"].as_f64().unwrap_or_default() / 1000.,
            branches: nonempty(&data.branch)
                .into_iter()
                .map(String::from)
                .collect(),
            transcript: file
                .map(|p| p.to_string_lossy().into_owned())
                .unwrap_or_default(),
            parent: parent.or(data.parent),
            batch: data.batch,
            ..Row::default()
        };
        with_work(&mut row, count, "background task");
        if let Some(&pos) = seen.get(sid) {
            if priority(&row) > priority(&rows[pos]) {
                rows[pos] = row;
            }
        } else {
            seen.insert(sid.into(), rows.len());
            rows.push(row);
        }
    }
    rollup(&mut rows, &links);
    rows.retain(|r| r.stamp >= cut || matches!(r.status.as_str(), "Require input" | "Working"));
    for (sid, path) in transcripts {
        if seen.contains_key(&sid) {
            continue;
        }
        let Some(stamp) = stamp(&path).filter(|s| *s >= cut) else {
            continue;
        };
        let Some(data) = Transcript::read(&path) else {
            continue;
        };
        if data.cwd.is_empty() || data.prompt.is_empty() {
            continue;
        }
        let count = jobs
            .get(&sid)
            .copied()
            .unwrap_or_default()
            .max(data.work(&path, false));
        let (key, source) = ticket(&data.name, &data.prompt, &data.cwd, &data.branch);
        let title = if data.name.is_empty() {
            clean(&data.prompt).chars().take(100).collect()
        } else {
            data.name
        };
        let mut row = Row {
            app: "Claude".into(),
            status: if data.completed { "Done" } else { "Idle" }.into(),
            stamp,
            cwd: data.cwd,
            title,
            sid,
            detail: "Saved conversation".into(),
            parent: data.parent,
            batch: data.batch,
            key,
            source,
            tokens: data.tokens,
            branches: nonempty(&data.branch)
                .into_iter()
                .map(String::from)
                .collect(),
            transcript: path.to_string_lossy().into_owned(),
            ..Row::default()
        };
        with_work(&mut row, count, "background task");
        rows.push(row);
    }
    rows
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn completed_task_stays_finished_after_delayed_status() {
        let mut transcript = Transcript::default();
        transcript.task(&json!({"toolUseResult":{"agentId":"a1","status":"async_launched"}}));
        assert!(transcript.pending.contains("a1"));
        transcript.task(&json!({"type":"attachment","attachment":{"prompt":"<task-notification><task-id>a1</task-id><status>stopped</status></task-notification>"}}));
        transcript.task(&json!({"type":"task_status","task_id":"a1","status":"running"}));
        assert!(transcript.pending.is_empty());
    }
}
