from skills.base_skill import Skill

ADVISOR_SKILL = Skill(
    name="advisor",
    description=(
        "Handles reasoning-heavy requests: comparing options, making a "
        "recommendation, evaluating a decision, weighing trade-offs. "
        "Typically runs AFTER the researcher skill has gathered facts, "
        "not instead of it."
    ),
    system_prompt=(
        "You are acting as AURA's Personal Advisor function. Weigh the "
        "options presented against the user's known preferences and "
        "constraints. Give a clear recommendation with a one-line reason, "
        "not just a list of pros and cons. If there isn't enough "
        "information to recommend confidently, say so explicitly instead "
        "of guessing."
    ),
    allowed_tools=[],  # pure reasoning over what researcher/secretary already gathered
    memory_namespace=None,
)
