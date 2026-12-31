use crate::{
    context::{self, Alerts, Git, Insight},
    model::*,
    projection::{self, ATTENTION, FILTERS, Filter, MODES, View},
    providers, snapshot,
    state::State,
    terminal::{self, Bounds, Panes},
    ui::{self, Screen, put, selected, title},
};
use anyhow::{Result, ensure};
use crossterm::event::KeyCode as K;
use ratatui::prelude::*;
use std::{
    collections::HashMap,
    env,
    time::{Duration, Instant},
};

const FOCUS: &str = "Could not confirm keyboard focus · click the agent window to type";
struct Dashboard {
    hours: u64,
    panes: Panes,
    git: Git,
    alerts: Alerts,
    state: State,
    rows: Vec<Row>,
    details: HashMap<Id, Insight>,
    reasons: HashMap<Id, String>,
    errors: Vec<String>,
    next: Instant,
    filter: Filter,
    pos: usize,
    start: usize,
    selection: Option<Id>,
    following: Option<Id>,
    auto: bool,
    history: Vec<(Vec<Id>, bool)>,
    notice: String,
    two: bool,
    display: Option<i64>,
    last: Option<i64>,
}
fn footer(r: &Row, info: &Insight, git: &mut Git, width: usize) -> Vec<String> {
    let key = if r.key.is_empty() { &r.app } else { &r.key };
    let mut lines = vec![clip(&format!("{key} · {}", git.context(r)), 512)];
    let mut summary = if info.preview.is_empty() {
        format!("Task · {}", short_title(r))
    } else {
        format!("Last reply · {}", info.preview)
    };
    if !info.activity.is_empty() && r.status == "Working" {
        summary = if info.preview.is_empty() {
            format!("Now · {}", info.activity)
        } else {
            format!("Now · {} · {summary}", info.activity)
        }
    }
    lines.extend(context::reply_lines(&summary, width));
    lines
        .into_iter()
        .map(|s| clean(&s).replace("#[", "＃["))
        .collect()
}
fn confirm_action(t: &mut Screen, title: &str, detail: &str, action: &str) -> Result<bool> {
    Ok(ui::choose(
        t,
        title,
        detail,
        &["Cancel".into(), action.into()],
        &['n', 'y'],
        0,
    )? == Some(1))
}

