"""
tools/implementations/reminder_tools.py

Tool wrappers around memory/reminders.py for the Secretary skill.
Provides reminder_add, reminder_list, reminder_complete, due_today.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, date
from typing import Optional

from core.session import Session
from core.response_formatter import _human_date, _human_time
from memory.reminders import ReminderService
from tools.base_tool import Tool, ToolResult


_reminder_service = ReminderService()


def _parse_relative_date(query: str) -> str:
    """Extract a due date from natural-language date phrases in *query*.

    Handles:
      - ISO dates: 2024-01-15 or 01/15/2024
      - 'today', 'tomorrow'
      - 'on <weekday>' (this or next occurrence)
      - 'in N days' / 'in N weeks'
      - 'next week', 'next month'

    Returns ISO YYYY-MM-DD.
    """
    today = date.today()

    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", query)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date().isoformat()
        except ValueError:
            pass

    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", query)
    if m:
        try:
            return datetime(int(m.group(3)), int(m.group(1)), int(m.group(2))).date().isoformat()
        except ValueError:
            pass

    low = query.lower().strip()

    if re.search(r"\btoday\b", low):
        return today.isoformat()

    if re.search(r"\btomorrow\b", low):
        return (today + timedelta(days=1)).isoformat()

    m = re.search(r"in (\d+) (day|week|month)s?", low)
    if m:
        n = int(m.group(1))
        unit = m.group(2)
        if unit == "day":
            d = today + timedelta(days=n)
        elif unit == "week":
            d = today + timedelta(weeks=n)
        else:
            d = today + timedelta(days=n * 30)
        return d.isoformat()

    if re.search(r"\bnext week\b", low):
        return (today + timedelta(weeks=1)).isoformat()

    if re.search(r"\bnext month\b", low):
        m_month = today.month + 1
        y = today.year
        if m_month > 12:
            m_month = 1
            y += 1
        from calendar import monthrange
        day = min(today.day, monthrange(y, m_month)[1])
        return date(y, m_month, day).isoformat()

    weekday_map = {
        "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
        "friday": 4, "saturday": 5, "sunday": 6,
    }
    for day_name, day_num in weekday_map.items():
        if re.search(rf"\bon {day_name}\b", low):
            days_ahead = day_num - today.weekday()
            if days_ahead <= 0:
                days_ahead += 7
            return (today + timedelta(days=days_ahead)).isoformat()
        if re.search(rf"\bthis {day_name}\b", low):
            days_ahead = day_num - today.weekday()
            if days_ahead < 0:
                days_ahead += 7
            return (today + timedelta(days=days_ahead)).isoformat()

    for day_name, day_num in weekday_map.items():
        if re.search(rf"\bnext {day_name}\b", low):
            days_ahead = day_num - today.weekday()
            if days_ahead <= 0:
                days_ahead += 7
            return (today + timedelta(days=days_ahead)).isoformat()

    return today.isoformat()


def _parse_time_from_query(query: str) -> str:
    """Extract a time from natural-language phrases in *query*.

    Handles: '8 AM', '8:30 PM', '14:00', 'at 3pm', 'noon', 'midnight'.
    Returns normalised string like '8:00 AM', or empty string if none found.
    """
    low = query.lower().replace(".", "")

    if re.search(r"\bnoon\b", low):
        return "12:00 PM"
    if re.search(r"\bmidnight\b", low):
        return "12:00 AM"

    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", low)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2)) if m.group(2) else 0
        meridiem = m.group(3)
        return f"{hour}:{minute:02d} {meridiem.upper()}"

    m = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\b", low)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2)) if m.group(2) else 0
        if hour >= 12:
            return f"{hour}:{minute:02d} PM"
        else:
            return f"{hour}:{minute:02d} AM"

    return ""


def _normalize_title(text: str) -> str:
    """Clean up a reminder title before storing.

    Removes leading separator phrases (called, named, titled, with the name,
    name it), accidental quotes, and normalizes whitespace.
    Preserves the user's original capitalization.
    """
    text = text.strip()
    # Remove leading separator words/phrases
    text = re.sub(
        r"^(?:called|named|titled|with the name|name it)\s+",
        "",
        text,
        flags=re.I,
    )
    # Remove surrounding quotes
    text = text.strip().strip("'\"`").strip()
    # Normalize whitespace
    text = re.sub(r"\s+", " ", text)
    return text


def _extract_reminder_text(query: str) -> str:
    """Extract the core reminder text from a natural-language query.

    Strips trigger phrases ('remind me to', 'remember', etc.) and any
    date/time phrases so what remains is the actual task description.
    Preserves original casing of the remaining text.
    """
    low = query.lower()

    # Trigger phrases that hand off directly to a task description via 'to'
    # ('remind me to X', 'remember to X', 'set a reminder to X') are checked
    # first since they're unambiguous and don't involve the noun 'reminder'
    # sitting in the middle of the sentence.
    m = re.search(
        r"(?:remind me to |remind me |remember to |remember |"
        r"set a reminder to |set a reminder )",
        low,
    )
    if m:
        # Lowercasing doesn't change string length for ASCII, so m.end()
        # maps correctly back to the original query.
        text = query[m.end():]
    else:
        # General case: 'add'/'create' + any amount of filler ('this',
        # 'a new', 'the', etc.) + 'reminder(s)' + any amount of filler
        # ('for', 'about', 'that says', ...) + the actual title. Rather
        # than enumerate every possible filler word/adjective that could
        # sit in those gaps (which breaks the moment a new one shows up —
        # e.g. "add a NEW reminder", "please add a reminder"), anchor on
        # the word 'reminder(s)' itself and take whatever comes after it,
        # then strip a leading preposition/connector in a second pass.
        rm = re.search(r"\breminders?\b", low)
        if rm:
            text = query[rm.end():]
            text = re.sub(
                r"^\s*(?:for|about|to|that says|saying|called|named|titled)\s+",
                "",
                text,
                flags=re.I,
            )
        else:
            text = query

    # Remove time phrases (with optional 'at' prefix)
    text = re.sub(
        r"\b(?:at\s+)?\d{1,2}(?::\d{2})?\s*(?:am|pm)\b", "", text, flags=re.I
    )
    text = re.sub(r"\bnoon\b", "", text, flags=re.I)
    text = re.sub(r"\bmidnight\b", "", text, flags=re.I)

    # Remove date phrases
    weekday = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    text = re.sub(rf"\b(?:on|this|next)\s+{weekday}\b", "", text, flags=re.I)
    text = re.sub(r"\bnext week\b", "", text, flags=re.I)
    text = re.sub(r"\bin\s+\d+\s+(?:day|week|month)s?\b", "", text, flags=re.I)
    text = re.sub(r"\b(?:today|tomorrow|yesterday)\b", "", text, flags=re.I)
    text = re.sub(r"\b\d{4}-\d{1,2}-\d{1,2}\b", "", text)
    text = re.sub(r"\b\d{1,2}/\d{1,2}/\d{4}\b", "", text)

    # Remove leftover prepositions / filler
    text = re.sub(r"\b(?:at|by|for|on|due|deadline)\b\s*", "", text, flags=re.I)

    # Safety net: strip any remaining command words that shouldn't appear in the title
    text = re.sub(
        r"\b(?:add|set|create|new|remind|remember|please)\b\s*", "", text, flags=re.I
    )

    # Strip leading 'to' that lingered from trigger phrases.
    # Must strip whitespace first so "  to update" → "to update" → "update".
    text = text.strip(" ,.;:")
    text = re.sub(r"^to\s+", "", text, flags=re.I)

    # Normalize title: remove separator phrases ("called", "named", etc.),
    # stray quotes, and extra whitespace. Preserve original capitalization.
    text = _normalize_title(text)

    return text or "Untitled reminder"


def _extract_update_text(query: str) -> Optional[str]:
    """Extract the new title from a rename/update query.

    Handles: "rename this reminder to AWS Meeting", "change reminder to X",
    "Rename reminder #2 to New Title".
    Returns the new title (normalised — separator phrases stripped, quotes removed,
    whitespace cleaned, original capitalization preserved), or None if not found.
    """
    m = re.search(
        r"(?:rename|update|change|edit|modify|move|reschedule|postpone)\b.*?\b(?:reminder|task)\b(?:\s*#?\d+)?\s*(?:to|as)\s+(.+)",
        query,
        re.I,
    )
    if m:
        text = m.group(1).strip(" ,.;:")
        text = _normalize_title(text)
        if text:
            return text
    return None


class ReminderAddTool(Tool):
    name = "reminder_add"
    description = "Stores a new reminder with an optional due date/time."
    trigger_patterns = [
        # Note: also covers "create a reminder" / "create reminder", which
        # _extract_reminder_text() already knew how to strip but this trigger
        # list previously did not recognise — that meant "create a reminder
        # to buy milk" could never even route to this tool. Also broadened
        # to accept the plural "reminders" phrasing, and to tolerate filler
        # between the verb and the noun ("add THIS reminder", "add a NEW
        # reminder") the same way reminder_list tolerates "any UPCOMING
        # reminders" — the old literal "add (?:a\s+)?reminder" required the
        # noun to sit immediately after the verb, so any determiner/adjective
        # in between meant the tool silently never fired.
        r"\bremind me\b|\bset a reminder\b|\bremember to\b",
        r"\badd\b[^.?!\n]{0,15}\breminders?\b",
        r"\bcreate\b[^.?!\n]{0,15}\breminders?\b",
    ]

    async def run(
        self, query: str, session: Session, input_data: Optional[dict] = None
    ) -> ToolResult:
        if input_data and input_data.get("title"):
            text = input_data["title"]
            due_date = input_data.get("due_date", _parse_relative_date(query))
            time_str = input_data.get("time", _parse_time_from_query(query))
        else:
            due_date = _parse_relative_date(query)
            time_str = _parse_time_from_query(query)
            text = _extract_reminder_text(query)

        # Normalize: strip separator phrases ("called", "named", etc.),
        # stray quotes, and extra whitespace. Preserve original capitalization.
        text = _normalize_title(text)

        # If the title is empty or still contains only command words,
        # ask the user what to remind them about.
        if not text or text == "Untitled reminder":
            return ToolResult(
                output=f"What should I remind you about? (for {due_date} at {_human_time(time_str)})",
                data={
                    "type": "reminder_need_title",
                    "due_date": due_date,
                    "time": time_str,
                },
                needs_summary=False,
                response_type="reminder_need_title",
            )

        reminder = _reminder_service.create_reminder(text, due_date, time_str)

        data = {
            "type": "reminder_created",
            "id": reminder.id,
            "title": text,
            "due_date": due_date,
            "time": time_str,
        }
        output = f"Reminder stored: '{text}' (due {due_date})"

        return ToolResult(
            output=output,
            data=data,
            needs_summary=False,
            response_type="reminder_created",
        )


class ReminderListTool(Tool):
    name = "reminder_list"
    description = "Lists all active (non-completed) reminders."
    trigger_patterns = [
        # Previously required the trigger verb to be immediately followed by
        # (optionally) my/all/upcoming/active and then "reminder(s)" — so
        # "Show me my upcoming reminders" never matched, because "me" isn't
        # in that filler list. Now tolerates up to ~30 chars of anything
        # between the verb and the object, so "show me my ...", "what are
        # my current ...", etc. all match.
        r"\b(?:list|show|what are|view|see|get|check)\b[^.?!\n]{0,30}\b(?:reminders?|tasks?)\b",
        # 'any' / 'have' previously required "reminders" to sit immediately
        # next to them, so filler like "upcoming" ("any upcoming reminders",
        # "do I have any upcoming reminders") fell through this tool
        # entirely and the query hit ungrounded generation instead — which
        # can freely produce something that *reads* like the real "no
        # reminders" formatter output without ever touching the DB. Widened
        # to tolerate up to ~20 chars of filler, same as the verb pattern above.
        r"\bany\b[^.?!\n]{0,20}\b(?:reminders?|tasks?)\b",
        r"\bhave\b[^.?!\n]{0,20}\b(?:reminders?|tasks?)\b",
        r"\bwhat(?:'s| is| do i have)?\b[^.?!\n]{0,20}\breminders?\b",
    ]

    async def run(
        self, query: str, session: Session, input_data: Optional[dict] = None
    ) -> ToolResult:
        reminders = _reminder_service.list_reminders()
        debug = bool(session and session.debug_flags.get("debug", False))
        items = []
        lines = []
        for r in reminders:
            item = {
                "id": r.id,
                "text": r.text,
                "due_date": r.due_date,
                "time": r.time_str,
                "completed": r.completed,
            }
            items.append(item)
            status = "DONE" if r.completed else "ACTIVE"
            star = " *" if not r.completed else ""
            if debug:
                lines.append(f"  [{r.id}] {status} — {r.text} (due {r.due_date}){star}")
            else:
                human_d = _human_date(r.due_date)
                human_t = _human_time(r.time_str) if r.time_str else ""
                time_part = f" at {human_t}" if human_t else ""
                lines.append(f"  {r.text}\n  Due: {human_d}{time_part}{star}")

        if not reminders:
            output = "No active reminders."
        else:
            output = "Active reminders:\n" + "\n".join(lines)

        data = {
            "type": "reminder_list",
            "reminders": items,
        }

        return ToolResult(
            output=output,
            data=data,
            needs_summary=False,
            response_type="reminder_list",
        )


class ReminderCompleteTool(Tool):
    name = "reminder_complete"
    description = "Marks a reminder as completed/deleted by ID, or all/both active reminders at once."
    trigger_patterns = [
        # Previously required the object to immediately follow the verb
        # (plus a narrow filler list), and only matched the singular
        # "reminder"/"task" — so "Remove both reminder(s)" never matched at
        # all (neither the "both" filler nor the plural "s" fit the old
        # pattern). Broadened the same way as reminder_list above, and
        # allowed the plural form.
        r"\b(?:delete|remove|cancel|complete|finish|mark|done|check off)\b[^.?!\n]{0,30}\b(?:reminders?|tasks?)\b",
    ]

    async def run(
        self, query: str, session: Session, input_data: Optional[dict] = None
    ) -> ToolResult:
        low = query.lower()

        # ---- bulk removal: "remove all/both/every reminder(s)" ----
        # Only takes this branch when there's no explicit id (via chain
        # follow-up or an explicit number in the query) — an explicit id
        # always means "just this one", even if "all"/"both" also appear
        # somewhere else in the sentence.
        has_explicit_id = bool(input_data and input_data.get("id")) or bool(re.search(r"#?\b\d+\b", query))
        if not has_explicit_id and re.search(r"\b(?:all|both|every|everything)\b", low):
            active = _reminder_service.list_reminders()
            if not active:
                return ToolResult(
                    output="You have no reminders to remove.",
                    data={"type": "reminder_completed", "error": "no_reminders"},
                    needs_summary=False,
                    response_type="reminder_completed",
                )

            removed_titles = []
            for r in active:
                result = _reminder_service.delete_reminder(r.id)
                if result is not None:
                    removed_titles.append(result.text)

            if not removed_titles:
                return ToolResult(
                    output="Reminder not found or already removed.",
                    data={"type": "reminder_completed", "error": "already_removed"},
                    needs_summary=False,
                    response_type="reminder_completed",
                )

            count = len(removed_titles)
            output = (
                f"\u2713 Removed {count} reminder{'s' if count != 1 else ''}\n"
                + "\n".join(removed_titles)
            )
            return ToolResult(
                output=output,
                data={
                    "type": "reminder_completed",
                    "count": count,
                    "titles": removed_titles,
                },
                needs_summary=False,
                response_type="reminder_completed",
            )

        # ---- single-reminder removal (unchanged) ----
        # Chain follow-up: a previous step may have pre-selected an ID
        if input_data and input_data.get("id"):
            rid = int(input_data["id"])
        else:
            # Try to find an explicit ID or position in the query
            m = re.search(r"#?\b(\d+)\b", query)
            if m:
                num = int(m.group(1))
                active = _reminder_service.list_reminders()
                # Check if num matches a database ID directly
                if any(r.id == num for r in active):
                    rid = num
                elif 1 <= num <= len(active):
                    rid = active[num - 1].id
                else:
                    rid = num  # fallback
            else:
                # No ID — fetch active reminders and decide
                active = _reminder_service.list_reminders()
                if not active:
                    return ToolResult(
                        output="You have no reminders to remove.",
                        data={"type": "reminder_completed", "error": "no_reminders"},
                        needs_summary=False,
                        response_type="reminder_completed",
                    )
                if len(active) == 1:
                    # Auto-select the only active reminder
                    rid = active[0].id
                else:
                    # Multiple — list them and ask the user to choose
                    debug = bool(session and session.debug_flags.get("debug", False))
                    items = []
                    lines = []
                    for i, r in enumerate(active, 1):
                        items.append({
                            "id": r.id,
                            "title": r.text,
                            "due_date": r.due_date,
                            "time": r.time_str,
                            "completed": r.completed,
                        })
                        human_d = _human_date(r.due_date)
                        human_t = _human_time(r.time_str) if r.time_str else ""
                        time_part = f" at {human_t}" if human_t else ""
                        if debug:
                            lines.append(
                                f"{i}. \U0001F514 {human_d}{time_part}\n"
                                f"   {r.text} (ID #{r.id})"
                            )
                        else:
                            lines.append(
                                f"{i}. \U0001F514 {human_d}{time_part}\n"
                                f"   {r.text}"
                            )
                    prompt = (
                        f"I found {len(active)} reminders:\n\n"
                        + "\n\n".join(lines)
                        + "\n\nWhich one should I remove? (e.g. \"remove reminder #1\")"
                    )
                    return ToolResult(
                        output=prompt,
                        data={"type": "reminder_select", "reminders": items},
                        needs_summary=False,
                        response_type="reminder_select",
                    )

        # Service.delete_reminder() calls complete_reminder() internally,
        # which does the storage UPDATE + REMINDER DELETE debug logging
        result = _reminder_service.delete_reminder(rid)
        if result is None:
            # Check whether the reminder exists but was already completed
            existing = _reminder_service.get_reminder(rid)
            if existing is not None and existing.completed:
                return ToolResult(
                    output="Reminder not found or already removed.",
                    data={
                        "type": "reminder_completed",
                        "id": rid,
                        "title": existing.text,
                        "due_date": existing.due_date,
                        "time": existing.time_str,
                        "error": "already_removed",
                    },
                    needs_summary=False,
                    response_type="reminder_completed",
                )
            return ToolResult(
                output="No matching reminder found.",
                data={
                    "type": "reminder_completed",
                    "error": "no_reminders",
                },
                needs_summary=False,
                response_type="reminder_completed",
            )

        data = {
            "type": "reminder_completed",
            "id": rid,
            "title": result.text,
            "due_date": result.due_date,
            "time": result.time_str,
        }
        output = (
            "\u2713 Reminder removed\n"
            f"\n{result.text}"
        )

        return ToolResult(
            output=output,
            data=data,
            needs_summary=False,
            response_type="reminder_completed",
        )


class ReminderUpdateTool(Tool):
    name = "reminder_update"
    description = "Renames or updates an existing reminder by ID."
    trigger_patterns = [
        # Added plural support ("reminders"/"tasks") — the old pattern's
        # trailing \b right after the singular noun meant "reminders" (with
        # a trailing "s") never satisfied the word-boundary check.
        r"\b(?:rename|update|change|edit|modify|move|reschedule|postpone)\b.*\b(?:reminders?|tasks?)\b",
    ]

    async def run(
        self, query: str, session: Session, input_data: Optional[dict] = None
    ) -> ToolResult:
        # Extract the new title from the query
        new_text = _extract_update_text(query)
        if not new_text:
            # Fallback: try input_data
            if input_data and input_data.get("title"):
                new_text = input_data["title"]
            else:
                return ToolResult(
                    output="What should I rename the reminder to?",
                    data={"type": "reminder_need_title", "action": "update"},
                    needs_summary=False,
                    response_type="reminder_need_title",
                )

        # Find the target reminder
        if input_data and input_data.get("id"):
            rid = int(input_data["id"])
        else:
            m = re.search(r"#?\b(\d+)\b", query)
            if m:
                num = int(m.group(1))
                active = _reminder_service.list_reminders()
                if any(r.id == num for r in active):
                    rid = num
                elif 1 <= num <= len(active):
                    rid = active[num - 1].id
                else:
                    rid = num
            else:
                active = _reminder_service.list_reminders()
                if not active:
                    return ToolResult(
                        output="You have no reminders to update.",
                        data={"type": "reminder_completed", "error": "no_reminders"},
                        needs_summary=False,
                        response_type="reminder_completed",
                    )
                if len(active) == 1:
                    rid = active[0].id
                else:
                    items = []
                    lines = []
                    debug = bool(session and session.debug_flags.get("debug", False))
                    for i, r in enumerate(active, 1):
                        items.append({
                            "id": r.id,
                            "title": r.text,
                            "due_date": r.due_date,
                            "time": r.time_str,
                            "completed": r.completed,
                        })
                        human_d = _human_date(r.due_date)
                        human_t = _human_time(r.time_str) if r.time_str else ""
                        time_part = f" at {human_t}" if human_t else ""
                        if debug:
                            lines.append(
                                f"{i}. \U0001F514 {human_d}{time_part}\n"
                                f"   {r.text} (ID #{r.id})"
                            )
                        else:
                            lines.append(
                                f"{i}. \U0001F514 {human_d}{time_part}\n"
                                f"   {r.text}"
                            )
                    prompt = (
                        f"I found {len(active)} reminders:\n\n"
                        + "\n\n".join(lines)
                        + f"\n\nWhich one should I rename to \"{new_text}\"? (e.g. \"rename reminder #1\")"
                    )
                    return ToolResult(
                        output=prompt,
                        data={"type": "reminder_select", "reminders": items, "new_title": new_text},
                        needs_summary=False,
                        response_type="reminder_select",
                    )

        result = _reminder_service.update_reminder(rid, text=new_text)
        if result is None:
            existing = _reminder_service.get_reminder(rid)
            if existing is not None and existing.completed:
                return ToolResult(
                    output="Reminder not found or already removed.",
                    data={
                        "type": "reminder_updated",
                        "id": rid,
                        "error": "already_removed",
                    },
                    needs_summary=False,
                    response_type="reminder_updated",
                )
            return ToolResult(
                output="No matching reminder found.",
                data={
                    "type": "reminder_updated",
                    "id": rid,
                    "error": "not_found",
                },
                needs_summary=False,
                response_type="reminder_updated",
            )

        data = {
            "type": "reminder_updated",
            "id": rid,
            "title": new_text,
            "due_date": result.due_date,
            "time": result.time_str,
        }
        human_d = _human_date(result.due_date)
        human_t = _human_time(result.time_str) if result.time_str else ""
        time_part = f" at {human_t}" if human_t else ""
        output = f"\u2713 Updated:\n   {new_text}\n   \U0001F514 {human_d}{time_part}"

        return ToolResult(
            output=output,
            data=data,
            needs_summary=False,
            response_type="reminder_updated",
        )


class DueTodayTool(Tool):
    """Internal-use tool triggered by the background poll, not by regex match."""

    name = "due_today"
    description = "Checks for reminders due today or overdue. (internal)"
    trigger_patterns = []

    async def run(
        self, query: str, session: Session, input_data: Optional[dict] = None
    ) -> ToolResult:
        due = _reminder_service.due_today()
        if not due:
            return ToolResult(
                output="No reminders due today or overdue.",
                data={"reminders": []},
                needs_summary=False,
            )
        lines = []
        for r in due:
            human_t = _human_time(r.time_str) if r.time_str else ""
            time_part = f" at {human_t}" if human_t else ""
            lines.append(
                f"  \U0001F514 {_human_date(r.due_date)}{time_part}\n  {r.text}"
            )
        output = "Reminders due today or overdue:\n" + "\n".join(lines)

        return ToolResult(
            output=output,
            data={
                "reminders": [
                    dict(
                        id=r.id, text=r.text, due_date=r.due_date,
                        time_str=r.time_str, completed=r.completed,
                    )
                    for r in due
                ]
            },
            needs_summary=False,
        )