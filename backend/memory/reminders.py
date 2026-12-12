"""
memory/reminders.py

Persistent reminder/task store backing the Secretary skill's
reminder_add / reminder_list / reminder_complete tools.

Uses SQLite rather than the FAISS vector store because reminders need
exact-match, date-ordered querying, not semantic similarity search.
Lives alongside the existing FAISS files in store/.

ReminderService is the single entry point for all reminder operations.
Tools must call ReminderService — never access storage functions directly.
"""

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, date, timezone, timedelta
from pathlib import Path
from typing import List, Optional
import re
import zoneinfo

DB_PATH = Path(__file__).parent.parent / "store" / "reminders.db"


@dataclass
class Reminder:
    id: int
    text: str
    due_date: str  # ISO format YYYY-MM-DD
    time_str: str  # e.g. "8:00 AM" or ""
    created_at: str
    completed: bool


@contextmanager
def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                due_date TEXT NOT NULL,
                time_str TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                completed INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        # SQLite doesn't have a clean "add column if not exists", so
        # introspect the table columns and add only what's missing.
        cols = {row[1] for row in conn.execute("PRAGMA table_info(reminders)").fetchall()}
        if "time_str" not in cols:
            conn.execute("ALTER TABLE reminders ADD COLUMN time_str TEXT NOT NULL DEFAULT ''")
            conn.commit()


def add_reminder(text: str, due_date: str, time_str: str = "") -> Reminder:
    """due_date must be ISO format 'YYYY-MM-DD'. time_str is optional, e.g. '8:00 AM'.

    Duplicate guard: if an *active* (non-completed) reminder already exists
    with the exact same text/due_date/time_str, that existing row is
    returned instead of inserting a new one. This is defense-in-depth
    against a single user turn producing two identical rows — e.g. the
    orchestrator's planner occasionally emitting the same skill step twice
    for one message, which would otherwise call this function twice with
    identical arguments for what the user only asked for once.
    """
    datetime.strptime(due_date, "%Y-%m-%d")  # raises ValueError if malformed
    with _connect() as conn:
        existing = conn.execute(
            "SELECT * FROM reminders WHERE completed = 0 AND text = ? AND due_date = ? AND time_str = ?",
            (text, due_date, time_str),
        ).fetchone()
        if existing is not None:
            print(
                f"REMINDER STORE\n\nACTION:\nCREATE (deduped)\n\n"
                f"STORAGE:\n{DB_PATH}\n\n"
                f"Existing active reminder with the same text/due_date/time_str "
                f"already exists (id={existing['id']}) — returning it instead of "
                f"inserting a duplicate.",
                flush=True,
            )
            return _row_to_reminder(existing)

        created_at = datetime.utcnow().isoformat()
        cur = conn.execute(
            "INSERT INTO reminders (text, due_date, time_str, created_at, completed) "
            "VALUES (?, ?, ?, ?, 0)",
            (text, due_date, time_str, created_at),
        )
        return Reminder(
            id=cur.lastrowid,
            text=text,
            due_date=due_date,
            time_str=time_str,
            created_at=created_at,
            completed=False,
        )


def list_reminders(include_completed: bool = False) -> List[Reminder]:
    with _connect() as conn:
        query = "SELECT * FROM reminders"
        if not include_completed:
            query += " WHERE completed = 0"
        query += " ORDER BY due_date ASC"
        rows = conn.execute(query).fetchall()
        return [_row_to_reminder(r) for r in rows]


