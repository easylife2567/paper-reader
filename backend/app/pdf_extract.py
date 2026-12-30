from __future__ import annotations

import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader

from app.identifiers import extract_arxiv_id, extract_doi

_INVALID_UTF8_CHAR_RE = re.compile(r"[\ud800-\udfff\x00]")

_NOISE_LINE_PATTERNS = (
    re.compile(r"^arxiv:", re.IGNORECASE),
    re.compile(r"^preprint", re.IGNORECASE),
    re.compile(r"^published\s+as\s+", re.IGNORECASE),
    re.compile(r"^proceedings\s+of", re.IGNORECASE),
    re.compile(r"^under\s+review", re.IGNORECASE),
    re.compile(r"^doi:", re.IGNORECASE),
    re.compile(r"^https?://", re.IGNORECASE),
    re.compile(r"^\d+$"),
)


@dataclass(frozen=True)
class PdfMetadataHint:
    title: str | None
    arxiv_id: str | None
    doi: str | None
    first_page_text: str


def _clean_title(candidate: str | None) -> str | None:
    if not candidate:
        return None
    cleaned = " ".join(_INVALID_UTF8_CHAR_RE.sub("", candidate).split()).strip()
    if len(cleaned) < 4:
        return None
    if cleaned.lower().endswith(".pdf"):
        return None
    if cleaned.lower() in {"untitled", "microsoft word", "latex", "document"}:
        return None
    return cleaned[:300]


def _guess_title_from_text(text: str) -> str | None:
    lines = [" ".join(line.split()) for line in text.splitlines()]
    candidates: list[str] = []
    for line in lines[:20]:
        if len(line) < 6 or len(line) > 220:
            continue
        if any(pat.search(line) for pat in _NOISE_LINE_PATTERNS):
            continue
        if line.lower().startswith("abstract"):
            break
        candidates.append(line)
        if len(candidates) == 2:
            # Join wrapped two-line title if first line doesn't end with sentence punctuation
            if not candidates[0].endswith((".", "!", "?")) and len(candidates[1]) > 8:
                combined = f"{candidates[0]} {candidates[1]}"
                if len(combined) <= 220 and "@" not in candidates[1]:
                    return combined
            return candidates[0]
    return candidates[0] if candidates else None


def extract_pdf_hints(pdf_bytes: bytes, *, filename: str | None = None) -> PdfMetadataHint:
    title: str | None = None
    first_page_text = ""

    try:
        reader = PdfReader(BytesIO(pdf_bytes))
        meta = reader.metadata
        if meta and getattr(meta, "title", None):
            title = _clean_title(str(meta.title))

        extracted_pages: list[str] = []
        for page in reader.pages[:2]:
            page_text = _INVALID_UTF8_CHAR_RE.sub("", page.extract_text() or "")
            if page_text:
                extracted_pages.append(page_text)
        first_page_text = "\n".join(extracted_pages)
    except Exception:
        first_page_text = ""

    arxiv_id = extract_arxiv_id(first_page_text)
    doi = extract_doi(first_page_text)

    if not title and first_page_text:
        title = _clean_title(_guess_title_from_text(first_page_text))

    if not title and filename:
        stem = Path(filename).stem.replace("_", " ").replace("-", " ")
        title = _clean_title(stem) or Path(filename).stem

    return PdfMetadataHint(
        title=title,
        arxiv_id=arxiv_id,
        doi=doi,
        first_page_text=first_page_text,
    )
