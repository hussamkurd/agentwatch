use crate::{model::*, state::State};
use std::io::{self, Write};
use unicode_width::UnicodeWidthStr;
fn fit(text: &str, width: usize) -> String {
    let s = clean(text);
    let mut line = clip(&s, width);
    if line != s && width > 0 {
        line = clip(&s, width - 1) + "…";
    }
    line.push_str(&" ".repeat(width.saturating_sub(line.width())));
    line
}
pub fn token_label(n: Option<u64>, exact: bool) -> String {
    let Some(n) = n else { return "—".into() };
    if exact {
        let mut text = n.to_string();
        for index in (1..text.len()).rev().skip(2).step_by(3) {
            text.insert(index, ',');
        }
        return format!("{text} tokens");
    }
    for (unit, scale) in [('B', 1_000_000_000), ('M', 1_000_000), ('K', 1000)] {
        if n >= scale {
            return format!("{:.1}{unit}", n as f64 / scale as f64);
        }
    }
    n.to_string()
}
pub fn age(seconds: f64) -> String {
    for (unit, scale) in [('d', 86400.), ('h', 3600.), ('m', 60.), ('s', 1.)] {
        if seconds >= scale {
            return format!("{}{unit}", (seconds / scale) as u64);
        }
    }
    "0s".into()
}

pub fn line(row: &Row, width: usize) -> String {
    let key_width = if width >= 60 {
        11
    } else {
        row.key.len().min(9)
    };
    let mut key = if key_width == 0 {
        String::new()
    } else {
        fit(if row.key.is_empty() { "—" } else { &row.key }, key_width) + " "
    };
    let mut project_width = (width / 4).clamp(6, 32);
    if let Some(branch) = row.branches.first().filter(|_| width >= 90) {
        key += &fit(&format!("@{branch}"), (width / 5).min(30));
        key.push(' ');
        project_width = project_width.min(16);
    }
    let project = fit(project_name(row), project_width);
    let age = age(now() - row.stamp);
    let app = clean(&row.app);
    let mut suffix = if width >= 60 {
        format!(" {app:<6} {age:>4}")
    } else {
        format!(" {:<2} {age:>4}", clip(&app, 2))
    };
    if width >= 50 {
        suffix = format!(" {:>6} tok{suffix}", token_label(row.tokens, false));
    }
    let free = width.saturating_sub(key.chars().count() + project_width + 2);
    if free < suffix.chars().count() + 4 {
        suffix = format!(" {age}");
    }
    let title_width = free.saturating_sub(suffix.chars().count());
    if title_width == 0 {
        return clip(&(key + &project), width);
    }
    let title = if row.work.is_empty() {
        short_title(row)
    } else {
        format!("[{}] {}", row.work, short_title(row))
    };
    format!("{key}{project}  {}{suffix}", fit(&title, title_width))
}
pub fn snapshot(hours: u64, mut rows: Vec<Row>, mut errors: Vec<String>) -> io::Result<()> {
    let state = State::load(&mut errors);
    for error in errors {
        eprintln!("{error}")
    }
    rows.retain(|r| !state.hidden.contains(&r.id()));
    if state.history_loaded {
        rows.sort_by(|a, b| {
            state
                .touch(b)
                .total_cmp(&state.touch(a))
                .then_with(|| b.stamp.total_cmp(&a.stamp))
        });
    }
    let stamp = now();
    let mut output = io::stdout().lock();
    if rows.is_empty() {
        return writeln!(output, "No recent sessions");
    }
    for heading in GROUPS {
        let items: Vec<_> = rows
            .iter()
            .filter(|r| group(&r.status) == heading)
            .collect();
        if items.is_empty() {
            continue;
        }
        writeln!(output, "{heading}  {}\n{}", items.len(), "─".repeat(80))?;
        for row in items {
            let marker = if state.touch(row) >= stamp - hours as f64 * 3600. {
                "★"
            } else {
                "●"
            };
            writeln!(output, "{marker} {}", line(row, 98))?;
        }
        writeln!(output)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ticket_and_display() {
        assert_eq!(ticket("AW-2 and AW-3", "", "", "").1, "multiple tickets");
        assert_eq!(
            ticket("UTF-8 fix", "", "/project", "feature/AW-8").0,
            "AW-8"
        );
        assert_eq!(token_label(Some(1234567), true), "1,234,567 tokens");
        assert_eq!(fit("短いです", 5), "短い…");
        let row = Row {
            key: "AW-8".into(),
            title: "[AW-8] - Work".into(),
            cwd: "/project".into(),
            ..Default::default()
        };
        assert_eq!(task(&row), "AW-8 - project - Work");
        assert_eq!(line(&row, 98).width(), 98);
    }
}
