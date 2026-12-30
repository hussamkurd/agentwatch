use crate::model::*;
use anyhow::Result;
use rusqlite::{Connection, OpenFlags};
use serde_json::Value;
use std::{
    collections::{HashMap, HashSet},
    env,
    fs::{DirBuilder, File},
    io::{BufRead, BufReader},
    path::PathBuf,
    time::Duration,
};

#[derive(Default)]
pub struct State {
    pub hidden: HashSet<Id>,
    pub times: HashMap<Id, f64>,
    pub aliases: HashMap<Id, String>,
    pub pins: HashSet<Id>,
    pub alerts: bool,
    pub history_loaded: bool,
    path: PathBuf,
}

impl State {
    pub fn load(errors: &mut Vec<String>) -> Self {
        let mut state = Self {
            path: state_dir().join("hidden.sqlite"),
            ..Default::default()
        };
        for (app, var, dir, key, time_key, divisor) in [
            (
                "Claude",
                "CLAUDE_CONFIG_DIR",
                ".claude",
                "sessionId",
                "timestamp",
                1000.,
            ),
            ("Codex", "CODEX_HOME", ".codex", "session_id", "ts", 1.),
        ] {
            let dir = env::var_os(var)
                .map(PathBuf::from)
                .unwrap_or_else(|| home().join(dir));
            let Ok(file) = File::open(dir.join("history.jsonl")) else {
                continue;
            };
            for line in BufReader::new(file).lines().map_while(Result::ok) {
                let Ok(event) = serde_json::from_str::<Value>(&line) else {
                    continue;
                };
                let time = &event[time_key];
                if let (Some(id), Some(stamp)) = (
                    event[key].as_str(),
                    time.as_f64().or_else(|| time.as_str()?.parse().ok()),
                ) {
                    state.record((app.into(), id.into()), stamp / divisor);
                }
            }
        }
        if let Err(e) = state.read() {
            errors.push(match e.downcast_ref::<rusqlite::Error>() {
                Some(rusqlite::Error::SqlInputError { msg, .. }) => msg.clone(),
                _ => e.to_string(),
            });
        }
        state
    }

    fn record(&mut self, id: Id, stamp: f64) {
        if stamp.is_finite() && stamp > 0. {
            let old = self.times.entry(id).or_default();
            *old = old.max(stamp);
        }
    }

