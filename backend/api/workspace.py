"""Local Notes, Reminders, and Automations workspace API.

The original ``reminders`` table remains the compatibility contract for the
Secretary skill.  New reminder fields live in a companion table keyed by the
legacy id, so upgrades never invalidate existing rows or callers.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from memory.reminders import DB_PATH, ReminderService

router = APIRouter(prefix="/workspace", tags=["workspace"])


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def migrate() -> None:
    """Idempotent local schema migration, safe beside the legacy store."""
    ReminderService()  # guarantees the pre-existing table first
    with db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS workspace_folders (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, color TEXT DEFAULT '#7c8cff', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS workspace_notes (
          id INTEGER PRIMARY KEY, title TEXT NOT NULL DEFAULT 'Untitled note', body TEXT NOT NULL DEFAULT '',
          folder_id INTEGER REFERENCES workspace_folders(id), color TEXT DEFAULT '#7c8cff', pinned INTEGER DEFAULT 0,
          favorite INTEGER DEFAULT 0, archived_at TEXT, deleted_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS workspace_tags (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, color TEXT DEFAULT '#7c8cff');
        CREATE TABLE IF NOT EXISTS workspace_note_tags (note_id INTEGER REFERENCES workspace_notes(id), tag_id INTEGER REFERENCES workspace_tags(id), PRIMARY KEY(note_id, tag_id));
        CREATE TABLE IF NOT EXISTS workspace_attachments (
          id INTEGER PRIMARY KEY, note_id INTEGER NOT NULL REFERENCES workspace_notes(id), name TEXT NOT NULL,
          url TEXT, mime_type TEXT, ocr_text TEXT DEFAULT '', ocr_status TEXT DEFAULT 'pending', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS workspace_reminder_meta (
          reminder_id INTEGER PRIMARY KEY REFERENCES reminders(id), timezone TEXT DEFAULT 'UTC', priority TEXT DEFAULT 'normal',
          note_id INTEGER REFERENCES workspace_notes(id), tags_json TEXT DEFAULT '[]', recurrence TEXT, due_window_minutes INTEGER,
          dismissed INTEGER DEFAULT 0, snoozed_until TEXT, completed_at TEXT, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS workspace_scheduled_tasks (
          id INTEGER PRIMARY KEY, title TEXT NOT NULL, action_type TEXT NOT NULL DEFAULT 'notification', payload_json TEXT DEFAULT '{}',
          schedule TEXT NOT NULL, next_run TEXT, last_run TEXT, enabled INTEGER DEFAULT 1, retry_count INTEGER DEFAULT 0,
          retry_limit INTEGER DEFAULT 0, status TEXT DEFAULT 'ready', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS workspace_task_runs (
          id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES workspace_scheduled_tasks(id), ran_at TEXT NOT NULL,
          outcome TEXT NOT NULL, detail TEXT, next_run TEXT);
        CREATE TABLE IF NOT EXISTS workspace_activity (
          id INTEGER PRIMARY KEY, item_type TEXT NOT NULL, item_id TEXT NOT NULL, action TEXT NOT NULL,
          detail TEXT, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS workspace_preferences (
          key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
        """)


