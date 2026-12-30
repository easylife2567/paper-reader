from __future__ import annotations

import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader

from app.identifiers import extract_arxiv_id, extract_doi

_INVALID_UTF8_CHAR_RE = re.compile(r"[\ud800-\udfff\x00]")

_MONTH_PAT = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)

_DATE_RANGE_RE = re.compile(
    rf"(?:{_MONTH_PAT}\.?\s+\d{{1,2}}(?:\s*[-–—]\s*(?:{_MONTH_PAT}\.?\s+)?\d{{1,2}})?,?\s*(?:19|20)\d{{2}}"
    rf"|\d{{1,2}}(?:\s*[-–—]\s*\d{{1,2}})?\s+{_MONTH_PAT}\.?,?\s*(?:19|20)\d{{2}})",
    re.IGNORECASE,
)

# Leading conference/date/copyright fragments that pypdf sometimes glues onto the title line
_LEADING_HEADER_PATTERNS = (
    re.compile(
        rf"^(?:[A-Z][a-zA-Z.\-]+(?:\s+[A-Z][a-zA-Z.\-]+){{0,2}},\s+){{0,2}}"
        rf"{_DATE_RANGE_RE.pattern}\s*[,.;|·\-–—]*\s*",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:copyright\s*)?(?:©|\(c\))\s*(?:(?:19|20)\d{2}\s*)?"
        r"(?:(?:by\s+)?(?:the\s+)?(?:"
        r"association\s+for\s+computational\s+linguistics|"
        r"association\s+for\s+the\s+advancement\s+of\s+artificial\s+intelligence|"
        r"ieee(?:/cvf)?|acm|springer(?:\s+nature)?|elsevier|authors?\(s\)?|author\(s\)"
        r"))?\s*[,.;|·\-–—]*\s*",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:findings\s+of\s+the\s+association\s+for\s+computational\s+linguistics(?:\s*:\s*[A-Z]{2,10}\s*(?:19|20)\d{2})?|"
        r"annual\s+meeting\s+of\s+the\s+association\s+for\s+computational\s+linguistics|"
        r"association\s+for\s+computational\s+linguistics|"
        r"published\s+as\s+a\s+conference\s+paper\s+at\s+[A-Za-z0-9\- ]{2,40}|"
        r"under\s+review\s+as\s+a\s+conference\s+paper\s+at\s+[A-Za-z0-9\- ]{2,40}|"
        r"preprint\.?(?:\s+under\s+review\.?|\s+work\s+in\s+progress\.?)?)"
        r"\s*[,.;|·\-–—]*\s*",
        re.IGNORECASE,
    ),
)

_NOISE_LINE_PATTERNS = (
    re.compile(r"^arxiv:", re.IGNORECASE),
    re.compile(r"^preprint\b", re.IGNORECASE),
    re.compile(r"^published\s+(?:as|in)\b", re.IGNORECASE),
    re.compile(r"^(?:in\s+)?proceedings\s+of\b", re.IGNORECASE),
    re.compile(r"^findings\s+of\s+the\b", re.IGNORECASE),
    re.compile(r"^under\s+review\b", re.IGNORECASE),
    re.compile(r"^submitted\s+to\b", re.IGNORECASE),
    re.compile(r"^accepted\s+(?:to|at|for|in)\b", re.IGNORECASE),
    re.compile(r"^to\s+appear\s+in\b", re.IGNORECASE),
    re.compile(r"^work\s+in\s+progress\b", re.IGNORECASE),
    re.compile(r"^anonymous\b.*submission", re.IGNORECASE),
    re.compile(r"^camera[\s\-]ready\b", re.IGNORECASE),
    re.compile(r"^doi:", re.IGNORECASE),
    re.compile(r"^https?://", re.IGNORECASE),
    re.compile(r"^(?:pages?|pp\.)\s*\d+", re.IGNORECASE),
    re.compile(r"^vol(?:ume)?\.?\s*\d+", re.IGNORECASE),
    re.compile(r"^[\d\s\-–—]+$"),
    re.compile(r"^©|\bcopyright\s*(?:©|\(c\)|(?:19|20)\d{2})", re.IGNORECASE),
    re.compile(
        r"\b(?:association\s+for\s+computational\s+linguistics|"
        r"annual\s+meeting\s+of\s+the\s+association|"
        r"empirical\s+methods\s+in\s+natural\s+language\s+processing|"
        r"north\s+american\s+chapter\s+of\s+the\s+association|"
        r"neural\s+information\s+processing\s+systems|"
        r"international\s+conference\s+on\s+learning\s+representations|"
        r"international\s+conference\s+on\s+machine\s+learning|"
        r"computer\s+vision\s+and\s+pattern\s+recognition|"
        r"international\s+conference\s+on\s+computer\s+vision|"
        r"european\s+conference\s+on\s+computer\s+vision|"
        r"aaai\s+conference\s+on\s+artificial\s+intelligence|"
        r"transactions\s+of\s+the\s+association\s+for\s+computational\s+linguistics|"
        r"transactions\s+on\s+machine\s+learning\s+research|"
        r"journal\s+of\s+machine\s+learning\s+research|"
        r"ieee/cvf\s+conference|pmlr\s+\d+)\b",
        re.IGNORECASE,
    ),
)

