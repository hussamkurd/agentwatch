use super::*;

pub(crate) fn valid_opencode_id(s: &str) -> bool {
    s.strip_prefix("ses_").is_some_and(|id| {
        (1..=128).contains(&id.len())
            && id
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_'))
    })
}

pub(super) fn sessions(cut: f64) -> Result<Vec<Row>> {
    let path = folder("XDG_DATA_HOME", ".local/share").join("opencode/opencode.db");
    if !path.is_file() {
        return Ok(vec![]);
    }
    let db = readonly(&path)?;
    let query = include_str!("../../../src/agentwatch/opencode.sql");
    let tokens = db
        .prepare("SELECT tokens_input, tokens_output FROM session")
        .is_ok();
    let sql = if tokens {
        query.replace("/*tokens*/ NULL", "s.tokens_input + s.tokens_output")
    } else {
        query.to_owned()
    };
    let mut stmt = db.prepare(&sql)?;
    let rows = stmt.query_map([cut * 1000.], |r| {
        let sid: String = r.get(0)?;
        let cwd: String = r.get(1)?;
        let title = clean(
            &r.get::<_, Option<String>>(2)?
                .unwrap_or_else(|| sid.clone()),
        );
        let (key, source) = ticket(&title, "", &cwd, "");
        Ok(Row {
            app: "OpenCode".into(),
            sid,
            cwd,
            title,
            key,
            source,
            stamp: r.get::<_, f64>(3)? / 1000.,
            parent: r
                .get::<_, Option<String>>(4)?
                .filter(|id| !id.is_empty())
                .map(|id| ("OpenCode".into(), id)),
            status: r.get(5)?,
            preview: clean(&r.get::<_, Option<String>>(6)?.unwrap_or_default()),
            tokens: r.get::<_, Option<u64>>(7)?.filter(|n| *n > 0),
            detail: "Local OpenCode".into(),
            ..Default::default()
        })
    })?;
    Ok(rows.collect::<rusqlite::Result<_>>()?)
}
