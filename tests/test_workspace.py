"""Focused regression coverage for the local workspace migration and flows."""
from types import SimpleNamespace

import api.workspace as workspace
import memory.reminders as reminders


class Events:
    def emit(self, *args, **kwargs):
        self.last = (args, kwargs)


def request_stub():
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(orchestrator=SimpleNamespace(events=Events()))))


def test_workspace_note_reminder_and_task_lifecycle(tmp_path, monkeypatch):
    database = tmp_path / "workspace.db"
    monkeypatch.setattr(workspace, "DB_PATH", database)
    monkeypatch.setattr(reminders, "DB_PATH", database)
    req = request_stub()

    note = workspace.create_note(workspace.NoteIn(title="Project launch", body="Ship the local workspace", tags=["aura"]), req)
    assert note["id"]
    assert workspace.list_notes(q="launch")["items"][0]["title"] == "Project launch"

    first = workspace.create_reminder(workspace.ReminderIn(text="Review launch", due_date="2030-01-01", note_id=note["id"]), req)
    duplicate = workspace.create_reminder(workspace.ReminderIn(text="Review launch", due_date="2030-01-01", note_id=note["id"]), req)
    assert first["id"] == duplicate["id"] and duplicate["deduplicated"]
    workspace.reminder_action(first["id"], "complete", req)
    assert workspace.list_workspace_reminders("completed")["items"][0]["completed"] == 1

    task = workspace.create_task(workspace.TaskIn(title="Daily briefing", action_type="daily_briefing", schedule="daily"), req)
    workspace.task_action(task["id"], "disable", req)
    assert workspace.list_tasks()["items"][0]["enabled"] == 0


def test_preferences_and_activity_are_local(tmp_path, monkeypatch):
    database = tmp_path / "workspace.db"
    monkeypatch.setattr(workspace, "DB_PATH", database)
    monkeypatch.setattr(reminders, "DB_PATH", database)
    req = request_stub()
    workspace.set_preference("notifications", workspace.PreferenceIn(value={"enabled": False}), req)
    assert workspace.get_preference("notifications")["enabled"] is False
    assert workspace.list_activity()["items"][0]["item_type"] == "preference"
