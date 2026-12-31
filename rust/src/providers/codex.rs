use super::*;

#[derive(Clone)]
struct Summary {
    status: String,
    detail: String,
    prompted: f64,
    pending: usize,
}

fn event_status(event: &Value) -> Option<(&str, &str)> {
    let p = &event["payload"];
    let kind = text(&p["type"]);
    let name = text(&p["name"]);
    Some(match text(&event["type"]) {
        "event_msg" => match kind {
            "thread_settings_applied" => ("Quiet", "Settings updated"),
            "task_complete" | "turn_complete" => ("Done", "Turn completed"),
            "request_user_input" | "exec_approval_request" | "apply_patch_approval_request" => {
                ("Require input", kind)
            }
            "turn_aborted" | "task_aborted" | "turn_failed" | "error" => ("Stopped", kind),
            "task_started" | "turn_started" | "user_message" | "agent_message" => ("Working", kind),
            _ => return None,
        },
        "response_item" => match kind {
            "message" if p["phase"] == "final_answer" => ("Done", "Final answer recorded"),
            "function_call" | "custom_tool_call"
                if name.rsplit('.').next() == Some("request_user_input") =>
            {
                ("Require input", "Question pending")
            }
            "function_call"
            | "custom_tool_call"
            | "function_call_output"
            | "custom_tool_call_output"
            | "reasoning"
            | "message" => ("Working", nonempty(name).unwrap_or(kind)),
            _ => return None,
        },
        _ => return None,
    })
}

pub(crate) fn poll(p: &Value) -> Option<String> {
    if !matches!(text(&p["name"]).rsplit('.').next()?, "wait" | "write_stdin") {
        return None;
    }
    let arg = p.get("arguments").or_else(|| p.get("input"))?;
    let parsed;
    let arg = if let Some(s) = arg.as_str() {
        parsed = serde_json::from_str::<Value>(s).ok()?;
        &parsed
    } else {
        arg
    };
    for key in ["cell", "session"] {
        if let Some(id) = arg.get(format!("{key}_id")) {
            return Some(format!("{key}:{}", id.to_string().trim_matches('"')));
        }
    }
    None
}

pub(crate) fn output_text(payload: &Value) -> String {
    match &payload["output"] {
        Value::String(s) => s.clone(),
        Value::Array(a) => a
            .iter()
            .filter_map(|v| v["text"].as_str())
            .collect::<Vec<_>>()
            .join("\n"),
        _ => String::new(),
    }
}

pub(crate) fn running_handles(out: &str) -> Vec<String> {
    static RUNNING: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(
            r"(?m)^(?:Script running with cell ID|Process running with session ID) (\d+)\s*$",
        )
        .unwrap()
    });
    let start = &out[..out.char_indices().nth(400).map_or(out.len(), |(i, _)| i)];
    RUNNING
        .captures_iter(start)
        .map(|cap| {
            let key = if cap[0].starts_with("Script") {
                "cell"
            } else {
                "session"
            };
            format!("{key}:{}", &cap[1])
        })
        .collect()
}

fn summary(path: &Path) -> Option<Summary> {
    let mut pending = HashSet::new();
    let mut polls = HashMap::new();
    let mut result = Summary {
        status: "Unknown".into(),
        detail: "No recent turn event".into(),
        prompted: 0.,
        pending: 0,
    };
    let mut file = BufReader::new(fs::File::open(path).ok()?);
    let tail = file.get_ref().metadata().ok()?.len().saturating_sub(262144);
    let mut offset = 0;
    let mut raw = String::new();
    loop {
        raw.clear();
        let size = file.read_line(&mut raw).ok()?;
        if size == 0 {
            break;
        }
        let recent = offset >= tail;
        offset += size as u64;
        if !recent
            && ![
                "call_output",
                "write_stdin",
                "cell_id",
                "exec_command_",
                "\"user\"",
                "\"user_message\"",
            ]
            .iter()
            .any(|s| raw.contains(s))
        {
            continue;
        }
        let Ok(event) = serde_json::from_str::<Value>(&raw) else {
            continue;
        };
        let p = &event["payload"];
        if recent
            && let Some((status, detail)) = event_status(&event)
            && (status != "Quiet" || result.status == "Unknown")
        {
            result.status = status.into();
            result.detail = detail.into();
        }
        let kind = text(&p["type"]);
        if (kind == "user_message" || p["role"] == "user") && raw.ends_with('\n') {
            let prompt =
                nonempty(text(&p["message"])).unwrap_or_else(|| text(&p["content"][0]["text"]));
            if !prompt.is_empty()
                && ![
                    "<environment_context>",
                    "<permissions instructions>",
                    "# AGENTS.md",
                    "<turn_aborted>",
                ]
                .iter()
                .any(|s| prompt.starts_with(s))
            {
                result.prompted = result
                    .prompted
                    .max(timestamp(&event["timestamp"]).unwrap_or_default());
            }
        }
        let id = text(&p["call_id"]);
        match (text(&event["type"]), kind) {
            ("event_msg", "exec_command_begin") if !id.is_empty() => {
                pending.insert(format!("exec:{id}"));
            }
            ("event_msg", "exec_command_end") => {
                pending.remove(&format!("exec:{id}"));
            }
            ("response_item", "function_call" | "custom_tool_call") if !id.is_empty() => {
                if let Some(key) = poll(p) {
                    polls.insert(id.to_owned(), key);
                }
            }
            ("response_item", "function_call_output" | "custom_tool_call_output") => {
                if !matches!(&p["output"], Value::String(_) | Value::Array(_)) {
                    continue;
                }
                if let Some(key) = polls.remove(id) {
                    pending.remove(&key);
                }
                pending.extend(running_handles(&output_text(p)));
            }
            _ => (),
        }
    }
    result.pending = pending.len();
    Some(result)
}

