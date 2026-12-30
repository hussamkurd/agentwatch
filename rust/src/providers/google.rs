use super::*;

fn message_id(v: &Value) -> String {
    v["id"].to_string()
}
fn add_message(messages: &mut Vec<Value>, index: &mut HashMap<String, usize>, msg: Value) {
    if msg.get("id").is_none() {
        return;
    }
    let i = *index.entry(message_id(&msg)).or_insert(messages.len());
    if i == messages.len() {
        messages.push(msg)
    } else {
        messages[i] = msg;
    }
}

fn chat(path: &Path) -> Option<Row> {
    let mut meta = serde_json::Map::new();
    let mut messages = Vec::new();
    let mut index = HashMap::new();
    for line in lines(path).ok()? {
        let Ok(v) = serde_json::from_str::<Value>(&line) else {
            continue;
        };
        if v.get("id").is_some() && v.get("type").is_some() {
            add_message(&mut messages, &mut index, v);
        } else if let Some(update) = v.get("$set").unwrap_or(&v).as_object() {
            if let Some(items) = update.get("messages").and_then(Value::as_array) {
                messages.clear();
                index.clear();
                for m in items {
                    add_message(&mut messages, &mut index, m.clone());
                }
            }
            meta.extend(update.clone());
        }
    }
    if !meta.contains_key("sessionId") {
        meta = json(path)?.as_object()?.clone();
        messages.clear();
        index.clear();
        for m in meta.get("messages")?.as_array()? {
            add_message(&mut messages, &mut index, m.clone());
        }
    }
    let data = Value::Object(meta);
    let sid = nonempty(text(&data["sessionId"]))?;
    let mut users = messages.iter().filter(|m| m["type"] == "user");
    let content = &users.clone().next()?["content"];
    let prompt = match content.as_array() {
        Some(p) => p
            .iter()
            .filter_map(|x| x["text"].as_str())
            .collect::<Vec<_>>()
            .join(" "),
        None => text(content).to_owned(),
    };
    let title = clean(nonempty(text(&data["summary"])).unwrap_or(&prompt))
        .chars()
        .take(100)
        .collect::<String>();
    let prompted = users
        .next_back()
        .and_then(|u| timestamp(&u["timestamp"]))
        .unwrap_or_default();
    let tokens = messages
        .iter()
        .filter_map(|m| m["tokens"]["total"].as_u64())
        .reduce(u64::saturating_add);
    let mut status = messages
        .iter()
        .rev()
        .find_map(|m| match text(&m["type"]) {
            "user" => Some("Working"),
            "gemini" => Some("Review"),
            "error" => Some("Stopped"),
            _ => None,
        })
        .unwrap_or("Idle");
    let mut calls = HashMap::new();
    for m in &messages {
        for call in m["toolCalls"].as_array().into_iter().flatten() {
            let id = call["id"]
                .as_str()
                .map(str::to_owned)
                .unwrap_or_else(|| format!("{}:{}", m["id"], call["name"]));
            calls.insert(id, text(&call["status"]).to_ascii_lowercase());
        }
    }
    let count = calls
        .values()
        .filter(|s| {
            matches!(
                s.as_str(),
                "executing" | "scheduled" | "validating" | "running" | "pending" | "in_progress"
            )
        })
        .count();
    if count > 0 {
        status = "Working"
    } else if calls.values().any(|s| s == "awaiting_approval") {
        status = "Require input"
    }
    let (key, source) = ticket(&title, &prompt, "", "");
    let mut row = Row {
        app: "Gemini".into(),
        status: status.into(),
        sid: sid.into(),
        title: super::title(&title, sid),
        detail: "Gemini transcript".into(),
        key,
        source,
        tokens,
        prompted,
        transcript: path.to_string_lossy().into(),
        ..Row::default()
    };
    with_work(&mut row, count, "background task");
    Some(row)
}

pub(super) fn gemini(root: &Path, now: f64, cut: f64) -> Vec<Row> {
    thread_local! {static CHATS:Cache<Row>=RefCell::default();}
    let data = json(&root.join("projects.json")).unwrap_or_default();
    let projects: HashMap<_, _> = data["projects"]
        .as_object()
        .into_iter()
        .flatten()
        .filter_map(|(dir, k)| Some((k.as_str()?, dir.as_str())))
        .collect();
    let mut seen = HashSet::new();
    files(&root.join("tmp"), "*/chats/session-*.json*")
        .into_iter()
        .filter_map(|path| {
            let stamp = stamp(&path)?;
            if stamp < cut || !matches!(path.extension()?.to_str()?, "json" | "jsonl") {
                return None;
            }
            let mut row = cached(&CHATS, &path, || chat(&path))?;
            let dir = path.parent()?.parent()?;
            row.cwd = match projects.get(dir.file_name()?.to_str()?) {
                Some(p) => (*p).to_owned(),
                None => fs::read_to_string(dir.join(".project_root"))
                    .ok()?
                    .trim()
                    .to_owned(),
            };
            if !seen.insert(row.sid.clone()) {
                return None;
            }
            if row.source.is_empty() {
                (row.key, row.source) = ticket("", "", &row.cwd, "");
            }
            row.stamp = stamp;
            if row.status == "Working" && row.work.is_empty() && now - stamp > 180. {
                row.status = "Quiet".into();
            }
            Some(row)
        })
        .collect()
}

