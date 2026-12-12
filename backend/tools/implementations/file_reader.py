from __future__ import annotations

import csv
import io
import os
import re
from typing import Optional

from core.session import Session
from memory.extraction import extract_text
from tools.base_tool import Tool, ToolResult

FILE_PATH_RE = r"([./\w\- ]+\.(pdf|csv|txt|md|docx|html?|json|rtf|yaml|yml))\b"


class FileReaderTool(Tool):
    name = "file_reader"
    description = "Parses PDF/CSV/TXT files and returns text or structured rows."
    trigger_patterns = [FILE_PATH_RE, r"\bread (this|the) file\b", r"\bopen .*\.(pdf|csv|txt|md|docx|html?|json|rtf|yaml|yml)\b"]

    async def run(self, query: str, session: Session, input_data: Optional[dict] = None) -> ToolResult:
        matches = re.findall(FILE_PATH_RE, query, re.I)
        paths = [m[0] for m in matches]
        if not paths:
            return ToolResult(output="No file path found in query.", status="error", needs_summary=False)

        parsed = []
        errors = []
        for path in paths:
            if not os.path.exists(path):
                errors.append(f"{path}: not found")
                continue
            ext = path.rsplit(".", 1)[-1].lower()
            try:
                with open(path, "rb") as f:
                    raw = f.read()
                if ext == "csv":
                    text = raw.decode("utf-8", errors="ignore")
                    rows = list(csv.reader(io.StringIO(text)))
                    parsed.append({"path": path, "type": "csv", "rows": len(rows), "preview": rows[:5]})
                    text = ""
                else:
                    text = extract_text(path, raw)
                    parsed.append({"path": path, "type": ext, "chars": len(text), "text": text})
            except Exception as e:  # noqa: BLE001
                errors.append(f"{path}: {e}")

        if not parsed:
            return ToolResult(output=f"Failed to read files: {'; '.join(errors)}", status="error", needs_summary=False)

        summary = f"Parsed {len(parsed)} file(s)" + (f", {len(errors)} failed" if errors else "")
        # chain: hand parsed text off to local_search so it can be indexed for future retrieval
        combined_text = "\n\n".join(p.get("text", "") for p in parsed if p.get("text"))

        return ToolResult(
            output=summary,
            data={"files": parsed, "errors": errors, "combined_text": combined_text},
            needs_summary=True,
            requires_followup=bool(combined_text.strip()),
            next_tool="local_search" if combined_text.strip() else None,
        )