def _parse_time_str(time_str: str) -> tuple[int, int]:
    """Parse time_str like '16:23', '4:23 PM', '16:23:00' into (hour, minute)."""
    import re
    if not time_str:
        return (0, 0)
    t = time_str.strip()
    # Try HH:MM[:SS] with optional AM/PM
    m = re.match(r"^\s*(\d{1,2}):(\d{2})(?::\d{2})?\s*([AaPp][Mm])?\s*$", t)
    if m:
        h = int(m.group(1))
        minute = int(m.group(2))
        ampm = m.group(3)
        if ampm:
            am = ampm.lower() == "am"
            if am and h == 12:
                h = 0
            elif not am and h != 12:
                h += 12
        return (h, minute)
    # Try HH:MM without colon? fallback
    try:
        parts = t.split(":")
        if len(parts) >= 2:
            return (int(parts[0]), int(parts[1]))
    except:
        pass
    return (0, 0)

def _get_local_zone():
    try:
        import zoneinfo
        # Try system local timezone
        local_tz = datetime.now().astimezone().tzinfo
        if local_tz is not None:
            return local_tz
        return zoneinfo.ZoneInfo("UTC")
    except:
        return timezone.utc

def _parse_due_datetime(due_date: str, time_str: str, tz_str: str = "UTC") -> datetime:
    """Parse due_date + time_str into a timezone-aware datetime.
    Handles date-only as local date, time_str as local time, with timezone handling.
    For backward compat, if tz_str is 'UTC' but due_date was created from local date,
    we treat it as local time to avoid the 1-day shift bug."""
    from datetime import timezone as tz_utc
    import zoneinfo
    # Parse due_date
    try:
        y, m, d = map(int, due_date.split("-"))
    except:
        # fallback to today
        y, m, d = date.today().year, date.today().month, date.today().day
    hour, minute = _parse_time_str(time_str)
    # Determine timezone to use
    tz = None
    if tz_str and tz_str != "UTC":
        try:
            # Handle Windows names like "Turkey Standard Time" -> map to IANA
            windows_map = {
                "Turkey Standard Time": "Europe/Istanbul",
                "GTB Standard Time": "Europe/Istanbul",
                "Eastern Standard Time": "America/New_York",
                "Pacific Standard Time": "America/Los_Angeles",
                "W. Europe Standard Time": "Europe/Berlin",
                "Central Europe Standard Time": "Europe/Warsaw",
                "E. Europe Standard Time": "Europe/Chisinau",
                "Egypt Standard Time": "Africa/Cairo",
            }
            iana = windows_map.get(tz_str, tz_str)
            tz = zoneinfo.ZoneInfo(iana)
        except:
            tz = None
    if tz is None:
        # For UTC or unknown, treat as local time for backward compat
        # Frontend sends local date/time but claims UTC (default), so we must interpret as local
        # Otherwise 16:23 local would be stored as 16:23 UTC = 19:23 local, causing 3-hour delay
        try:
            local_tz = datetime.now().astimezone().tzinfo
            tz = local_tz
        except:
            tz = tz_utc.utc
    try:
        dt = datetime(y, m, d, hour, minute, 0, tzinfo=tz)
        return dt
    except:
        # fallback to UTC
        return datetime(y, m, d, hour, minute, 0, tzinfo=timezone.utc)

def due_today_or_overdue() -> List[Reminder]:
    # Legacy wrapper — now checks actual due datetime, not just date
    return get_due_reminders()