fn workspace(raw: &str) -> Option<String> {
    let uris = serde_json::from_str::<Vec<Value>>(raw).ok()?;
    uris.iter().find_map(|v| {
        let uri = v.as_str()?.strip_prefix("file:")?;
        let path = match uri.strip_prefix("//") {
            None => uri,
            Some(host) => host.strip_prefix("localhost").unwrap_or(host),
        }
        .split(['?', '#'])
        .next()?;
        if !path.starts_with('/') {
            return None;
        }
        let mut bytes = path.as_bytes();
        let mut out = Vec::new();
        while !bytes.is_empty() {
            if bytes[0] == b'%'
                && bytes.len() >= 3
                && let Ok(hex) = std::str::from_utf8(&bytes[1..3])
                && let Ok(n) = u8::from_str_radix(hex, 16)
            {
                out.push(n);
                bytes = &bytes[3..];
            } else {
                out.push(bytes[0]);
                bytes = &bytes[1..];
            }
        }
        (!out.contains(&0)).then(|| String::from_utf8_lossy(&out).into_owned())
    })
}

fn records(path: &Path, cut: f64) -> Result<Vec<Row>> {
    let db = readonly(path)?;
    let mut query=db.prepare("SELECT conversation_id,title,last_modified_time,workspace_uris,status,killed FROM conversation_summaries WHERE julianday(last_modified_time)>=julianday(?, 'unixepoch')")?;
    let mut rows = query.query([cut])?;
    let mut result = Vec::new();
    while let Some(row) = rows.next()? {
        let col = |i| row.get_ref(i).ok()?.as_str().ok();
        let Some(id) = col(0).and_then(|s| uuid::Uuid::parse_str(s).ok()) else {
            continue;
        };
        let Some(cwd) = col(3).and_then(workspace) else {
            continue;
        };
        let Some(stamp) = col(2).and_then(|s| timestamp(&Value::from(s))) else {
            continue;
        };
        if stamp < cut {
            continue;
        }
        let sid = id.to_string();
        let title = title(
            &clean(col(1).unwrap_or_default())
                .chars()
                .take(100)
                .collect::<String>(),
            &sid,
        );
        let status = if row.get::<_, bool>(5).unwrap_or(false) {
            "Stopped"
        } else {
            match col(4).unwrap_or_default() {
                "CASCADE_RUN_STATUS_IDLE" => "Idle",
                "CASCADE_RUN_STATUS_RUNNING" => "Working",
                "CASCADE_RUN_STATUS_WAITING_FOR_USER" => "Require input",
                _ => "Unknown",
            }
        };
        let (key, source) = ticket(&title, "", &cwd, "");
        result.push(Row {
            app: "Antigravity".into(),
            status: status.into(),
            stamp,
            cwd,
            title,
            sid,
            detail: "Antigravity CLI".into(),
            key,
            source,
            ..Row::default()
        });
    }
    Ok(result)
}

pub(super) fn antigravity(root: &Path, cut: f64) -> Result<Vec<Row>> {
    let path = root.join("antigravity-cli/conversation_summaries.db");
    if !path.is_file() {
        return Ok(Vec::new());
    }
    let error = match records(&path, cut) {
        Ok(rows) => return Ok(rows),
        Err(e) => e,
    };
    if !error.to_string().contains("unable to open database file") {
        return Err(error);
    }
    let wal = path.with_file_name("conversation_summaries.db-wal");
    let current = || -> Result<_> {
        Ok((
            version(&path)?,
            if wal.is_file() {
                Some(version(&wal)?)
            } else {
                None
            },
        ))
    };
    let before = current()?;
    let tmp = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
    let mut builder = fs::DirBuilder::new();
    #[cfg(unix)]
    std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
    builder.create(&tmp)?;
    let result = (|| {
        let copy = tmp.join("sessions.db");
        fs::copy(&path, &copy)?;
        if before.1.is_some() {
            fs::copy(&wal, tmp.join("sessions.db-wal"))?;
        }
        anyhow::ensure!(
            current()? == before,
            "Antigravity history changed during refresh"
        );
        records(&copy, cut)
    })();
    let _ = fs::remove_dir_all(tmp);
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn workspace_is_local_and_decoded() {
        assert_eq!(
            workspace(r#"["file://remote/no","file:///a%00b","file://localhost/a%20b"]"#)
                .as_deref(),
            Some("/a b")
        );
    }
}
