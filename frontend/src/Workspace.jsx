import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Bell, CalendarDays, Check, Clock3, FileText, History, LayoutDashboard, Plus, Search, Settings2, Sparkles, Workflow, X, Edit2, Trash2 } from "lucide-react";
import "./Workspace.css";

const API = "http://localhost:8000/workspace";
const nav = [["dashboard", LayoutDashboard, "Overview"], ["notes", FileText, "Notes"], ["reminders", Bell, "Reminders"], ["tasks", Workflow, "Scheduled tasks"], ["calendar", CalendarDays, "Calendar"], ["activity", History, "Activity"]];
const request = async (path, options = {}) => { const res = await fetch(`${API}${path}`, { headers: { "Content-Type": "application/json" }, ...options }); if (!res.ok) throw new Error(await res.text()); return res.json(); };
const dateText = (value) => value ? new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: value.includes("T") ? "short" : undefined }).format(new Date(value)) : "Not scheduled";
const toLocalISODate = (d) => { const y=d.getFullYear(); const m=String(d.getMonth()+1).padStart(2,'0'); const day=String(d.getDate()).padStart(2,'0'); return `${y}-${m}-${day}`; };

// helpers
function parseLocalDateOnly(str) {
  if (!str) return null;
  const m = String(str).trim().match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (m) return new Date(parseInt(m[1],10), parseInt(m[2],10)-1, parseInt(m[3],10));
  return new Date(str);
}
function parseTimeToDate(due_date, time_str) {
 if (!due_date) return null;
 try {
  let d = parseLocalDateOnly(due_date);
  if (time_str) {
   // time_str like "9:00 AM" or "14:00"
   let t = time_str.trim();
   let m = t.match(/(\d{1,2}):(\d{2})\s*(AM|PM)?/i);
   if (m) {
    let h = parseInt(m[1],10); let min=parseInt(m[2],10);
    if (m[3]) { if (m[3].toUpperCase()==="PM" && h!==12) h+=12; if (m[3].toUpperCase()==="AM" && h===12) h=0; }
    d.setHours(h, min, 0, 0);
   } else if (t.match(/^\d{1,2}:\d{2}$/)) { const [h,mm]=t.split(":").map(Number); d.setHours(h,mm,0,0); }
  } else {
   d.setHours(0,0,0,0);
  }
  return d;
 } catch { return null; }
}

function NewNote({ onClose, onCreated, initialDate }) {
 const [title, setTitle] = useState(""); const [body, setBody] = useState(""); const [tags, setTags] = useState(""); const [saving, setSaving] = useState(false);
 const save = async () => { setSaving(true); try { await request("/notes", { method: "POST", body: JSON.stringify({ title: title || "Untitled note", body, tags: tags.split(",").map(x => x.trim()).filter(Boolean) }) }); onCreated(); onClose(); } finally { setSaving(false); } };
 return <div className="sheet-backdrop" role="dialog" aria-modal="true" aria-label="New note"><section className="editor-sheet"><div className="sheet-top"><span>Quick capture</span><button className="icon-button" onClick={onClose} aria-label="Close"><X /></button></div><input autoFocus className="note-title-input" placeholder="Untitled note" value={title} onChange={e => setTitle(e.target.value)} /><textarea placeholder="Write in Markdown, paste a link, or drop a thought here..." value={body} onChange={e => setBody(e.target.value)} /><input className="tag-input" placeholder="Tags, separated by commas" value={tags} onChange={e => setTags(e.target.value)} /><footer><span>Saved locally</span><button className="primary" onClick={save} disabled={saving}>{saving ? "Saving..." : "Create note"}</button></footer></section></div>;
}


function EditNote({ note, onClose, onSaved }) {
  const [title, setTitle] = useState(note.title || "");
  const [body, setBody] = useState(note.body || "");
  const [tags, setTags] = useState(note.tags || "");
  const [saving, setSaving] = useState(false);
  const save = async () => {
    setSaving(true);
    try {
      await request(`/notes/${note.id}`, { method: "PATCH", body: JSON.stringify({ title: title || "Untitled note", body, tags: tags.split(",").map(x=>x.trim()).filter(Boolean) }) });
      onSaved(); onClose();
    } finally { setSaving(false); }
  };
  return <div className="sheet-backdrop" role="dialog" aria-modal="true" aria-label="Edit note"><section className="editor-sheet"><div className="sheet-top"><span>Edit note</span><button className="icon-button" onClick={onClose} aria-label="Close"><X /></button></div><input autoFocus className="note-title-input" placeholder="Untitled note" value={title} onChange={e=>setTitle(e.target.value)} /><textarea placeholder="Edit your note..." value={body} onChange={e=>setBody(e.target.value)} /><input className="tag-input" placeholder="Tags, separated by commas" value={tags} onChange={e=>setTags(e.target.value)} /><footer><span>Editing</span><button className="primary" onClick={save} disabled={saving}>{saving?"Saving...":"Save changes"}</button></footer></section></div>;
}

function Dashboard({ data, select }) { const cards = [["Notes", data.notes_count, "notes", "Collected ideas and drafts"], ["Due today", data.reminders_today, "reminders", "A calm, focused list"], ["Overdue", data.overdue, "reminders", "Nothing gets lost"], ["Next automation", data.next_task?.title || "--", "tasks", data.next_task?.next_run ? dateText(data.next_task.next_run) : "No task scheduled"]]; return <><div className="workspace-heading"><div><p className="eyebrow">YOUR PRIVATE SPACE</p><h1>Good {new Date().getHours() < 12 ? "morning" : new Date().getHours() < 18 ? "afternoon" : "evening"}.</h1><p className="lede">Everything important, kept quietly in sync on this device.</p></div><div className="date-orb"><CalendarDays /> <span>{new Intl.DateTimeFormat(undefined, { weekday: "short", month: "short", day: "numeric" }).format(new Date())}</span></div></div><div className="metric-grid">{cards.map(([label, value, target, detail]) => <button key={label} className="metric-card" onClick={() => select(target)}><span>{label}</span><strong>{value}</strong><small>{detail}</small></button>)}</div><section className="glass-section activity-preview"><div className="section-title"><div><p className="eyebrow">RECENTLY</p><h2>Activity</h2></div><button className="quiet-button" onClick={() => select("activity")}>View all</button></div>{data.recent_activity?.length ? data.recent_activity.map(item => <div className="activity-row" key={item.id}><span className="event-dot" /><div><b>{item.action.replace(/-/g, " ")}</b><p>{item.detail || item.item_type}</p></div><time>{dateText(item.created_at)}</time></div>) : <div className="empty"><Sparkles /><p>Your workspace is ready for its first thought.</p></div>}</section></> }

