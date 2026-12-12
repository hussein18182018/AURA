"""
core/response_formatter.py

Converts structured ToolResult / skill outputs into polished, user-facing
messages.  Tools return ToolResult objects with structured data; the
formatter decides whether it recognises that type and renders it
human-friendly, or returns ``None`` so the caller falls back to model
summarisation.

This layer exists so that tools and skills never need to know how
AURA *sounds* — they just return facts and a type tag.
"""

from __future__ import annotations

import re
from datetime import datetime, date
from typing import Optional

from tools.base_tool import ToolResult


def _human_date(iso_date: str) -> str:
    """Convert YYYY-MM-DD into a friendly relative phrase.

    Compares against the *actual* current date, not the original user wording.
    """
    try:
        d = datetime.strptime(iso_date, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return iso_date

    today = date.today()
    delta = (d - today).days

    if delta == 0:
        return "Today"
    elif delta == 1:
        return "Tomorrow"
    elif delta == 2:
        return "In 2 days"
    elif 3 <= delta <= 6:
        return d.strftime("%A")
    elif 7 <= delta <= 13:
        return f"Next {d.strftime('%A')}"
    elif delta == -1:
        return "Yesterday"
    elif delta < -1:
        return d.strftime("%B %d")
    else:
        return d.strftime("%B %d")


def _human_time(time_str: str) -> str:
    """Normalise various time strings to '8:00 AM' style."""
    if not time_str:
        return "8:00 AM"
    t = time_str.strip().lower().replace(".", "")

    if re.search(r"\bnoon\b", t):
        return "12:00 PM"
    if re.search(r"\bmidnight\b", t):
        return "12:00 AM"

    m = re.match(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)", t)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2)) if m.group(2) else 0
        meridiem = m.group(3)
        if meridiem == "pm" and hour != 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0
        ampm = "PM" if hour >= 12 else "AM"
        h12 = hour if hour <= 12 else hour - 12
        if h12 == 0:
            h12 = 12
        return f"{h12}:{minute:02d} {ampm}"

    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\b", t)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2)) if m.group(2) else 0
        ampm = "PM" if hour >= 12 else "AM"
        h12 = hour if hour <= 12 else hour - 12
        if h12 == 0:
            h12 = 12
        return f"{h12}:{minute:02d} {ampm}"

    return "8:00 AM"


def _format_reminder_created(data: dict) -> Optional[str]:
    title = data.get("title", "reminder")
    due_date = data.get("due_date", "")
    time_str = data.get("time", "")
    human_date = _human_date(due_date)
    human_time = _human_time(time_str)
    body = f"\u2713 Reminder created\n\n{title}\n{human_date} at {human_time}"
    return _wrap_aura(body)


def _format_reminder_list(data: dict) -> Optional[str]:
    reminders = data.get("reminders", [])
    if not reminders:
        return _wrap_aura("You have no upcoming reminders.")
    lines = []
    for r in reminders:
        due_date = r.get("due_date", "")
        time_str = r.get("time", "") or r.get("time_str", "")
        human_date = _human_date(due_date)
        human_time = _human_time(time_str)
        lines.append(
            f"\U0001F514 {human_date} at {human_time}\n   {r.get('text', 'Untitled reminder')}"
        )
    formatted = "\n\n".join(lines)
    if len(reminders) == 1:
        header = "I've got one upcoming reminder:"
        closer = "I'll notify you when it's time."
    else:
        header = f"You have {len(reminders)} upcoming reminders:"
        closer = "I'll keep track of them for you."
    return _wrap_aura(f"{header}\n\n{formatted}\n\n{closer}")


def _format_reminder_completed(data: dict) -> Optional[str]:
    error = data.get("error")
    if error == "already_removed":
        return _wrap_aura("Reminder not found or already removed.")
    if error == "no_reminders":
        return _wrap_aura("You have no reminders to remove.")

    # Bulk removal ("remove all/both reminders") — ReminderCompleteTool's
    # bulk branch returns {"count": N, "titles": [...]} instead of a single
    # "title", so render that shape here instead of falling through to the
    # single-reminder default ("reminder") below, which would silently drop
    # everything but the word "reminder" for a multi-delete.
    if "titles" in data:
        titles = data.get("titles", [])
        count = data.get("count", len(titles))
        lines = "\n".join(f"\u2022 {t}" for t in titles)
        body = f"\u2713 Removed {count} reminder{'s' if count != 1 else ''}\n\n{lines}"
        return _wrap_aura(body)

    title = data.get("title", "reminder")
    body = f"\u2713 Reminder removed\n\n{title}"
    return _wrap_aura(body)


def _format_reminder_updated(data: dict) -> Optional[str]:
    title = data.get("title", "reminder")
    error = data.get("error")
    if error:
        if error == "already_removed":
            return _wrap_aura("Reminder not found or already removed.")
        return _wrap_aura("No matching reminder found.")

    body_lines = [f"\u2713 Updated your reminder:"]
    due_date = data.get("due_date", "")
    time_str = data.get("time", "")
    if due_date or time_str:
        human_date = _human_date(due_date) if due_date else ""
        human_time = _human_time(time_str) if time_str else ""
        if human_date and human_time:
            body_lines.append(f"\n\n\U0001F514 {human_date} at {human_time}")
        elif human_date:
            body_lines.append(f"\n\n\U0001F514 {human_date}")
    body_lines.append(f"\n   {title}")
    return _wrap_aura("".join(body_lines))


def _format_reminder_need_title(data: dict) -> Optional[str]:
    due_date = data.get("due_date", "")
    time_str = data.get("time", "")
    human_date = _human_date(due_date) if due_date else ""
    human_time = _human_time(time_str) if time_str else ""
    if human_date and human_time:
        body = f"What should I remind you about?\n\n(For {human_date} at {human_time})"
    elif human_date:
        body = f"What should I remind you about?\n\n(For {human_date})"
    else:
        body = "What should I remind you about?"
    return _wrap_aura(body)


def _format_reminder_select(data: dict) -> Optional[str]:
    reminders = data.get("reminders", [])
    if not reminders:
        return _wrap_aura("You have no reminders to remove.")
    lines = []
    for i, r in enumerate(reminders, 1):
        due_date = r.get("due_date", "")
        time_str = r.get("time", "")
        human_date = _human_date(due_date)
        human_time = _human_time(time_str)
        time_part = f" at {human_time}" if time_str else ""
        lines.append(
            f"{i}. \U0001F514 {human_date}{time_part}\n"
            f"   {r.get('title', r.get('text', 'Untitled reminder'))}"
        )
    formatted = "\n\n".join(lines)
    return _wrap_aura(
        f"I found {len(reminders)} reminders:\n\n"
        f"{formatted}\n\n"
        f"Which one should I remove? (e.g. \"remove reminder #1\")"
    )


def _wrap_aura(body: str) -> str:
    """Wrap *body* in the standard AURA envelope: header only.

    Feedback buttons (⧉ 👍 👎) are rendered by the frontend, not the backend.
    """
    return f"AURA\n\n{body}"


def _format_app_control(data: dict) -> Optional[str]:
    """AppControlTool (tools/implementations/app_control_tool.py) already
    sets needs_summary=False, so a missing formatter here was never a
    functional bug — the raw executor message already reaches the user
    unparaphrased. This just gives it the same "✓ / ✗" confirmation
    styling every other formatted tool result gets, instead of a bare
    string with no visual affordance."""
    app = data.get("app", "the app")
    action = data.get("action", "action")
    if data.get("success"):
        return _wrap_aura(f"\u2713 {data.get('message', f'{action} succeeded for {app}')}")
    return _wrap_aura(f"\u2717 {data.get('message', f'Could not {action} {app}')}")


def _format_clarification(data: dict) -> Optional[str]:
    """General clarification_required — question + numbered options."""
    question = data.get("question") or "Which one did you mean?"
    options = data.get("options") or data.get("matches") or []
    allow_free = data.get("allow_free_text", True)
    lines = []
    for i, opt in enumerate(options, 1):
        label = opt.get("label") or f"{opt.get('title','')} — {opt.get('location','')}".strip()
        jid = opt.get("id") or ""
        lines.append(f"{i}. {label}  (ID: {jid})" if jid else f"{i}. {label}")
    body = question
    if lines:
        body += "\n\n" + "\n".join(lines)
        body += "\n\nReply with the number, location, or ID."
        if allow_free:
            body += "  You can also describe it (e.g., \"The Pennsylvania one\")."
        body += "\nOr say \"cancel\" to stop."
    return _wrap_aura(body)


_FORMATTERS = {
    "reminder_created": _format_reminder_created,
    "reminder_list": _format_reminder_list,
    "reminder_completed": _format_reminder_completed,
    "reminder_updated": _format_reminder_updated,
    "reminder_select": _format_reminder_select,
    "reminder_need_title": _format_reminder_need_title,
    "app_control_result": _format_app_control,
    "clarification_required": _format_clarification,
}


def format_tool_result(result: ToolResult) -> Optional[str]:
    """Return a formatted user-facing string if *result* has a recognised
    ``response_type``.  Returns ``None`` when no special formatting applies
    so the caller can fall back to model summarisation."""
    rtype = result.response_type or result.data.get("type")
    if rtype is None:
        return None
    formatter = _FORMATTERS.get(rtype)
    if formatter is None:
        return None
    return formatter(result.data)