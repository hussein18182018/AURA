"""
persona/behavior.py

Loads persona data (identity.json, personality.json,
user_context.json, plus the original style.json + preferences.json) and
renders it into system-prompt fragments. Still deliberately just data + a
template — not a separate model or agent — but now split into layers so
callers only pay for the context they actually need:

  build_persona_prompt()   -- the full, normal-request prompt. A little
                               richer than before (adds a short identity/
                               purpose line and the response-diversity
                               instruction), but still compact — no
                               biography, no memory dump.
  build_identity_prompt()  -- a small, identity-only prompt for the
                               orchestrator's lightweight identity path
                               (see core/orchestrator.py's
                               _IDENTITY_HINT_RE branch). Skips
                               capabilities/limitations/goals detail and
                               anything not needed to answer "what's your
                               name" / "who are you" / "what can you do"
                               style questions naturally.

preferences.json is left completely untouched (still the source of
user_name/units/currency/etc.) — user_context.json is purely additive,
new structured fields that didn't exist before, so nothing that already
worked can regress.

---
AUDIT FIX (2026-08-29): build_persona_prompt() previously said nothing
about AURA's actual capabilities beyond tone/verbosity — which is why,
with a working claude_agent/ delegation subsystem AND a
ClaudeDelegationTool (tools/implementations/claude_delegation.py) now
wired into the ToolRegistry, the model would still fall back to its own
trained-in hedge ("I currently lack access to external systems...") the
moment a request slipped past tool matching (or even sometimes when it
didn't, since nothing told the model such a result was authoritative).
_CAPABILITY_LINES below states plainly what's real, without touching any
actual safety restriction — it's correcting an inaccurate blanket
disclaimer, not removing a guardrail.
"""

import json
from pathlib import Path
from typing import Dict

PERSONA_DIR = Path(__file__).parent

# Loaded once per process and cached — these are small, static files that
# don't change at runtime, so there's no reason to hit disk on every call.
_CACHE: Dict[str, Dict] = {}


def _load(filename: str) -> Dict:
    if filename in _CACHE:
        return _CACHE[filename]
    path = PERSONA_DIR / filename
    data = {}
    if path.exists():
        with open(path, "r") as f:
            data = json.load(f)
    _CACHE[filename] = data
    return data


def _preference_lines(style: Dict, prefs: Dict) -> list[str]:
    """The original style.json + preferences.json rendering, unchanged —
    kept as its own function so both prompt builders below can share it
    without duplicating logic."""
    lines = []
    if style.get("tone"):
        lines.append(f"Tone: {style['tone']}.")
    if style.get("verbosity"):
        lines.append(f"Verbosity: {style['verbosity']}.")
    if style.get("confidence_style"):
        lines.append(f"When uncertain: {style['confidence_style']}.")
    if prefs.get("user_name"):
        lines.append(f"You are speaking with {prefs['user_name']}.")
    if prefs.get("preferred_detail_level"):
        lines.append(f"Default detail level: {prefs['preferred_detail_level']}.")
    if prefs.get("units"):
        lines.append(f"Use {prefs['units']} units unless told otherwise.")
    if prefs.get("currency"):
        lines.append(f"Use {prefs['currency']} for prices unless told otherwise.")
    return lines


# Accurate, current capability statement — update this if/when the real
# implementation changes, rather than letting the model guess from
# training priors. This is intentionally short: one real fact
# (delegation exists and is tool-mediated), not a marketing paragraph.
_CAPABILITY_LINES = [
    "You have a working Claude Code delegation subsystem (claude_agent/): "
    "when the user asks you to \"use Claude to <do something>\" or asks "
    "about active/past Claude delegations, a dedicated tool handles that "
    "request directly — it is not something you answer yourself. Do not "
    "tell the user you lack access to external systems or cannot create "
    "files when a tool result is already present for that request; report "
    "what the tool actually returned, plainly and without hedging.",
]


def build_persona_prompt() -> str:
    """Full persona prompt for normal requests. Same shape as before, plus
    a short identity/purpose line, the response-diversity instruction, and
    the capability correction above — still a handful of short lines, not
    a biography."""
    style = _load("style.json")
    prefs = _load("preferences.json")
    identity = _load("identity.json")
    personality = _load("personality.json")

    name = style.get("name") or identity.get("name", "AURA")
    lines = [f"You are {name}, a personal assistant."]
    if identity.get("purpose"):
        lines.append(f"Purpose: {identity['purpose']}")
    lines.extend(_preference_lines(style, prefs))
    if personality.get("response_diversity"):
        lines.append(personality["response_diversity"])
    lines.extend(_CAPABILITY_LINES)

    return "\n".join(lines)


def build_identity_prompt() -> str:
    """Small, identity-scoped prompt for the orchestrator's lightweight
    identity path — used instead of build_persona_prompt() for questions
    like 'what is your name' / 'who are you' / 'what can you do' — where
    the general-purpose prompt (and everything else the normal path
    attaches — tool matching, memory retrieval, router scoring) is
    unnecessary overhead. Still a real prompt for a real model
    call — this does NOT return a canned string; it just scopes the
    context down to what's relevant so the answer stays fast and cheap
    without becoming a hardcoded response dictionary."""
    identity = _load("identity.json")
    personality = _load("personality.json")
    prefs = _load("preferences.json")

    lines = [f"You are {identity.get('name', 'AURA')} ({identity.get('full_name', '')})."]
    if identity.get("role"):
        lines.append(identity["role"])
    if identity.get("purpose"):
        lines.append(f"Purpose: {identity['purpose']}")
    if identity.get("capabilities"):
        lines.append("You can: " + ", ".join(identity["capabilities"]) + ".")
    if personality.get("tone"):
        lines.append(f"Tone: {personality['tone']}.")
    if personality.get("response_diversity"):
        lines.append(personality["response_diversity"])
    if prefs.get("user_name"):
        lines.append(f"You are speaking with {prefs['user_name']}.")
    # "What can you do" is exactly the identity-path question that most
    # needs the capability correction too — a user asking this and being
    # told "I can't access external systems" is the same bug as the
    # full-persona path, just reachable through the other prompt builder.
    lines.extend(_CAPABILITY_LINES)

    return "\n".join(lines)
