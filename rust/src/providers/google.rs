use super::*;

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
    let parent=if db.query_row("select exists(select 1 from pragma_table_info('conversation_summaries') where name='parent_conversation_id')",[],|r|r.get::<_,bool>(0))? {"parent_conversation_id"} else {"NULL"};
    let mut query=db.prepare(&format!("SELECT conversation_id,title,last_modified_time,workspace_uris,status,killed,{parent} FROM conversation_summaries WHERE julianday(last_modified_time)>=julianday(?, 'unixepoch')"))?;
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
            parent: col(6)
                .and_then(nonempty)
                .map(|s| ("Antigravity".into(), s.into())),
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