function Notes({ notes, create, refresh, folders, onFoldersRefresh, selectedNoteId, onSelectedNoteIdChange }) {
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState("all"); // all|favorites|recent|archived|smart|folder:<id>
  const [selectedFolderId, setSelectedFolderId] = useState(null);
  const searchRef = useRef(null);
  const [newFolderName, setNewFolderName] = useState("");
   const [editingNote, setEditingNote] = useState(null);
  useEffect(()=>{ if(selectedNoteId){ const n = notes.find(x=>x.id===selectedNoteId); if(n){ setEditingNote(n); } if(onSelectedNoteIdChange) onSelectedNoteIdChange(null); } },[selectedNoteId, notes, onSelectedNoteIdChange]);
 const [showNewFolder, setShowNewFolder] = useState(false);

 // Cmd+K / Ctrl+K focuses search when Notes is active
 useEffect(() => {
  const handler = (e) => {
   if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
    // only when Notes page is visible — check if searchRef exists in DOM
    if (searchRef.current) {
     e.preventDefault();
     searchRef.current.focus();
    }
   }
  };
  window.addEventListener("keydown", handler);
  return () => window.removeEventListener("keydown", handler);
 }, []);

 const createFolder = async () => {
  const name = newFolderName.trim();
  if (!name) return;
  try {
   const res = await fetch(`${API}/folders?name=${encodeURIComponent(name)}`, { method: "POST" });
   if (!res.ok) throw new Error(await res.text());
   setNewFolderName(""); setShowNewFolder(false);
   onFoldersRefresh?.();
  } catch (e) { console.error(e); }
 };

 const shown = useMemo(() => {
  let arr = [...notes];
  // apply filter
  if (filter === "favorites") arr = arr.filter(n => n.favorite);
  else if (filter === "archived") arr = arr.filter(n => n.archived_at);
  else if (filter === "smart") arr = arr.filter(n => n.pinned || n.favorite); // smart: pinned/favorited as example
  else if (filter.startsWith("folder:")) {
   const fid = parseInt(filter.split(":")[1],10);
   arr = arr.filter(n => n.folder_id === fid);
  } else if (filter === "all") {
   arr = arr.filter(n => !n.archived_at);
  }
  // recently edited: sort by updated_at desc, but keep filter as all+sort
  if (filter === "recent") {
   arr = arr.filter(n => !n.archived_at);
   arr.sort((a,b)=> new Date(b.updated_at)-new Date(a.updated_at));
  } else if (filter !== "archived") {
   // default sort pinned first then updated
   arr.sort((a,b)=> (b.pinned - a.pinned) || (new Date(b.updated_at)-new Date(a.updated_at)) );
  }
  // search
  if (q.trim()) {
   const needle = q.toLowerCase();
   arr = arr.filter(n => `${n.title} ${n.body} ${n.tags}`.toLowerCase().includes(needle));
  }
  return arr;
 }, [notes, q, filter]);

 // empty search restores current filter (already handled)

  return <><div className="list-heading"><div><p className="eyebrow">NOTES</p><h1>Thoughts, beautifully kept.</h1></div><button className="primary" onClick={create}><Plus /> New note</button></div><div className="filter-row"><Search /><input ref={searchRef} value={q} onChange={e => setQ(e.target.value)} placeholder="Search titles, text, and tags" /></div><div className="notes-layout"><aside className="note-filters">
  <button className={filter==="all"?"active":""} onClick={()=>{setFilter("all"); setSelectedFolderId(null);}}>All notes <span>{notes.filter(n=>!n.archived_at).length}</span></button>
  <button className={filter==="favorites"?"active":""} onClick={()=>setFilter("favorites")}>Favorites</button>
  <button className={filter==="recent"?"active":""} onClick={()=>setFilter("recent")}>Recently edited</button>
  <hr/>
  {!showNewFolder ? <button onClick={()=>setShowNewFolder(true)}>+ New folder</button> : <div className="inline-folder"><input autoFocus placeholder="Folder name" value={newFolderName} onChange={e=>setNewFolderName(e.target.value)} onKeyDown={e=>{if(e.key==="Enter") createFolder(); if(e.key==="Escape") setShowNewFolder(false);}} /><button className="quiet-button" onClick={createFolder}>Create</button><button className="quiet-button" onClick={()=>setShowNewFolder(false)}>Cancel</button></div>}
  {folders?.map(f=> <button key={f.id} className={filter===`folder:${f.id}`?"active":""} onClick={()=>setFilter(`folder:${f.id}`)}>{f.name} <span>{f.note_count}</span></button>)}
  <p>SMART VIEWS</p>
  <button className={filter==="smart"?"active":""} onClick={()=>setFilter("smart")}>Smart views</button>
  <button className={filter==="archived"?"active":""} onClick={()=>setFilter("archived")}>Archived</button>
 </aside><section className="note-list">{shown.length ? shown.map(note => <article className="note-card" key={note.id} onClick={()=>setEditingNote(note)} style={{cursor:"pointer"}}><div className="note-color" style={{ background: note.color }} /><div><div className="note-card-top"><h3>{note.title}</h3>{note.pinned ? <span>PINNED</span> : null}{note.favorite ? <span>★</span> : null}</div><p>{note.body || "No additional text"}</p><footer><span>{note.tags?.split(",").filter(Boolean).map(t => `#${t}`).join(" ") || "Unfiled"}</span><time>{dateText(note.updated_at)}</time></footer></div>
 <div className="card-actions" style={{display:"flex",gap:6, alignSelf:"center"}}>
  <button className="card-action" title="Favorite" onClick={async () => { await request(`/notes/${note.id}/actions/favorite`, { method:"POST" }); refresh(); }}>{note.favorite ? "★" : "☆"}</button>
  <button className="card-action" title="Pin" onClick={async (e) => { e.stopPropagation(); await request(`/notes/${note.id}/actions/pin`, { method:"POST" }); refresh(); }}>📌</button>
  <button className="card-action" onClick={async (e) => { e.stopPropagation(); if (note.archived_at) await request(`/notes/${note.id}/actions/restore`, { method:"POST" }); else await request(`/notes/${note.id}/actions/archive`, { method:"POST" }); refresh(); }}>{note.archived_at ? "Restore" : "Archive"}</button>
 </div>
 </article>) : <div className="empty large"><FileText /><h3>No notes yet</h3><p>{q ? `No results for "${q}"` : filter==="favorites" ? "No favorites yet" : filter==="archived" ? "No archived notes" : "Use quick capture for an idea you don't want to lose."}</p>{!q && filter==="all" && <button className="primary" onClick={create}>Create your first note</button>}</div>}</section></div>{editingNote && <EditNote note={editingNote} onClose={()=>setEditingNote(null)} onSaved={()=>{setEditingNote(null); refresh();}} />}</>
}

