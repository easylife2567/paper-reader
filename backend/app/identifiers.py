from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

# New-style arXiv IDs: YYMM.NNNN or YYMM.NNNNN (optional vN)
_ARXIV_NEW_RE = re.compile(
    r"(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf|html)/|ar5iv\.labs\.arxiv\.org/html/|10\.48550/arxiv\.)?"
    r"\b(?P<id>(?:0[7-9]|[1-9]\d)(?:0[1-9]|1[0-2])\.\d{4,5})(?:v\d+)?(?:\.pdf)?\b",
    re.IGNORECASE,
)

# Legacy arXiv IDs: archive(.sub)/YYMMNNN (optional vN)
_ARXIV_OLD_RE = re.compile(
    r"(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/)?"
    r"\b(?P<id>(?:astro-ph|cond-mat|gr-qc|hep-ex|hep-lat|hep-ph|hep-th|math-ph|nlin|nucl-ex|nucl-th|physics|quant-ph|math|cs|q-bio|q-fin|stat)(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?(?:\.pdf)?\b",
    re.IGNORECASE,
)

# Standard DOI syntax
_DOI_RE = re.compile(
    r"(?:https?://(?:dx\.)?doi\.org/|doi\s*:\s*)?(?P<doi>10\.\d{4,9}/[^\s\"'<>]+)",
    re.IGNORECASE,
)

_TRAILING_PUNCT = ".,;)]}>\"'"
_TITLE_NON_ALNUM_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")
MIN_TITLE_DEDUP_LEN = 12


def normalize_title_key(title: str | None) -> str:
    """Normalize a paper title for punctuation/case/whitespace-insensitive dedup."""
    if not title:
        return ""
    normalized = unicodedata.normalize("NFKC", title).lower()
    cleaned = _TITLE_NON_ALNUM_RE.sub(" ", normalized)
    return " ".join(cleaned.split())


def is_dedupable_title_key(title_key: str) -> bool:
    return len(title_key) >= MIN_TITLE_DEDUP_LEN


@dataclass(frozen=True)
class ParsedIdentifier:
    kind: Literal["arxiv", "doi", "unknown"]
    arxiv_id: str | None = None
    doi: str | None = None
    raw: str = ""


def extract_arxiv_id(text: str | None) -> str | None:
    if not text:
        return None
    # Prefer explicit arXiv context or URL first to avoid false positives on random decimals in PDF text.
    explicit_new = re.search(
        r"(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf|html)/|ar5iv\.labs\.arxiv\.org/html/|10\.48550/arxiv\.)"
        r"(?P<id>(?:0[7-9]|[1-9]\d)(?:0[1-9]|1[0-2])\.\d{4,5})(?:v\d+)?(?:\.pdf)?",
        text,
        re.IGNORECASE,
    )
    if explicit_new:
        return explicit_new.group("id")

    explicit_old = re.search(
        r"(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/)"
        r"(?P<id>[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?(?:\.pdf)?",
        text,
        re.IGNORECASE,
    )
    if explicit_old:
        return explicit_old.group("id").lower()

    trimmed = text.strip()
    # Direct bare ID or short single-line input
    if len(trimmed) <= 64 and "\n" not in trimmed:
        m_new = _ARXIV_NEW_RE.search(trimmed)
        if m_new:
            return m_new.group("id")
        m_old = _ARXIV_OLD_RE.search(trimmed)
        if m_old:
            return m_old.group("id").lower()

    return None


def extract_doi(text: str | None) -> str | None:
    if not text:
        return None
    m = _DOI_RE.search(text)
    if not m:
        return None
    doi = m.group("doi").rstrip(_TRAILING_PUNCT)
    # Balance parentheses if DOI ends with unmatched ')'
    while doi.endswith(")") and doi.count(")") > doi.count("("):
        doi = doi[:-1]
    return doi or None


def parse_identifier(raw: str | None) -> ParsedIdentifier:
    if not raw or not raw.strip():
        return ParsedIdentifier(kind="unknown", raw=raw or "")

    text = raw.strip()
    doi = extract_doi(text)
    arxiv_id = extract_arxiv_id(text)

    # arXiv DOI like 10.48550/arXiv.2307.09288 provides both DOI and arXiv ID.
    if arxiv_id and doi and doi.lower().startswith("10.48550/arxiv."):
        return ParsedIdentifier(kind="arxiv", arxiv_id=arxiv_id, doi=doi, raw=text)

    if arxiv_id:
        return ParsedIdentifier(kind="arxiv", arxiv_id=arxiv_id, doi=doi, raw=text)

    if doi:
        return ParsedIdentifier(kind="doi", arxiv_id=None, doi=doi, raw=text)

    return ParsedIdentifier(kind="unknown", raw=text)