def get_due_reminders(now: Optional[datetime] = None) -> List[Reminder]:
    """Get reminders that are due now, handling time, timezone, snoozed, dismissed."""
    from datetime import timezone as tz_utc
    if now is None:
        now = datetime.now(timezone.utc)
        # Also get local now for comparison
    # Ensure now is timezone-aware UTC
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now_utc = now.astimezone(timezone.utc)
    with _connect() as conn:
        # Get all active reminders
        rows = conn.execute("SELECT * FROM reminders WHERE completed = 0 ORDER BY due_date ASC, time_str ASC").fetchall()
        due = []
        for r in rows:
            rid = r["id"]
            # Check meta for dismissed/snoozed
            try:
                meta = conn.execute("SELECT dismissed, snoozed_until, timezone FROM workspace_reminder_meta WHERE reminder_id=?", (rid,)).fetchone()
            except:
                meta = None
            if meta:
                dismissed = meta["dismissed"] if meta["dismissed"] is not None else 0
                if dismissed:
                    continue
                snoozed_until = meta["snoozed_until"]
                if snoozed_until:
                    try:
                        snoozed_dt = datetime.fromisoformat(snoozed_until.replace("Z", "+00:00"))
                        if snoozed_dt.tzinfo is None:
                            snoozed_dt = snoozed_dt.replace(tzinfo=timezone.utc)
                        # If snoozed_until is in future, not due yet
                        if snoozed_dt > now_utc:
                            continue
                        # If snoozed_until is in past, it's due (use snoozed_until as due time)
                        # So we consider it due now
                        due.append(_row_to_reminder(r))
                        continue
                    except:
                        pass
                tz_str = meta["timezone"] or "UTC"
            else:
                tz_str = "UTC"
            # Parse due datetime
            try:
                due_dt = _parse_due_datetime(r["due_date"], r["time_str"] or "", tz_str)
                due_utc = due_dt.astimezone(timezone.utc)
                if due_utc <= now_utc:
                    due.append(_row_to_reminder(r))
            except Exception:
                # fallback to date-only check
                try:
                    if r["due_date"] <= date.today().isoformat():
                        due.append(_row_to_reminder(r))
                except:
                    pass
        return due


def complete_reminder(reminder_id: int) -> Optional[Reminder]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM reminders WHERE id = ?", (reminder_id,)
        ).fetchone()
        if row is None:
            return None

        before = dict(row)
        before["completed"] = bool(before["completed"])
        before.setdefault("time_str", "")

        # Already completed — signal "already removed" to caller
        if before["completed"]:
            print(
                f"REMINDER DELETE\n"
                f"ID:\n{reminder_id}\n\n"
                f"This reminder was already removed (no change made)\n"
                f"Before:\n{{"
                f'"title":"{before["text"]}",'
                f'"completed":{str(before["completed"]).lower()}'
                f"}}",
                flush=True,
            )
            return None

        conn.execute(
            "UPDATE reminders SET completed = 1 WHERE id = ?", (reminder_id,)
        )
        after = dict(row)
        after["completed"] = True
        after.setdefault("time_str", "")

        print(
            f"REMINDER DELETE\n"
            f"ID:\n{reminder_id}\n\n"
            f"Before:\n{{"
            f'"title":"{before["text"]}",'
            f'"completed":{str(before["completed"]).lower()}'
            f"}}\n\n"
            f"After:\n{{"
            f'"title":"{after["text"]}",'
            f'"completed":{str(after["completed"]).lower()}'
            f"}}",
            flush=True,
        )

        return Reminder(
            id=after["id"],
            text=after["text"],
            due_date=after["due_date"],
            time_str=after.get("time_str", ""),
            created_at=after["created_at"],
            completed=True,
        )


def update_reminder(
    reminder_id: int,
    text: Optional[str] = None,
    due_date: Optional[str] = None,
    time_str: Optional[str] = None,
) -> Optional[Reminder]:
    """Partially update a reminder's text / due_date / time_str.

    Only the fields that are not None are changed.
    Returns the updated Reminder, or None if the ID was not found.
    """
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM reminders WHERE id = ?", (reminder_id,)
        ).fetchone()
        if row is None:
            return None

        before = dict(row)
        before["completed"] = bool(before["completed"])
        before.setdefault("time_str", "")
        before.setdefault("due_date", "")

        new_text = text if text is not None else before["text"]
        new_due_date = due_date if due_date is not None else before["due_date"]
        new_time_str = time_str if time_str is not None else before["time_str"]

        print(
            f"REMINDER UPDATE\n"
            f"ID:\n{reminder_id}\n\n"
            f"Before:\n{{"
            f'"title":"{before["text"]}",'
            f'"due_date":"{before["due_date"]}",'
            f'"time_str":"{before.get("time_str", "")}",'
            f'"completed":{str(before["completed"]).lower()}'
            f"}}\n\n"
            f"After:\n{{"
            f'"title":"{new_text}",'
            f'"due_date":"{new_due_date}",'
            f'"time_str":"{new_time_str}",'
            f'"completed":{str(before["completed"]).lower()}'
            f"}}",
            flush=True,
        )

        conn.execute(
            "UPDATE reminders SET text = ?, due_date = ?, time_str = ? WHERE id = ?",
            (new_text, new_due_date, new_time_str, reminder_id),
        )

        return Reminder(
            id=row["id"],
            text=new_text,
            due_date=new_due_date,
            time_str=new_time_str,
            created_at=row["created_at"],
            completed=before["completed"],
        )