_GENERIC_BAD_TITLES = frozenset(
    {
        "untitled",
        "microsoft word",
        "latex",
        "document",
        "paper",
        "main",
        "draft",
        "manuscript",
        "anonymous",
    }
)

_AFFILIATION_HINT_RE = re.compile(
    r"\b(?:university|institute\s+of|college\s+of|department\s+of|school\s+of|"
    r"laboratory|research\s+(?:lab|laboratory|center|centre|institute|group)|"
    r"academy\s+of|center\s+for|centre\s+for|google\s+(?:research|deepmind|brain)|"
    r"microsoft\s+research|meta\s+(?:ai|research)|openai|deepmind|nvidia|"
    r"ibm\s+research|amazon\s+science|alibaba|tencent|bytedance|tsinghua|peking|"
    r"stanford|berkeley|eth\s+zurich)\b",
    re.IGNORECASE,
)
_AUTHOR_SYMBOL_RE = re.compile(r"[@∗*†‡§✉]")
_TITLE_CONNECTOR_WORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "for",
        "of",
        "in",
        "on",
        "with",
        "via",
        "from",
        "using",
        "towards",
        "toward",
        "beyond",
        "through",
        "into",
        "under",
        "over",
        "between",
        "by",
        "to",
        "is",
        "are",
    }
)

_UNDER_REVIEW_RE = re.compile(r"\b(?:under\s+review|submitted\s+to|anonymous)\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")

# Ordered from most specific to broadest so e.g. Findings/EMNLP/NAACL win over generic ACL.
_HEADER_VENUE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"findings\s+of\s+the\s+association\s+for\s+computational\s+linguistics.*\bemnlp\b|"
            r"\bfindings\s+of\s+emnlp\b",
            re.IGNORECASE,
        ),
        "Findings of EMNLP",
    ),
    (
        re.compile(
            r"findings\s+of\s+the\s+association\s+for\s+computational\s+linguistics|"
            r"\bfindings\s+of\s+acl\b",
            re.IGNORECASE,
        ),
        "Findings of ACL",
    ),
    (
        re.compile(
            r"transactions\s+of\s+the\s+association\s+for\s+computational\s+linguistics|\btacl\b",
            re.IGNORECASE,
        ),
        "TACL",
    ),
    (
        re.compile(
            r"north\s+american\s+chapter\s+of\s+the\s+association\s+for\s+computational\s+linguistics|\bnaacl\b",
            re.IGNORECASE,
        ),
        "NAACL",
    ),
    (
        re.compile(
            r"empirical\s+methods\s+in\s+natural\s+language\s+processing|\bemnlp\b",
            re.IGNORECASE,
        ),
        "EMNLP",
    ),
    (
        re.compile(
            r"association\s+for\s+computational\s+linguistics|\bacl\s+(?:19|20)\d{2}\b",
            re.IGNORECASE,
        ),
        "ACL",
    ),
    (
        re.compile(
            r"neural\s+information\s+processing\s+systems|\bneurips\b",
            re.IGNORECASE,
        ),
        "NeurIPS",
    ),
    (
        re.compile(
            r"international\s+conference\s+on\s+learning\s+representations|\biclr\b",
            re.IGNORECASE,
        ),
        "ICLR",
    ),
    (
        re.compile(
            r"international\s+conference\s+on\s+machine\s+learning|\bicml\b",
            re.IGNORECASE,
        ),
        "ICML",
    ),
    (
        re.compile(
            r"computer\s+vision\s+and\s+pattern\s+recognition|\bcvpr\b",
            re.IGNORECASE,
        ),
        "CVPR",
    ),
    (
        re.compile(
            r"international\s+conference\s+on\s+computer\s+vision|\biccv\b",
            re.IGNORECASE,
        ),
        "ICCV",
    ),
    (
        re.compile(
            r"european\s+conference\s+on\s+computer\s+vision|\beccv\b",
            re.IGNORECASE,
        ),
        "ECCV",
    ),
    (
        re.compile(
            r"aaai\s+conference\s+on\s+artificial\s+intelligence|\baaai\b",
            re.IGNORECASE,
        ),
        "AAAI",
    ),
    (
        re.compile(
            r"international\s+joint\s+conference\s+on\s+artificial\s+intelligence|\bijcai\b",
            re.IGNORECASE,
        ),
        "IJCAI",
    ),
    (
        re.compile(
            r"knowledge\s+discovery\s+and\s+data\s+mining|\bsigkdd\b|\bkdd\s+(?:19|20)\d{2}\b",
            re.IGNORECASE,
        ),
        "KDD",
    ),
    (
        re.compile(r"acm\s+web\s+conference|\bthe\s+web\s+conference\b", re.IGNORECASE),
        "WWW",
    ),
    (
        re.compile(r"transactions\s+on\s+machine\s+learning\s+research|\btmlr\b", re.IGNORECASE),
        "TMLR",
    ),
    (
        re.compile(r"journal\s+of\s+machine\s+learning\s+research|\bjmlr\b", re.IGNORECASE),
        "JMLR",
    ),
)