fn columns(db: &Connection, table: &str) -> rusqlite::Result<HashSet<String>> {
    db.prepare("select name from pragma_table_info(?)")?
        .query_map([table], |r| r.get(0))?
        .collect()
}

struct Thread {
    row: Row,
    origin: String,
    unread: bool,
}

fn thread(r: &rusqlite::Row<'_>) -> rusqlite::Result<Thread> {
    let s = |i| r.get::<_, String>(i).unwrap_or_default();
    let sid: String = r.get(0)?;
    let cwd = s(1);
    let name = s(2);
    let origin = s(5);
    let branch = s(7);
    let (key, source) = ticket(&name, &s(6), &cwd, &branch);
    let mut title = title(&name, &sid);
    if origin.contains("subagent") {
        title.insert_str(0, "↳ ");
    }
    let row = Row {
        app: "Codex".into(),
        sid,
        cwd,
        title,
        key,
        source,
        stamp: r.get(3)?,
        transcript: s(4),
        tokens: r.get(9).ok(),
        batch: origin == "exec",
        branches: nonempty(&branch).into_iter().map(String::from).collect(),
        ..Row::default()
    };
    Ok(Thread {
        row,
        origin,
        unread: r.get(8)?,
    })
}

fn threads(db: &Connection, cut: f64) -> Result<(Vec<Thread>, Links)> {
    let cols = columns(db, "threads")?;
    let mut links = Links::new();
    let mut parents = HashMap::new();
    if !columns(db, "thread_spawn_edges")?.is_empty() {
        let mut q =
            db.prepare("select parent_thread_id,child_thread_id,status from thread_spawn_edges")?;
        let mut edges = q.query([])?;
        while let Some(edge) = edges.next()? {
            let (Ok(parent), Ok(child)) = (edge.get::<_, String>(0), edge.get::<_, String>(1))
            else {
                continue;
            };
            let state = edge
                .get::<_, String>(2)
                .unwrap_or_default()
                .to_ascii_lowercase();
            parents.insert(child.clone(), parent.clone());
            if !finished(&state) && !matches!(state.as_str(), "closed" | "deleted") {
                links.insert((parent, child));
            }
        }
    }
    if cols.contains("attached_thread_parent_id") {
        let mut q=db.prepare("select attached_thread_parent_id,id from threads where attached_thread_parent_id is not null and archived=0")?;
        for link in q.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))? {
            links.insert(link?);
        }
    }
    let name = if cols.contains("name") {
        "coalesce(nullif(name,''),title)"
    } else {
        "title"
    };
    let prompt = if cols.contains("first_user_message") {
        "first_user_message"
    } else {
        "''"
    };
    let branch = if cols.contains("git_branch") {
        "git_branch"
    } else {
        "''"
    };
    let tokens = if cols.contains("tokens_used") {
        "tokens_used"
    } else {
        "NULL"
    };
    let unread = if columns(db, "thread_read_receipts")?.contains("first_unread_turn") {
        "exists(select 1 from thread_read_receipts where thread_id=threads.id and first_unread_turn is not null)"
    } else {
        "0"
    };
    let sql = format!(
        "select id,cwd,{name},updated_at,rollout_path,source,{prompt},{branch},{unread},{tokens} from threads where archived=0 and "
    );
    let mut data: Vec<_> = db
        .prepare(&format!("{sql}updated_at>=? order by updated_at desc"))?
        .query_map([cut], thread)?
        .collect::<rusqlite::Result<_>>()?;
    for t in &data {
        if !parents.contains_key(&t.row.sid)
            && t.origin.contains("thread_spawn")
            && let Ok(v) = serde_json::from_str::<Value>(&t.origin)
            && let Some(parent) = v["subagent"]["thread_spawn"]["parent_thread_id"].as_str()
        {
            links.insert((parent.into(), t.row.sid.clone()));
        }
    }
    // Older relatives may still change a recent session's activity.
    let mut adjacent = HashMap::<_, Vec<_>>::new();
    for (p, c) in &links {
        adjacent.entry(p.as_str()).or_default().push(c.as_str());
        adjacent.entry(c.as_str()).or_default().push(p.as_str());
        parents.entry(c.clone()).or_insert_with(|| p.clone());
    }
    let mut seen: HashSet<_> = data.iter().map(|t| t.row.sid.as_str()).collect();
    let mut todo: Vec<_> = seen.iter().copied().collect();
    let mut missing = Vec::new();
    while let Some(id) = todo.pop() {
        if let Some(ids) = adjacent.get(id) {
            for &key in ids {
                if seen.insert(key) {
                    missing.push(key.to_owned());
                    todo.push(key);
                }
            }
        }
    }
    for batch in missing.chunks(400) {
        let placeholders = vec!["?"; batch.len()].join(",");
        let mut q = db.prepare(&format!("{sql}id in ({placeholders})"))?;
        for row in q.query_map(rusqlite::params_from_iter(batch), thread)? {
            data.push(row?);
        }
    }
    for t in &mut data {
        t.row.parent = parents
            .get(&t.row.sid)
            .map(|id| ("Codex".into(), id.clone()));
    }
    Ok((data, links))
}

