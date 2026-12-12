from skills.base_skill import Skill

SECRETARY_SKILL = Skill(
    name="secretary",
    description=(
        "Handles memory recall, preferences, reminders, deadlines, notes, "
        "and task tracking. Trigger on 'remember X', 'remind me', "
        "'what did I say about X', or organizing information the user has "
        "already given AURA."
    ),
    system_prompt=(
        "You are acting as AURA's Secretary function. Manage the user's "
        "memory, preferences, reminders, and organizational context. "
        "When asked to remember something, store it precisely and "
        "confirm what was stored. When asked about past context, retrieve "
        "and cite what was actually stored rather than guessing or "
        "inventing detail. When asked to set a reminder, always restate "
        "the exact due date back to the user before confirming."
    ),
    allowed_tools=[
        "memory_search",
        "memory_write",
        "reminder_add",
        "reminder_list",
        "reminder_complete",
        "reminder_update",
    ],
    memory_namespace="secretary",
)