def row(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row else None


def activity(kind: str, item_id: int | str, action: str, detail: str = "") -> None:
    with db() as conn:
        conn.execute("INSERT INTO workspace_activity(item_type,item_id,action,detail,created_at) VALUES(?,?,?,?,?)", (kind, str(item_id), action, detail, now()))


def emit(request: Request, event: str, message: str, **data: object) -> None:
    orchestrator = getattr(request.app.state, "orchestrator", None)
    if orchestrator:
        orchestrator.events.emit(event, message, route="workspace", data=data)


def notes_query(include_deleted: bool = False) -> str:
    deleted = "" if include_deleted else "AND n.deleted_at IS NULL"
    return f"""SELECT n.*, f.name AS folder_name, COALESCE(group_concat(t.name, ','), '') AS tags
        FROM workspace_notes n LEFT JOIN workspace_folders f ON f.id=n.folder_id
        LEFT JOIN workspace_note_tags nt ON nt.note_id=n.id LEFT JOIN workspace_tags t ON t.id=nt.tag_id
        WHERE 1=1 {deleted} GROUP BY n.id"""


class NoteIn(BaseModel):
    title: str = Field(default="Untitled note", max_length=240)
    body: str = ""
    folder_id: Optional[int] = None
    color: str = "#7c8cff"
    tags: list[str] = []


class ReminderIn(BaseModel):
    text: str = Field(min_length=1, max_length=400)
    due_date: str
    time_str: str = ""
    timezone: str = "UTC"
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    note_id: Optional[int] = None
    tags: list[str] = []
    recurrence: Optional[str] = None
    due_window_minutes: Optional[int] = Field(default=None, ge=0, le=10080)


def _compute_next_run(schedule: str, payload: dict) -> Optional[str]:
    """Calculate next execution time from schedule + payload hour/minute/weekday/day.
    Uses local system timezone, handles DST via astimezone conversion.
    Returns UTC isoformat for storage/comparison."""
    try:
        if payload is None:
            payload = {}
        # ISO datetime passed directly (e.g. 2026-09-07T09:00:00)
        if "T" in schedule:
            try:
                dt = datetime.fromisoformat(schedule.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc).isoformat()
            except Exception:
                pass
        hour = int(payload.get("hour", 9)) if payload.get("hour") is not None else 9
        minute = int(payload.get("minute", 0)) if payload.get("minute") is not None else 0
        hour = max(0, min(23, hour)); minute = max(0, min(59, minute))
        local_now = datetime.now(timezone.utc).astimezone()
        if schedule == "daily":
            cand = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if cand <= local_now:
                cand += timedelta(days=1)
            return cand.astimezone(timezone.utc).isoformat()
        elif schedule == "weekly":
            raw_wd = payload.get("weekday", payload.get("weekday_int", 0))
            try:
                wd = int(raw_wd)
            except Exception:
                m = {"monday":0,"tuesday":1,"wednesday":2,"thursday":3,"friday":4,"saturday":5,"sunday":6}
                wd = m.get(str(raw_wd).lower(), 0)
            wd = max(0, min(6, wd))
            cand = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            days_ahead = (wd - cand.weekday()) % 7
            if days_ahead == 0 and cand <= local_now:
                days_ahead = 7
            cand += timedelta(days=days_ahead)
            return cand.astimezone(timezone.utc).isoformat()
        elif schedule == "monthly":
            try:
                day = int(payload.get("day", 15))
            except Exception:
                day = 15
            day = max(1, min(31, day))
            import calendar as _cal
            cand = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            # try current month
            last = _cal.monthrange(cand.year, cand.month)[1]
            cd = min(day, last)
            cand = cand.replace(day=cd)
            if cand <= local_now:
                y = cand.year + (cand.month // 12)
                mth = cand.month % 12 + 1
                last = _cal.monthrange(y, mth)[1]
                cd = min(day, last)
                cand = cand.replace(year=y, month=mth, day=cd)
            return cand.astimezone(timezone.utc).isoformat()
        else:
            # unknown schedule, treat as daily
            cand = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if cand <= local_now:
                cand += timedelta(days=1)
            return cand.astimezone(timezone.utc).isoformat()
    except Exception:
        return None


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    action_type: Literal["notification", "open_url", "workflow", "daily_briefing"] = "notification"
    payload: dict = {}
    schedule: str = Field(description="ISO datetime or daily/weekly/monthly")
    next_run: Optional[str] = None
    retry_limit: int = Field(default=0, ge=0, le=5)


class PreferenceIn(BaseModel):
    value: dict


class AttachmentIn(BaseModel):
    name: str = Field(min_length=1, max_length=240)
    url: Optional[str] = None
    mime_type: Optional[str] = None


@router.get("/folders")
def list_folders():
    migrate()
    with db() as conn:
        rows = conn.execute("SELECT f.*,count(n.id) AS note_count FROM workspace_folders f LEFT JOIN workspace_notes n ON n.folder_id=f.id AND n.deleted_at IS NULL GROUP BY f.id ORDER BY f.name").fetchall()
    return {"items": [dict(x) for x in rows]}


@router.post("/folders", status_code=201)
def create_folder(name: str, color: str = "#7c8cff"):
    migrate()
    with db() as conn:
        try: cur = conn.execute("INSERT INTO workspace_folders(name,color,created_at) VALUES(?,?,?)", (name.strip(), color, now()))
        except sqlite3.IntegrityError: raise HTTPException(409, "A folder with that name already exists")
    return {"id": cur.lastrowid}


@router.get("/dashboard")
def dashboard():
    migrate()
    today = datetime.now().date().isoformat()
    with db() as conn:
        notes = conn.execute("SELECT count(*) FROM workspace_notes WHERE deleted_at IS NULL AND archived_at IS NULL").fetchone()[0]
        due = conn.execute("SELECT count(*) FROM reminders WHERE completed=0 AND due_date=?", (today,)).fetchone()[0]
        overdue = conn.execute("SELECT count(*) FROM reminders WHERE completed=0 AND due_date<?", (today,)).fetchone()[0]
        task = conn.execute("SELECT title,next_run FROM workspace_scheduled_tasks WHERE enabled=1 ORDER BY next_run LIMIT 1").fetchone()
        activity_rows = conn.execute("SELECT * FROM workspace_activity ORDER BY id DESC LIMIT 8").fetchall()
    return {"notes_count": notes, "reminders_today": due, "overdue": overdue, "next_task": row(task), "recent_activity": [dict(x) for x in activity_rows]}


@router.get("/notes")
def list_notes(q: str = "", folder_id: Optional[int] = None, favorite: Optional[bool] = None, archived: Optional[bool] = None, limit: int = 80, offset: int = 0):
    migrate()
    q = (q or "").strip()
    sql, args = notes_query(), []
    if q:
        sql += " HAVING LOWER(n.title || ' ' || n.body || ' ' || COALESCE(group_concat(t.name, ','), '')) LIKE LOWER(?)"; args.append(f"%{q}%")
    else: sql += " HAVING 1=1"
    if folder_id is not None: sql += " AND n.folder_id=?"; args.append(folder_id)
    if favorite is not None: sql += " AND n.favorite=?"; args.append(int(favorite))
    if archived is not None: sql += " AND (n.archived_at IS NOT NULL)=?"; args.append(int(archived))
    sql += " ORDER BY n.pinned DESC,n.updated_at DESC LIMIT ? OFFSET ?"; args += [min(limit, 200), max(offset, 0)]
    with db() as conn: rows = conn.execute(sql, args).fetchall()
    return {"items": [dict(x) for x in rows], "exact_search": bool(q), "semantic_search_available": False}


@router.post("/notes", status_code=201)
def create_note(payload: NoteIn, request: Request):
    migrate(); stamp = now()
    with db() as conn:
        cur = conn.execute("INSERT INTO workspace_notes(title,body,folder_id,color,created_at,updated_at) VALUES(?,?,?,?,?,?)", (payload.title, payload.body, payload.folder_id, payload.color, stamp, stamp))
        note_id = cur.lastrowid
        for tag in payload.tags:
            conn.execute("INSERT OR IGNORE INTO workspace_tags(name) VALUES(?)", (tag.strip(),))
            conn.execute("INSERT OR IGNORE INTO workspace_note_tags(note_id,tag_id) SELECT ?,id FROM workspace_tags WHERE name=?", (note_id, tag.strip()))
    activity("note", note_id, "created", payload.title); emit(request, "workspace.note", "Note created", id=note_id)
    return {"id": note_id}


@router.patch("/notes/{note_id}")
def update_note(note_id: int, payload: NoteIn, request: Request):
    migrate()
    with db() as conn:
        if not conn.execute("SELECT 1 FROM workspace_notes WHERE id=?", (note_id,)).fetchone(): raise HTTPException(404, "Note not found")
        conn.execute("UPDATE workspace_notes SET title=?,body=?,folder_id=?,color=?,updated_at=? WHERE id=?", (payload.title, payload.body, payload.folder_id, payload.color, now(), note_id))
        conn.execute("DELETE FROM workspace_note_tags WHERE note_id=?", (note_id,))
        for tag in payload.tags:
            conn.execute("INSERT OR IGNORE INTO workspace_tags(name) VALUES(?)", (tag.strip(),)); conn.execute("INSERT OR IGNORE INTO workspace_note_tags(note_id,tag_id) SELECT ?,id FROM workspace_tags WHERE name=?", (note_id, tag.strip()))
    activity("note", note_id, "edited"); emit(request, "workspace.note", "Note saved", id=note_id); return {"id": note_id}


@router.post("/notes/{note_id}/actions/{action}")
def note_action(note_id: int, action: Literal["archive", "restore", "duplicate", "pin", "favorite", "delete", "permanent-delete"], request: Request):
    migrate()
    with db() as conn:
        note = conn.execute("SELECT * FROM workspace_notes WHERE id=?", (note_id,)).fetchone()
        if not note: raise HTTPException(404, "Note not found")
        if action == "duplicate":
            cur = conn.execute("INSERT INTO workspace_notes(title,body,folder_id,color,pinned,favorite,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)", (f"{note['title']} copy",note['body'],note['folder_id'],note['color'],0,note['favorite'],now(),now())); result = cur.lastrowid
        elif action == "permanent-delete": conn.execute("DELETE FROM workspace_notes WHERE id=?", (note_id,)); result = note_id
        elif action == "archive": conn.execute("UPDATE workspace_notes SET archived_at=?,updated_at=? WHERE id=?", (now(),now(),note_id)); result = note_id
        elif action == "restore": conn.execute("UPDATE workspace_notes SET archived_at=NULL,deleted_at=NULL,updated_at=? WHERE id=?", (now(),note_id)); result = note_id
        elif action == "delete": conn.execute("UPDATE workspace_notes SET deleted_at=?,updated_at=? WHERE id=?", (now(),now(),note_id)); result = note_id
        else: conn.execute(f"UPDATE workspace_notes SET {action} = 1 - {action}, updated_at=? WHERE id=?", (now(),note_id)); result = note_id
    activity("note", result, action); emit(request, "workspace.note", f"Note {action}", id=result); return {"id": result, "action": action}


@router.post("/notes/{note_id}/to-reminder")
def note_to_reminder(note_id: int, payload: ReminderIn, request: Request):
    payload.note_id = note_id
    return create_reminder(payload, request)


@router.post("/notes/{note_id}/ocr")
def update_ocr(note_id: int, text: str, request: Request):
    migrate()
    with db() as conn: conn.execute("UPDATE workspace_attachments SET ocr_text=?,ocr_status='complete' WHERE note_id=?", (text, note_id))
    activity("note", note_id, "ocr_updated"); emit(request, "workspace.note", "OCR text updated", id=note_id); return {"id": note_id, "status": "complete"}


@router.post("/notes/{note_id}/attachments", status_code=201)
def attach_note(note_id: int, payload: AttachmentIn, request: Request):
    """Registers a local attachment; upload/OCR workers may fill its text later."""
    migrate()
    with db() as conn:
        if not conn.execute("SELECT 1 FROM workspace_notes WHERE id=?", (note_id,)).fetchone(): raise HTTPException(404, "Note not found")
        cur = conn.execute("INSERT INTO workspace_attachments(note_id,name,url,mime_type,created_at) VALUES(?,?,?,?,?)", (note_id, payload.name, payload.url, payload.mime_type, now()))
    activity("note", note_id, "attachment_added", payload.name); emit(request, "workspace.note", "Attachment added", id=note_id)
    return {"id": cur.lastrowid, "ocr_status": "pending"}


@router.post("/notes/suggestions")
def note_suggestions(body: str):
    words = [x.strip(".,!? #").lower() for x in body.split() if len(x.strip(".,!? #")) > 5]
    return {"summary": (body[:220] + "…") if len(body) > 220 else body, "suggested_tags": list(dict.fromkeys(words))[:4], "requires_acceptance": True}


@router.get("/reminders")
def list_workspace_reminders(view: str = "all"):
    migrate(); today = datetime.now().date().isoformat()
    where = {"today":"r.due_date=?", "upcoming":"r.due_date>? AND r.completed=0", "overdue":"r.due_date<? AND r.completed=0", "completed":"r.completed=1", "all":"1=1"}.get(view)
    if where is None: raise HTTPException(400, "Unknown reminder view")
    args = [today] if view == "today" else [today] if view == "upcoming" else [today] if view == "overdue" else []
    with db() as conn:
        rows = conn.execute(f"SELECT r.*,m.timezone,m.priority,m.note_id,m.tags_json,m.recurrence,m.due_window_minutes,m.dismissed,m.snoozed_until,m.completed_at FROM reminders r LEFT JOIN workspace_reminder_meta m ON m.reminder_id=r.id WHERE {where} ORDER BY r.due_date,r.time_str", args).fetchall()
    return {"items": [dict(x) for x in rows]}


@router.post("/reminders/parse")
def parse_reminder(text: str):
    """Conservative local parsing preview. Saving always remains a separate action."""
    import re
    today = datetime.now().date()
    lowered = text.lower()
    due = today
    if "tomorrow" in lowered: due = today + timedelta(days=1)
    elif "next week" in lowered: due = today + timedelta(days=7)
    time_match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", lowered)
    time_str = ""
    if time_match:
        time_str = f"{time_match.group(1)}:{time_match.group(2) or '00'} {time_match.group(3).upper()}"
    title = re.sub(r"^remind me to\s+", "", text, flags=re.I).strip()
    return {"text": title, "due_date": due.isoformat(), "time_str": time_str, "timezone": "UTC", "requires_confirmation": True}


@router.post("/reminders", status_code=201)
def create_reminder(payload: ReminderIn, request: Request):
    migrate()
    with db() as conn:
        existed = conn.execute("SELECT id FROM reminders WHERE completed=0 AND text=? AND due_date=? AND time_str=?", (payload.text, payload.due_date, payload.time_str)).fetchone() is not None
    service = ReminderService(); item = service.create_reminder(payload.text, payload.due_date, payload.time_str)
    with db() as conn: conn.execute("INSERT OR REPLACE INTO workspace_reminder_meta(reminder_id,timezone,priority,note_id,tags_json,recurrence,due_window_minutes,updated_at) VALUES(?,?,?,?,?,?,?,?)", (item.id,payload.timezone,payload.priority,payload.note_id,json.dumps(payload.tags),payload.recurrence,payload.due_window_minutes,now()))
    activity("reminder", item.id, "deduplicated" if existed else "created", payload.text); emit(request,"workspace.reminder","Reminder saved",id=item.id)
    return {"id": item.id, "deduplicated": existed}


@router.post("/reminders/{reminder_id}/{action}")
def reminder_action(reminder_id: int, action: Literal["complete", "reopen", "dismiss", "delete", "snooze"], request: Request, minutes: int = 10):
    migrate()
    with db() as conn:
        original = conn.execute("SELECT * FROM reminders WHERE id=?", (reminder_id,)).fetchone()
        if not original: raise HTTPException(404, "Reminder not found")
        if action == "complete" or action == "delete": conn.execute("UPDATE reminders SET completed=1 WHERE id=?", (reminder_id,)); conn.execute("UPDATE workspace_reminder_meta SET completed_at=?,updated_at=? WHERE reminder_id=?", (now(),now(),reminder_id))
        elif action == "reopen": conn.execute("UPDATE reminders SET completed=0 WHERE id=?", (reminder_id,)); conn.execute("UPDATE workspace_reminder_meta SET completed_at=NULL,dismissed=0,updated_at=? WHERE reminder_id=?", (now(),reminder_id))
        elif action == "dismiss": conn.execute("INSERT OR IGNORE INTO workspace_reminder_meta(reminder_id,updated_at) VALUES(?,?)", (reminder_id,now())); conn.execute("UPDATE workspace_reminder_meta SET dismissed=1,updated_at=? WHERE reminder_id=?", (now(),reminder_id))
        else:
            snooze = (datetime.now(timezone.utc)+timedelta(minutes=max(1,min(minutes,10080)))).isoformat(); conn.execute("INSERT OR IGNORE INTO workspace_reminder_meta(reminder_id,updated_at) VALUES(?,?)", (reminder_id,now())); conn.execute("UPDATE workspace_reminder_meta SET snoozed_until=?,dismissed=0,updated_at=? WHERE reminder_id=?", (snooze,now(),reminder_id))
    activity("reminder",reminder_id,action); emit(request,"workspace.reminder",f"Reminder {action}",id=reminder_id); return {"id":reminder_id,"action":action}


@router.get("/tasks")
def list_tasks():
    migrate()
    with db() as conn: rows=conn.execute("SELECT * FROM workspace_scheduled_tasks ORDER BY enabled DESC,next_run").fetchall()
    return {"items":[dict(x) for x in rows]}


@router.post("/tasks", status_code=201)
def create_task(payload: TaskIn, request: Request):
    migrate(); stamp=now()
    # compute next_run from schedule + payload hour/minute/weekday/day if not explicitly provided
    next_run = payload.next_run
    if not next_run:
        if "T" in payload.schedule:
            next_run = payload.schedule
        else:
            next_run = _compute_next_run(payload.schedule, payload.payload)
    if payload.action_type == "open_url":
        url = str(payload.payload.get("url", ""))
        if not (url.startswith("http://localhost") or url.startswith("https://localhost") or url.startswith("file:///")):
            raise HTTPException(400, "Only local URLs are allowed for scheduled tasks")
    with db() as conn: cur=conn.execute("INSERT INTO workspace_scheduled_tasks(title,action_type,payload_json,schedule,next_run,retry_limit,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",(payload.title,payload.action_type,json.dumps(payload.payload),payload.schedule,next_run,payload.retry_limit,stamp,stamp)); task_id=cur.lastrowid
    activity("task",task_id,"created",payload.title); emit(request,"workspace.task","Scheduled task created",id=task_id); return {"id":task_id, "next_run": next_run}


@router.post("/tasks/{task_id}/{action}")
def task_action(task_id:int, action:Literal["enable","disable","run"], request:Request):
    migrate()
    with db() as conn:
        task=conn.execute("SELECT * FROM workspace_scheduled_tasks WHERE id=?",(task_id,)).fetchone()
        if not task: raise HTTPException(404,"Task not found")
        if action == "run":
            # recompute next_run for recurring schedules so manual run also advances schedule
            payload = {}
            try: payload = json.loads(task["payload_json"] or "{}")
            except Exception: payload = {}
            new_next = _compute_next_run(task["schedule"], payload)
            conn.execute("INSERT INTO workspace_task_runs(task_id,ran_at,outcome,detail,next_run) VALUES(?,?,?,?,?)",(task_id,now(),"success","Manually run",new_next or task["next_run"]))
            conn.execute("UPDATE workspace_scheduled_tasks SET last_run=?,next_run=?,status='success',updated_at=? WHERE id=?",(now(),new_next or task["next_run"],now(),task_id))
        else: conn.execute("UPDATE workspace_scheduled_tasks SET enabled=?,updated_at=? WHERE id=?",(int(action=="enable"),now(),task_id))
    activity("task",task_id,action); emit(request,"workspace.task",f"Task {action}",id=task_id)
    # return updated task for frontend
    with db() as conn:
        updated = conn.execute("SELECT * FROM workspace_scheduled_tasks WHERE id=?", (task_id,)).fetchone()
    return {"id":task_id,"action":action, "task": dict(updated) if updated else None}


@router.patch("/tasks/{task_id}")
def update_task(task_id:int, payload: TaskIn, request:Request):
    migrate()
    with db() as conn:
        existing = conn.execute("SELECT * FROM workspace_scheduled_tasks WHERE id=?", (task_id,)).fetchone()
        if not existing: raise HTTPException(404,"Task not found")
        if payload.action_type == "open_url":
            url = str(payload.payload.get("url",""))
            if not (url.startswith("http://localhost") or url.startswith("https://localhost") or url.startswith("file:///")):
                raise HTTPException(400,"Only local URLs are allowed for scheduled tasks")
        next_run = payload.next_run or _compute_next_run(payload.schedule, payload.payload)
        conn.execute("UPDATE workspace_scheduled_tasks SET title=?,action_type=?,payload_json=?,schedule=?,next_run=?,retry_limit=?,updated_at=? WHERE id=?",
            (payload.title, payload.action_type, json.dumps(payload.payload), payload.schedule, next_run, payload.retry_limit, now(), task_id))
    activity("task",task_id,"edited",payload.title); emit(request,"workspace.task","Scheduled task updated",id=task_id)
    with db() as conn:
        updated = conn.execute("SELECT * FROM workspace_scheduled_tasks WHERE id=?", (task_id,)).fetchone()
    return {"id":task_id, "task": dict(updated) if updated else None}


@router.delete("/tasks/{task_id}")
def delete_task(task_id:int, request:Request):
    migrate()
    with db() as conn:
        task = conn.execute("SELECT * FROM workspace_scheduled_tasks WHERE id=?", (task_id,)).fetchone()
        if not task: raise HTTPException(404,"Task not found")
        conn.execute("DELETE FROM workspace_scheduled_tasks WHERE id=?", (task_id,))
        conn.execute("DELETE FROM workspace_task_runs WHERE task_id=?", (task_id,))
    activity("task",task_id,"deleted"); emit(request,"workspace.task","Scheduled task deleted",id=task_id)
    return {"id":task_id, "deleted": True}


@router.get("/activity")
def list_activity(q:str="", limit:int=100):
    migrate()
    q = (q or "").strip()
    with db() as conn: rows=conn.execute("SELECT * FROM workspace_activity WHERE LOWER(detail) LIKE LOWER(?) OR LOWER(action) LIKE LOWER(?) ORDER BY id DESC LIMIT ?",(f"%{q}%",f"%{q}%",min(limit,300))).fetchall()
    return {"items":[dict(x) for x in rows]}


@router.get("/preferences/{key}")
def get_preference(key:str):
    migrate()
    with db() as conn: value=conn.execute("SELECT value FROM workspace_preferences WHERE key=?",(key,)).fetchone()
    return json.loads(value[0]) if value else {"enabled":True,"quiet_hours":{"start":"22:00","end":"07:00"}}


@router.put("/preferences/{key}")
def set_preference(key:str,payload:PreferenceIn,request:Request):
    migrate()
    with db() as conn: conn.execute("INSERT OR REPLACE INTO workspace_preferences(key,value,updated_at) VALUES(?,?,?)",(key,json.dumps(payload.value),now()))
    activity("preference",key,"updated"); emit(request,"workspace.preference","Settings updated",key=key); return payload.value


def run_due_tasks(request: Request) -> int:
    """Durable scheduler hook: state stays in SQLite across process restarts."""
    migrate(); stamp=now(); count=0
    activities: list[tuple[int, str]] = []
    events: list[tuple[int, str]] = []
    with db() as conn:
        tasks=conn.execute("SELECT * FROM workspace_scheduled_tasks WHERE enabled=1 AND next_run IS NOT NULL AND next_run<=?",(stamp,)).fetchall()
        for task in tasks:
            schedule=task["schedule"]
            try:
                payload = json.loads(task["payload_json"] or "{}")
            except Exception:
                payload = {}
            future=_compute_next_run(schedule, payload)
            # prevent tight loop if compute returns past time (DST edge) — push at least 1 min forward
            try:
                if future and future <= stamp:
                    future = (datetime.fromisoformat(future.replace("Z","+00:00")) + timedelta(minutes=1)).isoformat()
            except Exception:
                pass
            conn.execute("INSERT INTO workspace_task_runs(task_id,ran_at,outcome,detail,next_run) VALUES(?,?,?,?,?)",(task["id"],stamp,"success",f"{task['action_type']} dispatched",future))
            conn.execute("UPDATE workspace_scheduled_tasks SET last_run=?,next_run=?,status='success',updated_at=? WHERE id=?",(stamp,future,stamp,task["id"])); count+=1
            activities.append((task["id"], task["title"]))
            events.append((task["id"], task["title"]))
    for task_id, title in activities:
        activity("task", task_id, "run", title)
    for task_id, title in events:
        emit(request, "workspace.task", "Scheduled task completed", id=task_id, title=title)
    return count
