use super::{records, text};
use crate::{model::Row, providers::message_tokens};
use chrono::{DateTime, Local, NaiveDate, NaiveDateTime};
use serde_json::Value;
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    env, fs,
};
fn daily(row: &Row, day: NaiveDate) -> Option<u128> {
    if !fs::metadata(&row.transcript).ok()?.is_file() {
        return None;
    }
    let mut counts = HashMap::<String, u64>::new();
    let mut previous = 0;
    let mut high = None;
    records(row, 8 * 1024 * 1024, |e| {
        let stamp = text(&e["timestamp"]);
        let today = DateTime::parse_from_rfc3339(stamp)
            .map(|date| date.with_timezone(&Local).date_naive())
            .or_else(|_| stamp.parse::<NaiveDateTime>().map(|dt| dt.date()))
            .is_ok_and(|date| date == day);
        if row.app == "Codex" {
            let p = &e["payload"];
            if p["type"] != "token_count" {
                return;
            }
            let info = &p["info"];
            let Some(total) = info["total_token_usage"]["total_tokens"].as_u64() else {
                return;
            };
            if !today {
                previous = previous.max(total);
                return;
            }
            if let Some(last) = high {
                if total > last {
                    counts.insert(total.to_string(), total - last);
                }
            } else if total > previous
                && let Some(last) = info["last_token_usage"]["total_tokens"].as_u64()
                && last <= total
            {
                counts.insert(total.to_string(), last);
            }
            high = Some(previous.max(total).max(high.unwrap_or_default()));
        } else if today {
            let usage = match (row.app.as_str(), text(&e["type"])) {
                ("Claude", "assistant") => message_tokens(e),
                ("Gemini", "gemini") => e["id"].as_str().zip(e["tokens"]["total"].as_u64()),
                _ => None,
            };
            if let Some((id, total)) = usage
                && !id.is_empty()
            {
                let entry = counts.entry(id.into()).or_default();
                *entry = (*entry).max(total)
            }
        }
    })
    .ok()?;
    (!counts.is_empty()).then(|| counts.values().map(|&n| n as u128).sum())
}
fn grouped(mut digits: String) -> String {
    let end = digits.find('.').unwrap_or(digits.len());
    for i in (1..end).rev().skip(2).step_by(3) {
        digits.insert(i, ',')
    }
    digits
}
fn line(app: &str, n: u128, price: Option<f64>) -> String {
    let cost = price
        .map(|v| format!("~USD {}", grouped(format!("{v:.4}"))))
        .unwrap_or_else(|| "cost unknown".into());
    format!("{app} · {} tokens · {cost}", grouped(n.to_string()))
}
pub fn usage_lines(rows: &[Row]) -> Vec<String> {
    let rates = env::var("AGENTWATCH_USD_PER_MILLION")
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or(Value::Null);
    report(rows, &rates)
}
pub(super) fn report(rows: &[Row], rates: &Value) -> Vec<String> {
    let day = Local::now().date_naive();
    let mut seen = HashSet::new();
    let mut totals = BTreeMap::<&str, u128>::new();
    for r in rows {
        if !r.mini
            && seen.insert(r.id())
            && let Some(tokens) = daily(r, day)
        {
            *totals.entry(&r.app).or_default() += tokens
        }
    }
    let mut lines = vec![
        format!("Today · {day} · local time"),
        "Partial coverage · recorded usage only".into(),
    ];
    if totals.is_empty() {
        lines.push("Daily usage unavailable".into());
        return lines;
    }
    let mut price = Some(0.);
    for (&app, &n) in &totals {
        let cost = rates[app]
            .as_f64()
            .filter(|x| (0.0..1e12).contains(x))
            .map(|x| x * n as f64 / 1e6);
        price = price.zip(cost).map(|(a, b)| a + b);
        lines.push(line(app, n, cost))
    }
    lines.push(line("Total", totals.values().sum(), price));
    lines
}
