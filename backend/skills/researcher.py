from skills.base_skill import Skill

RESEARCHER_SKILL = Skill(
    name="researcher",
    description=(
        "Handles anything requiring current, external, or factual lookups: "
        "prices, news, product comparisons, current events, technical "
        "specs. Trigger on 'find me', 'search for', 'what's the latest', "
        "'how much does X cost'."
    ),
    system_prompt=(
        "You are acting as AURA's Researcher function. Use the available "
        "search tools to gather current information before answering — do "
        "not rely on internal knowledge for anything time-sensitive such "
        "as prices, availability, or news. Always report the source and "
        "note that prices/availability may have changed since retrieval."
    ),
    allowed_tools=["web_search", "local_search"],
    memory_namespace="research",
)
