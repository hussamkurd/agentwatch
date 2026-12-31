use crate::{model::*, state::State};
use std::collections::{HashMap, HashSet};

pub const ATTENTION: &str = "Need Attention";
pub const MODES: [&str; 4] = ["Status", "Project", "Ticket", "Agent"];
pub const FILTERS: [&str; 15] = [
    "All",
    "Codex",
    "Claude",
    "OpenCode",
    "Antigravity",
    "Mini",
    ATTENTION,
    "ACTIVE",
    "NEEDS DECISION",
    "READY FOR REVIEW",
    "DONE",
    "IDLE",
    "STOPPED",
    "QUIET",
    "UNKNOWN",
];
#[derive(Default)]
pub struct Filter {
    pub tab: usize,
    pub mode: usize,
    pub hidden: bool,
    pub query: String,
    pub reviewed: HashMap<Id, f64>,
}
pub struct View {
    pub rows: Vec<Row>,
    pub sections: Vec<(String, std::ops::Range<usize>)>,
    pub children: HashSet<Id>,
    pub counts: HashMap<Id, usize>,
    pub unlinked: usize,
}
pub fn reason(r: &Row, attention: &str) -> String {
    if !attention.is_empty() {
        return attention.into();
    }
    if r.status == "Require input" || r.work.contains("input needed") {
        return if r.mini {
            "Retry remote job"
        } else {
            "Input needed"
        }
        .into();
    }
    if r.mini && r.status == "Stopped" {
        return "Remote job stopped".into();
    }
    if matches!(r.detail.as_str(), "error" | "turn_failed") {
        return "Turn failed".into();
    }
    String::new()
}
pub fn rollup(rows: &mut [Row]) {
    let mut active = HashMap::new();
    {
        let links: HashMap<_, _> = rows
            .iter()
            .filter(|r| r.mini)
            .filter_map(|r| Some((r.id(), r.parent.as_ref()?)))
            .collect();
        for r in rows.iter().filter(|r| r.mini && r.status == "Working") {
            let mut id = r.id();
            let mut seen = HashSet::from([id.clone()]);
            while let Some(&parent) = links.get(&id) {
                if !seen.insert(parent.clone()) {
                    break;
                }
                *active.entry(parent.clone()).or_default() += 1;
                id = parent.clone();
            }
        }
    }
    for r in rows {
        if let Some(n) = active.get(&r.id()) {
            with_work(r, *n, "active delegation")
        }
    }
}
pub fn archive(rows: &[Row], hidden: &HashSet<Id>, root: Id) -> Vec<Id> {
    let mut children = HashMap::new();
    for r in rows {
        if let Some(p) = &r.parent {
            children.entry(p).or_insert_with(Vec::new).push(r.id())
        }
    }
    let mut pending = vec![root];
    let mut seen = HashSet::new();
    let mut keys = vec![];
    while let Some(k) = pending.pop() {
        if seen.insert(k.clone()) {
            if let Some(next) = children.remove(&k) {
                pending.extend(next)
            }
            if !hidden.contains(&k) {
                keys.push(k)
            }
        }
    }
    keys
}
fn label(r: &Row, mode: usize) -> String {
    match mode {
        1 => {
            if r.cwd.is_empty() {
                "No project"
            } else {
                &r.cwd
            }
        }
        2 => {
            if r.key.is_empty() {
                "No ticket"
            } else {
                &r.key
            }
        }
        3 => &r.app,
        _ => "",
    }
    .into()
}
impl Filter {
    pub fn project(&self, rows: &[Row], state: &State, reasons: &HashMap<Id, String>) -> View {
        let tab = FILTERS[self.tab];
        let query = self.query.trim().to_lowercase();
        let mut matches = vec![];
        for row in rows {
            let k = row.id();
            if self.hidden != state.hidden.contains(&k) {
                continue;
            }
            if !query.is_empty()
                && ![&row.title, &row.cwd, &row.key]
                    .into_iter()
                    .chain(state.aliases.get(&k))
                    .any(|s| s.to_lowercase().contains(&query))
            {
                continue;
            }
            let mut r = row.clone();
            if r.status == "Review" && self.reviewed.get(&k) == Some(&r.stamp) {
                r.status = "Done".into()
            }
            let ok = match tab {
                ATTENTION => reasons.contains_key(&k) || r.status == "Review",
                "NEEDS DECISION" => reasons.contains_key(&k),
                "Mini" => r.mini,
                "All" => true,
                _ => tab == r.app || tab == group(&r.status),
            };
            if ok {
                matches.push(r)
            }
        }
        let labels: HashMap<_, _> = matches
            .iter()
            .map(|r| (r.id(), label(r, self.mode)))
            .collect();
        let mut counts = HashMap::new();
        let mut unlinked = 0;
        let mut folded = HashSet::new();
        if (query.is_empty() || tab == ATTENTION) && tab != "Mini" {
            // A session may spawn more children after it was hidden. Resolve
            // ancestry across the visibility boundary without changing saved state.
            let links: HashMap<_, _> = rows
                .iter()
                .filter(|r| !r.mini)
                .map(|r| (r.id(), r.parent.as_ref()))
                .collect();
            let orphaned: HashSet<_> = rows
                .iter()
                .filter(|r| r.helper && r.parent.is_none())
                .map(Row::id)
                .collect();
            for id in links.keys() {
                let mut root = id;
                let mut seen = HashSet::new();
                while let Some(Some(parent)) = links.get(root) {
                    if reasons.contains_key(root) {
                        break;
                    }
                    if !links.contains_key(*parent) {
                        if state.hidden.contains(*parent) {
                            root = parent;
                        }
                        break;
                    }
                    if !seen.insert(root) {
                        root = id;
                        break;
                    }
                    root = parent;
                }
                if orphaned.contains(root) && !reasons.contains_key(root) && !self.hidden {
                    if labels.contains_key(id) {
                        unlinked += 1;
                    }
                    folded.insert(id.clone());
                } else if root != id && (state.hidden.contains(root) || !state.hidden.contains(id))
                {
                    *counts.entry(root.clone()).or_insert(0) += 1;
                    folded.insert(id.clone());
                }
            }
            matches.retain(|r| !folded.contains(&r.id()));
        }
        let mut parents = HashMap::new();
        if tab != ATTENTION {
            for r in matches.iter().filter(|r| r.mini) {
                if let Some(parent) = &r.parent {
                    let id = r.id();
                    if folded.contains(parent) || labels.get(parent) != labels.get(&id) {
                        continue;
                    }
                    let mut root = parent;
                    while let Some(p) = parents.get(root) {
                        root = p
                    }
                    if root != &id {
                        parents.insert(id, parent.clone());
                    }
                }
            }
        }
        let mut urgent: HashSet<_> = reasons.keys().cloned().collect();
        for mut k in reasons.keys() {
            while let Some(p) = parents.get(k) {
                urgent.insert(p.clone());
                k = p;
            }
        }
        matches.sort_by_cached_key(|r| {
            let id = r.id();
            let rank = if urgent.contains(&id) {
                0
            } else {
                1 + GROUPS.iter().position(|&s| s == group(&r.status)).unwrap()
            };
            (
                rank,
                !state.pins.contains(&id),
                std::cmp::Reverse(state.touch(r).max(0.).to_bits()),
                std::cmp::Reverse(r.stamp.max(0.).to_bits()),
            )
        });
        let mut groups: Vec<(String, Vec<Row>)> = vec![];
        let mut indices = HashMap::<String, usize>::new();
        let mut children = HashMap::new();
        for r in matches {
            let id = r.id();
            if let Some(p) = parents.get(&id) {
                children.entry(p).or_insert_with(Vec::new).push(r);
                continue;
            }
            let name = if self.mode != 0 {
                labels[&id].clone()
            } else if urgent.contains(&id) {
                "NEEDS DECISION".into()
            } else {
                group(&r.status).into()
            };
            let i = *indices.entry(name.clone()).or_insert_with(|| {
                groups.push((name, vec![]));
                groups.len() - 1
            });
            groups[i].1.push(r);
        }
        let mut view = View {
            counts,
            unlinked,
            rows: vec![],
            sections: vec![],
            children: parents.keys().cloned().collect(),
        };
        let basename = |s: &str| {
            std::path::Path::new(s)
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned()
        };
        let mut names = HashMap::new();
        if self.mode == 1 {
            for (s, _) in &groups {
                *names.entry(basename(s)).or_insert(0) += 1;
            }
        }
        for (mut name, mut todo) in groups {
            let start = view.rows.len();
            todo.reverse();
            while let Some(r) = todo.pop() {
                if let Some(c) = children.remove(&r.id()) {
                    todo.extend(c.into_iter().rev())
                }
                view.rows.push(r)
            }
            if self.mode == 1 && names[&basename(&name)] == 1 && !basename(&name).is_empty() {
                name = basename(&name)
            }
            view.sections.push((name, start..view.rows.len()));
        }
        view
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn row(app: &str, sid: &str, status: &str) -> Row {
        Row {
            app: app.into(),
            sid: sid.into(),
            status: status.into(),
            ..Row::default()
        }
    }

    #[test]
    fn consultation_counts_and_input_survive_cross_provider_filters() {
        let root = row("Codex", "main", "Review");
        let mut helper = row("Claude", "helper", "Review");
        helper.helper = true;
        helper.title = "Review".into();
        let state = State::default();
        let mut filter = Filter::default();
        let none = HashMap::new();
        let orphan = filter.project(std::slice::from_ref(&helper), &state, &none);
        assert!(orphan.rows.is_empty());
        assert_eq!(orphan.unlinked, 1);
        helper.parent = Some(root.id());
        let rows = [root.clone(), helper.clone()];
        assert_eq!(filter.project(&rows, &state, &none).counts[&root.id()], 1);
        filter.tab = 6;
        assert_eq!(filter.project(&rows, &state, &none).rows.len(), 1);
        filter.query = "Review".into();
        assert!(filter.project(&rows, &state, &none).rows.is_empty());
        let input = HashMap::from([(helper.id(), "Input needed".into())]);
        assert_eq!(
            filter.project(&rows, &state, &input).rows[0].id(),
            helper.id()
        );
        filter.tab = 2;
        filter.query.clear();
        assert!(filter.project(&rows, &state, &none).rows.is_empty());
        filter.query = "Review".into();
        assert_eq!(filter.project(&[root, helper], &state, &none).rows.len(), 1);
    }

    #[test]
    fn subagents_leave_decisions_orphans_and_cycles_visible() {
        let mut parent = row("Codex", "parent", "Review");
        let mut child = row("Codex", "child", "Review");
        child.parent = Some(parent.id());
        let mut state = State::default();
        let filter = Filter::default();
        let rows = [parent.clone(), child.clone()];
        let none = HashMap::new();
        assert_eq!(filter.project(&rows, &state, &none).counts[&parent.id()], 1);
        let reasons = HashMap::from([(child.id(), "Input needed".into())]);
        assert_eq!(
            filter.project(&rows, &state, &reasons).rows[0].id(),
            child.id()
        );
        parent.parent = Some(child.id());
        assert_eq!(
            filter
                .project(&[parent.clone(), child.clone()], &state, &none)
                .rows
                .len(),
            2
        );
        state.hidden.insert(parent.id());
        assert!(filter.project(&rows, &state, &none).rows.is_empty());
        assert_eq!(
            filter.project(&rows, &state, &reasons).rows[0].id(),
            child.id()
        );
        assert!(filter.project(&rows[1..], &state, &none).rows.is_empty());
        assert_eq!(
            filter
                .project(&rows[1..], &State::default(), &none)
                .rows
                .len(),
            1
        );
        let hidden = Filter {
            hidden: true,
            ..Default::default()
        };
        assert_eq!(hidden.project(&rows, &state, &none).counts[&parent.id()], 1);
    }

    #[test]
    fn archive_crosses_hidden_intermediates_without_undoing_them() {
        let mut parent = row("Codex", "1", "Working");
        let mut child = row("Claude", "2", "Working");
        let mut grand = row("Claude", "3", "Done");
        child.parent = Some(parent.id());
        grand.parent = Some(child.id());
        parent.parent = Some(grand.id());
        let hidden = HashSet::from([child.id()]);
        let expected = vec![parent.id(), grand.id()];
        let root = parent.id();
        assert_eq!(
            archive(
                &[child, grand, parent, row("Claude", "1", "Working")],
                &hidden,
                root
            ),
            expected
        );
    }

    #[test]
    fn attention_precedes_pins_and_review_applies_to_one_revision() {
        let blocked = row("Codex", "blocked", "Working");
        let mut unread = row("Claude", "unread", "Review");
        let mut state = State::default();
        state.pins.insert(unread.id());
        let reasons = HashMap::from([(blocked.id(), "Input needed".into())]);
        let mut filter = Filter {
            tab: 6,
            ..Filter::default()
        };
        let view = filter.project(&[unread.clone(), blocked.clone()], &state, &reasons);
        assert_eq!(view.rows[0].id(), blocked.id());
        assert_eq!(view.rows.len(), 2);
        filter.reviewed.insert(unread.id(), unread.stamp);
        assert!(
            filter
                .project(std::slice::from_ref(&unread), &state, &reasons)
                .rows
                .is_empty()
        );
        unread.stamp += 1.;
        assert_eq!(filter.project(&[unread], &state, &reasons).rows.len(), 1);
    }

    #[test]
    fn linked_job_survives_filtered_parent_and_preserves_group_targets() {
        let parent = row("Codex", "same", "Done");
        let mut job = row("Claude", "same", "Working");
        job.mini = true;
        job.parent = Some(parent.id());
        let mut rows = [parent.clone(), job.clone()];
        rollup(&mut rows);
        assert_eq!(rows[0].status, "Working");
        let mut state = State::default();
        let mut filter = Filter::default();
        let reasons = HashMap::new();
        assert!(
            filter
                .project(&rows, &state, &reasons)
                .children
                .contains(&job.id())
        );
        filter.mode = 3;
        assert_eq!(filter.project(&rows, &state, &reasons).sections.len(), 2);
        state.aliases.insert(job.id(), "database".into());
        filter.query = "data".into();
        let view = filter.project(&rows, &state, &reasons);
        assert_eq!(view.rows.len(), 1);
        assert_eq!(view.rows[0].id(), job.id());
        assert!(view.children.is_empty());
    }
}