    fn read(&mut self) -> Result<()> {
        if self.path.try_exists()? {
            let db = Connection::open_with_flags(&self.path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
            db.busy_timeout(Duration::from_millis(500))?;
            if db.table_exists(None, "hidden")? {
                let mut stmt = db.prepare("select app,sid from hidden")?;
                self.hidden = stmt
                    .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
                    .collect::<rusqlite::Result<_>>()?;
            }
            if db.table_exists(None, "interactions")? {
                let mut stmt = db.prepare("select app,sid,stamp from interactions")?;
                let mut rows = stmt.query([])?;
                while let Some(row) = rows.next()? {
                    self.record((row.get(0)?, row.get(1)?), row.get(2)?);
                }
            }
            self.history_loaded = true;
            if db.table_exists(None, "preferences")? {
                let mut stmt = db.prepare("select app,sid,name,value from preferences")?;
                let mut rows = stmt.query([])?;
                while let Some(row) = rows.next()? {
                    let id: Id = (row.get(0)?, row.get(1)?);
                    let value: String = row.get(3)?;
                    match row.get::<_, String>(2)?.as_str() {
                        "alias" => {
                            self.aliases.insert(id, clean(&value));
                        }
                        "pin" if value == "1" => {
                            self.pins.insert(id);
                        }
                        "alerts" if id.0.is_empty() && id.1.is_empty() => {
                            self.alerts = value == "1"
                        }
                        _ => {}
                    }
                }
            }
        } else {
            self.history_loaded = true;
        }
        Ok(())
    }
    pub fn touch(&self, row: &Row) -> f64 {
        row.prompted.max(*self.times.get(&row.id()).unwrap_or(&0.))
    }
    fn writer(&self) -> Result<Connection> {
        let mut dir = DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            dir.mode(0o700);
        }
        dir.recursive(true).create(self.path.parent().unwrap())?;
        let db = Connection::open(&self.path)?;
        db.busy_timeout(Duration::from_millis(500))?;
        Ok(db)
    }
    pub fn remember(&mut self, row: &Row) -> Result<()> {
        let stamp = now();
        self.record(row.id(), stamp);
        let db = self.writer()?;
        db.execute("create table if not exists interactions(app text,sid text,stamp real,primary key(app,sid))",[])?;
        db.execute(
            "insert or replace into interactions values(?,?,?)",
            (&row.app, &row.sid, stamp),
        )?;
        Ok(())
    }
    pub fn change_hidden(&self, keys: &[Id], hide: bool) -> Result<()> {
        let mut db = self.writer()?;
        let tx = db.transaction()?;
        tx.execute(
            "create table if not exists hidden(app text,sid text,primary key(app,sid))",
            [],
        )?;
        let sql = if hide {
            "insert or ignore into hidden values(?,?)"
        } else {
            "delete from hidden where app=? and sid=?"
        };
        let mut stmt = tx.prepare(sql)?;
        for (app, sid) in keys {
            stmt.execute((app, sid))?;
        }
        drop(stmt);
        tx.commit()?;
        Ok(())
    }
    fn save(&self, id: &Id, name: &str, value: &str) -> Result<()> {
        let db = self.writer()?;
        db.execute("create table if not exists preferences(app text,sid text,name text,value text,primary key(app,sid,name))",[])?;
        if value.is_empty() {
            db.execute(
                "delete from preferences where app=? and sid=? and name=?",
                (&id.0, &id.1, name),
            )?;
        } else {
            db.execute(
                "insert or replace into preferences values(?,?,?,?)",
                (&id.0, &id.1, name, value),
            )?;
        }
        Ok(())
    }
    pub fn set_alias(&self, id: &Id, text: &str) -> Result<()> {
        self.save(id, "alias", &clean(text))
    }
    pub fn set_pin(&self, id: &Id, pinned: bool) -> Result<()> {
        self.save(id, "pin", if pinned { "1" } else { "" })
    }
    pub fn set_alerts(&self, enabled: bool) -> Result<()> {
        self.save(&Id::default(), "alerts", if enabled { "1" } else { "" })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn state_is_read_only_until_saved_and_batch_writes_are_atomic() -> Result<()> {
        let dir = env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        let mut s = State {
            path: dir.join("hidden.sqlite"),
            ..Default::default()
        };
        s.read()?;
        assert!(!dir.exists());
        let row = Row {
            app: "Claude".into(),
            sid: "same".into(),
            ..Default::default()
        };
        let id = row.id();
        let peer = ("Codex".into(), "same".into());
        s.set_alias(&id, "a\t b")?;
        s.set_pin(&peer, true)?;
        s.set_alerts(true)?;
        s.remember(&row)?;
        s.change_hidden(std::slice::from_ref(&id), true)?;
        {
            let db = s.writer()?;
            db.execute_batch("begin immediate")?;
            assert!(s.set_alerts(false).is_err());
            db.execute_batch("rollback; create trigger refuse before delete on hidden when old.app='Claude' begin select raise(abort,'blocked'); end")?;
            s.change_hidden(std::slice::from_ref(&peer), true)?;
            assert!(s.change_hidden(&[peer.clone(), id.clone()], false).is_err());
        }
        let mut loaded = State {
            path: s.path,
            ..Default::default()
        };
        loaded.read()?;
        assert!(loaded.alerts);
        assert_eq!(loaded.aliases[&id], "a b");
        assert!(loaded.touch(&row) > 0.);
        assert_eq!(loaded.pins, HashSet::from([peer.clone()]));
        assert_eq!(loaded.hidden, HashSet::from([id, peer]));
        std::fs::remove_dir_all(dir)?;
        Ok(())
    }
}