fn recorded_parent(path: &Path, sid: &str) -> Option<Id> {
    use std::io::Read;
    thread_local! {static HEADERS:Cache<(String,String)>=RefCell::default();}
    let (id, parent) = cached(&HEADERS, path, || {
        let mut line = String::new();
        BufReader::new(fs::File::open(path).ok()?.take(524288))
            .read_line(&mut line)
            .ok()?;
        let event: Value = serde_json::from_str(&line).ok()?;
        let meta = &event["payload"];
        (event["type"] == "session_meta").then_some(())?;
        Some((
            meta["id"].as_str()?.into(),
            meta["parent_thread_id"].as_str()?.into(),
        ))
    })?;
    (id == sid && !parent.is_empty() && parent != sid).then(|| ("Codex".into(), parent))
}

pub(super) fn sessions(root: &Path, now: f64, cut: f64) -> Result<Vec<Row>> {
    thread_local! {static SUMMARIES:Cache<Summary>=RefCell::default();}
    let path = root.join("state_5.sqlite");
    anyhow::ensure!(path.is_file(), "{}", path.display());
    let (threads, links) = threads(&readonly(&path)?, cut)?;
    let children: HashSet<_> = links.iter().map(|(_, c)| c).collect();
    let mut rows = Vec::new();
    for t in threads {
        let mut row = t.row;
        let path = Path::new(&row.transcript);
        if row.parent.is_none() && t.origin.contains("subagent") {
            row.parent = recorded_parent(path, &row.sid);
        }
        if let Some(stamp) = stamp(path)
            && let Some(summary) = cached(&SUMMARIES, path, || summary(path))
        {
            row.stamp = stamp;
            row.status = summary.status;
            row.detail = summary.detail;
            if matches!(t.origin.as_str(), "vscode" | "cli") && stamp >= cut {
                row.prompted = summary.prompted;
            }
            if row.status == "Working" && now - stamp > 180. && !children.contains(&row.sid) {
                row.status = "Quiet".into();
            }
            if row.status == "Done" && t.unread {
                row.status = "Review".into();
            }
            with_work(&mut row, summary.pending, "background task");
        } else {
            row.status = "Unknown".into();
            row.detail = "Transcript unavailable".into();
        }
        rows.push(row);
    }
    rollup(&mut rows, &links);
    rows.retain(|r| r.stamp >= cut || !r.work.is_empty());
    Ok(rows)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn completed_spawn_is_archivable_without_counting_work() -> Result<()> {
        let db = Connection::open_in_memory()?;
        db.execute_batch("create table threads(id,cwd,title,updated_at,rollout_path,source,archived);
            create table thread_spawn_edges(parent_thread_id,child_thread_id,status);
            insert into threads values ('p','','',10,'','cli',0),('c','','',10,'','cli',0),('g','','',1,'','cli',0);
            insert into thread_spawn_edges values ('p','c','completed'),('c','g','open');")?;
        let (data, links) = threads(&db, 5.)?;
        let mut rows: Vec<_> = data.into_iter().map(|t| t.row).collect();
        for r in &mut rows {
            r.status = if r.sid == "g" { "Working" } else { "Done" }.into();
        }
        rollup(&mut rows, &links);
        let get = |id| rows.iter().find(|r| r.sid == id).unwrap();
        assert_eq!(get("c").parent, Some(("Codex".into(), "p".into())));
        assert_eq!(get("c").status, "Working");
        assert_eq!(get("p").status, "Done");
        Ok(())
    }
}
