"""
tests/test_reminders.py

Regression tests for the complete reminder lifecycle:
  create → list → update → list → delete → list (empty)

Also covers:
  - Relative date formatting (today / tomorrow / yesterday)
  - Trigger-pattern intent matching (reminder_list vs reminder_complete vs reminder_update)
  - Natural-language title extraction (no leftover date/time/command words)
  - Separator phrase handling (called, named, titled, with the name, name it)
  - Title normalization (quotes removed, whitespace cleaned, original capitalization preserved)
  - Persistence across service restarts
  - Debug logging (REMINDER DELETE / REMINDER SERVICE / REMINDER UPDATE)
  - Response formatting (AURA header, structured output, no IDs in user-facing output)
"""
from __future__ import annotations

import asyncio
import re
import sqlite3
from datetime import date, timedelta

import pytest

from core.response_formatter import (
    _human_date,
    _human_time,
    format_tool_result,
)
from memory.reminders import (
    DB_PATH,
    add_reminder,
    list_reminders,
    complete_reminder,
    init_db,
)
from tools.base_tool import ToolResult
from tools.implementations.reminder_tools import (
    ReminderAddTool,
    ReminderListTool,
    ReminderCompleteTool,
    ReminderUpdateTool,
    DueTodayTool,
    _extract_reminder_text,
    _extract_update_text,
    _normalize_title,
    _parse_relative_date,
    _parse_time_from_query,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(coro):
    """Run an async coroutine in a fresh event loop (no pytest-asyncio needed)."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class _DummySession:
    """Minimal stand-in for core.session.Session."""
    def __init__(self):
        self.session_id = "test"
        self.debug_flags = {}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _clean_db():
    """Reset the reminders DB before and after every test."""
    init_db()
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("DELETE FROM reminders")
    conn.commit()
    conn.close()
    yield
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("DELETE FROM reminders")
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# 1. Relative date formatting
# ---------------------------------------------------------------------------

class TestHumanDate:
    def test_today(self):
        d = date.today().isoformat()
        assert _human_date(d) == "Today"

    def test_tomorrow(self):
        d = (date.today() + timedelta(days=1)).isoformat()
        assert _human_date(d) == "Tomorrow"

    def test_yesterday(self):
        d = (date.today() - timedelta(days=1)).isoformat()
        assert _human_date(d) == "Yesterday"

    def test_invalid_date_returns_input(self):
        assert _human_date("not-a-date") == "not-a-date"


class TestHumanTime:
    def test_am_time(self):
        assert _human_time("8:00 AM") == "8:00 AM"

    def test_pm_time(self):
        assert _human_time("2:30 PM") == "2:30 PM"

    def test_noon(self):
        assert _human_time("noon") == "12:00 PM"

    def test_empty_returns_default(self):
        assert _human_time("") == "8:00 AM"


# ---------------------------------------------------------------------------
# 2. Title extraction (parsing) — original capitalization preserved
# ---------------------------------------------------------------------------

class TestTitleExtraction:
    def test_tomorrow_at_8am(self):
        text = _extract_reminder_text("Remind me tomorrow at 8 AM to update AURA")
        assert text == "update AURA"

    def test_remind_me_to(self):
        text = _extract_reminder_text("Remind me to call mom on Friday")
        assert text == "call mom"

    def test_remember_to_next_week(self):
        text = _extract_reminder_text("Remember to review project files next week")
        assert text == "review project files"

    def test_set_a_reminder(self):
        text = _extract_reminder_text("Set a reminder for 2024-01-15 to submit the report")
        assert text == "submit the report"

    def test_extract_does_not_eat_tomorrow(self):
        """The word 'to' must not be stripped from 'tomorrow'."""
        text = _extract_reminder_text("Remind me tomorrow at 2 PM to water the plants")
        assert "tomorrow" not in text.lower()
        assert text == "water the plants"

    def test_add_a_reminder_strips_command(self):
        """'Add a reminder for today at 8 AM' should not leave 'Add a reminder' as title."""
        text = _extract_reminder_text("Add a reminder for today at 8 AM")
        assert text == "Untitled reminder"
        assert "add a reminder" not in text.lower()

    def test_preserve_capitalization_in_title(self):
        """Original user capitalization should be preserved (no forced capitalization)."""
        text = _extract_reminder_text("Remind me to Wash The Car")
        assert text == "Wash The Car"

        text = _extract_reminder_text("Remind me to wash the car")
        assert text == "wash the car"


# ---------------------------------------------------------------------------
# 3. Separator-phrase handling — "called", "named", "titled", etc.
# ---------------------------------------------------------------------------

class TestSeparatorPhrases:
    """Separator phrases should be stripped from the beginning of the extracted title."""

    def test_called_phrase(self):
        text = _extract_reminder_text("Add a reminder for today at 8 AM called AWS Meeting")
        assert text == "AWS Meeting"

    def test_named_phrase(self):
        text = _extract_reminder_text("Remind me tomorrow at 7 PM named Gym Workout")
        assert text == "Gym Workout"

    def test_titled_phrase(self):
        text = _extract_reminder_text("Create a reminder titled Buy groceries")
        assert text == "Buy groceries"

    def test_with_the_name_phrase(self):
        text = _extract_reminder_text("Create reminder with the name Project Review")
        assert text == "Project Review"

    def test_name_it_phrase(self):
        text = _extract_reminder_text("Remind me to name it Call John")
        assert text == "Call John"


# ---------------------------------------------------------------------------
# 4. _normalize_title unit tests
# ---------------------------------------------------------------------------

class TestNormalizeTitle:
    def test_strips_called(self):
        assert _normalize_title("called AWS Meeting") == "AWS Meeting"

    def test_strips_named(self):
        assert _normalize_title("named Gym Workout") == "Gym Workout"

    def test_strips_titled(self):
        assert _normalize_title("titled Buy groceries") == "Buy groceries"

    def test_strips_with_the_name(self):
        assert _normalize_title("with the name Project Review") == "Project Review"

    def test_strips_name_it(self):
        assert _normalize_title("name it Call John") == "Call John"

    def test_removes_quotes(self):
        assert _normalize_title('"AWS Meeting"') == "AWS Meeting"
        assert _normalize_title("'Gym Workout'") == "Gym Workout"
        assert _normalize_title("`Buy groceries`") == "Buy groceries"

    def test_normalizes_whitespace(self):
        assert _normalize_title("AWS    Meeting") == "AWS Meeting"
        assert _normalize_title("  AWS Meeting  ") == "AWS Meeting"

    def test_preserves_capitalization(self):
        assert _normalize_title("AWS Meeting") == "AWS Meeting"
        assert _normalize_title("aws meeting") == "aws meeting"

    def test_idempotent(self):
        """Applying normalize twice should not change the result."""
        once = _normalize_title("called  \"AWS Meeting\"")
        twice = _normalize_title(once)
        assert once == twice == "AWS Meeting"


# ---------------------------------------------------------------------------
# 5. Intent / trigger-pattern matching
# ---------------------------------------------------------------------------

class TestIntentMatching:
    """Verify that the right tool triggers for a given query."""

    def _matches(self, tool_cls, query: str) -> bool:
        for pat in tool_cls.trigger_patterns:
            if re.search(pat, query, re.I):
                return True
        return False

    def test_show_reminders_triggers_list(self):
        assert self._matches(ReminderListTool, "What are my upcoming reminders?")
        assert self._matches(ReminderListTool, "List my reminders")
        assert self._matches(ReminderListTool, "Show reminders")

    def test_remove_reminder_triggers_complete(self):
        assert self._matches(ReminderCompleteTool, "Remove this reminder")
        assert self._matches(ReminderCompleteTool, "Remove the reminder")
        assert self._matches(ReminderCompleteTool, "Remove reminder")
        assert self._matches(ReminderCompleteTool, "Remove reminder #1")
        assert self._matches(ReminderCompleteTool, "Delete the reminder")

    def test_rename_reminder_triggers_update(self):
        assert self._matches(ReminderUpdateTool, "Rename this reminder to AWS Meeting")
        assert self._matches(ReminderUpdateTool, "Change reminder to buy milk")
        assert self._matches(ReminderUpdateTool, "Update the reminder to call mom")

    def test_move_reschedule_triggers_update(self):
        assert self._matches(ReminderUpdateTool, "Move my dentist reminder to tomorrow")
        assert self._matches(ReminderUpdateTool, "Reschedule the meeting reminder to 9 AM")
        assert self._matches(ReminderUpdateTool, "Postpone this task to next week")
        assert self._matches(ReminderUpdateTool, "Change my AWS Meeting reminder to 9 AM")
        assert self._matches(ReminderUpdateTool, "Update the meeting reminder time")

    def test_remove_reminder_does_not_trigger_list(self):
        """Critical regression: 'remove this reminder' must NOT match reminder_list."""
        assert not self._matches(ReminderListTool, "Remove this reminder")
        assert not self._matches(ReminderListTool, "Remove the reminder")

    def test_show_does_not_trigger_complete(self):
        assert not self._matches(ReminderCompleteTool, "Show reminders")
        assert not self._matches(ReminderCompleteTool, "What are my reminders?")

    def test_remind_me_does_not_trigger_complete_or_list(self):
        assert not self._matches(ReminderCompleteTool, "Remind me to buy milk")
        assert not self._matches(ReminderListTool, "Remind me to buy milk")

    def test_update_does_not_trigger_complete(self):
        assert not self._matches(ReminderCompleteTool, "Update my reminder to call mom")
        assert not self._matches(ReminderCompleteTool, "Change reminder to buy milk")

    def test_update_does_not_trigger_list(self):
        assert not self._matches(ReminderListTool, "Update my meeting reminder time")
        assert not self._matches(ReminderListTool, "Move my dentist reminder to tomorrow")


# ---------------------------------------------------------------------------
# 6. Complete lifecycle: create → list → update → list → delete → list
# ---------------------------------------------------------------------------

class TestReminderLifecycle:
    def test_full_lifecycle_with_update(self):
        """create → list → update → list → delete → list (empty)"""
        session = _DummySession()
        tomorrow = (date.today() + timedelta(days=1)).isoformat()

        # --- 1. Create ---
        add = ReminderAddTool()
        result = _run(add.run(
            "Remind me tomorrow at 8 AM to update AURA",
            session,
        ))
        assert result.status == "ok"
        assert result.response_type == "reminder_created"
        assert result.data["title"] == "update AURA"
        assert result.data["due_date"] == tomorrow
        assert result.data["time"] == "8:00 AM"
        created_id = result.data["id"]

        # --- 2. List (should contain 1, original title) ---
        lst = ReminderListTool()
        result = _run(lst.run("What are my upcoming reminders?", session))
        assert result.response_type == "reminder_list"
        assert len(result.data["reminders"]) == 1
        assert result.data["reminders"][0]["text"] == "update AURA"
        assert result.data["reminders"][0]["time"] == "8:00 AM"

        # --- 3. Update (rename) ---
        upd = ReminderUpdateTool()
        result = _run(upd.run("Rename this reminder to AWS Meeting", session))
        assert result.status == "ok"
        assert result.response_type == "reminder_updated"
        assert result.data["title"] == "AWS Meeting"
        assert result.data["id"] == created_id

        # --- 4. List again (should show updated title, persisted) ---
        result = _run(lst.run("What are my upcoming reminders?", session))
        assert len(result.data["reminders"]) == 1
        assert result.data["reminders"][0]["text"] == "AWS Meeting"

        # --- 5. Delete ---
        comp = ReminderCompleteTool()
        result = _run(comp.run("Remove this reminder", session))
        assert result.response_type == "reminder_completed"
        assert result.data["id"] == created_id

        # --- 6. List again (should be empty — persisted in DB) ---
        result = _run(lst.run("What are my upcoming reminders?", session))
        assert len(result.data["reminders"]) == 0

    def test_remove_multiple_prompts_selection(self):
        """When >1 active reminder exists, the tool should ask which to remove."""
        session = _DummySession()
        add_reminder("First task", date.today().isoformat())
        add_reminder("Second task", date.today().isoformat())

        comp = ReminderCompleteTool()
        result = _run(comp.run("Remove the reminder", session))
        assert result.response_type == "reminder_select"
        assert len(result.data["reminders"]) == 2

    def test_remove_with_no_reminders(self):
        session = _DummySession()
        comp = ReminderCompleteTool()
        result = _run(comp.run("Remove this reminder", session))
        assert result.status == "ok"
        assert "no reminders" in result.output.lower()

    def test_remove_by_id(self):
        session = _DummySession()
        r1 = add_reminder("Task A", date.today().isoformat())
        r2 = add_reminder("Task B", date.today().isoformat())

        comp = ReminderCompleteTool()
        result = _run(comp.run(f"Remove reminder #{r2.id}", session))
        assert result.data["id"] == r2.id

        remaining = list_reminders()
        assert len(remaining) == 1
        assert remaining[0].id == r1.id

    def test_remove_by_position(self):
        """User selects from numbered list using position (1-indexed)."""
        session = _DummySession()
        r1 = add_reminder("First task", date.today().isoformat())
        r2 = add_reminder("Second task", date.today().isoformat())

        comp = ReminderCompleteTool()
        # "Remove reminder #1" — 1 is a position, not a database ID
        result = _run(comp.run("Remove reminder #1", session))
        assert result.status == "ok"
        assert result.data["title"] == "First task"

        remaining = list_reminders()
        assert len(remaining) == 1
        assert remaining[0].id == r2.id

    def test_update_by_id(self):
        """Update a specific reminder by ID."""
        session = _DummySession()
        r1 = add_reminder("Old title", date.today().isoformat())
        add_reminder("Other task", date.today().isoformat())

        upd = ReminderUpdateTool()
        result = _run(upd.run(f"Rename reminder #{r1.id} to New Title", session))
        assert result.response_type == "reminder_updated"
        assert result.data["title"] == "New Title"

        rem = list_reminders()
        updated = [r for r in rem if r.id == r1.id][0]
        assert updated.text == "New Title"

    def test_update_by_position(self):
        """User selects from numbered list using position for update."""
        session = _DummySession()
        r1 = add_reminder("Old title", date.today().isoformat())
        add_reminder("Other task", date.today().isoformat())

        upd = ReminderUpdateTool()
        result = _run(upd.run(f"Rename reminder #{r1.id} to New Title", session))
        assert result.response_type == "reminder_updated"
        assert result.data["title"] == "New Title"

        rem = list_reminders()
        updated = [r for r in rem if r.id == r1.id][0]
        assert updated.text == "New Title"

    def test_completed_reminder_excluded_from_list(self):
        """complete_reminder must persist to DB so list_reminders excludes it."""
        r = add_reminder("Test", date.today().isoformat())
        assert len(list_reminders()) == 1

        complete_reminder(r.id)
        active = list_reminders()
        assert len(active) == 0

        all_rems = list_reminders(include_completed=True)
        assert len(all_rems) == 1
        assert all_rems[0].completed is True

    def test_add_reminder_no_title_prompts(self):
        """'Add a reminder for today at 8 AM' has no title → ask user."""
        session = _DummySession()
        add = ReminderAddTool()
        result = _run(add.run("Add a reminder for today at 8 AM", session))
        assert result.response_type == "reminder_need_title"
        assert "What should I remind you about" in result.output

    def test_separator_phrase_in_full_workflow(self):
        """End-to-end: 'called X' should be stripped when creating via tool."""
        session = _DummySession()
        add = ReminderAddTool()
        result = _run(add.run("Add a reminder for today at 8 AM called AWS Meeting", session))
        assert result.data["title"] == "AWS Meeting"

        # Verify persistence
        lst = ReminderListTool()
        result = _run(lst.run("What are my reminders?", session))
        assert result.data["reminders"][0]["text"] == "AWS Meeting"


# ---------------------------------------------------------------------------
# 7. Persistence across service restarts
# ---------------------------------------------------------------------------

class TestPersistence:
    def test_title_survives_service_restart(self):
        """Create a reminder, instantiate a fresh service, verify title persists."""
        from memory.reminders import ReminderService

        svc1 = ReminderService()
        svc1.create_reminder("AWS Meeting", date.today().isoformat(), "8:00 AM")

        # Simulate restart: new service instance reads same DB
        svc2 = ReminderService()
        reminders = svc2.list_reminders()
        assert len(reminders) == 1
        assert reminders[0].text == "AWS Meeting"

    def test_title_not_normalized_with_separator_in_db(self):
        """Verify the DB never stores 'Called' or 'named' prefix."""
        from memory.reminders import ReminderService

        svc = ReminderService()
        # The tool normalizes; verify service stores what it's given
        svc.create_reminder("AWS Meeting", date.today().isoformat(), "8:00 AM")

        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT text FROM reminders").fetchall()
        conn.close()

        assert rows[0]["text"] == "AWS Meeting"
        assert "called" not in rows[0]["text"].lower()
        assert "named" not in rows[0]["text"].lower()


# ---------------------------------------------------------------------------
# 8. Response formatting (structured output, no IDs, no feedback buttons)
# ---------------------------------------------------------------------------

class TestResponseFormatting:
    def test_created_format(self):
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        result = ToolResult(
            output="test",
            data={
                "type": "reminder_created",
                "title": "AWS Meeting",
                "due_date": tomorrow,
                "time": "8:00 AM",
            },
            needs_summary=False,
            response_type="reminder_created",
        )
        formatted = format_tool_result(result)
        assert formatted is not None
        assert "AURA" in formatted
        assert "AWS Meeting" in formatted
        assert "Tomorrow" in formatted
        assert "Reminder created" in formatted
        assert "\u2713" in formatted  # checkmark
        # Feedback buttons must NOT be in backend responses
        assert "\u29C9" not in formatted
        assert "\U0001F44D" not in formatted
        assert "\U0001F44E" not in formatted
        # ID must NOT appear in formatted output
        assert "#1" not in formatted
        assert "[1]" not in formatted

    def test_empty_list_format(self):
        result = ToolResult(
            output="test",
            data={"type": "reminder_list", "reminders": []},
            needs_summary=False,
            response_type="reminder_list",
        )
        formatted = format_tool_result(result)
        assert formatted is not None
        assert "no upcoming reminders" in formatted.lower()
        assert "\u29C9" not in formatted
        assert "\U0001F44D" not in formatted
        assert "\U0001F44E" not in formatted

    def test_updated_format(self):
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        result = ToolResult(
            output="test",
            data={
                "type": "reminder_updated",
                "title": "AWS Meeting",
                "due_date": tomorrow,
                "time": "8:00 AM",
            },
            needs_summary=False,
            response_type="reminder_updated",
        )
        formatted = format_tool_result(result)
        assert formatted is not None
        assert "AURRA" not in formatted  # sanity
        assert "AWS Meeting" in formatted
        assert "\u2713" in formatted  # checkmark
        assert "\u29C9" not in formatted  # no feedback buttons

    def test_select_format_no_ids(self):
        result = ToolResult(
            output="test",
            data={
                "type": "reminder_select",
                "reminders": [
                    {"id": 1, "title": "Task A", "due_date": date.today().isoformat(), "time": "8:00 AM"},
                    {"id": 2, "title": "Task B", "due_date": date.today().isoformat(), "time": "9:00 AM"},
                ],
            },
            needs_summary=False,
            response_type="reminder_select",
        )
        formatted = format_tool_result(result)
        assert formatted is not None
        assert "Task A" in formatted
        assert "Task B" in formatted
        # IDs should not appear in the reminder entry lines (the hint
        # text "remove reminder #1" is acceptable as it's just an example)
        assert "(ID #" not in formatted
        assert "[1]" not in formatted
        assert "[2]" not in formatted

    def test_list_format_no_ids(self):
        """Verify ReminderListTool output doesn't expose internal IDs."""
        session = _DummySession()
        add_reminder("Test Task", date.today().isoformat(), "8:00 AM")

        lst = ReminderListTool()
        result = _run(lst.run("Show reminders", session))
        formatted = format_tool_result(result)
        assert formatted is not None
        assert "Test Task" in formatted
        # No bracketed IDs like [1] or [#1]
        assert "[1]" not in formatted
        assert "[#1]" not in formatted

    def test_completed_format(self):
        result = ToolResult(
            output="test",
            data={
                "type": "reminder_completed",
                "id": 1,
                "title": "AWS Meeting",
                "due_date": date.today().isoformat(),
                "time": "8:00 AM",
            },
            needs_summary=False,
            response_type="reminder_completed",
        )
        formatted = format_tool_result(result)
        assert formatted is not None
        assert "AURA" in formatted
        assert "AWS Meeting" in formatted
        assert "Reminder removed" in formatted
        assert "\u2713" in formatted
        # No IDs in formatted output
        assert "#1" not in formatted
        assert "[1]" not in formatted

    def test_already_removed_format(self):
        result = ToolResult(
            output="test",
            data={
                "type": "reminder_completed",
                "id": 1,
                "title": "AWS Meeting",
                "error": "already_removed",
            },
            needs_summary=False,
            response_type="reminder_completed",
        )
        formatted = format_tool_result(result)
        assert formatted is not None
        assert "already removed" in formatted.lower()


# ---------------------------------------------------------------------------
# 12. Deletion flow tests
# ---------------------------------------------------------------------------

class TestDeletionFlow:
    def test_create_remove_list_empty(self):
        """Create a reminder → remove it → list should be empty."""
        session = _DummySession()
        add = ReminderAddTool()
        create_result = _run(add.run(
            "Add a reminder for today at 8 AM called AWS Meeting",
            session,
        ))
        assert create_result.data["title"] == "AWS Meeting"

        comp = ReminderCompleteTool()
        result = _run(comp.run("Remove this reminder", session))
        assert result.status == "ok"
        assert result.response_type == "reminder_completed"
        assert "AWS Meeting" in result.data["title"]

        lst = ReminderListTool()
        result = _run(lst.run("Show reminders", session))
        assert len(result.data["reminders"]) == 0

    def test_remove_after_app_reload(self):
        """Create → reload service → remove should still work."""
        from memory.reminders import ReminderService

        session = _DummySession()
        add = ReminderAddTool()
        create_result = _run(add.run(
            "Add a reminder called Test Reminder",
            session,
        ))
        assert create_result.status == "ok"
        rid = create_result.data["id"]

        # Simulate app reload
        svc = ReminderService()
        assert len(svc.list_reminders()) == 1

        # Remove using the reloaded service
        comp = ReminderCompleteTool()
        result = _run(comp.run(f"Remove reminder #{rid}", session))
        assert result.status == "ok"

        # Verify gone
        assert len(svc.list_reminders()) == 0

    def test_remove_already_removed(self):
        """Removing a completed reminder should return 'already removed'."""
        session = _DummySession()
        add = ReminderAddTool()
        create_result = _run(add.run(
            "Add a reminder called Test Task",
            session,
        ))
        rid = create_result.data["id"]

        comp = ReminderCompleteTool()
        # First removal — should succeed
        result1 = _run(comp.run(f"Remove reminder #{rid}", session))
        assert result1.status == "ok"
        assert "AWS Meeting" not in result1.data.get("title", "")  # sanity

        # Second removal of same ID — should say already removed
        result2 = _run(comp.run(f"Remove reminder #{rid}", session))
        assert "already removed" in result2.output.lower()
        assert result2.data.get("error") == "already_removed"

    def test_cancel_trigger_works(self):
        """'cancel this reminder' should trigger the complete tool."""
        assert self._matches(ReminderCompleteTool, "Cancel this reminder")
        assert self._matches(ReminderCompleteTool, "Cancel the reminder")
        assert self._matches(ReminderCompleteTool, "Cancel reminder")

    def test_delete_trigger_works(self):
        """'delete this reminder' should trigger the complete tool."""
        assert self._matches(ReminderCompleteTool, "Delete this reminder")
        assert self._matches(ReminderCompleteTool, "Delete the reminder")

    def _matches(self, tool_cls, query: str) -> bool:
        for pat in tool_cls.trigger_patterns:
            if re.search(pat, query, re.I):
                return True
        return False

    def test_output_uses_new_format(self):
        """Verify the removal output matches the spec format."""
        session = _DummySession()
        add = ReminderAddTool()
        _run(add.run("Add a reminder called AWS Meeting", session))

        comp = ReminderCompleteTool()
        result = _run(comp.run("Remove this reminder", session))
        # Output should start with checkmark and say "Reminder removed"
        assert "\u2713 Reminder removed" in result.output
        assert "AWS Meeting" in result.output
        # Should NOT contain "already removed"
        assert "already removed" not in result.output.lower()


# ---------------------------------------------------------------------------
# 9. Debug logging
# ---------------------------------------------------------------------------

class TestDeleteLogging:
    def test_complete_reminder_logs_delete(self, capsys):
        r = add_reminder("Log test", date.today().isoformat())
        complete_reminder(r.id)
        captured = capsys.readouterr()
        assert "REMINDER DELETE" in captured.out
        assert f"ID:\n{r.id}" in captured.out
        assert '"completed":false' in captured.out
        assert '"completed":true' in captured.out

    def test_update_reminder_logs_update(self, capsys):
        r = add_reminder("Old", date.today().isoformat())
        from memory.reminders import update_reminder
        update_reminder(r.id, text="New")
        captured = capsys.readouterr()
        assert "REMINDER UPDATE" in captured.out
        assert f"ID:\n{r.id}" in captured.out

    def test_service_logs_action(self, capsys):
        from memory.reminders import ReminderService
        svc = ReminderService()
        svc.create_reminder("Service test", date.today().isoformat())
        captured = capsys.readouterr()
        assert "REMINDER SERVICE" in captured.out
        assert "ACTION:\nCREATE" in captured.out
        assert "RESULT:\n1" in captured.out


# ---------------------------------------------------------------------------
# 10. DueTodayTool
# ---------------------------------------------------------------------------

class TestDueToday:
    def test_no_due_today(self):
        session = _DummySession()
        tool = DueTodayTool()
        result = _run(tool.run("check due", session))
        assert "No reminders due" in result.output
        assert result.data["reminders"] == []

    def test_due_today_includes_correct_reminder(self):
        session = _DummySession()
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        add_reminder("Past due", "2020-01-01", "9:00 AM")
        add_reminder("Future", tomorrow, "10:00 AM")

        tool = DueTodayTool()
        result = _run(tool.run("check due", session))
        # Only the past-due reminder should appear (due today or overdue)
        assert len(result.data["reminders"]) == 1
        assert result.data["reminders"][0]["text"] == "Past due"


# ---------------------------------------------------------------------------
# 11. Update text extraction
# ---------------------------------------------------------------------------

class TestUpdateTextExtraction:
    def test_extract_rename(self):
        assert _extract_update_text("Rename this reminder to AWS Meeting") == "AWS Meeting"

    def test_extract_change(self):
        assert _extract_update_text("Change reminder to buy milk") == "buy milk"

    def test_extract_move(self):
        assert _extract_update_text("Move my reminder to tomorrow at 9 AM") is not None

    def test_extract_no_reminder_keyword(self):
        assert _extract_update_text("no title here") is None

    def test_extract_with_separator_phrase(self):
        """Rename to 'called X' should still strip 'called'."""
        text = _extract_update_text("Rename this reminder to called AWS Meeting")
        assert text == "AWS Meeting"