_PROCEEDINGS_GENERIC_RE = re.compile(
    r"proceedings\s+of\s+(?:the\s+)?([^,\n.;]{4,90})",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PdfMetadataHint:
    title: str | None
    arxiv_id: str | None
    doi: str | None
    first_page_text: str
    venue: str | None = None
    year: int | None = None


def _strip_leading_header_noise(text: str) -> str:
    """Strip leading date/copyright/venue header fragments when glued onto a title line."""
    cur = " ".join(_INVALID_UTF8_CHAR_RE.sub("", text).split()).strip()
    for _ in range(4):
        prev = cur
        for pat in _LEADING_HEADER_PATTERNS:
            m = pat.match(cur)
            if m and m.end() > 0:
                cur = cur[m.end() :].strip(" ,.;:|·-–—")
        if cur == prev:
            break
    return cur


def _is_pure_date_or_header_line(line: str) -> bool:
    stripped = _strip_leading_header_noise(line)
    if not stripped:
        return True
    # Line that consists only of date range + optional city/country or punctuation
    without_date = _DATE_RANGE_RE.sub("", line).strip(" ,.;:|·-–—()")
    if not without_date:
        return True
    if without_date != line and len(without_date.split()) <= 4 and ":" not in without_date:
        # e.g. "San Diego, California, July 2-7, 2026"
        return True
    return False


def _is_noise_line(line: str) -> bool:
    if not line or len(line) < 4:
        return True
    if _is_pure_date_or_header_line(line):
        return True
    if any(pat.search(line) for pat in _NOISE_LINE_PATTERNS):
        # If stripping leading header leaves a substantive title (glued header + title),
        # do NOT discard the whole line here; caller will strip the prefix.
        stripped = _strip_leading_header_noise(line)
        if stripped != line and len(stripped) >= 12 and not any(
            pat.search(stripped) for pat in _NOISE_LINE_PATTERNS
        ):
            return False
        return True
    return False


def _looks_like_author_or_affiliation_line(line: str) -> bool:
    if _AUTHOR_SYMBOL_RE.search(line):
        return True
    if _AFFILIATION_HINT_RE.search(line):
        return True
    if "http://" in line.lower() or "https://" in line.lower() or "github.com" in line.lower():
        return True

    # Comma- or "and"-separated person names like "Alice Smith, Bob Jones" or "Wei Zhang1, Ming Li2"
    if ":" not in line and ("," in line or re.search(r"\band\b", line)):
        parts = [
            p.strip()
            for p in re.split(r",|\band\b", line)
            if p.strip()
        ]
        if len(parts) >= 2:
            lower_words = set(re.findall(r"[a-z]+", line.lower()))
            if not (lower_words & _TITLE_CONNECTOR_WORDS):
                person_like = 0
                for part in parts:
                    cleaned_part = re.sub(r"[\d*†‡§]+$", "", part).strip()
                    words = cleaned_part.split()
                    if 1 <= len(words) <= 4 and all(
                        re.match(r"^[A-Z][a-zA-Z.\-']+$", w) for w in words
                    ):
                        person_like += 1
                if person_like == len(parts):
                    return True
    return False


def _clean_title(candidate: str | None) -> str | None:
    if not candidate:
        return None
    cleaned = _strip_leading_header_noise(candidate)
    if len(cleaned) < 4:
        return None
    lowered = cleaned.lower()
    if lowered.endswith(".pdf") or lowered.endswith(".docx") or lowered.endswith(".tex"):
        return None
    if lowered in _GENERIC_BAD_TITLES:
        return None
    if lowered.startswith("microsoft word"):
        return None
    if any(pat.search(cleaned) for pat in _NOISE_LINE_PATTERNS):
        return None
    return cleaned[:300]


def _guess_title_from_text(text: str) -> str | None:
    lines = [" ".join(line.split()) for line in text.splitlines()]
    candidates: list[str] = []
    for raw_line in lines[:24]:
        if not raw_line:
            continue
        if raw_line.lower().startswith("abstract"):
            break
        if _is_noise_line(raw_line):
            continue
        line = _strip_leading_header_noise(raw_line)
        if len(line) < 6 or len(line) > 220:
            continue
        if line.lower().startswith("abstract"):
            break
        if not candidates and _looks_like_author_or_affiliation_line(line):
            continue
        if candidates and _looks_like_author_or_affiliation_line(line):
            break

        candidates.append(line)
        if len(candidates) == 2:
            # Join wrapped two-line title if first line doesn't end with sentence punctuation
            if not candidates[0].endswith((".", "!", "?")) and len(candidates[1]) > 8:
                combined = f"{candidates[0]} {candidates[1]}"
                if len(combined) <= 220:
                    return combined
            return candidates[0]
    return candidates[0] if candidates else None


def _extract_header_venue_and_year(text: str) -> tuple[str | None, int | None]:
    """Gently infer fallback venue/year strictly from front-matter header/copyright lines."""
    if not text:
        return None, None

    header_lines: list[str] = []
    for raw_line in text.splitlines()[:14]:
        line = " ".join(raw_line.split())
        if not line:
            continue
        if line.lower().startswith("abstract"):
            break
        header_lines.append(line)

    if not header_lines:
        return None, None

    # Only inspect lines that look like venue/copyright/publication headers
    meta_lines: list[str] = []
    for idx, line in enumerate(header_lines):
        if _UNDER_REVIEW_RE.search(line):
            continue
        has_header_cue = (
            "©" in line
            or "copyright" in line.lower()
            or "proceedings" in line.lower()
            or "published" in line.lower()
            or "accepted" in line.lower()
            or "findings of" in line.lower()
            or "transactions" in line.lower()
            or "conference" in line.lower()
            or "association for computational linguistics" in line.lower()
            or "neural information processing systems" in line.lower()
            or bool(_DATE_RANGE_RE.search(line))
            or idx < 3
        )
        if has_header_cue:
            meta_lines.append(line)

    if not meta_lines:
        return None, None

    header_blob = " \n ".join(meta_lines)
    venue: str | None = None
    for pat, canonical in _HEADER_VENUE_PATTERNS:
        if pat.search(header_blob):
            venue = canonical
            break

    if venue is None:
        m = _PROCEEDINGS_GENERIC_RE.search(header_blob)
        if m:
            raw_v = m.group(1).strip(" ,.;:-–—()")
            if 4 <= len(raw_v) <= 80:
                venue = raw_v

    year: int | None = None
    for line in meta_lines:
        if (
            "©" in line
            or "copyright" in line.lower()
            or _DATE_RANGE_RE.search(line)
            or (venue and (venue.lower() in line.lower() or "proceedings" in line.lower() or "published" in line.lower()))
        ):
            m_yr = _YEAR_RE.search(line)
            if m_yr:
                parsed_yr = int(m_yr.group(1))
                if 1990 <= parsed_yr <= 2035:
                    year = parsed_yr
                    break

    return venue, year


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
    header_venue, header_year = _extract_header_venue_and_year(first_page_text)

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
        venue=header_venue,
        year=header_year,
    )
