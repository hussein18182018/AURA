"""
tools/implementations/web_search.py

Live web search tool backing the Researcher skill. Uses duckduckgo-search
(no API key required) as the default backend — AURA is local/offline-first,
so it shouldn't need a paid API just to answer 'what's the current price
of X' questions.
"""

from __future__ import annotations

from typing import Optional

from core.session import Session
from tools.base_tool import Tool, ToolResult

try:
    from duckduckgo_search import DDGS
except ImportError:
    DDGS = None


class WebSearchTool(Tool):
    name = "web_search"
    description = (
        "Searches the live web for current information — prices, news, "
        "specs, availability. Returns a list of {title, url, snippet}."
    )
    trigger_patterns = [
        r"\b(search|find|look up|what('s| is)|how much|current |latest |news on |price of )\b.*\b(web|online|current|latest|price|news|specs|availability|today)\b",
        r"\bduckduckgo\b",
    ]

    @property
    def status(self) -> str:
        return "ready" if DDGS is not None else "offline: duckduckgo-search not installed"

    async def run(
        self, query: str, session: Session, input_data: Optional[dict] = None
    ) -> ToolResult:
        if DDGS is None:
            return ToolResult(
                output="duckduckgo-search is not installed. Run: pip install duckduckgo-search",
                data={"error": "duckduckgo_search not installed", "results": []},
                needs_summary=False,
                status="error",
            )

        results: list[dict[str, str]] = []
        try:
            with DDGS() as ddgs:
                for r in ddgs.text(query, max_results=5):
                    results.append(
                        {
                            "title": r.get("title", ""),
                            "url": r.get("href", ""),
                            "snippet": r.get("body", ""),
                        }
                    )
        except Exception as e:  # network errors, rate limits, etc.
            return ToolResult(
                output=f"Web search failed: {e}",
                data={"error": str(e), "results": []},
                needs_summary=False,
                status="error",
            )

        if not results:
            return ToolResult(
                output=f"No web results found for '{query}'.",
                data={"query": query, "results": [], "count": 0},
                needs_summary=False,
            )

        formatted = "\n\n".join(
            f"[{i+1}] {r['title']}\n  URL: {r['url']}\n  {r['snippet']}"
            for i, r in enumerate(results)
        )
        return ToolResult(
            output=formatted,
            data={"query": query, "results": results, "count": len(results)},
            needs_summary=True,
        )
