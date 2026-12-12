"""
File-type-agnostic text extraction for memory ingestion.

Instead of hardcoding a fixed allow-list of extensions, this module tries
the best-available parser for each format and gracefully falls back to a
raw decode so *any* text document can be fed into the memory index.

Supported with dedicated parsers:
  .pdf   -> pypdf
  .docx  -> python-docx  (optional dependency; falls back to raw decode)
  .html  -> BeautifulSoup if available, else strip-tags regex
  .md/.txt/.csv/.json/.log/.rtf/.xml/.yaml/.yml -> decoded as UTF-8

Everything else: try utf-8, then latin-1 as a last resort.
"""
from __future__ import annotations

import io


def _ext_of(filename: str) -> str:
    return (filename.rsplit(".", 1)[-1].lower() if "." in filename else "").lower()


def _decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_pdf(raw: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover – pypdf is in requirements
        return _decode_bytes(raw)
    reader = PdfReader(io.BytesIO(raw))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _extract_docx(raw: bytes) -> str:
    try:
        from docx import Document
    except ImportError:
        return _decode_bytes(raw)
    doc = Document(io.BytesIO(raw))
    parts = [p.text for p in doc.paragraphs if p.text]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                if cell.text:
                    parts.append(cell.text)
    return "\n".join(parts)


def _strip_html(raw: bytes) -> str:
    text = _decode_bytes(raw)
    try:
        from bs4 import BeautifulSoup
        return BeautifulSoup(text, "html.parser").get_text(separator="\n")
    except ImportError:
        import re
        text = re.sub(r"<script[^>]*>.*?</script>", "", text, flags=re.S | re.I)
        text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", "", text)
        return text


def extract_text(filename: str, raw: bytes) -> str:
    """Return the textual content of *raw* (which was uploaded as *filename*).

    No extension allow-list: every format is attempted; unknown formats fall
    back to a best-effort decode so ingestion never silently drops content.
    """
    ext = _ext_of(filename)
    if ext == "pdf":
        return _extract_pdf(raw)
    if ext == "docx":
        return _extract_docx(raw)
    if ext in ("html", "htm"):
        return _strip_html(raw)
    # default: text-based formats (txt, md, csv, json, yaml, xml, log, rtf, …)
    return _decode_bytes(raw)


__all__ = ["extract_text"]