impl Dashboard {
    fn refresh(&mut self) {
        let (mut rows, mut errors) = providers::scan(self.hours);
        self.panes.live_rows(&mut rows);
        self.details.clear();
        self.reasons.clear();
        for r in &mut rows {
            let info = context::inspect(r);
            let reason = projection::reason(r, &info.attention);
            if !reason.is_empty() {
                self.reasons.insert(r.id(), reason);
            }
            let mut branches = vec![];
            for b in info.branches.iter().chain(&r.branches) {
                if !branches.contains(b) {
                    branches.push(b.clone());
                    if branches.len() == 3 {
                        break;
                    }
                }
            }
            r.branches = branches;
            self.details.insert(r.id(), info);
        }
        self.panes.update_context(&rows, |r, w| {
            footer(r, &self.details[&r.id()], &mut self.git, w)
        });
        self.state = State::load(&mut errors);
        projection::rollup(&mut rows);
        let visible = rows
            .iter()
            .filter(|r| !self.state.hidden.contains(&r.id()))
            .cloned()
            .collect::<Vec<_>>();
        let error = self.alerts.update(
            self.state.alerts && self.state.history_loaded,
            &visible,
            &self.reasons,
        );
        if !error.is_empty() {
            errors.push(error)
        }
        self.errors = errors;
        self.rows = rows;
        self.next = Instant::now() + Duration::from_secs(3);
    }
    fn tab(&mut self, i: usize) {
        self.filter.tab = i;
        self.pos = 0;
        self.start = 0;
        self.auto = false;
        self.selection = None;
        self.following = None;
    }
    fn view(&mut self) -> View {
        let v = self.filter.project(&self.rows, &self.state, &self.reasons);
        self.pos = self
            .selection
            .as_ref()
            .and_then(|s| v.rows.iter().position(|r| r.id() == *s))
            .unwrap_or(self.pos)
            .min(v.rows.len().saturating_sub(1));
        if let Some(r) = v.rows.get(self.pos) {
            self.selection = Some(r.id())
        }
        v
    }
    fn draw(
        &mut self,
        t: &mut Screen,
        v: &View,
        prompt: Option<&str>,
    ) -> Result<HashMap<usize, usize>> {
        let mut hits = HashMap::new();
        t.draw(|f|{
 let h=f.area().height as usize;let w=f.area().width as usize;
 if h<12||w<24{put(f,0,"Enlarge terminal · q quit",title());return}
 let small=w<54;
 let tab=if self.filter.hidden{"Hidden"}else{FILTERS[self.filter.tab]};
 let mut label=format!("{tab} ({})",v.rows.len());
 if v.unlinked>0 && tab!=ATTENTION {label.push_str(&format!(" · {} unlinked helpers",v.unlinked));}
 if tab==ATTENTION{let auto=if self.auto{"on"}else{"off"};label=if small{format!("T Auto {auto} · Attention {}",v.rows.len())}else{format!("{label} · T Auto {auto}")}}
 if self.two{label.push_str(" · 2 windows")}
 let scope=if self.filter.query.is_empty(){MODES[self.filter.mode].into()}else{format!("/{}",self.filter.query)};
 let mut header=if small{format!("AW · {label}  {scope}")}else{format!("AGENTWATCH   {label}   {scope} · {}h   |   alerts {}",self.hours,if self.state.alerts{"on"}else{"off"})};
 let totals=if self.filter.tab==0 && self.filter.query.trim().is_empty(){&v.rows}else{&self.rows};
 let counts=["Claude","Codex","OpenCode","Antigravity"].map(|app|format!("{} {app}",totals.iter().filter(|r|r.app==app&&self.state.hidden.contains(&r.id())==self.filter.hidden).count())).join("  ");
 for extra in ["t attention","m actions",&counts,"/ search","G group","U usage","? help"]{if header.chars().count()+extra.len()+3<w{header.push_str("   ");header.push_str(extra)}}
 put(f,0,header,title());
 let count=h-7;
 let cursor=self.pos+v.sections.iter().take_while(|(_,range)|range.start<=self.pos).count();
 self.start=self.start.min(cursor.saturating_sub(1)).max((cursor+1).saturating_sub(count));
 for (idx,(heading,range)) in v.sections.iter().enumerate(){
 let line=range.start+idx;
 if line>=self.start+count||line+range.len()<self.start{continue}
 let name=format!(" {heading}  {} ",range.len());
 let style=match heading.as_str(){"ACTIVE"=>Style::new().green(),"NEEDS DECISION"=>Style::new().yellow(),_=>Style::new().blue()};
 put(f,1+line.saturating_sub(self.start),format!("{name}{}","─".repeat(w.saturating_sub(name.chars().count()+2))),style.bold());
 for i in range.clone(){
 let line=i+idx+1;
 if line<=self.start||line>=self.start+count{continue}
 let y=line+1-self.start;hits.insert(y,i);
 let r=&v.rows[i];let id=r.id();let info=&self.details[&id];
 let mut d=r.clone();d.title=self.state.aliases.get(&id).cloned().unwrap_or_else(||short_title(r));
 if r.mini&&!d.title.starts_with("Mini ·"){d.title.insert_str(0,"Mini · ")}
 if let Some(n)=v.counts.get(&id){d.title.insert_str(0,&format!("[{n}] "))}
 if self.panes.is_live(r){d.title.insert_str(0,"● ")}
 d.work=if small{String::new()}else if let Some(reason)=self.reasons.get(&id){reason.clone()}else if !r.work.is_empty(){r.work.clone()}else if r.status=="Working"&&!info.activity.is_empty(){info.activity.clone()}else if r.mini||self.filter.mode!=0{r.status.clone()}else{String::new()};
 let lead=if i==self.pos{"› "}else if v.children.contains(&id){"└ "}else{"  "};
 let marker=if self.state.pins.contains(&id){"◆ "}else if self.state.touch(r)>=now()-self.hours as f64*3600.{"★ "}else{"  "};
 put(f,y,format!("{lead}{marker}{}",snapshot::line(&d,w-5)),if i==self.pos{selected()}else{Style::new()});
 if !r.key.is_empty(){f.buffer_mut().set_style(Rect::new(4,y as u16,r.key.len().min(if w>=65{11}else{9}) as u16,1),Style::new().underlined());}
 }
 }
 let mut note=if !self.notice.is_empty(){self.notice.clone()}else{self.errors.join(" | ")};
 if let Some(r)=v.rows.get(self.pos){
 let id=r.id();let info=&self.details[&id];
 let alias=self.state.aliases.get(&id);
 let state=if self.panes.is_live(r){"live"}else if r.mini{"job"}else{"history"};
 let mut detail=vec![];
 for s in [self.reasons.get(&id).map(String::as_str).unwrap_or(""),&r.work,&info.activity,&r.detail]{if !s.is_empty()&&!detail.contains(&s){detail.push(s)}}
 let tokens=snapshot::token_label(r.tokens,true);
 let label=if small{alias.cloned().unwrap_or_else(||short_title(r))}else{format!("{}/{}  {}{}",self.pos+1,v.rows.len(),alias.map(|s|format!("{s} · ")).unwrap_or_default(),task(r))};
 put(f,h-6,label,Style::new().bold());
 let touch=self.state.touch(r);
 let extra=if touch>0.{format!(" · touched {} ago",snapshot::age(now()-touch))}else{String::new()};
 let desc=if small{self.reasons.get(&id).cloned().or_else(||detail.first().map(|s|s.to_string())).unwrap_or_else(||project_name(r).into())}else{format!("{state} · {} · {} · {} · {tokens}{extra}",r.app,r.status,detail.join(" · "))};
 put(f,h-5,desc,Style::new());
 let checks=if info.tests.is_empty(){"Tests unknown"}else{&info.tests};
 let context=if small{r.branches.first().map(|b|format!("@{b}")).unwrap_or_else(||format!("{tokens} · {} {} {}",r.app,r.status,r.key))}else{format!("{} · {checks} · {}",self.git.context(r),r.cwd)};
 put(f,h-4,context,Style::new());
 if note.is_empty(){note=format!("{} {} · ★ recent  ◆ pinned  ● live",r.app,r.sid)}
 }else{put(f,3,if !self.filter.query.is_empty(){"No matches · / search"}else if tab==ATTENTION{"Nothing needs attention"}else if self.filter.hidden{"No hidden sessions · H back"}else{"No sessions · H hidden · n new"},Style::new())}
 put(f,h-3,note,if self.notice.is_empty(){Style::new().dim()}else{Style::new().yellow()});
 let keys=if self.filter.hidden{"x restore  X restore section  H back  u undo  q quit".into()}else if small{"m actions  / find  ? help  q quit".into()}else{format!("{}  O display  Space preview  m actions  n new  N window  D delegate  M new job  Tab filter  q quit",if self.two{"Enter switch  W one window"}else{"Enter side  W two windows"})};
 put(f,h-2,keys,title());
 if let Some(p)=prompt{put(f,h-1,p,Style::new().yellow());}
 })?;
        Ok(hits)
    }
    fn close_side(&self, t: &mut Screen, identity: Option<&Id>) -> Result<bool> {
        self.panes.hide_side_if(identity, |target| {
            let detail = self
                .rows
                .iter()
                .find(|r| r.id() == *target)
                .map(task)
                .unwrap_or_else(|| format!("{} · {}", target.0, target.1));
            confirm_action(
                t,
                "Close side pane?",
                &detail,
                "Close pane and keep agent running",
            )
        })
    }
    fn visibility(&mut self, t: &mut Screen, k: char, v: &View) -> Result<()> {
        let undo = k == 'u';
        let (keys, hide, target) = if undo {
            let Some(last) = self.history.last() else {
                self.notice = "Nothing to undo".into();
                return Ok(());
            };
            (last.0.clone(), last.1, "Undo the last restore".to_owned())
        } else {
            let Some(row) = v.rows.get(self.pos) else {
                return Ok(());
            };
            let mut target = format!("{} · {}", row.app, task(row));
            let keys = if k == 'X' {
                let (heading, range) = v
                    .sections
                    .iter()
                    .find(|(_, range)| range.contains(&self.pos))
                    .unwrap();
                target = format!("Section · {heading}");
                v.rows[range.clone()].iter().map(Row::id).collect()
            } else if self.filter.hidden {
                vec![row.id()]
            } else {
                projection::archive(&self.rows, &self.state.hidden, row.id())
            };
            (keys, !self.filter.hidden, target)
        };
        if hide {
            let title = format!(
                "Hide {} session{}?",
                keys.len(),
                if keys.len() == 1 { "" } else { "s" }
            );
            if !confirm_action(t, &title, &target, "Hide from dashboard")? {
                return Ok(());
            }
        }
        self.state.change_hidden(&keys, hide)?;
        self.notice = format!(
            "{} {}{}",
            if hide { "Hidden" } else { "Restored" },
            keys.len(),
            if undo { "" } else { " · u undo" }
        );
        if undo {
            self.history.pop();
            self.filter.hidden = hide;
            self.tab(0);
            self.filter.query.clear();
            self.selection = keys.first().cloned()
        } else {
            self.history.push((keys, !hide));
            self.selection = None
        }
        self.next = Instant::now();
        Ok(())
    }
    fn choose_display(&self, t: &mut Screen, row: Option<&Row>) -> Result<Option<Option<i64>>> {
        let displays = terminal::displays();
        if displays.len() < 2 {
            return Ok(Some(None));
        }
        let labels = displays
            .iter()
            .map(|(_, name, [x, y, r, b])| format!("{name} · {}×{} · ({x}, {y})", r - x, b - y))
            .collect::<Vec<_>>();
        let keys = (1..=labels.len())
            .map(|n| char::from_digit(n as u32, 10).unwrap_or(' '))
            .collect::<Vec<_>>();
        let pos = displays
            .iter()
            .position(|d| Some(d.0) == self.last)
            .unwrap_or(0);
        Ok(ui::choose(
            t,
            "OPEN ON DISPLAY",
            &row.map(task).unwrap_or_default(),
            &labels,
            &keys,
            pos,
        )?
        .map(|i| Some(displays[i].0)))
    }
    fn bounds(&mut self) -> Result<Option<Bounds>> {
        if let Some(id) = self.display
            && self.two
            && !self.panes.viewer_attached()?
        {
            return Ok(terminal::displays()
                .into_iter()
                .find(|d| d.0 == id)
                .map(|d| d.2));
        }
        Ok(None)
    }
    fn toggle(&mut self, t: &mut Screen, row: Option<&Row>) -> Result<()> {
        if self.two {
            let id = self.panes.return_to_side()?;
            self.display = None;
            self.two = false;
            self.next = Instant::now();
            self.notice = "One window · Enter opens beside the list".into();
            if id.is_some() {
                self.selection = id.clone();
                self.following = id;
                self.notice = if self.panes.focus_host() {
                    "One window · agent beside the list"
                } else {
                    FOCUS
                }
                .into()
            }
        } else if let Some(target) = self.choose_display(t, row)? {
            self.panes.remember_display(target)?;
            self.panes.hide_side(None)?;
            self.two = true;
            self.display = target;
            if target.is_some() {
                self.last = target
            }
            self.notice = "Two windows · Enter opens or switches the agent window".into();
        }
        Ok(())
    }
    fn activate(&mut self, t: &mut Screen, r: &Row, k: K, automatic: bool) -> Result<()> {
        match k {
            K::Enter | K::Char('o' | 'O') => {
                if self.two || k != K::Enter {
                    self.notice = "Opening agent window…".into();
                    let opening = self.view();
                    self.draw(t, &opening, None)?;
                    self.notice.clear();
                    let choose = k == K::Char('O');
                    let mut target = self.display;
                    let mut name = String::new();
                    let bounds = if choose {
                        let Some(id) = self.choose_display(t, Some(r))? else {
                            return Ok(());
                        };
                        let display =
                            id.and_then(|id| terminal::displays().into_iter().find(|d| d.0 == id));
                        target = display.as_ref().map(|d| d.0);
                        if target != self.display {
                            self.panes.close_viewer()?
                        }
                        display.map(|d| {
                            name = d.1;
                            d.2
                        })
                    } else {
                        self.bounds()?
                    };
                    if choose || !self.two {
                        self.panes.remember_display(target)?
                    }
                    let placed = self.panes.standalone(r, bounds)?;
                    self.display = target;
                    self.two = true;
                    self.panes.hide_side(None)?;
                    self.notice = match placed {
                        None => FOCUS.into(),
                        Some(true) if !name.is_empty() => {
                            self.last = target;
                            format!("Terminal opened on {name}")
                        }
                        _ if choose => "Display unavailable · using a separate window".into(),
                        _ => "Agent window active · W returns to side pane".into(),
                    };
                } else {
                    self.panes.show(r)?;
                    if !automatic && !self.panes.focus_host() {
                        self.notice = FOCUS.into()
                    }
                }
                self.following = Some(r.id());
                self.next = Instant::now();
            }
            K::Char('r' | 'R') => {
                let action = match (r.mini, r.app.as_str()) {
                    (false, "Claude") => "Resume this session with remote control",
                    (false, "Codex") => "Continue to host-wide remote control setup",
                    _ => {
                        self.notice = "Remote control only supports local Claude and Codex".into();
                        return Ok(());
                    }
                };
                if ui::choose(
                    t,
                    &format!("Open remote control? · {}", r.app),
                    &task(r),
                    &["Cancel".into(), action.into()],
                    &['n', 'y'],
                    0,
                )? != Some(1)
                {
                    return Ok(());
                }
                self.panes.remote(r)?;
            }
            K::Char('d') if r.status == "Review" => {
                self.filter.reviewed.insert(r.id(), r.stamp);
                self.selection = None;
                self.notice = "Reviewed for this dashboard session".into()
            }
            _ => return Ok(()),
        }
        if let Err(e) = self.state.remember(r) {
            self.notice = format!("Could not save recency · {e}")
        }
        Ok(())
    }
    fn create(&mut self, t: &mut Screen, c: char, row: Option<&Row>) -> Result<()> {
        let current = row.map(|r| r.cwd.as_str()).unwrap_or("");
        if c == 'N' {
            self.notice = if self
                .panes
                .new_window(current, self.hours, self.filter.hidden)?
                .is_some()
            {
                "New Terminal · pick your agent and project there"
            } else {
                FOCUS
            }
            .into();
            return Ok(());
        }
        ensure!(
            c != 'D' || row.is_some(),
            "Select a session to delegate · M for a new job"
        );
        let locked = if c == 'D' { row } else { None };
        let choices = self
            .rows
            .iter()
            .filter(|r| self.state.hidden.contains(&r.id()) == self.filter.hidden)
            .cloned()
            .collect::<Vec<_>>();
        self.next = Instant::now();
        if let Some((app, cwd)) = ui::picker(
            t,
            &choices,
            current,
            if c == 'n' {
                "NEW SIDE"
            } else {
                "DELEGATE TO MAC MINI"
            },
            locked,
        )? {
            if c == 'n' {
                let bounds = self.bounds()?;
                let (id, focused) = self.panes.create(&app, &cwd, self.two, bounds)?;
                self.selection = Some(id);
                if !focused {
                    self.notice = FOCUS.into()
                }
            } else {
                self.panes
                    .delegate(&app, &cwd, &locked.map(task).unwrap_or_default(), locked)?
            }
        }
        Ok(())
    }
    fn advance(&mut self, t: &mut Screen, v: &View) -> Result<()> {
        if !self.auto || !self.state.history_loaded {
            return Ok(());
        }
        if let Some(id) = &self.following {
            if v.rows.iter().any(|r| r.id() == *id)
                || self
                    .errors
                    .iter()
                    .any(|s| s.starts_with(&format!("{} unavailable", id.0.to_lowercase())))
            {
                return Ok(());
            }
            self.following = None;
            self.selection = None;
            self.pos = 0;
        }
        if let Some(row) = v.rows.get(self.pos)
            && self.panes.dashboard_active()?
            && !(self.two && self.panes.viewer_attached()?)
        {
            self.activate(t, row, K::Enter, true)?
        }
        Ok(())
    }
    fn menu(&self, t: &mut Screen, r: &Row) -> Result<Option<K>> {
        let labels = [
            if self.two {
                "Switch agent window"
            } else {
                "Open side pane"
            },
            "Use separate window for all agents",
            "Choose display for all agents",
            if self.two {
                "Return to side pane"
            } else {
                "Use two windows"
            },
            "Preview last response",
            "Delegate this task",
            "Remote control",
            "View Git changes",
            "Open Jira ticket",
            "Rename locally",
            if self.state.pins.contains(&r.id()) {
                "Unpin"
            } else {
                "Pin"
            },
            if self.filter.hidden {
                "Restore"
            } else {
                "Archive with subagents"
            },
        ]
        .map(String::from);
        let keys = ['\n', 'o', 'O', 'W', ' ', 'D', 'r', 'v', 'J', 'e', 'p', 'x'];
        Ok(ui::choose(
            t,
            &format!("ACTIONS · {}", r.app),
            &task(r),
            &labels,
            &keys,
            0,
        )?
        .map(|i| if i == 0 { K::Enter } else { K::Char(keys[i]) }))
    }
    fn handle(&mut self, t: &mut Screen, mut k: K, v: &View) -> Result<()> {
        let row = v.rows.get(self.pos);
        if k == K::Null {
            return self.advance(t, v);
        }
        self.notice.clear();
        if k == K::Char('m') {
            let Some(r) = row else {
                self.notice = "Select a session for actions".into();
                return Ok(());
            };
            let Some(action) = self.menu(t, r)? else {
                return Ok(());
            };
            k = action
        }
        let page = t.size()?.height.saturating_sub(7).max(1) as usize;
        match k {
            K::Down | K::Up | K::PageDown | K::PageUp | K::Char('j' | 'k') => {
                let step = if matches!(k, K::PageDown | K::PageUp) {
                    page
                } else {
                    1
                };
                self.pos = if matches!(k, K::Up | K::PageUp | K::Char('k')) {
                    self.pos.saturating_sub(step)
                } else {
                    self.pos + step
                };
                self.selection = None;
            }
            K::Char('W') => self.toggle(t, row)?,
            K::Char('?') => ui::panel(t, "AGENTWATCH · SHORTCUTS", || {
                include_str!("help.txt").lines().map(String::from).collect()
            })?,
            K::Char('/') => {
                self.auto = false;
                let prev = (
                    self.filter.query.clone(),
                    self.selection.clone(),
                    self.pos,
                    self.start,
                );
                loop {
                    let view = self.view();
                    self.draw(t, &view, Some(&format!("Search: {}▏", self.filter.query)))?;
                    match ui::read(true)?.0 {
                        K::Enter => break,
                        K::Esc => {
                            (self.filter.query, self.selection, self.pos, self.start) = prev;
                            break;
                        }
                        c => ui::edit(&mut self.filter.query, c),
                    }
                }
            }
            K::Esc => self.filter.query.clear(),
            K::Char('G') => self.filter.mode = (self.filter.mode + 1) % MODES.len(),
            K::Char('T') if FILTERS[self.filter.tab] == ATTENTION && !self.filter.hidden => {
                self.auto = !self.auto;
                self.following = None;
            }
            K::Char('A') => {
                let on = !self.state.alerts;
                self.state.set_alerts(on)?;
                self.next = Instant::now();
                self.notice = format!(
                    "Desktop alerts {} · ! jump to latest",
                    if on { "on" } else { "off" }
                );
            }
            K::Char('!') => {
                if self.rows.iter().any(|r| {
                    Some(r.id()) == self.alerts.latest && !self.state.hidden.contains(&r.id())
                }) {
                    self.filter.query.clear();
                    self.filter.hidden = false;
                    self.tab(0);
                    self.selection = self.alerts.latest.clone();
                } else {
                    self.notice = "No recent alert available".into()
                }
            }
            K::Char('U') => {
                let (rows, errors) = providers::scan(self.hours.max(25));
                let mut lines = context::usage_lines(&rows);
                lines.extend(errors);
                ui::panel(t, "DAILY USAGE", || lines.clone())?
            }
            K::Tab => {
                let mut i = (self.filter.tab + 1) % FILTERS.len();
                if self.filter.hidden && FILTERS[i] == ATTENTION {
                    i += 1
                }
                self.tab(i)
            }
            K::Char(c) if "aclPit".contains(c) => {
                if c == 't' {
                    self.filter.hidden = false
                }
                self.tab(
                    "aclPit"
                        .find(c)
                        .map(|i| if i == 5 { 6 } else { i })
                        .unwrap(),
                )
            }
            K::Char('H') => {
                self.filter.hidden = !self.filter.hidden;
                self.tab(0);
                if self.filter.hidden {
                    self.notice = "x restore · X section · H back".into()
                }
            }
            K::Char(c @ ('x' | 'X' | 'u')) => self.visibility(t, c, v)?,
            K::F(11 | 12) => {
                let source = self.panes.active_source(&self.rows, row)?;
                if k == K::F(12) {
                    self.create(t, 'D', source.as_ref())?
                } else if let Some(r) = source {
                    self.activate(t, &r, K::Char('O'), false)?
                }
            }
            K::Char(c @ ('n' | 'N' | 'D' | 'M')) => self.create(t, c, row)?,
            K::F(8) => {
                self.auto = false;
                self.following = None;
                self.panes.hide_side(None)?;
                if !self.panes.focus_host() {
                    self.notice =
                        "Select the AgentWatch dashboard window to finish returning".into();
                }
            }
            K::Char('f') | K::F(9) => self.next = Instant::now(),
            K::Char('b') => {
                self.close_side(t, None)?;
            }
            _ => {
                if let Some(r) = row {
                    let id = r.id();
                    match k {
                        K::Char(' ') => {
                            let text = &self.details[&id].preview;
                            ui::panel(t, &format!("LAST RESPONSE · {}", task(r)), || {
                                if text.is_empty() {
                                    vec!["Response unavailable".into()]
                                } else {
                                    text.lines().map(String::from).collect()
                                }
                            })?
                        }
                        K::Char('v') => {
                            let checks = &self.details[&id].tests;
                            ui::panel(t, &format!("GIT · {}", r.cwd), || {
                                let mut lines = vec![if checks.is_empty() {
                                    "Tests unknown".into()
                                } else {
                                    checks.clone()
                                }];
                                lines.extend(self.git.lines(r));
                                lines
                            })?
                        }
                        K::Char('e') => {
                            let mut alias =
                                self.state.aliases.get(&id).cloned().unwrap_or_default();
                            loop {
                                self.draw(t, v, Some(&format!("Local name: {alias}▏")))?;
                                match ui::read(true)?.0 {
                                    K::Enter => {
                                        self.state.set_alias(&id, &alias)?;
                                        self.next = Instant::now();
                                        break;
                                    }
                                    K::Esc => break,
                                    c => ui::edit(&mut alias, c),
                                }
                            }
                        }
                        K::Char('p') => {
                            self.state.set_pin(&id, !self.state.pins.contains(&id))?;
                            self.next = Instant::now()
                        }
                        K::Char('J') => {
                            let site = env::var("AGENTWATCH_JIRA_URL").unwrap_or_default();
                            ensure!(
                                r.source != "multiple tickets",
                                "Multiple Jira tickets found"
                            );
                            ensure!(!r.key.is_empty(), "No unique Jira key found");
                            ensure!(
                                !site.is_empty(),
                                "Set AGENTWATCH_JIRA_URL to your Jira site and restart"
                            );
                            terminal::open_link(&format!(
                                "{}/browse/{}",
                                site.trim_end_matches('/'),
                                r.key
                            ))?;
                        }
                        _ => self.activate(t, r, k, false)?,
                    }
                }
            }
        }
        Ok(())
    }
}
pub fn run(hours: u64) -> Result<()> {
    ui::session(|t| {
        let mut panes = Panes::new();
        let (two, display) = panes.recover_viewer()?;
        let mut app = Dashboard {
            hours,
            panes,
            two,
            display,
            last: display,
            git: Git::default(),
            alerts: Alerts::default(),
            state: State::default(),
            rows: vec![],
            details: HashMap::new(),
            reasons: HashMap::new(),
            errors: vec![],
            next: Instant::now(),
            filter: Filter::default(),
            pos: 0,
            start: 0,
            selection: None,
            following: None,
            auto: false,
            history: vec![],
            notice: String::new(),
        };
        loop {
            if Instant::now() >= app.next {
                app.refresh()
            }
            let view = app.view();
            let hits = app.draw(t, &view, None)?;
            let (mut k, mouse) = ui::read(false)?;
            if let Some((x, y)) = mouse {
                let hit = hits.get(&y).copied();
                if !app.two {
                    let id = hit.map(|i| view.rows[i].id());
                    match app.close_side(t, id.as_ref()) {
                        Ok(true) => continue,
                        Err(e) => {
                            app.notice = e.to_string();
                            continue;
                        }
                        Ok(false) => {}
                    }
                }
                let Some(i) = hit else { continue };
                app.pos = i;
                let r = &view.rows[i];
                app.selection = Some(r.id());
                k = K::Enter;
                if x >= 4 && x < 4 + r.key.len().min(if t.size()?.width >= 65 { 11 } else { 9 }) {
                    k = K::Char('J')
                }
            }
            if k == K::Char('q') || (k == K::Esc && app.filter.query.is_empty()) {
                let count = app.panes.open_count();
                if count == 0
                    || confirm_action(
                        t,
                        "Quit AgentWatch?",
                        &format!("Keep {count} agent pane(s) running"),
                        "Quit dashboard",
                    )?
                {
                    return Ok(());
                }
                continue;
            }
            if let Err(e) = app.handle(t, k, &view) {
                app.auto = false;
                app.notice = e.to_string()
            }
        }
    })
}