function Reminders({ items, refresh, onToast, initialDate }) {
  const getLocalTimezone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch { return "UTC"; } };
  const [view, setView] = useState("all");
  const [showNew, setShowNew] = useState(false);
  const [form, setForm] = useState({ text:"", due_date:toLocalISODate(new Date()), time_str:"", priority:"normal", timezone: getLocalTimezone() });
   useEffect(()=>{ if(initialDate){ setForm(f=>({...f, due_date: initialDate})); setShowNew(true); } },[initialDate]);
  const save = async () => { if (!form.text.trim()) return; const payload = {...form, timezone: form.timezone || getLocalTimezone()}; await request("/reminders", { method:"POST", body:JSON.stringify(payload) }); setShowNew(false); setForm({ text:"", due_date:toLocalISODate(new Date()), time_str:"", priority:"normal", timezone: getLocalTimezone()}); refresh(); onToast && onToast("Reminder saved"); };
 const nowIso = new Date().toISOString();
 const filtered = items.filter(r => {
  // hide snoozed until time passes, and dismissed
  if (r.dismissed) return false;
  if (r.snoozed_until && r.snoozed_until > nowIso) return false;
  if (view === "all") return !r.completed;
  if (view === "completed") return r.completed;
  if (view === "overdue") return !r.completed && r.due_date < toLocalISODate(new Date());
  if (view === "today") return !r.completed && r.due_date === toLocalISODate(new Date());
  return true;
 });
 // include completed in view all? spec says Reminders list - show active; we filter accordingly

 const snooze = async (id) => { await request(`/reminders/${id}/snooze?minutes=10`,{method:"POST"}); refresh(); onToast && onToast("Snoozed for 10 minutes"); };
 const dismiss = async (id) => { await request(`/reminders/${id}/dismiss`,{method:"POST"}); refresh(); onToast && onToast("Dismissed"); };

 return <><div className="list-heading"><div><p className="eyebrow">REMINDERS</p><h1>Make time feel lighter.</h1></div><button className="primary" onClick={() => setShowNew(true)}><Plus /> New reminder</button></div><div className="segmented">{["all","today","overdue","completed"].map(x => <button className={view===x?"selected":""} key={x} onClick={() => setView(x)}>{x}</button>)}</div>{showNew && <div className="inline-form"><input autoFocus placeholder="Remind me to..." value={form.text} onChange={e=>setForm({...form,text:e.target.value})}/><input type="date" value={form.due_date} onChange={e=>setForm({...form,due_date:e.target.value})}/><input type="time" value={form.time_str} onChange={e=>setForm({...form,time_str:e.target.value})}/><select value={form.priority} onChange={e=>setForm({...form,priority:e.target.value})}><option value="low">Low</option><option value="normal">Normal</option><option value="high">High</option><option value="urgent">Urgent</option></select><button className="primary" onClick={save}>Save</button><button className="quiet-button" onClick={()=>setShowNew(false)}>Cancel</button></div>}<section className="reminder-list">{filtered.map(item => <article className={`reminder-row ${item.completed ? "done" : item.due_date < toLocalISODate(new Date()) ? "overdue" : ""}`} key={item.id}><button className="completion" onClick={async()=>{ await request(`/reminders/${item.id}/${item.completed?"reopen":"complete"}`,{method:"POST"}); refresh(); }} aria-label="Toggle completion">{item.completed && <Check />}</button><div><h3>{item.text}</h3><p>{item.priority !== "normal" ? `${item.priority} · ` : ""}{item.recurrence ? `${item.recurrence} · ` : ""}{item.due_date}{item.time_str ? ` at ${item.time_str}` : ""}</p></div><div className="reminder-actions"><button onClick={()=>snooze(item.id)}>Snooze 10m</button><button onClick={()=>dismiss(item.id)}>Dismiss</button></div></article>)}{!filtered.length && <div className="empty large"><Bell /><h3>Nothing here</h3><p>Enjoy the clear space.</p></div>}</section></>
}