class ReminderService:
    """Single source of truth for all reminder operations.

    All tools must call this service — never access add_reminder /
    list_reminders / complete_reminder / update_reminder directly.
    """

    def __init__(self):
        init_db()

    def create_reminder(self, text: str, due_date: str, time_str: str = "") -> Reminder:
        result = add_reminder(text, due_date, time_str)
        print(
            f"REMINDER SERVICE\n\nACTION:\nCREATE\n\n"
            f"STORAGE:\n{DB_PATH}\n\nRESULT:\n1",
            flush=True,
        )
        return result

    def list_reminders(self, include_completed: bool = False) -> List[Reminder]:
        results = list_reminders(include_completed=include_completed)
        active = [r for r in results if not r.completed]
        count = len(active) if not include_completed else len(results)
        print(
            f"REMINDER SERVICE\n\nACTION:\nLIST\n\n"
            f"STORAGE:\n{DB_PATH}\n\nRESULT:\n{count}",
            flush=True,
        )
        return results

    def update_reminder(
        self,
        reminder_id: int,
        text: Optional[str] = None,
        due_date: Optional[str] = None,
        time_str: Optional[str] = None,
    ) -> Optional[Reminder]:
        result = update_reminder(reminder_id, text, due_date, time_str)
        print(
            f"REMINDER SERVICE\n\nACTION:\nUPDATE\n\n"
            f"STORAGE:\n{DB_PATH}\n\nRESULT:\n{1 if result else 0}",
            flush=True,
        )
        return result

    def delete_reminder(self, reminder_id: int) -> Optional[Reminder]:
        result = complete_reminder(reminder_id)
        print(
            f"REMINDER SERVICE\n\nACTION:\nDELETE\n\n"
            f"STORAGE:\n{DB_PATH}\n\nRESULT:\n{1 if result else 0}",
            flush=True,
        )
        return result

    def get_reminder(self, reminder_id: int) -> Optional[Reminder]:
        """Fetch a reminder by ID, including completed ones.

        Returns None if the ID does not exist in the database.
        """
        with _connect() as conn:
            row = conn.execute(
                "SELECT * FROM reminders WHERE id = ?", (reminder_id,)
            ).fetchone()
            if row is None:
                return None
            return _row_to_reminder(row)

    def is_reminder_completed(self, reminder_id: int) -> Optional[bool]:
        """Check if a reminder is already completed.

        Returns True if completed, False if active, None if not found.
        """
        with _connect() as conn:
            row = conn.execute(
                "SELECT completed FROM reminders WHERE id = ?", (reminder_id,)
            ).fetchone()
            if row is None:
                return None
            return bool(row[0])

    def due_today(self) -> List[Reminder]:
        results = due_today_or_overdue()
        print(
            f"REMINDER SERVICE\n\nACTION:\nLIST_DUE_TODAY\n\n"
            f"STORAGE:\n{DB_PATH}\n\nRESULT:\n{len(results)}",
            flush=True,
        )
        return results


def _row_to_reminder(row: sqlite3.Row) -> Reminder:
    data = dict(row)
    data["completed"] = bool(data["completed"])
    data.setdefault("time_str", "")
    return Reminder(**data)
