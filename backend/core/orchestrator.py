"""
AURA's core brain. handle_stream() is an async generator: it emits
agent_step events (routing/tool/memory/planning/model) via the shared EventBus as it
goes, then yields real model tokens as they arrive from Ollama — no fake
delays, no keyword-only shortcuts.

Flow:
  0. Planning step — a short, non-streamed classification call against the
     already-loaded dense model decides whether a skill (researcher /
     secretary / advisor) applies and in what order. No second model is
     loaded and VRAM footprint is unchanged.
  1. If a plan exists — run each skill in sequence (non-streamed, same
     dense model, scoped prompt + tool whitelist per step). If exactly one
     step ran and it returned a deterministic, already-formatted tool
     response (ToolResult.needs_summary=False + response_type set), that
     response is returned as-is — it is NEVER re-paraphrased by the model.
     Only when more than one skill ran (or the step(s) need summarizing)
     does the orchestrator synthesize a combined final answer.
  1b. If no plan → tool routing / memory / router / generate (exactly like
     before, now with the persona prompt layered in).
  2. Memory: if the query references past context/docs (or RAG isn't
     disabled and retrieval scores well), retrieve + build a bounded
     [MEMORY CONTEXT] block sized to the chosen model's chunk budget.
  3. Router: weighted score -> dense / moe / hybrid.
  4. Generate: stream tokens from the chosen path, emitting a "token" event
     alongside each chunk for the HUD's live stream view (in addition to
     yielding it back to the HTTP/WS caller).
  5. Session update: record the turn, update sticky-reasoning state.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import AsyncIterator, Optional

from core.events import EventBus
from core.fusion import FusionEngine
from core.router import Router
from core.session import Session
from memory.rag import RAG
from memory.extraction import extract_text
from models.dense_model import DenseModel
from models.manager import ModelManager
from models.moe_model import MoEModel
from tools.registry import ToolRegistry
from skills.planner import build_planner_prompt, parse_plan
from skills.registry import get_skill, all_skills
from persona.behavior import build_persona_prompt, build_identity_prompt
from core.response_formatter import format_tool_result


# Cheap, deterministic pre-filter for the planning step — NOT a second
# model. Every skill's own trigger vocabulary (see researcher.py,
# secretary.py, advisor.py, and the rules in skills/planner.py's own
# PLANNER_SYSTEM_PROMPT) is keyword-based to begin with; this just checks
# for that same vocabulary with a regex BEFORE paying for a full extra
# dense-model round-trip to ask the model the same question. Anything that
# doesn't match still goes through the real planner — this only skips the
# call for queries that are obviously simple conversation (identity,
# personality, capability questions, small talk), which previously paid
# for a full planning inference cycle before the real answer even started
# streaming, for zero benefit (the planner would return steps: [] anyway).
_SKILL_HINT_RE = re.compile(
    r"\b(remember|remind(er)?|reminder|note|preferences?|deadline|schedule|task)\b"
    r"|\b(find me|search (for|my)|latest|news|price|cost|how much does)\b"
    r"|\b(compare|comparison|recommend(ation)?|should i|which is better|"
    r"pros and cons|versus|vs\.?)\b"
    r"|\bwhat did i (say|tell you|mention)\b",
    re.I,
)

# Lightweight identity path (see core/orchestrator.py's handle_stream and
# persona/behavior.py's build_identity_prompt). Deliberately conservative,
# same philosophy as _SKILL_HINT_RE above: a cheap, deterministic keyword
# check, NOT a second model. Only checked when _SKILL_HINT_RE has already
# failed to match (a query that's both a skill request AND phrased like an
# identity question — unlikely, but skill intent should always win). A
# match here swaps the FULL persona prompt + tool-match/memory-retrieval/
# router-scoring path for a small identity-scoped prompt straight into
# dense.stream() — still a real model call (so answers stay natural and
# varied, never a hardcoded string), just without the overhead that was
# always going to come back empty for these questions anyway.
_IDENTITY_HINT_RE = re.compile(
    r"\bwhat('?s| is) your name\b"
    r"|\bwho are you\b"
    r"|\bwhat can you do\b"
    r"|\btell me about yourself\b"
    r"|\bwhat are your capabilit(y|ies)\b"
    r"|\bwho am i\b"
    r"|\bwhat do you know about me\b"
    r"|\bwhat (is|are) your (goals?|purpose|limitations|weaknesses)\b"
    r"|\bhow do you work\b"
    r"|\bwhat('?s| is) your personality\b",
    re.I,
)

# ---- General clarification capability (pause → clarify → resume) ----
# Small, tool-agnostic helpers. Not a second orchestrator — just control-flow
# state stored on Session.pending_clarification.
_CANCEL_RE = re.compile(r"\b(cancel|never\s*mind|nevermind|stop|abort|forget\s*it|don'?t\s*prepare|no\s*thanks)\b", re.I)

def _resolve_clarification_answer(query: str, pending: dict) -> Optional[dict]:
    """Try to map *query* to one of pending['options']. Returns matched option or None."""
    if not pending or not pending.get("options"):
        return None
    q = query.strip()
    q_low = q.lower()
    opts = pending["options"]
    # 1. exact option id match
    for o in opts:
        if q_low == str(o.get("id", "")).lower():
            return o
    # 2. numeric choice 1..n
    if q.strip().isdigit():
        idx = int(q.strip())
        if 1 <= idx <= len(opts):
            return opts[idx - 1]
    # 3. location/label substring (e.g., "West Mifflin" or "Schenectady")
    # also handle state name ↔ abbreviation (PA ↔ Pennsylvania, NY ↔ New York)
    state_syn = {"pennsylvania": "pa", "new york": "ny"}
    for full, abbr in state_syn.items():
        if full in q_low:
            # find options matching that state
            matches = [o for o in opts if abbr in str(o.get("location","")).lower() or full in str(o.get("location","")).lower() or abbr in str(o.get("label","")).lower()]
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                # need tie-break with other words
                pass
    # handle abbreviation typed as "PA" or "NY" alone? Already covered by substring above, but ensure
    # Score each option by word overlap
    best = None
    best_score = 0
    q_words = [w for w in re.split(r"\W+", q_low) if len(w) >= 3]
    for o in opts:
        label_low = str(o.get("label", "")).lower()
        loc_low = str(o.get("location", "")).lower()
        combined = f"{label_low} {loc_low}"
        # direct substring of loc/label
        if q_low in label_low or q_low in loc_low or q_low in combined:
            # strong direct match
            return o
        score = sum(1 for w in q_words if w in combined)
        # also consider abbreviation match: if q contains "pa" and loc contains "pa"
        if "pennsylvania" in q_low and "pa" in loc_low:
            score += 1
        if "new york" in q_low and "ny" in loc_low:
            score += 1
        if score > best_score:
            best_score = score
            best = o
    # Need at least 1 significant word; for "West Mifflin" score will be 2
    if best and best_score >= 1:
        # ensure not ambiguous - if two options tie, return None
        # Check tie: count options with same best_score
        ties = sum(1 for o in opts if sum(1 for w in q_words if w in f"{str(o.get('label','')).lower()} {str(o.get('location','')).lower()}") == best_score)
        if ties == 1:
            return best
        # if tie, don't guess
        return None
    # 4. allow free text: if pending allow_free_text and query is reasonably specific, still no guess
    return None


class Orchestrator:
    def __init__(self):
        self.events = EventBus()
        self.dense = DenseModel()
        self.moe = MoEModel()
        self.manager = ModelManager(events=self.events)
        self.tools = ToolRegistry()
        self.rag = RAG()
        self.router = Router()
        self.fusion = FusionEngine(self.dense, self.moe)

        # ---- TEMPORARY DIAGNOSTIC: registry ground truth ----
        # Answers "are memory tools actually exposed, and under what
        # trigger patterns / skill whitelist" with zero guessing. Safe to
        # delete once the memory-routing investigation is closed — this is
        # not meant to be permanent logging.
        print("[DIAG] ==== Tool registry at startup ====", flush=True)
        for t in self.tools.all():
            print(f"[DIAG]   tool={t.name!r} status={getattr(t, 'status', 'ready')!r} "
                  f"trigger_patterns={t.trigger_patterns}", flush=True)
        print("[DIAG] ==== Skill registry at startup ====", flush=True)
        for s in all_skills():
            print(f"[DIAG]   skill={s.name!r} allowed_tools={s.allowed_tools} "
                  f"memory_namespace={s.memory_namespace!r}", flush=True)
        print("[DIAG] ==================================", flush=True)

    async def dry_run_route(self, query: str, session: Session) -> dict:
        """Powers /route — decides but never generates."""
        tool = None if session.debug_flags.get("disable_tools") else self.tools.match(query)
        decision = self.router.score(query, session)
        return {
            "would_use_tool": tool.name if tool else None,
            "route": "tool" if tool else decision.route,
            "score": decision.score,
            "signals": decision.signals,
        }

    # ---- attachment → memory ingestion ----------------------------------------
    # Called by POST /memory/index (and reusable from the chat pipeline when an
    # attachment arrives with the request).  Reuses the same index_document()
    # path as rebuild/sync so there is exactly one indexing implementation.
    def ingest_attachment(
        self, raw: bytes, filename: str, source: Optional[str] = None,
        memory_intent: bool = True,
    ) -> dict:
        """Extract text from *raw* (uploaded as *filename*), index it into FAISS,
        and return a structured result with before/after vector counts.

        The raw bytes are persisted to ``.aura/tmp/`` first (per the
        application's save-temporarily-then-extract contract) so that the
        original file is preserved on disk during processing.
        """
        effective_source = source or filename

        print(
            f"[ATTACHMENT]\n"
            f"filename={filename}\n"
            f"size={len(raw)}\n"
            f"memory_intent={'true' if memory_intent else 'false'}",
            flush=True,
        )

        tmp_dir = Path(".aura/tmp")
        tmp_dir.mkdir(parents=True, exist_ok=True)
        safe_name = filename.replace("/", "_").replace("\\", "_")
        tmp_path = tmp_dir / safe_name
        tmp_path.write_bytes(raw)
        text = extract_text(filename, raw)
        store = self.rag.store
        vectors_before = store.ntotal()
        chunks_indexed = self.rag.index_document(text, source=effective_source)
        vectors_after = store.ntotal()
        status = "success" if chunks_indexed > 0 else (
            "empty_file" if not text.strip() else "no_content"
        )

        print(
            f"[MEMORY INDEX]\n"
            f"chunks={chunks_indexed}\n"
            f"vectors_before={vectors_before}\n"
            f"vectors_after={vectors_after}",
            flush=True,
        )

        self.events.emit(
            "memory",
            f"Ingested attachment '{filename}' -> {chunks_indexed} chunks, "
            f"{vectors_before}→{vectors_after} vectors",
             data={
                "file": filename,
                "size": len(raw),
                "temp_path": str(tmp_path),
                "memory_intent": memory_intent,
                "chunks": chunks_indexed,
                "vectors_before": vectors_before,
                "vectors_after": vectors_after,
                "status": status,
            },
        )
         # ---- post-ingestion: retrieve the freshly-indexed chunks ----
        # Use the filename topic as the retrieval query so the just-indexed
        # content is pulled back immediately.  This bridges the ingestion
        # result and the chat pipeline — the chunks become the pre-retrieved
        # memory context that /chat can consume without re-querying RAG.
        topic = effective_source.rsplit(".", 1)[0] if "." in effective_source else effective_source
        retrieval_query = topic
        retrieved = self.rag.retrieve(retrieval_query)
        used = [c for c in retrieved if c.used]
        context_block = self.rag.build_context_block(retrieved, max_chunks=len(used)) or None

        print(
            f"[RETRIEVAL]\n"
            f"query={retrieval_query}\n"
            f"results={len(retrieved)}\n"
            f"used={len(used)}\n"
            f"context_len={len(context_block) if context_block else 0}",
            flush=True,
        )

        return {
            "source": effective_source,
            "chunks_indexed": chunks_indexed,
            "vectors_before": vectors_before,
            "vectors_after": vectors_after,
            "temp_path": str(tmp_path),
            "context": context_block,
            "retrieval_query": retrieval_query,
            "status": status,
        }

    async def handle_stream(
        self, query: str, session: Session, pre_context: Optional[str] = None
    ) -> AsyncIterator[str]:
        self.events.reset_trace()
        t_start = time.monotonic()
        persona_prompt = build_persona_prompt()
        self.events.emit("routing", f'Analyzing query: "{query[:60]}"')

        # ---- pending clarification check (general pause→clarify→resume) ----
        # First, handle HUD-bound answers with clarification_id (one-time lifecycle)
        if query.startswith("__clarification__:"):
            # format: __clarification__:<id>:<value>
            try:
                _, rest = query.split("__clarification__:", 1)
                clar_id, val = rest.split(":", 1)
            except ValueError:
                clar_id, val = "", query
            clar_id = clar_id.strip()
            val = val.strip()
            # Stale check: must match active pending id
            pending = getattr(session, "pending_clarification", None)
            active_id = pending.get("clarification_id") if pending else None
            if pending is None or clar_id != active_id:
                # stale — look up history
                hist = session.clarification_history.get(clar_id) if clar_id else None
                if hist:
                    if hist.get("cancelled"):
                        msg = "That clarification was cancelled."
                    else:
                        sel = hist.get("selected_label") or hist.get("selected_id") or "previous selection"
                        msg = f"That clarification has already been resolved. {sel} was selected."
                elif pending is not None and clar_id != active_id:
                    # active is different (B), old A is stale
                    hist2 = session.clarification_history.get(clar_id)
                    if hist2:
                        if hist2.get("cancelled"):
                            msg = "That clarification was cancelled."
                        else:
                            sel = hist2.get("selected_label") or hist2.get("selected_id") or "previous selection"
                            msg = f"That clarification has already been resolved. {sel} was selected."
                    else:
                        msg = "That clarification has already been resolved."
                else:
                    msg = "That clarification has already been resolved."
                self.events.emit("done", "Stale clarification", route="clarify")
                yield f"AURA\n\n{msg}"
                session.add_turn("user", val)
                session.add_turn("assistant", msg, route="clarify")
                return
            # active and matches — handle cancel/value
            q_low_val = val.lower()
            if _CANCEL_RE.search(q_low_val) or val.lower() == "cancel":
                # record history as cancelled
                session.clarification_history[clar_id] = {"cancelled": True, "question": pending.get("question")}
                session.last_resolved_clarification = {"id": clar_id, "cancelled": True}
                session.pending_clarification = None
                msg = "Cancelled."
                self.events.emit("done", "Clarification cancelled", route="clarify")
                yield f"AURA\n\n{msg}"
                session.add_turn("user", val)
                session.add_turn("assistant", msg, route="clarify")
                return
            resolved = _resolve_clarification_answer(val, pending)
            # also allow direct id pass-through if val is already an id
            if resolved is None and any(val.lower() == str(o.get("id","")).lower() for o in pending.get("options",[])):
                for o in pending["options"]:
                    if val.lower() == str(o.get("id","")).lower():
                        resolved = o
                        break
            if resolved is not None:
                # record history before clearing
                sel_label = resolved.get("label") or resolved.get("id")
                sel_id = resolved.get("id")
                session.clarification_history[clar_id] = {"selected_id": sel_id, "selected_label": sel_label, "resolved": True, "question": pending.get("question")}
                session.last_resolved_clarification = {"id": clar_id, "selected_id": sel_id, "selected_label": sel_label}
                session.pending_clarification = None
                tool_name = pending.get("tool") or pending.get("resume_context", {}).get("tool") or pending.get("data", {}).get("resume_context", {}).get("tool")
                rid = resolved.get("id")
                resume_q = f"prepare my documents for job {rid}"
                tool = self.tools.get(tool_name) if tool_name else None
                if tool:
                    self.events.emit("routing", f"Clarification resolved → resuming {tool_name} with {rid}")
                    async for chunk in self._run_tool_path(tool, resume_q, session, t_start, persona_prompt):
                        yield chunk
                    return
                query = resume_q
            else:
                # value didn't resolve - treat as stale/invalid for this clarification
                msg = "That clarification has already been resolved or could not be matched."
                yield f"AURA\n\n{msg}"
                session.add_turn("user", val)
                session.add_turn("assistant", msg, route="clarify")
                return

        if getattr(session, "pending_clarification", None) is not None:
            pending = session.pending_clarification
            q_low = query.strip().lower()
            # cancel via typed word (without id)
            if _CANCEL_RE.search(q_low):
                clar_id = pending.get("clarification_id")
                if clar_id:
                    session.clarification_history[clar_id] = {"cancelled": True, "question": pending.get("question")}
                    session.last_resolved_clarification = {"id": clar_id, "cancelled": True}
                session.pending_clarification = None
                msg = "Cancelled."
                self.events.emit("done", "Clarification cancelled", route="clarify")
                yield f"AURA\n\n{msg}"
                session.add_turn("user", query)
                session.add_turn("assistant", msg, route="clarify")
                return
            resolved = _resolve_clarification_answer(query, pending)
            if resolved is not None:
                clar_id = pending.get("clarification_id")
                sel_label = resolved.get("label") or resolved.get("id")
                sel_id = resolved.get("id")
                if clar_id:
                    session.clarification_history[clar_id] = {"selected_id": sel_id, "selected_label": sel_label, "resolved": True, "question": pending.get("question")}
                    session.last_resolved_clarification = {"id": clar_id, "selected_id": sel_id, "selected_label": sel_label}
                session.pending_clarification = None
                tool_name = pending.get("tool") or pending.get("resume_context", {}).get("tool") or pending.get("data", {}).get("resume_context", {}).get("tool")
                rid = resolved.get("id")
                resume_q = query
                tool = self.tools.get(tool_name) if tool_name else None
                if tool:
                    self.events.emit("routing", f"Clarification resolved → resuming {tool_name} with {rid}")
                    async for chunk in self._run_tool_path(tool, resume_q, session, t_start, persona_prompt):
                        yield chunk
                    return
                # fallback: treat resolved as new query
                query = resume_q
            else:
                # Not a clarification answer — keep pending, but allow unrelated new query to be handled normally
                # If the new query is clearly unrelated (e.g., weather) we keep pending for next turn
                # We proceed to normal handling without clearing pending
                pass

        # ---- lightweight identity path ----
        # Skill intent always wins if a query matches both (unlikely, but
        # e.g. "remember my name" should still hit the secretary skill, not
        # this path). Otherwise: "what is your name" / "who are you" /
        # "what can you do" style questions skip planning,
        # tool matching, memory retrieval, AND router scoring entirely —
        # none of them were ever going to return anything for these
        # questions anyway — and go straight to a SINGLE real model call
        # with a small, identity-scoped prompt (persona/behavior.py's
        # build_identity_prompt()) instead of the general-purpose one.
        # This is still a real generation, not a canned string, so answers
        # stay natural and vary turn to turn.
        if not _SKILL_HINT_RE.search(query) and _IDENTITY_HINT_RE.search(query):
            self.events.emit(
                "routing", "Identity/persona question — lightweight path", route="identity",
            )
            identity_prompt = build_identity_prompt()
            full_text_parts: list[str] = []
            async for token in self.dense.stream(
                query, session, context=None, system_prompt=identity_prompt
            ):
                full_text_parts.append(token)
                self.events.emit("token", token, route="identity", data={"token": token})
                yield token

            elapsed_ms = int((time.monotonic() - t_start) * 1000)
            self.events.emit(
                "done", "Identity response generated", route="identity",
                data={"elapsed_ms": elapsed_ms},
            )
            session.add_turn("user", query)
            session.add_turn("assistant", "".join(full_text_parts), route="identity")
            return

        # ---- 0. planning step: classify intent into a skill plan ----
        # One short, non-streamed call against the dense model decides
        # whether a skill (researcher/secretary/advisor) applies and
        # in what order.  Same VRAM footprint — just one more inference
        # call per user turn.
        #
        # Skipped entirely (see _SKILL_HINT_RE above) when the query has no
        # skill-relevant keywords at all — this is what made trivial
        # identity/persona questions ("what is your name?") pay for a full
        # extra model round-trip before the real answer even started
        # streaming, for an outcome (empty plan) the heuristic already
        # predicts correctly. Anything even slightly ambiguous still goes
        # through the real planner call below, unchanged.
        if _SKILL_HINT_RE.search(query):
            self.events.emit("planning", "Classifying intent")
            plan_raw = await self.dense.generate(
                query, session, context=None,
                system_prompt=build_planner_prompt(),
                max_tokens=200,
            )
            plan = parse_plan(plan_raw)
            self.events.emit("planning", f"Plan resolved: {len(plan)} step(s)")
            # ---- TEMPORARY DIAGNOSTIC ----
            print(f"[DIAG planner] query={query!r}", flush=True)
            print(f"[DIAG planner] raw_model_output={plan_raw!r}", flush=True)
            print(f"[DIAG planner] resolved_plan={plan}", flush=True)
        else:
            plan = []
            self.events.emit("planning", "Skipped — no skill-relevant keywords detected")
            print(f"[DIAG planner] query={query!r} — planning call SKIPPED (no skill keywords)", flush=True)

        if plan:
            # ---- 1. plan exists: run each skill in sequence ----
            # Dedupe consecutive-or-repeated identical skill entries — the
            # planner is a probabilistic LLM classification call, not a
            # deterministic one, and nothing about parse_plan() guarantees
            # a skill name appears at most once. Without this guard a plan
            # like [{"skill":"secretary"}, {"skill":"secretary"}] for a
            # single "add a reminder" message would run the underlying
            # mutating tool (reminder_add) twice and insert two rows for
            # what the user typed once.
            seen_skills: set[str] = set()
            step_results: list[dict] = []
            formatted_final: Optional[str] = None
            formatted_count = 0
            for step in plan:
                skill_name = step["skill"]
                if skill_name in seen_skills:
                    self.events.emit("routing", f"Skipping duplicate skill in plan: {skill_name}")
                    continue
                seen_skills.add(skill_name)
                skill = get_skill(skill_name)
                if skill is None:
                    continue
                self.events.emit("routing", f"Skill: {skill.name}")
                print(f"[DIAG plan-step] skill={skill.name!r} allowed_tools={skill.allowed_tools}", flush=True)
                result, is_formatted = await self._run_skill(
                    skill, query, session, step_results, pre_context
                )
                step_results.append({"skill": skill.name, "result": result})
                if is_formatted:
                    formatted_final = result
                    formatted_count += 1

            # ---- short-circuit: a single deterministic tool response is
            # ground truth (built by response_formatter.py straight from
            # ToolResult.data) and must never be re-paraphrased by the
            # model. Only fall through to synthesis when more than one
            # skill ran, or when nothing produced a formatted response
            # (e.g. the skill had to fall back to a free-form generation).
            if formatted_final is not None and len(step_results) == 1 and formatted_count == 1:
                elapsed_ms = int((time.monotonic() - t_start) * 1000)
                self.events.emit(
                    "done", "Formatted skill response", route="skills+format",
                    data={"elapsed_ms": elapsed_ms},
                )
                yield formatted_final
                session.add_turn("user", query)
                session.add_turn("assistant", formatted_final, route="skills+format")
                return

            # ---- 2. synthesize final answer from accumulated step results ----
            self.events.emit("model", "Synthesizing final answer from skill results")
            results_text = self._format_step_results(step_results)
            final_system = persona_prompt + "\n\nGathered results:\n" + results_text
            full_text_parts: list[str] = []
            async for token in self.dense.stream(
                query, session, context=pre_context, system_prompt=final_system
            ):
                full_text_parts.append(token)
                self.events.emit("token", token, route="skills", data={"token": token})
                yield token

            elapsed_ms = int((time.monotonic() - t_start) * 1000)
            self.events.emit(
                "done", "Response generated", route="skills",
                data={"elapsed_ms": elapsed_ms},
            )
            session.add_turn("user", query)
            session.add_turn(
                "assistant", "".join(full_text_parts), route="skills"
            )
            return

        # ---- 1. tool routing (no plan → fall through to existing flow) ----
        tool = None if session.debug_flags.get("disable_tools") else self.tools.match(query)
        print(f"[DIAG fallback-tool-match] query={query!r} matched_tool={tool.name if tool else None}", flush=True)
        if tool:
            async for chunk in self._run_tool_path(
                tool, query, session, t_start, persona_prompt
            ):
                yield chunk
            return

        # ---- 2. memory ----
        # When pre_context is provided (e.g. from a prior /memory/index call),
        # use it directly instead of re-querying the vector store.  This guarantees
        # the model receives the freshly-ingested chunks without relying on RAG
        # retrieval scoring — the application layer already knows the file exists.
        if pre_context:
            context = pre_context
            print(
                f"[CHAT CONTEXT]\n"
                f"memory_chunks_injected=true\n"
                f"context_len={len(context)}",
                flush=True,
            )
        else:
            context = await self._maybe_retrieve_memory(query, session)

        # ---- 3. route ----
        decision = self.router.score(query, session)
        self.events.emit(
            "routing",
            f"Weighted score {decision.score} -> {decision.route}",
            route=decision.route,
            confidence=decision.score,
            data={"signals": decision.signals},
        )
        if decision.route in ("moe", "hybrid"):
            session.enter_reasoning_mode()
        else:
            session.complete_task()

        # ---- 4. generate ----
        full_text_parts: list[str] = []
        if decision.route == "dense":
            self.events.emit("model", "Dense (fast) model engaged", route="dense")
            async for token in self.dense.stream(
                query, session, context, system_prompt=persona_prompt
            ):
                full_text_parts.append(token)
                self.events.emit("token", token, route="dense", data={"token": token})
                yield token

        elif decision.route == "moe":
            loaded = await self.manager.ensure_moe_loaded()
            if not loaded:
                self.events.emit("error", "MoE failed to load, falling back to dense", route="dense")
                async for token in self.dense.stream(
                    query, session, context, system_prompt=persona_prompt
                ):
                    full_text_parts.append(token)
                    yield token
            else:
                self.events.emit("model", "MoE (reasoning) model engaged", route="moe")
                async for token in self.moe.stream(
                    query, session, context, system_prompt=persona_prompt
                ):
                    full_text_parts.append(token)
                    self.events.emit("token", token, route="moe", data={"token": token})
                    yield token

        else:  # hybrid
            loaded = await self.manager.ensure_moe_loaded()
            if not loaded:
                self.events.emit("error", "MoE unavailable for hybrid, falling back to dense", route="dense")
                async for token in self.dense.stream(
                    query, session, context, system_prompt=persona_prompt
                ):
                    full_text_parts.append(token)
                    yield token
            else:
                async for token in self.fusion.hybrid_stream(
                    query, session, context, self.events,
                    system_prompt=persona_prompt,
                ):
                    full_text_parts.append(token)
                    self.events.emit("token", token, route="hybrid", data={"token": token})
                    yield token

        elapsed_ms = int((time.monotonic() - t_start) * 1000)
        self.events.emit("done", "Response generated", route=decision.route, data={"elapsed_ms": elapsed_ms})

        session.add_turn("user", query)
        session.add_turn("assistant", "".join(full_text_parts), route=decision.route)

    async def _maybe_retrieve_memory(self, query: str, session: Session) -> Optional[str]:
        if session.debug_flags.get("disable_rag"):
            return None
        chunks = self.rag.retrieve(query)
        used = [c for c in chunks if c.used]

        if not used:
            return None

        print(
            f"[MEMORY]\n"
            f"source={chunks[0].source if chunks else 'none'}\n"
            f"chunks={len(chunks)}\n"
            f"vectors={len(used)}",
            flush=True,
        )

        self.events.emit(
            "memory",
            f"Retrieved {len(used)}/{len(chunks)} chunks above relevance floor",
            data={"chunks": [c.to_dict() for c in chunks]},
        )

        max_chunks = self.dense.settings.moe_max_memory_chunks
        return self.rag.build_context_block(chunks, max_chunks=max_chunks)

    async def _run_tool_path(
        self, tool, query: str, session: Session, t_start: float,
        persona_prompt: Optional[str] = None,
    ) -> AsyncIterator[str]:
        self.events.emit("tool", f"{tool.name}() triggered", data={"tool": tool.name})
        session.enter_tool_chain(tool.name)

        results = await self.tools.run_chain(tool, query, session)
        for r in results:
            self.events.emit(
                "tool",
                f"{tool.name} step complete (status={r.status})",
                data=r.to_dict(),
            )

        final = results[-1]
        combined_output = "\n".join(r.output for r in results)

        # ---- clarification required (general pause→clarify→resume) ----
        if final.status == "clarification_required" or final.response_type == "clarification_required" or final.data.get("type") == "clarification_required":
            # store pending on session with unique id
            clar_id = final.data.get("clarification_id") or final.data.get("resume_context", {}).get("clarification_id")
            session.pending_clarification = {
                "clarification_id": clar_id,
                "tool": tool.name,
                "original_query": query,
                "question": final.data.get("question"),
                "options": final.data.get("options", []),
                "allow_free_text": final.data.get("allow_free_text", True),
                "resume_context": final.data.get("resume_context", {}),
                "data": final.data,
            }
            formatted = format_tool_result(final)
            out_text = formatted if formatted is not None else final.output
            self.events.emit("done", "Clarification required", route="clarify", data=final.to_dict())
            yield out_text
            session.add_turn("user", query)
            session.add_turn("assistant", out_text, route="clarify")
            # do not complete_task in a way that clears pending — keep pending
            return

        if final.status == "error":
            self.events.emit("error", f"Tool error: {final.output}")
            yield final.output
            session.add_turn("user", query)
            session.add_turn("assistant", final.output, route="tool")
            session.complete_task()
            return

        # --- Response formatter: structured types get a pre-built reply ---
        formatted = format_tool_result(final)
        if formatted is not None:
            elapsed_ms = int((time.monotonic() - t_start) * 1000)
            self.events.emit(
                "done", "Formatted tool response",
                route="tool+format", data={"elapsed_ms": elapsed_ms},
            )
            yield formatted
            session.add_turn("user", query)
            session.add_turn("assistant", formatted, route="tool+format")
            session.complete_task()
            return

        if not final.needs_summary:
            elapsed_ms = int((time.monotonic() - t_start) * 1000)
            self.events.emit("done", "Raw tool output returned", route="tool", data={"elapsed_ms": elapsed_ms})
            yield combined_output
            session.add_turn("user", query)
            session.add_turn("assistant", combined_output, route="tool")
            session.complete_task()
            return

        self.events.emit("model", "Dense engaged to summarize tool output", route="tool+dense")
        if tool.name == "system_monitor":
            # Explicit anti-fabrication instruction, specific to this tool:
            # the model must render ONLY the fields actually present in the
            # tool output below — never invent disk I/O, network, clock
            # speeds, or any other metric this tool doesn't report.
            summary_prompt = (
                f"Real, live system metrics just read from this machine:\n{combined_output}\n\n"
                f"Answering: {query}\n\n"
                "Present these exact numbers in a short, natural, readable way "
                "(e.g. short lines or bullets per metric). Use ONLY the metrics "
                "given above — do not mention disk, network, clock speed, or any "
                "other value that isn't explicitly present in the data above. "
                "If GPU data shows unavailable, say GPU metrics aren't available "
                "right now rather than guessing a value."
            )
        else:
            summary_prompt = f"Tool output:\n{combined_output}\n\nSummarize this for the user, answering: {query}"
        parts: list[str] = []
        async for token in self.dense.stream(
            summary_prompt, session, context=None, system_prompt=persona_prompt
        ):
            parts.append(token)
            self.events.emit("token", token, route="tool+dense", data={"token": token})
            yield token

        elapsed_ms = int((time.monotonic() - t_start) * 1000)
        self.events.emit("done", "Response generated", route="tool+dense", data={"elapsed_ms": elapsed_ms})
        session.add_turn("user", query)
        session.add_turn("assistant", "".join(parts), route="tool+dense")
        session.complete_task()

    # ---- skill execution -----------------------------------------------------

    async def _run_skill(
        self,
        skill,
        query: str,
        session: Session,
        prior_results: list[dict],
        pre_context: Optional[str] = None,
    ) -> tuple[str, bool]:
        """Execute a single skill step.

        Builds a scoped system prompt (persona + skill instructions),
        optionally retrieves memory filtered to the skill's namespace,
        matches and runs any tools in skill.allowed_tools, then either
        returns a deterministic formatted tool response, or generates one
        with the dense model.

        Returns (text, is_formatted). is_formatted=True means *text* is
        already a final, ground-truth response built by
        core.response_formatter.format_tool_result() from a
        needs_summary=False tool result — the caller must not paraphrase
        or re-synthesize it any further.
        """
        persona_prompt = build_persona_prompt()
        system_prompt = skill.build_prompt(persona_prompt)

        context_parts: list[str] = []

        if pre_context:
            context_parts.append(pre_context)

        # Scoped memory retrieval — keeps secretary vs researcher chunks separate
        if skill.memory_namespace and not session.debug_flags.get("disable_rag"):
            chunks = self.rag.retrieve(query, namespace=skill.memory_namespace)
            used = [c for c in chunks if c.used]
            if used:
                ns_context = self.rag.build_context_block(used, max_chunks=len(used))
                if ns_context:
                    context_parts.append(ns_context)

        # Prior step results so skills can build on each other
        if prior_results:
            results_text = self._format_step_results(prior_results)
            context_parts.append(f"[Previous steps]\n{results_text}")

        # Match and run tools from the skill's whitelist
        if not session.debug_flags.get("disable_tools"):
            tool = self.tools.match_from(query, skill.allowed_tools)
            print(f"[DIAG skill-tool-match] skill={skill.name!r} query={query!r} "
                  f"whitelist={skill.allowed_tools} matched_tool={tool.name if tool else None}", flush=True)
            if tool:
                self.events.emit(
                    "tool",
                    f"{tool.name}() triggered for skill '{skill.name}'",
                    data={"tool": tool.name},
                )
                results = await self.tools.run_chain(tool, query, session)
                for r in results:
                    self.events.emit(
                        "tool",
                        f"{tool.name} step complete (status={r.status})",
                        data=r.to_dict(),
                    )

                final = results[-1]

                # ---- clarification required (general) ----
                if final.status == "clarification_required" or final.response_type == "clarification_required" or final.data.get("type") == "clarification_required":
                    clar_id = final.data.get("clarification_id") or final.data.get("resume_context", {}).get("clarification_id")
                    session.pending_clarification = {
                        "clarification_id": clar_id,
                        "tool": tool.name,
                        "original_query": query,
                        "question": final.data.get("question"),
                        "options": final.data.get("options", []),
                        "allow_free_text": final.data.get("allow_free_text", True),
                        "resume_context": final.data.get("resume_context", {}),
                        "data": final.data,
                    }
                    formatted = format_tool_result(final)
                    out_text = formatted if formatted is not None else final.output
                    self.events.emit("done", "Clarification required", route="clarify", data=final.to_dict())
                    return out_text, True

                # If the tool returns a pre-formatted response (recognised
                # response_type, no model summary needed), return it directly.
                # This prevents the model from hallucinating over stale
                # conversation memory — the DB result is the source of truth.
                if (
                    final.status == "ok"
                    and not final.needs_summary
                    and final.response_type
                ):
                    formatted = format_tool_result(final)
                    if formatted is not None:
                        self.events.emit(
                            "done", f"{tool.name} returned formatted response",
                            route="tool+format",
                        )
                        return formatted, True

                tool_output = "\n".join(r.output for r in results)
                context_parts.append(f"[Tool results]\n{tool_output}")

        context = "\n\n".join(context_parts) if context_parts else None

        self.events.emit(
            "model", f"Skill '{skill.name}' generating", route="tool+dense"
        )
        text = await self.dense.generate(
            query, session, context=context, system_prompt=system_prompt
        )
        return text, False

    def _format_step_results(self, step_results: list[dict]) -> str:
        """Render accumulated skill results into a prompt-friendly block."""
        parts = []
        for entry in step_results:
            parts.append(f"[{entry['skill']}]\n{entry['result']}")
        return "\n\n".join(parts)