function Tasks({ items, refresh, onToast, initialDate }) {
 const [show, setShow] = useState(false);
  useEffect(()=>{ if(initialDate){ setShow(true); } },[initialDate]);
 const [editing, setEditing] = useState(null);
 const TASK_TEMPLATES = {
  notification: `# Notification

Show the following notification:

[Write notification message here]

Keep the notification concise and actionable.`,
  daily_briefing: `# Daily Briefing

Prepare my daily briefing.

## Instructions

Provide a concise but useful overview of the most important information I should know today.

### Include

- Important tasks and scheduled activities for today
- Upcoming reminders
- Upcoming scheduled tasks
- Important items that require my attention
- Any relevant updates available to AURA
- A short summary of the most important priorities for the day

## Format

Organize the briefing using clear Markdown headings and bullet points.

Keep the briefing concise and actionable.

Prioritize information that requires action today.

If there is nothing important in a category, do not invent information. Simply omit that section.

## Output

Return a clean Markdown briefing suitable for displaying directly inside AURA.

Start with:

# Daily Briefing

Then provide the relevant sections below it.`,
  open_url: `# Open Local URL

Open the following local URL:

http://localhost:3000/

This task will open the URL in a new browser tab when it runs. Only local URLs are allowed (http://localhost, https://localhost, file:///).

Configure the URL below.`,
  workflow: `# Approved Workflow

Execute the approved workflow:

[workflow name]

Ensure the workflow is approved in App Control before scheduling. The workflow will be executed with the configured parameters.

Provide any required workflow inputs below.`
 };
 const getTemplate = (type) => TASK_TEMPLATES[type] || TASK_TEMPLATES.notification;
 const [form,setForm]=useState({title:"",action_type:"notification",schedule:"daily", hour:"09", minute:"00", weekday:"1", day:"15", url:"", instruction: getTemplate("notification")});
 const [isDirty, setIsDirty] = useState(false);
 const isEditing = !!editing;
  const [pendingDelete, setPendingDelete] = useState(null);

 const resetForm = () => { setForm({title:"",action_type:"notification",schedule:"daily", hour:"09", minute:"00", weekday:"1", day:"15", url:"", instruction: getTemplate("notification")}); setIsDirty(false); };

 const openNew = () => { resetForm(); setEditing(null); setShow(true); };
 const openEdit = (task) => {
  let payload={};
  try { payload = JSON.parse(task.payload_json||"{}"); } catch { payload={}; }
  const instr = payload.message || payload.instruction || getTemplate(task.action_type||"notification");
  setForm({
   title: task.title||"",
   action_type: task.action_type||"notification",
   schedule: task.schedule||"daily",
   hour: String(payload.hour ?? "09").padStart(2,"0"),
   minute: String(payload.minute ?? "00").padStart(2,"0"),
   weekday: String(payload.weekday ?? 1),
   day: String(payload.day ?? 15),
   url: payload.url||"",
   instruction: instr
  });
  setIsDirty(true);
  setEditing(task);
  setShow(true);
 };

 const handleActionTypeChange = (e) => {
  const nextType = e.target.value;
  setForm(prev => {
   const isDefault = !isDirty || prev.instruction === getTemplate(prev.action_type) || prev.instruction.trim() === "";
   if (isDefault) {
    return {...prev, action_type: nextType, instruction: getTemplate(nextType)};
   }
   return {...prev, action_type: nextType};
  });
  if (!isDirty) {
   // if not dirty, keep isDirty false so next change can still replace
  }
 };

  const save=async()=>{
   if (!form.title.trim()) { onToast && onToast("Title required"); return; }
   if (!form.instruction || !form.instruction.trim()) { onToast && onToast("Task instruction required"); return; }
   const payload = {};
   // Store instruction in both message and instruction for backend compatibility
   payload.message = form.instruction;
   payload.instruction = form.instruction;
   if (form.action_type==="open_url") payload.url = form.url;
   if (form.action_type==="daily_briefing") payload.info = "daily briefing";
   if (form.action_type==="workflow") payload.workflow = form.instruction;
   payload.hour = parseInt(form.hour,10)||9;
   payload.minute = parseInt(form.minute,10)||0;
   payload.weekday = parseInt(form.weekday,10)||0;
   payload.day = parseInt(form.day,10)||15;

   const body = { title: form.title, action_type: form.action_type, schedule: form.schedule, payload };
   try {
    if (isEditing) {
     await request(`/tasks/${editing.id}`,{method:"PATCH", body:JSON.stringify(body)});
     onToast && onToast("Task updated");
    } else {
     await request("/tasks",{method:"POST",body:JSON.stringify(body)});
     onToast && onToast("Task created");
    }
    setShow(false); setEditing(null); resetForm(); refresh();
   } catch(e) { onToast && onToast(String(e.message||e)); }
  };
  const confirmDelete = async () => {
    if (!pendingDelete) return;
    await request(`/tasks/${pendingDelete}`,{method:"DELETE"});
    setPendingDelete(null);
    refresh(); onToast && onToast("Task deleted");
  };
  const del = (id) => setPendingDelete(id);
 const runNow = async (id) => {
  const res = await request(`/tasks/${id}/run`,{method:"POST"});
  refresh();
  let payload={}; try{ const t = res.task || items.find(x=>x.id===id); payload = JSON.parse((t && t.payload_json)||"{}"); }catch{}
  const instr = payload.message || payload.instruction || "";
  const msg = instr ? `${res.task?.title || id}: ${instr.substring(0,120)}` : `Ran task: ${res.task?.title || id}`;
  onToast && onToast(msg);
  try {
   const body = payload.message || payload.instruction || `Executed: ${res.task?.title || "Task"}`;
   if (Notification && Notification.permission==="granted") new Notification("AURA Task", { body: body.substring(0,200) });
   else if (Notification && Notification.permission!=="denied") { Notification.requestPermission().then(p=>{ if(p==="granted") new Notification("AURA Task", { body: body.substring(0,200)});});}
  } catch {}
 };

 return <><div className="list-heading"><div><p className="eyebrow">AUTOMATIONS</p><h1>Let AURA handle the rhythm.</h1></div><button className="primary" onClick={openNew}><Plus/> New task</button></div><div className="briefing-card"><Sparkles/><div><b>Daily briefing</b><p>Build a calm, local summary of reminders, agenda, recent notes, and overdue work.</p></div><button className="quiet-button" onClick={()=>{setForm({title:"Daily briefing",action_type:"daily_briefing",schedule:"daily", hour:"09", minute:"00", weekday:"1", day:"15", url:"", instruction: getTemplate("daily_briefing")}); setIsDirty(false); setShow(true)}}>Configure</button></div>{show&&<div className="inline-form task-form" style={{flexWrap:"wrap", flexDirection:"column", alignItems:"stretch", gap:"14px"}}>
  <div style={{display:"flex", gap:"10px", flexWrap:"wrap"}}>
   <input autoFocus placeholder="Task name" value={form.title} onChange={e=>setForm({...form,title:e.target.value})} style={{minWidth:180, flex:"1 1 200px"}}/>
   <select value={form.action_type} onChange={handleActionTypeChange} style={{minWidth:160}}>
    <option value="notification">Show notification</option>
    <option value="daily_briefing">Daily briefing</option>
    <option value="open_url">Open local URL</option>
    <option value="workflow">Approved workflow</option>
   </select>
  </div>
  <div>
   <label style={{fontSize:"12px", fontWeight:600, color:"var(--ink)", display:"block", marginBottom:"6px"}}>What is the task?</label>
   <textarea value={form.instruction} onChange={e=>{setForm({...form, instruction: e.target.value}); setIsDirty(true);}} placeholder="Describe what the task should do (Markdown supported)" rows={10} style={{width:"100%", minHeight:"160px", border:"1px solid var(--edge)", borderRadius:"10px", background:"var(--surface)", color:"var(--ink)", font:"13px inherit", padding:"10px", resize:"vertical", boxSizing:"border-box"}} />
   <div style={{fontSize:"11px", color:"var(--faint)", marginTop:"4px"}}>Markdown supported — headings, bullet points, code blocks.</div>
  </div>
  <div style={{borderTop:"1px solid var(--edge)", paddingTop:"12px"}}>
   <div style={{fontSize:"12px", fontWeight:600, color:"var(--ink)", marginBottom:"8px"}}>When should it run?</div>
   <div style={{display:"flex", gap:"10px", flexWrap:"wrap", alignItems:"center"}}>
    <select value={form.schedule} onChange={e=>setForm({...form,schedule:e.target.value})}>
     <option value="daily">Daily</option>
     <option value="weekly">Weekly</option>
     <option value="monthly">Monthly</option>
    </select>
    <span style={{display:"flex",gap:6,alignItems:"center"}}>
     <input type="number" min="0" max="23" value={form.hour} onChange={e=>setForm({...form,hour:e.target.value})} style={{width:60}} placeholder="HH"/>:
     <input type="number" min="0" max="59" value={form.minute} onChange={e=>setForm({...form,minute:e.target.value})} style={{width:60}} placeholder="MM"/>
    </span>
    {form.schedule==="weekly" && <select value={form.weekday} onChange={e=>setForm({...form,weekday:e.target.value})}><option value="0">Monday</option><option value="1">Tuesday</option><option value="2">Wednesday</option><option value="3">Thursday</option><option value="4">Friday</option><option value="5">Saturday</option><option value="6">Sunday</option></select>}
    {form.schedule==="monthly" && <select value={form.day} onChange={e=>setForm({...form,day:e.target.value})}>{Array.from({length:31},(_,i)=><option key={i+1} value={i+1}>{i+1}th</option>)}</select>}
   </div>
  </div>
  {form.action_type==="open_url" && <div><label style={{fontSize:"12px", fontWeight:600}}>Local URL</label><input placeholder="http://localhost:3000/ — only localhost/file URLs allowed" value={form.url} onChange={e=>setForm({...form,url:e.target.value})} style={{width:"100%", border:"1px solid var(--edge)", borderRadius:"9px", background:"var(--surface)", color:"var(--ink)", font:"13px inherit", padding:"8px", marginTop:"6px", boxSizing:"border-box"}}/><div style={{fontSize:"11px", color:"var(--faint)", marginTop:"4px"}}>Safety: only http://localhost, https://localhost, file:/// URLs are allowed.</div></div>}
  <div style={{display:"flex", gap:"10px"}}>
   <button className="primary" onClick={save}>{isEditing?"Update task":"Save task"}</button>
   <button className="quiet-button" onClick={()=>{setShow(false); setEditing(null);}}>Cancel</button>
  </div>
 </div>}<section className="task-list">{items.map(task=>{
  let payload={}; try{ payload=JSON.parse(task.payload_json||"{}"); } catch {}
  const nextLabel = task.enabled ? `Next ${dateText(task.next_run)}` : "Paused";
  const instrPreview = (payload.message || payload.instruction || "").split("\n")[0].substring(0,80);
  return <article className="task-row" key={task.id}><div className="task-icon"><Workflow/></div><div style={{minWidth:0, flex:1}}><h3>{task.title}</h3><p style={{whiteSpace:"nowrap", overflow:"hidden", textOverflow:"ellipsis"}}>{task.schedule} · {nextLabel} {payload.hour!=null?`at ${String(payload.hour).padStart(2,"0")}:${String(payload.minute).padStart(2,"0")}`:""} {task.schedule==="weekly"&&payload.weekday!=null?`(${["Mon","Tue","Wed","Thu","Fri","Sat","Sun"][payload.weekday]})`:""} {task.schedule==="monthly"&&payload.day?`on ${payload.day}th`:""} {payload.url?`· ${payload.url}`:""} {instrPreview?`· ${instrPreview}`:""}</p></div><span className={`status ${task.status}`}>{task.enabled ? task.status : "paused"}</span><button className="quiet-button" onClick={async()=>{await request(`/tasks/${task.id}/${task.enabled?"disable":"enable"}`,{method:"POST"});refresh();}}>{task.enabled?"Pause":"Enable"}</button><button className="quiet-button" onClick={()=>runNow(task.id)}>Run now</button><button className="quiet-button" onClick={()=>openEdit(task)}><Edit2 size={14}/> Edit</button><button className="quiet-button" onClick={()=>del(task.id)} style={{color:"var(--danger)"}}><Trash2 size={14}/> Delete</button></article>
 })}{!items.length&&<div className="empty large"><Workflow/><h3>Automate a small win</h3><p>Tasks perform approved actions; reminders simply bring something to your attention.</p></div>}</section>
  {pendingDelete && <div className="aura-modal-backdrop" onClick={()=>setPendingDelete(null)}><div className="aura-modal" role="dialog" aria-modal="true" onClick={e=>e.stopPropagation()}><h3>Delete task?</h3><p>This action cannot be undone. The task and its schedule will be permanently removed.</p><div className="aura-modal-actions"><button className="quiet-button" onClick={()=>setPendingDelete(null)}>Cancel</button><button className="primary" style={{background:"linear-gradient(125deg,#ff6b6b,#e55)"}} onClick={confirmDelete}>Delete</button></div></div></div>}</>
}

function Calendar({ reminders, tasks, onCreateNote, onCreateReminder, onCreateTask }) {
  const [view, setView] = useState("agenda");
  const [picker, setPicker] = useState(null);
  const events=[...reminders.filter(r=>!r.completed).map(r=>({title:r.text,when:r.due_date + (r.time_str?`T${r.time_str}`:""),type:"Reminder", raw:r})),...tasks.filter(t=>t.enabled).map(t=>({title:t.title,when:t.next_run,type:"Automation", raw:t}))].sort((a,b)=>(a.when||"").localeCompare(b.when||""));
  const today = new Date();
  const weekStart = useMemo(()=>{ const d=new Date(today); const day=d.getDay(); const diff=d.getDate()-day + (day===0? -6:1); d.setDate(diff); d.setHours(0,0,0,0); return d; },[today]);
  const weekDays = useMemo(()=> Array.from({length:7},(_,i)=>{ const d=new Date(weekStart); d.setDate(weekStart.getDate()+i); return d; }),[weekStart]);
  const monthDays = useMemo(()=>{
    const y=today.getFullYear(), m=today.getMonth();
    const first=new Date(y,m,1); const last=new Date(y,m+1,0);
    const startPad = (first.getDay()+6)%7;
    const arr=[];
    for(let i=0;i<startPad;i++) arr.push(null);
    for(let d=1; d<=last.getDate(); d++) arr.push(new Date(y,m,d));
    return arr;
  },[today]);
  const openPicker = (dateObj) => { const iso=toLocalISODate(dateObj); setPicker({iso, dateObj}); };
  const renderAgenda = () => <section className="timeline">{events.map((event,i)=><article key={`${event.title}${i}`}><time>{event.when ? dateText(event.when) : "Unscheduled"}</time><span className={event.type.toLowerCase()} /><div><b>{event.title}</b><p>{event.type}</p></div></article>)}{!events.length&&<div className="empty large"><CalendarDays/><h3>Your schedule is open</h3></div>}</section>;
  const renderWeek = () => <div className="calendar-week"><div className="calendar-week-grid">{weekDays.map(d=>{
    const iso=toLocalISODate(d);
    const dayEvents=events.filter(e=> (e.when||"").slice(0,10)===iso);
    const isToday = iso===toLocalISODate(today);
    return <div key={iso} className={`calendar-day-col ${isToday?"today":""}`} onClick={()=>openPicker(d)} style={{cursor:"pointer"}}><div className="calendar-day-head">{d.toLocaleDateString(undefined,{weekday:"short"})} <strong>{d.getDate()}</strong></div><div className="calendar-day-events">{dayEvents.length? dayEvents.map((e,i)=><div key={i} className={`calendar-event ${e.type.toLowerCase()}`}>{e.title}</div>): <span className="calendar-empty">—</span>}</div></div>
  })}</div></div>;
  const renderMonth = () => <div className="calendar-month"><div className="calendar-month-grid">{["Mon","Tue","Wed","Thu","Fri","Sat","Sun"].map(w=> <div key={w} className="calendar-month-head">{w}</div>)}{
    monthDays.map((d,i)=>{
      if (!d) return <div key={`pad-${i}`} className="calendar-month-cell pad"/>;
      const iso=toLocalISODate(d);
      const dayEvents=events.filter(e=> (e.when||"").slice(0,10)===iso);
      const isToday = iso===toLocalISODate(today);
      return <div key={iso} className={`calendar-month-cell ${isToday?"today":""}`} onClick={()=>openPicker(d)} style={{cursor:"pointer"}}><div className="cell-date">{d.getDate()}</div>{dayEvents.slice(0,3).map((e,j)=><div key={j} className={`calendar-event mini ${e.type.toLowerCase()}`}>{e.title}</div>)}{dayEvents.length>3 && <div className="more">+{dayEvents.length-3} more</div>}</div>
    })
  }</div></div>;
  return <><div className="list-heading"><div><p className="eyebrow">UNIFIED CALENDAR</p><h1>One gentle view of what&apos;s next.</h1></div><div className="segmented compact"><button className={view==="agenda"?"selected":""} onClick={()=>setView("agenda")}>Agenda</button><button className={view==="week"?"selected":""} onClick={()=>setView("week")}>Week</button><button className={view==="month"?"selected":""} onClick={()=>setView("month")}>Month</button></div></div>
  <div className="calendar-transition" style={{transition:"opacity 180ms ease, transform 180ms ease"}}>
    {view==="agenda" && renderAgenda()}
    {view==="week" && renderWeek()}
    {view==="month" && renderMonth()}
  </div>
  {picker && <div className="aura-modal-backdrop" onClick={()=>setPicker(null)}><div className="aura-modal" role="dialog" aria-modal="true" onClick={e=>e.stopPropagation()}><h3>{picker.iso}</h3><p>What would you like to create for this date?</p><div className="aura-modal-actions" style={{flexWrap:"wrap"}}><button className="primary" onClick={()=>{const iso=picker.iso; setPicker(null); onCreateNote&&onCreateNote(iso);}}>Add Note</button><button className="primary" onClick={()=>{const iso=picker.iso; setPicker(null); onCreateTask&&onCreateTask(iso);}}>Add Task</button><button className="primary" onClick={()=>{const iso=picker.iso; setPicker(null); onCreateReminder&&onCreateReminder(iso);}}>Add Reminder</button><button className="quiet-button" onClick={()=>setPicker(null)}>Cancel</button></div></div></div>}
  </>
}

function Activity({ items }) {
 return <><div className="list-heading"><div><p className="eyebrow">IMMUTABLE HISTORY</p><h1>Every change, accounted for.</h1></div></div><section className="glass-section activity-bounded"><div className="activity-scroll-inner">{items?.length ? items.map(item => <div className="activity-row" key={item.id}><span className="event-dot"/><div><b>{item.item_type} · {item.action.replace(/-/g," ")}</b><p>{item.detail || `Item ${item.item_id}`}</p></div><time>{dateText(item.created_at)}</time></div>) : <div className="empty large"><History/><h3>No activity yet</h3></div>}</div></section></>
}

export default function Workspace({ onReturn }) {
  const [page,setPage]=useState("dashboard"),[data,setData]=useState({}),[notes,setNotes]=useState([]),[folders,setFolders]=useState([]),[reminders,setReminders]=useState([]),[tasks,setTasks]=useState([]),[activity,setActivity]=useState([]),[showNote,setShowNote]=useState(false),[dark,setDark]=useState(true),[toast,setToast]=useState(""),[topQuery,setTopQuery]=useState(""),[topResults,setTopResults]=useState(null),[preselectedDate,setPreselectedDate]=useState(null),[noteInitialDate,setNoteInitialDate]=useState(null),[selectedNoteId,setSelectedNoteId]=useState(null);
  const topSearchRef = useRef(null);
 const load=useCallback(async()=>{
  try{
   const [d,n,r,t,a,f]=await Promise.all([request("/dashboard"),request("/notes"),request("/reminders"),request("/tasks"),request("/activity"), request("/folders").catch(()=>({items:[]} ))]);
   setData(d); setNotes(n.items); setReminders(r.items); setTasks(t.items); setActivity(a.items); setFolders(f.items||[]);
  } catch{ setToast("AURA is starting — workspace will connect when the local service is ready.");}
 },[]);
 useEffect(()=>{load();},[load]);

  const loadFolders = useCallback(async()=>{
   try { const f=await request("/folders"); setFolders(f.items||[]);} catch{}
  },[]);

  // Listen for backend reminder_due events via same WS as HUD (authoritative scheduler) — Windows notification only, no chat/toast
  useEffect(()=>{
    let ws;
    let closed = false;
    const connect = () => {
      try { ws = new WebSocket("ws://localhost:8000/ws"); } catch { return; }
      ws.onopen = () => { try { ws.send(JSON.stringify({type:"hud.hello", client:"workspace"})); } catch {} };
      ws.onmessage = (ev) => {
        try {
          const data = JSON.parse(ev.data);
          if (data.type === "agent_step" && data.step === "reminder_due") {
            const rems = data.data?.reminders || [];
            const list = rems.length ? rems : (data.data?.reminder_id ? [data.data] : []);
            // Refresh to move it to completed/archived (authoritative DB change already done)
            load();
            for (const r of list) {
              const txt = r.text || data.message || "Reminder";
              const rid = r.id || r.reminder_id || txt;
              const dedupeKey = `aura:reminder:notified:${rid}`;
              try {
                const last = localStorage.getItem(dedupeKey);
                if (last && Date.now() - parseInt(last,10) < 60000) continue;
                localStorage.setItem(dedupeKey, String(Date.now()));
              } catch {}
              try {
                if (typeof Notification !== "undefined") {
                  if (Notification.permission === "granted") {
                    new Notification("AURA Reminder", {body: txt});
                  } else if (Notification.permission !== "denied") {
                    Notification.requestPermission().then(p=>{ if(p==="granted") new Notification("AURA Reminder", {body: txt}); });
                  }
                }
              } catch {}
            }
          }
        } catch {}
      };
      ws.onclose = () => { if (!closed) setTimeout(connect, 4000); };
      ws.onerror = () => { try { ws.close(); } catch {} };
    };
    connect();
    return () => { closed = true; try { ws.close(); } catch {} };
  },[load]);

  useEffect(()=>{const handler=e=>{if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==="n"){e.preventDefault();setShowNote(true);} if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==="k"){ const notesActive = page==="notes"; if(!notesActive && topSearchRef.current){ e.preventDefault(); topSearchRef.current.focus(); }} };window.addEventListener("keydown",handler);return()=>window.removeEventListener("keydown",handler);},[page]);
  const refresh=async()=>{await load();setToast("Saved locally");setTimeout(()=>setToast(""),2500);};

  // top search: search workspace notes/activity/reminders — searches actual stored data
  const runTopSearch = useCallback(async (q)=>{
   const raw = q.trim();
   if (!raw) { setTopResults(null); return; }
   const needle = raw.toLowerCase();
   const terms = needle.split(/\s+/).filter(Boolean);
   const matchesHaystack = (haystack) => {
     const h = haystack.toLowerCase();
     return terms.every(t => h.includes(t));
   };
   try {
    const [n,a] = await Promise.all([request(`/notes?q=${encodeURIComponent(raw)}`), request(`/activity?q=${encodeURIComponent(raw)}&limit=20`) ]);
    const rFiltered = reminders.filter(r=>{
      let tags = "";
      try { const j = r.tags_json ? JSON.parse(r.tags_json) : []; tags = Array.isArray(j) ? j.join(" ") : String(j); } catch { tags = String(r.tags_json||""); }
      const haystack = [r.text, r.priority, r.recurrence, r.time_str, r.due_date, r.timezone, tags, r.detail||""].filter(Boolean).join(" ");
      return matchesHaystack(haystack);
    });
    const tFiltered = tasks.filter(t=>{
      let payloadStr = "";
      try { const p = JSON.parse(t.payload_json||"{}"); payloadStr = [p.message, p.instruction, p.url, p.workflow, p.info, p.title].filter(Boolean).join(" "); } catch { payloadStr = String(t.payload_json||""); }
      const haystack = [t.title, t.action_type, t.schedule, t.status, t.next_run, payloadStr].filter(Boolean).join(" ");
      return matchesHaystack(haystack);
    });
    // Fallback: if backend notes/activity returned empty but local notes would match, include local fallback (already from backend)
    setTopResults({ q: raw, notes: n.items, activity: a.items, reminders: rFiltered, tasks: tFiltered });
    if (!n.items.length && !a.items.length && !rFiltered.length && !tFiltered.length) setToast("No results");
   } catch(e){ setTopResults({ q: raw, notes: [], activity: [], reminders: [], tasks: [] }); }
  },[reminders, tasks]);

 const clearTopSearch = () => { setTopQuery(""); setTopResults(null); };

  // Reminder notifications: frontend timers are visual only — backend is authoritative for due detection/completion
  // Keep timers for immediate visual feedback, but dedupe via localStorage and use Windows notification only (no chat/toast)
  const notifiedRef = useRef(new Set());
  const reminderTimersRef = useRef([]);
  useEffect(()=>{
   // cleanup previous timers
   reminderTimersRef.current.forEach(id=>clearTimeout(id));
   reminderTimersRef.current=[];
   // request permission
   if (typeof Notification!=="undefined" && Notification.permission==="default") {
    Notification.requestPermission().catch(()=>{});
   }
   const now = Date.now();
   reminders.forEach(r=>{
    if (r.completed || r.dismissed) return;
    if (r.snoozed_until && new Date(r.snoozed_until).getTime() > now) {
     const snoozedTime = new Date(r.snoozed_until).getTime();
     const delay = snoozedTime - now;
     if (delay>0 && delay < 2147483647) {
      const id = setTimeout(()=>{
       const dedupeKey = `aura:reminder:notified:${r.id}`;
       try {
         const last = localStorage.getItem(dedupeKey);
         if (last && Date.now() - parseInt(last,10) < 60000) return;
       } catch {}
       if (notifiedRef.current.has(`snoozed-${r.id}-${r.snoozed_until}`)) return;
       notifiedRef.current.add(`snoozed-${r.id}-${r.snoozed_until}`);
       try { localStorage.setItem(dedupeKey, String(Date.now())); } catch {}
       const msg = r.text;
       try {
         if (typeof Notification !== "undefined") {
           if (Notification.permission === "granted") new Notification("AURA Reminder", {body: msg});
           else if (Notification.permission !== "denied") Notification.requestPermission().then(p=>{ if(p==="granted") new Notification("AURA Reminder", {body: msg}); });
         }
       } catch {}
      }, delay);
      reminderTimersRef.current.push(id);
     }
     return;
    }
    const due = parseTimeToDate(r.due_date, r.time_str);
    if (!due) return;
    const delay = due.getTime() - now;
    // only schedule future reminders within next 7 days, ignore far future duplicates
    if (delay <=0 || delay > 7*24*60*60*1000) return;
    const key=`${r.id}-${r.due_date}-${r.time_str}`;
    if (notifiedRef.current.has(key)) return;
    const dedupeKey = `aura:reminder:notified:${r.id}`;
    try {
      const last = localStorage.getItem(dedupeKey);
      if (last && Date.now() - parseInt(last,10) < 60000) return;
    } catch {}
    const id = setTimeout(()=>{
     if (notifiedRef.current.has(key)) return;
     notifiedRef.current.add(key);
     try { localStorage.setItem(dedupeKey, String(Date.now())); } catch {}
     const msg=r.text;
     try {
       if (typeof Notification !== "undefined") {
         if (Notification.permission === "granted") new Notification("AURA Reminder", {body: msg});
         else if (Notification.permission !== "denied") Notification.requestPermission().then(p=>{ if(p==="granted") new Notification("AURA Reminder", {body: msg}); });
       }
     } catch {}
    }, delay);
    reminderTimersRef.current.push(id);
   });
   return ()=> reminderTimersRef.current.forEach(id=>clearTimeout(id));
  },[reminders]);

 // Scheduled tasks scheduler: frontend timers for exact execution times
 const taskTimersRef = useRef([]);
 const taskFiredRef = useRef(new Set());
 useEffect(()=>{
  taskTimersRef.current.forEach(id=>clearTimeout(id));
  taskTimersRef.current=[];
  const now=Date.now();
  tasks.forEach(t=>{
   if (!t.enabled || !t.next_run) return;
   const next = new Date(t.next_run).getTime();
   if (isNaN(next)) return;
   const delay = next - now;
   if (delay<=0 || delay> 30*24*60*60*1000) return; // schedule only near future
   const key=`${t.id}-${t.next_run}`;
   if (taskFiredRef.current.has(key)) return;
   const id=setTimeout(async ()=>{
    if (taskFiredRef.current.has(key)) return;
    taskFiredRef.current.add(key);
    // trigger execution via backend run_due_tasks will also run, but we show notification now
    let payload={}; try{ payload=JSON.parse(t.payload_json||"{}"); }catch{}
    let body = t.title;
    if (t.action_type==="notification" && payload.message) body=payload.message;
    if (t.action_type==="open_url" && payload.url) {
     body=`Open: ${payload.url}`;
     // respect approved workflow safety: only localhost/file
     try { if (payload.url.startsWith("http://localhost")||payload.url.startsWith("https://localhost")||payload.url.startsWith("file:///")) window.open(payload.url,"_blank"); } catch {}
    }
    try {
     if (Notification && Notification.permission==="granted") new Notification("AURA Scheduled Task",{body});
     else setToast(body);
    } catch { setToast(body); }
    setToast(`Task: ${body}`); setTimeout(()=>setToast(""),4000);
    // also call backend to record execution if due (idempotent)
    try { await request(`/tasks/${t.id}/run`,{method:"POST"}); load(); } catch {}
   }, delay);
   taskTimersRef.current.push(id);
  });
  return ()=> taskTimersRef.current.forEach(id=>clearTimeout(id));
 },[tasks, load]);

 // polling for snoozed return and due tasks fallback
 useEffect(()=>{
  const id=setInterval(()=>{ load(); }, 60000);
  return ()=>clearInterval(id);
 },[load]);

  const contentMap = {
     dashboard:<Dashboard data={data} select={setPage}/>,
     notes:<Notes notes={notes} create={()=>{setNoteInitialDate(null); setShowNote(true);}} refresh={refresh} folders={folders} onFoldersRefresh={loadFolders} selectedNoteId={selectedNoteId} onSelectedNoteIdChange={setSelectedNoteId} />,
     reminders:<Reminders items={reminders} refresh={refresh} onToast={(m)=>{setToast(m); setTimeout(()=>setToast(""),2500);}} initialDate={preselectedDate} />,
     tasks:<Tasks items={tasks} refresh={refresh} onToast={(m)=>{setToast(m); setTimeout(()=>setToast(""),3500);}} initialDate={preselectedDate} />,
     calendar:<Calendar reminders={reminders} tasks={tasks} onCreateNote={(iso)=>{setNoteInitialDate(iso); setShowNote(true); setPage("notes");}} onCreateReminder={(iso)=>{setPreselectedDate(iso); setPage("reminders");}} onCreateTask={(iso)=>{setPreselectedDate(iso); setPage("tasks");}} />,
     activity:<Activity items={activity}/>
   };
  const content = topResults ? (
   <div className="search-results">
    <div className="search-results-head"><h2>Results for "{topResults.q}"</h2><button className="quiet-button" onClick={clearTopSearch}>Clear</button></div>
    {topResults.notes.length===0 && topResults.reminders.length===0 && topResults.tasks.length===0 && topResults.activity.length===0 ? <div className="empty large"><Search/><p>No results found</p></div> : <>
     {topResults.notes.length>0 && <section><h3>NOTES</h3>{topResults.notes.map(n=> <div key={n.id} className="search-hit" onClick={()=>{setSelectedNoteId(n.id); setPage("notes"); clearTopSearch();}}><b>{n.title}</b><p>{n.body?.slice(0,120)}</p></div>)}</section>}
     {topResults.reminders.length>0 && <section><h3>REMINDERS</h3>{topResults.reminders.map(r=> <div key={r.id} className="search-hit" onClick={()=>{setPage("reminders"); clearTopSearch();}}><b>{r.text}</b><p>{r.due_date} {r.time_str} · {r.priority}</p></div>)}</section>}
     {topResults.tasks.length>0 && <section><h3>TASKS</h3>{topResults.tasks.map(t=> { let p={}; try{ p=JSON.parse(t.payload_json||"{}"); }catch{} const preview=(p.message||p.instruction||"").split("\n")[0].substring(0,60); return <div key={t.id} className="search-hit" onClick={()=>{setPage("tasks"); clearTopSearch();}}><b>{t.title}</b><p>{t.action_type} · {preview}</p></div> })}</section>}
     {topResults.activity.length>0 && <section><h3>ACTIVITY</h3>{topResults.activity.map(a=> <div key={a.id} className="search-hit" onClick={()=>{setPage("activity"); clearTopSearch();}}><b>{a.action}</b><p>{a.detail||a.item_type}</p></div>)}</section>}
    </>}
   </div>
  ) : contentMap[page];

   return <main className={`aura-workspace ${dark?"dark":"light"}`}><aside className="workspace-sidebar"><div className="brand"><div className="brand-mark"><img src="/flora.png" alt="Flora" style={{width:"100%",height:"100%",objectFit:"cover",borderRadius:10}} /></div><span>AURA</span></div><button className="quick-capture" onClick={()=>setShowNote(true)}><Plus/> Quick capture</button><nav>{nav.map(([id,Icon,label])=><button key={id} className={page===id?"active":""} onClick={()=>{setPage(id); clearTopSearch();}}><Icon/><span>{label}</span>{id==="reminders"&&data.reminders_today?<em>{data.reminders_today}</em>:null}</button>)}</nav><div className="sidebar-bottom"><button onClick={()=>setDark(!dark)}><Settings2/> {dark?"Dark appearance":"Light appearance"}</button></div></aside><section className="workspace-main"><header className="workspace-topbar"><div className="command-search" style={{cursor:"text"}}><Search/><input ref={topSearchRef} value={topQuery} onChange={e=>{const v=e.target.value; setTopQuery(v); if(!v.trim()) setTopResults(null);}} onKeyDown={e=>{ if(e.key==="Enter"){ runTopSearch(topQuery); } if(e.key==="Escape"){ clearTopSearch(); }}} placeholder="Search your workspace" style={{flex:1, border:"none", background:"transparent", outline:"none", color:"inherit", font:"inherit"}}/>{topQuery && <button className="quiet-button" style={{marginLeft:8}} onClick={clearTopSearch}>✕</button>}</div><div className="top-controls"><button className="icon-button" onClick={()=>setPage("reminders")} aria-label="Reminders"><Bell/></button><button className="aura-swap-btn" onClick={onReturn} aria-label="Return to AURA HUD" title="Return to AURA HUD"><img src="/swap.png" alt="Swap" /></button></div></header><div className="workspace-scroll"><div className="workspace-content-anim" key={page + (topResults? "-search":"")}>{content}</div></div></section>{showNote&&<NewNote onClose={()=>{setShowNote(false); setNoteInitialDate(null);}} onCreated={refresh} initialDate={noteInitialDate} />} {toast&&<div className="workspace-toast">{toast}</div>}</main>
}
