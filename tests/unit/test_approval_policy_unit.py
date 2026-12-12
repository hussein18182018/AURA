import pytest

from core.response_formatter import format_tool_result
from core.session import Session
from tools.app_control.registry import (
    ActionNotAllowedError,
    AppNotFoundError,
    AppRegistry,
)
from tools.base_tool import ToolResult


def _registry() -> AppRegistry:
    return AppRegistry(
        {
            "notepad": {
                "name": "Notepad",
                "aliases": ["notepad", "text editor"],
                "actions": ["open"],
            },
            "music": {
                "name": "Music",
                "aliases": ["music"],
                "actions": ["open"],
            },
            "youtube_music": {
                "name": "YouTube Music",
                "aliases": ["youtube music", "yt music"],
                "actions": ["open", "open_url"],
            },
        }
    )


def test_allowed_action_passes():
    _registry().check_action_allowed("notepad", "open")


def test_disallowed_action_raises():
    with pytest.raises(ActionNotAllowedError):
        _registry().check_action_allowed("notepad", "close")


def test_unknown_app_raises():
    with pytest.raises(AppNotFoundError):
        _registry().check_action_allowed("no_such_app", "open")


def test_get_unknown_app_raises():
    with pytest.raises(AppNotFoundError):
        _registry().get("no_such_app")


def test_resolve_alias_matches():
    reg = _registry()
    assert reg.resolve_alias("open notepad please") == "notepad"


def test_resolve_alias_longest_match_wins():
    reg = _registry()
    assert reg.resolve_alias("play some youtube music") == "youtube_music"


def test_resolve_alias_no_match_returns_none():
    assert _registry().resolve_alias("open a spreadsheet") is None


def test_session_pending_clarification_defaults():
    session = Session("a1")
    assert session.pending_clarification is None
    assert session.clarification_history == {}
    session.pending_clarification = {"tool": "fake", "question": "Which one?"}
    assert session.pending_clarification["question"] == "Which one?"
    session.pending_clarification = None
    assert session.pending_clarification is None


def test_clarification_result_is_formatted_with_options():
    result = ToolResult(
        output="",
        status="clarification_required",
        response_type="clarification_required",
        data={
            "question": "Which document did you mean?",
            "options": [
                {"label": "Budget draft"},
                {"label": "Final budget", "id": "doc-2"},
            ],
        },
    )
    text = format_tool_result(result)
    assert text is not None
    assert "Which document did you mean?" in text
    assert "Budget draft" in text
    assert "Final budget" in text
    assert "(ID: doc-2)" in text


def test_clarification_without_options_still_asks_question():
    result = ToolResult(
        output="",
        status="clarification_required",
        response_type="clarification_required",
        data={"question": "Which one did you mean?"},
    )
    text = format_tool_result(result)
    assert text is not None
    assert "Which one did you mean?" in text


def test_unformatted_result_type_returns_none():
    result = ToolResult(output="plain", data={}, response_type="no_such_type")
    assert format_tool_result(result) is None
