from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from app.clients.academic import AcademicAPIError, AcademicClient, ExternalPaper
from app.config import Settings
from app.db import (
    Database,
    new_id,
    serialize_paper_row,
    upsert_citation_edge,
    upsert_paper,
    utc_now_iso,
)
from app.identifiers import is_dedupable_title_key, normalize_title_key
from app.llm import LLMClient
from app.recommender_config import RecommenderConfig, RecommenderConfigStore
from app.services.intent_service import (
    DEFAULT_GENERIC_COMPONENTS,
    load_cached_or_fallback_intent,
    resolve_topic_intent,
    translate_question_to_english_query,
    translate_question_to_english_query_sync,
)
from app.venues import load_venue_config, resolve_venue_tier

INTENT_EDGE_REASON_PREFIX = "研究意图主线检索"

NEGATIVE_ACTIONS = frozenset({"skip", "dismiss", "too_hard", "already_read"})
VALID_FEEDBACK_ACTIONS = frozenset(
    {"click", "to_read", "accept", "skip", "dismiss", "too_hard", "already_read"}
)
EXCLUDED_READING_STATUSES = frozenset({"mastered", "skimmed", "deferred"})
READ_STATUSES_FOR_COCITATION = frozenset({"mastered", "skimmed", "reading"})

_SURVEY_RE = re.compile(
    r"(?:\b(?:survey|review|tutorial|overview|taxonomy)\b|综述|教程|评述)",
    re.IGNORECASE,
)
_ADVANCE_TITLE_RE = re.compile(
    r"\b(?:efficient|fast|flash|improved|scaling|beyond|revisiting|sparse|linear|towards|next|unified|enhanced|adaptive|better)\b",
    re.IGNORECASE,
)
_EN_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9\-_]+")
_ZH_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_ARXIV_YYMM_RE = re.compile(r"^(\d{2})(0[1-9]|1[0-2])\.\d{4,5}$")

_EN_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "these",
        "those",
        "into",
        "onto",
        "over",
        "under",
        "between",
        "through",
        "about",
        "after",
        "before",
        "using",
        "used",
        "use",
        "based",
        "via",
        "towards",
        "toward",
        "are",
        "was",
        "were",
        "been",
        "being",
        "have",
        "has",
        "had",
        "can",
        "could",
        "may",
        "might",
        "will",
        "would",
        "should",
        "not",
        "but",
        "its",
        "our",
        "their",
        "they",
        "them",
        "you",
        "your",
        "how",
        "why",
        "what",
        "when",
        "where",
        "which",
        "who",
        "does",
        "did",
        "paper",
        "papers",
        "study",
        "work",
        "works",
        "method",
        "methods",
        "approach",
        "approaches",
        "model",
        "models",
        "result",
        "results",
        "show",
        "shows",
        "propose",
        "proposed",
        "new",
        "novel",
        "large",
        "deep",
        "neural",
        "learning",
        "network",
        "networks",
    }
)

_ZH_STOPWORDS = frozenset(
    {
        "什么",
        "为什么",
        "如何",
        "怎么",
        "怎样",
        "这个",
        "那个",
        "这篇",
        "论文",
        "文章",
        "方法",
        "模型",
        "问题",
        "相关",
        "以及",
        "通过",
        "关于",
        "我们",
        "可以",
        "需要",
        "用于",
        "进行",
        "是否",
        "哪些",
        "有没有",
        "不懂",
        "理解",
        "解释",
        "一下",
    }
)


def _format_paper_out(paper: dict[str, Any]) -> dict[str, Any]:
    pdf_path = paper.get("pdf_path")
    return {
        **paper,
        "has_pdf": bool(pdf_path and Path(pdf_path).exists()),
    }


def _serialize_reading_state(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    if data.get("useful") is not None:
        data["useful"] = bool(data["useful"])
    return data


def _serialize_log_row(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    raw = data.get("score_breakdown")
    if isinstance(raw, str):
        try:
            data["score_breakdown"] = json.loads(raw)
        except json.JSONDecodeError:
            data["score_breakdown"] = {}
    elif raw is None:
        data["score_breakdown"] = {}
    return data


def _normalize_en_token(token: str) -> str:
    tok = token.lower().strip("-_")
    if len(tok) >= 5 and tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        tok = tok[:-1]
    return tok


def extract_tokens(text: str | None) -> set[str]:
    if not text or not text.strip():
        return set()
    tokens: set[str] = set()

    for raw in _EN_TOKEN_RE.findall(text.lower()):
        norm = _normalize_en_token(raw)
        if len(norm) >= 2 and norm not in _EN_STOPWORDS and not norm.isdigit():
            tokens.add(norm)
            if "-" in norm:
                for part in norm.split("-"):
                    part_norm = _normalize_en_token(part)
                    if len(part_norm) >= 2 and part_norm not in _EN_STOPWORDS and not part_norm.isdigit():
                        tokens.add(part_norm)

    for run in _ZH_RUN_RE.findall(text):
        if run not in _ZH_STOPWORDS:
            tokens.add(run)
        if len(run) >= 3:
            for idx in range(len(run) - 1):
                bg = run[idx : idx + 2]
                if bg not in _ZH_STOPWORDS:
                    tokens.add(bg)

    return tokens


def _title_tokens(title: str | None) -> set[str]:
    return extract_tokens(title)


def _collect_identity_sets(
    papers: Iterable[dict[str, Any]],
) -> tuple[set[str], set[str], set[str], set[str]]:
    title_keys: set[str] = set()
    openalex_ids: set[str] = set()
    dois: set[str] = set()
    arxiv_ids: set[str] = set()
    for p in papers:
        tk = normalize_title_key(p.get("title"))
        if is_dedupable_title_key(tk):
            title_keys.add(tk)
        if p.get("openalex_id"):
            openalex_ids.add(str(p["openalex_id"]).strip())
        if p.get("doi"):
            dois.add(str(p["doi"]).strip().lower())
        if p.get("arxiv_id"):
            arxiv_ids.add(str(p["arxiv_id"]).strip().lower())
    return title_keys, openalex_ids, dois, arxiv_ids


def _paper_matches_identity(
    paper: dict[str, Any],
    title_keys: set[str],
    openalex_ids: set[str],
    dois: set[str],
    arxiv_ids: set[str],
) -> bool:
    oa = (paper.get("openalex_id") or "").strip()
    if oa and oa in openalex_ids:
        return True
    doi = (paper.get("doi") or "").strip().lower()
    if doi and doi in dois:
        return True
    arx = (paper.get("arxiv_id") or "").strip().lower()
    if arx and arx in arxiv_ids:
        return True
    tk = normalize_title_key(paper.get("title"))
    if is_dedupable_title_key(tk) and tk in title_keys:
        return True
    return False


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def _overlap_score(query_tokens: set[str], title_tokens: set[str], abstract_tokens: set[str]) -> float:
    if not query_tokens:
        return 0.0
    matched = 0.0
    for tok in query_tokens:
        if tok in title_tokens:
            matched += 1.0
        elif tok in abstract_tokens:
            matched += 0.75
    if matched <= 0.0:
        return 0.0
    recall = matched / len(query_tokens)
    # Smoothly map partial overlaps so domain matches remain distinguishable in [0, 1]
    return round(min(1.0, math.sqrt(recall)), 4)


def is_survey_paper(paper: dict[str, Any], relation_types: set[str] | None = None) -> bool:
    if relation_types and "survey" in relation_types:
        return True
    if (paper.get("role_tag") or "").lower() == "survey":
        return True
    title = paper.get("title") or ""
    return bool(_SURVEY_RE.search(title))


def is_recent_arxiv_preprint(
    paper: dict[str, Any],
    *,
    now: datetime,
    window_months: int = 18,
) -> bool:
    arxiv_id = (paper.get("arxiv_id") or "").strip()
    venue = (paper.get("venue") or "").strip().lower()
    venue_tier = float(paper.get("venue_tier") or 0.0)

    is_arxiv_like = bool(arxiv_id) or ("arxiv" in venue) or (venue == "corr")
    if not is_arxiv_like:
        return False

    # Papers already published in a Tier B/A/S venue do not need preprint frontier protection
    if venue_tier >= 0.65:
        return False

    match = _ARXIV_YYMM_RE.match(arxiv_id)
    if match:
        pub_year = 2000 + int(match.group(1))
        pub_month = int(match.group(2))
        months_diff = (now.year - pub_year) * 12 + (now.month - pub_month)
        return -1 <= months_diff <= window_months

    year = paper.get("year")
    if isinstance(year, int):
        # Without exact month, approximate mid-year (month=6) and allow current or previous year
        if year > now.year + 1:
            return False
        months_diff = (now.year - year) * 12 + (now.month - 6)
        return -6 <= months_diff <= window_months

    return False


def _matches_phrase(text_lower: str, phrase: str) -> bool:
    cleaned = phrase.strip().lower()
    if not cleaned or not text_lower:
        return False
    if len(cleaned) <= 3 or (" " not in cleaned and len(cleaned) <= 4):
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(cleaned)}(?![a-z0-9])", text_lower))
    return cleaned in text_lower


def _compute_intent_relevance(
    candidate: dict[str, Any],
    intent_profile: dict[str, Any] | None,
) -> float:
    if not intent_profile:
        return 0.0
    title_l = (candidate.get("title") or "").lower()
    abs_l = (candidate.get("abstract") or "").lower()
    if not title_l and not abs_l:
        return 0.0

    core_phrases: list[str] = list(intent_profile.get("core_phrases") or [])
    core_tokens: set[str] = set(intent_profile.get("core_tokens") or [])
    if not core_tokens and intent_profile.get("raw_goal"):
        core_tokens = extract_tokens(intent_profile.get("raw_goal"))

    cand_title_tokens = extract_tokens(candidate.get("title"))
    cand_abs_tokens = extract_tokens(candidate.get("abstract"))

    tok_sim = _overlap_score(core_tokens, cand_title_tokens, cand_abs_tokens) if core_tokens else 0.0

    title_phrase_hits = sum(1 for ph in core_phrases if _matches_phrase(title_l, ph))
    abs_phrase_hits = sum(1 for ph in core_phrases if _matches_phrase(abs_l, ph))
    phrase_boost = min(0.85, title_phrase_hits * 0.45 + abs_phrase_hits * 0.22)

    if phrase_boost > 0.0:
        return round(min(1.0, max(tok_sim, 0.55 * phrase_boost + 0.45 * tok_sim)), 4)
    return round(min(1.0, tok_sim), 4)


def _is_generic_component_paper(
    candidate: dict[str, Any],
    *,
    exclude_components: Iterable[str],
    intent_relevance: float,
) -> bool:
    """Detect pure generic algorithm/infrastructure components (e.g., GAT, Faiss, BART)
    while protecting domain papers that merely use such components to solve the user's goal."""
    if intent_relevance >= 0.50:
        return False
    title_l = (candidate.get("title") or "").lower()
    if not title_l:
        return False
    for term in exclude_components:
        if _matches_phrase(title_l, term):
            return True
    return False


def _filter_anchor_tokens(
    tokens: set[str],
    exclude_components: Iterable[str],
) -> set[str]:
    if not tokens or not exclude_components:
        return tokens
    excluded_words: set[str] = set()
    for comp in exclude_components:
        for w in _EN_TOKEN_RE.findall(comp.lower()):
            norm = _normalize_en_token(w)
            if len(norm) >= 2:
                excluded_words.add(norm)
    filtered = tokens - excluded_words
    return filtered or tokens


def _compute_topic_relevance(
    candidate: dict[str, Any],
    *,
    anchor_tokens: set[str],
    goal_tokens: set[str],
    question_tokens: set[str] | None = None,
    intent_profile: dict[str, Any] | None = None,
    anchor_title_tokens: set[str] | None = None,
) -> tuple[float, float]:
    topic_rel, _, _, q_sim, _ = _compute_topic_relevance_detailed(
        candidate,
        anchor_tokens=anchor_tokens,
        goal_tokens=goal_tokens,
        question_tokens=question_tokens,
        intent_profile=intent_profile,
        anchor_title_tokens=anchor_title_tokens,
    )
    return topic_rel, q_sim


def _compute_topic_relevance_detailed(
    candidate: dict[str, Any],
    *,
    anchor_tokens: set[str],
    goal_tokens: set[str],
    question_tokens: set[str] | None = None,
    intent_profile: dict[str, Any] | None = None,
    anchor_title_tokens: set[str] | None = None,
) -> tuple[float, float, float, float, bool]:
    """Returns (topic_relevance, intent_relevance, anchor_relevance, question_overlap, is_component)."""
    cand_title_tokens = extract_tokens(candidate.get("title"))
    cand_abs_tokens = extract_tokens(candidate.get("abstract"))
    if not cand_title_tokens and not cand_abs_tokens:
        return 0.25, 0.0, 0.25, 0.0, False

    exclude_components: list[str]
    if intent_profile:
        exclude_components = list(intent_profile.get("exclude_components") or DEFAULT_GENERIC_COMPONENTS)
    else:
        # Without explicit goal, never exclude terms present in anchor paper's own title
        base_title_l = " ".join(sorted(anchor_title_tokens or anchor_tokens))
        exclude_components = [
            term for term in DEFAULT_GENERIC_COMPONENTS
            if not any(w in base_title_l for w in _EN_TOKEN_RE.findall(term) if len(w) >= 4)
        ]

    clean_anchor_tokens = _filter_anchor_tokens(anchor_tokens, exclude_components)
    clean_anchor_title_tokens = (
        _filter_anchor_tokens(anchor_title_tokens, exclude_components)
        if anchor_title_tokens
        else set()
    )

    if clean_anchor_title_tokens and clean_anchor_tokens:
        t_sim = _overlap_score(clean_anchor_title_tokens, cand_title_tokens, cand_abs_tokens)
        full_sim = _overlap_score(clean_anchor_tokens, cand_title_tokens, cand_abs_tokens)
        anchor_rel = round(min(1.0, 0.65 * t_sim + 0.35 * full_sim), 4)
    else:
        anchor_rel = _overlap_score(clean_anchor_tokens, cand_title_tokens, cand_abs_tokens)

    if intent_profile:
        intent_rel = _compute_intent_relevance(candidate, intent_profile)
    elif goal_tokens:
        intent_rel = _overlap_score(goal_tokens, cand_title_tokens, cand_abs_tokens)
    else:
        intent_rel = anchor_rel

    is_component = _is_generic_component_paper(
        candidate,
        exclude_components=exclude_components,
        intent_relevance=intent_rel,
    )

    if question_tokens:
        q_sim = _overlap_score(question_tokens, cand_title_tokens, cand_abs_tokens)
        if intent_profile or goal_tokens:
            rel = 0.70 * q_sim + 0.20 * anchor_rel + 0.10 * intent_rel
        else:
            rel = 0.75 * q_sim + 0.25 * anchor_rel
        return round(min(1.0, rel), 4), intent_rel, anchor_rel, q_sim, is_component

    if intent_profile:
        # Goal-driven weighting: intent dominates over raw anchor lexical overlap
        rel = 0.70 * intent_rel + 0.30 * anchor_rel
    elif anchor_tokens and goal_tokens:
        rel = 0.70 * intent_rel + 0.30 * anchor_rel
    elif anchor_tokens:
        rel = anchor_rel
    elif goal_tokens:
        rel = intent_rel
    else:
        rel = 0.30

    return round(min(1.0, rel), 4), intent_rel, anchor_rel, 0.0, is_component


def _classify_recommendation_tier(
    candidate: dict[str, Any],
    *,
    direction: str,
    relation_types: set[str],
    recall_channel: str,
    has_intent: bool,
    intent_rel: float,
    anchor_rel: float,
    topic_rel: float,
    q_overlap: float,
    is_component: bool,
    co_citation_count: int,
    is_frontier: bool,
) -> tuple[bool, str, str | None, float]:
    """Classify candidate into (keep, recommendation_tier, tier_reason, component_penalty)."""
    survey = is_survey_paper(candidate, relation_types)
    is_direct_citation = (
        recall_channel in ("citation_graph", "both")
        and bool(relation_types & {"backward_prereq", "survey", "forward_advance", "co_citation"})
    )

    if direction == "question_branch":
        # Hard filter unrelated noise (e.g. Bilex Rx with topic_rel=0.0, q_overlap=0.0)
        if q_overlap < 0.15 and topic_rel < 0.20:
            return False, "secondary", None, 0.0
        if has_intent and (intent_rel < 0.30 or is_component):
            return True, "secondary", "概念补课", 0.06
        return True, "primary", "主线相关", 0.0

    primary_label = (
        "主线综述" if survey else ("主线前沿" if (direction == "forward" and is_frontier) else "主线相关")
    )

    if has_intent:
        if intent_rel >= 0.35 and not is_component:
            return True, "primary", primary_label, 0.0
        if recall_channel == "intent_search" and not is_direct_citation:
            if is_frontier and anchor_rel >= 0.35 and not is_component:
                return True, "primary", "主线前沿", 0.0
            return False, "secondary", None, 0.0
        if is_direct_citation:
            if is_component:
                return True, "secondary", "前置组件", 0.12
            if anchor_rel >= 0.12 or intent_rel >= 0.18 or co_citation_count >= 2:
                return True, "secondary", "跨领域方法", 0.06
            return True, "secondary", "跨领域方法", 0.08
        if topic_rel < 0.20:
            return False, "secondary", None, 0.0
        return True, "secondary", "跨领域方法", 0.08

    # No explicit goal: preserve backward compatibility while still demoting pure generic components
    if is_component and anchor_rel < 0.30:
        return True, "secondary", "前置组件", 0.10
    if is_direct_citation or topic_rel >= 0.15 or co_citation_count >= 2:
        return True, "primary", primary_label, 0.0
    return False, "secondary", None, 0.0


def _compute_role_match(
    candidate: dict[str, Any],
    *,
    direction: str,
    relation_types: set[str],
    co_citation_count: int,
    anchor_year: int | None,
    is_frontier: bool,
    question_direction: str | None = None,
) -> float:
    survey = is_survey_paper(candidate, relation_types)
    role_tag = (candidate.get("role_tag") or "").lower()
    cand_year = candidate.get("year")
    title = candidate.get("title") or ""
    citations = int(candidate.get("citation_count") or 0)

    if direction == "backward":
        score = 0.35
        if "backward_prereq" in relation_types or "survey" in relation_types:
            score += 0.25
        if survey:
            score += 0.25
        if co_citation_count >= 2:
            score += 0.20
        if role_tag in ("prerequisite", "foundational", "survey"):
            score += 0.10
        return round(min(1.0, score), 4)

    if direction == "forward":
        score = 0.35
        if "forward_advance" in relation_types:
            score += 0.30
        if role_tag in ("followup", "advance"):
            score += 0.10
        if _ADVANCE_TITLE_RE.search(title):
            score += 0.15
        if is_frontier:
            score += 0.20
        if survey:
            score += 0.05
        return round(min(1.0, score), 4)

    # question_branch
    q_dir = question_direction or "both"
    score = 0.40
    if "question_branch" in relation_types:
        score += 0.25
    if q_dir == "backward":
        if "backward_prereq" in relation_types or survey:
            score += 0.25
        if cand_year is not None and anchor_year is not None and cand_year <= anchor_year:
            score += 0.10
    elif q_dir == "forward":
        if "forward_advance" in relation_types or is_frontier:
            score += 0.25
        if _ADVANCE_TITLE_RE.search(title):
            score += 0.10
        if cand_year is not None and anchor_year is not None and cand_year >= anchor_year:
            score += 0.10
    else:
        if survey or "backward_prereq" in relation_types or "forward_advance" in relation_types:
            score += 0.20
        if _ADVANCE_TITLE_RE.search(title) or is_frontier:
            score += 0.10
    return round(min(1.0, score), 4)


def _compute_citation_strength(
    candidate: dict[str, Any],
    *,
    direction: str,
    relation_types: set[str],
    co_citation_count: int,
    has_mastered_citer: bool,
) -> float:
    direct = 0.0
    if direction == "backward":
        if "backward_prereq" in relation_types or "survey" in relation_types:
            direct = 0.32
        elif "co_citation" in relation_types:
            direct = 0.24
    elif direction == "forward":
        if "forward_advance" in relation_types:
            direct = 0.35
    else:
        if "question_branch" in relation_types:
            direct = 0.30
        elif relation_types & {"backward_prereq", "survey", "forward_advance"}:
            direct = 0.22

    cocite = 0.0
    if co_citation_count >= 2:
        cocite = min(0.45, 0.28 + 0.09 * (co_citation_count - 2))
        if has_mastered_citer:
            cocite = min(0.50, cocite + 0.05)

    citations = max(0, int(candidate.get("citation_count") or 0))
    log_norm = min(1.0, math.log1p(citations) / math.log1p(100_000))
    return round(min(1.0, direct + cocite + 0.30 * log_norm), 4)


def _compute_venue_weight(candidate: dict[str, Any], venue_config: dict[str, Any]) -> float:
    raw_tier = candidate.get("venue_tier")
    if isinstance(raw_tier, (int, float)) and raw_tier > 0:
        return round(min(1.0, max(0.0, float(raw_tier))), 4)
    resolved = resolve_venue_tier(candidate.get("venue"), config=venue_config)
    return round(min(1.0, max(0.0, float(resolved))), 4)


def _compute_time_fit(
    candidate: dict[str, Any],
    *,
    direction: str,
    anchor_year: int | None,
    now: datetime,
    is_frontier: bool,
    question_direction: str | None = None,
) -> tuple[float, float]:
    """Returns (time_fit_score, minor_time_penalty)."""
    cand_year = candidate.get("year")
    citations = int(candidate.get("citation_count") or 0)
    effective_dir = question_direction if direction == "question_branch" else direction

    if cand_year is None:
        return 0.45, 0.0

    if effective_dir == "backward":
        if anchor_year is not None:
            gap = anchor_year - cand_year
            if gap < 0:
                # 1-year publication lag tolerance with slight penalty
                return 0.45, 0.08
            if gap == 0:
                return 0.78, 0.0
            if 1 <= gap <= 8:
                return 0.95, 0.0
            if 9 <= gap <= 20:
                return (0.85 if citations >= 500 else 0.68), 0.0
            return (0.75 if citations >= 2000 else 0.50), 0.0
        # No anchor year: favor established classics
        age = max(0, now.year - cand_year)
        return (0.85 if age >= 2 else 0.65), 0.0

    if effective_dir == "forward":
        minor_penalty = 0.0
        if anchor_year is not None and cand_year < anchor_year:
            minor_penalty = 0.08
        if is_frontier:
            return 1.0, minor_penalty
        age = max(0, now.year - cand_year)
        recency = max(0.35, 1.0 - age * 0.11)
        if anchor_year is not None and cand_year > anchor_year:
            recency = min(1.0, recency + 0.08)
        return round(recency, 4), minor_penalty

    # question_branch with direction == 'both'
    if is_frontier:
        return 0.92, 0.0
    age = max(0, now.year - cand_year)
    if age <= 3:
        return 0.88, 0.0
    if citations >= 1000:
        return 0.82, 0.0
    return round(max(0.50, 0.82 - age * 0.03), 4), 0.0


def _clean_venue_label(venue: str | None) -> str:
    cleaned = (venue or "").strip()
    if not cleaned:
        return ""
    lowered = cleaned.lower()
    if lowered.startswith("arxiv") or lowered == "corr":
        return "arXiv"
    return cleaned


def _venue_year_label(candidate: dict[str, Any]) -> str:
    venue = _clean_venue_label(candidate.get("venue"))
    year = candidate.get("year")
    if venue and year:
        if str(year) in venue:
            return venue
        return f"{venue} {year}"
    if venue:
        return venue
    if year:
        return str(year)
    return "相关领域"


def generate_reason(
    candidate: dict[str, Any],
    *,
    direction: str,
    relation_types: set[str],
    co_citation_count: int,
    venue_weight: float,
    is_frontier: bool,
    frontier_protected: bool,
    question_text: str | None = None,
    question_direction: str | None = None,
    recommendation_tier: str = "primary",
    tier_reason: str | None = None,
    recall_channel: str = "citation_graph",
) -> str:
    if direction == "question_branch" and question_text:
        short_q = " ".join(question_text.strip().split())
        if len(short_q) > 28:
            cut = short_q[:28]
            if cut[-1].isascii() and cut[-1].isalnum() and " " in cut:
                candidate_cut = cut.rsplit(" ", 1)[0].rstrip()
                if len(candidate_cut) >= 12:
                    cut = candidate_cut
            short_q = cut + "…"
        q_dir = question_direction or "both"
        if q_dir == "backward" or is_survey_paper(candidate, relation_types) or "backward_prereq" in relation_types:
            return f"针对你的疑问「{short_q}」匹配度高，可作回溯解释。"
        if q_dir == "forward" or "forward_advance" in relation_types or is_frontier:
            return f"针对你的疑问「{short_q}」提供后续改进思路，适合延伸阅读。"
        return f"针对你的疑问「{short_q}」匹配度高，可作定向补充。"

    if direction == "backward" and co_citation_count >= 2:
        return f"被你已读的 {co_citation_count} 篇论文共同引用，适合补齐前置脉络。"

    if direction == "forward" and (frontier_protected or is_frontier):
        return "近 18 个月 arXiv 前沿预印本，聚焦该方向的最新进展。"

    venue_label = _venue_year_label(candidate)
    if recommendation_tier == "secondary":
        if tier_reason == "前置组件":
            if venue_weight >= 0.65 and candidate.get("venue"):
                return f"发表于 {venue_label} 的底层方法组件，供补齐前置概念时参考。"
            return "当前论文用到的底层方法组件，供补齐前置概念时参考。"
        if tier_reason == "跨领域方法":
            return "当前论文引用的跨领域参考方法，与研究主线有一定距离，可按需查阅。"

    survey = is_survey_paper(candidate, relation_types)
    if survey:
        if venue_weight >= 0.65 and candidate.get("venue"):
            return f"发表于 {venue_label} 的领域综述，可快速梳理整体脉络。"
        return "该方向代表性综述，适合快速梳理前置与演进脉络。"

    if recall_channel == "intent_search":
        if direction == "forward":
            return f"紧扣当前研究意图的后续主线文献（{venue_label}），值得对照阅读。"
        return f"紧扣当前研究意图的核心主线文献（{venue_label}），适合作为前置主线阅读。"

    if direction == "forward":
        if venue_weight >= 0.65 and "forward_advance" in relation_types:
            return f"发表于 {venue_label}，直接引用当前论文并延伸其核心方法。"
        if venue_weight >= 0.65:
            return f"发表于 {venue_label}，与当前主题高度相关的后续进展。"
        if "forward_advance" in relation_types:
            return "直接引用当前论文的后续工作，可追踪核心方法的演进。"
        return "与当前研究方向高度相关的近期进展，值得对照阅读。"

    # backward
    if venue_weight >= 0.65 and "backward_prereq" in relation_types:
        return f"发表于 {venue_label}，是当前论文直接引用的关键前置工作。"
    if venue_weight >= 0.65:
        return f"发表于 {venue_label}，该方向重要的前置基础工作。"
    if int(candidate.get("citation_count") or 0) >= 1000:
        return "高引奠基工作，有助于夯实当前论文的核心前置基础。"
    return "当前论文的直接前置参考，适合追溯核心思路来源。"


def _build_search_query(*parts: str | None, max_terms: int = 6) -> str:
    terms: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if not part:
            continue
        for raw in _EN_TOKEN_RE.findall(part.lower()):
            if len(raw) >= 2 and raw not in _EN_STOPWORDS and not raw.isdigit() and raw not in seen:
                seen.add(raw)
                terms.append(raw)
                if len(terms) >= max_terms:
                    return " ".join(terms)
    if terms:
        return " ".join(terms)
    # Fallback to raw cleaned text (e.g., pure Chinese query)
    for part in parts:
        if part and part.strip():
            return " ".join(part.strip().split())[:80]
    return ""


def _external_to_paper_record(
    ext: ExternalPaper,
    *,
    role_tag: str | None = None,
    venue_config: dict[str, Any],
) -> dict[str, Any]:
    tier = resolve_venue_tier(ext.venue, ext.source_metrics, config=venue_config)
    return {
        "title": ext.title,
        "authors": ext.authors,
        "year": ext.year,
        "venue": ext.venue,
        "venue_tier": tier,
        "abstract": ext.abstract,
        "arxiv_id": ext.arxiv_id,
        "doi": ext.doi,
        "openalex_id": ext.openalex_id,
        "citation_count": ext.citation_count,
        "role_tag": role_tag,
        "is_seed": False,
    }


def _load_topic_context(
    conn: sqlite3.Connection,
    topic_id: str,
) -> dict[str, Any]:
    topic_row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if topic_row is None:
        raise LookupError(f"Topic not found: {topic_id}")
    topic = dict(topic_row)
    anchor_id = topic.get("anchor_paper_id")
    anchor_paper: dict[str, Any] | None = None
    if anchor_id:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (anchor_id,)).fetchone()
        if row is not None:
            anchor_paper = serialize_paper_row(row)

    reading_rows = conn.execute(
        "SELECT * FROM reading_states WHERE topic_id = ?",
        (topic_id,),
    ).fetchall()
    reading_map = {row["paper_id"]: _serialize_reading_state(row) for row in reading_rows}

    # Latest non-'shown' feedback per paper determines whether negative feedback is active
    log_rows = conn.execute(
        """
        SELECT candidate_paper_id, action
        FROM recommendation_logs
        WHERE topic_id = ?
          AND action IS NOT NULL
          AND action != 'shown'
        ORDER BY created_at DESC, rowid DESC
        """,
        (topic_id,),
    ).fetchall()
    latest_feedback: dict[str, str] = {}
    for row in log_rows:
        pid = row["candidate_paper_id"]
        if pid not in latest_feedback:
            latest_feedback[pid] = row["action"]

    negative_ids = {pid for pid, act in latest_feedback.items() if act in NEGATIVE_ACTIONS}

    excluded_ids: set[str] = set(negative_ids)
    if anchor_id:
        excluded_ids.add(anchor_id)
    for pid, st in reading_map.items():
        if st.get("status") in EXCLUDED_READING_STATUSES:
            excluded_ids.add(pid)

    # Papers considered "read / actively reading" in this topic for co-citation analysis
    read_ids: set[str] = {
        pid
        for pid, st in reading_map.items()
        if st.get("status") in READ_STATUSES_FOR_COCITATION
    }
    if anchor_id:
        read_ids.add(anchor_id)
    mastered_ids: set[str] = {
        pid for pid, st in reading_map.items() if st.get("status") == "mastered"
    }

    # Co-citation map: candidate_paper_id -> set of read source_paper_ids referencing it
    co_citers: dict[str, set[str]] = {}
    if read_ids:
        placeholders = ",".join("?" for _ in read_ids)
        rows = conn.execute(
            f"""
            SELECT source_paper_id, target_paper_id
            FROM citation_edges
            WHERE source_paper_id IN ({placeholders})
              AND relation_type IN ('backward_prereq', 'survey', 'co_citation')
            """,
            tuple(read_ids),
        ).fetchall()
        for row in rows:
            co_citers.setdefault(row["target_paper_id"], set()).add(row["source_paper_id"])

        # Also count reverse forward_advance edges (other -> read_paper means read_paper cited other)
        rev_rows = conn.execute(
            f"""
            SELECT source_paper_id, target_paper_id
            FROM citation_edges
            WHERE target_paper_id IN ({placeholders})
              AND relation_type = 'forward_advance'
            """,
            tuple(read_ids),
        ).fetchall()
        for row in rev_rows:
            co_citers.setdefault(row["source_paper_id"], set()).add(row["target_paper_id"])

    excluded_papers: list[dict[str, Any]] = []
    if anchor_paper is not None:
        excluded_papers.append(anchor_paper)
    if excluded_ids:
        ex_placeholders = ",".join("?" for _ in excluded_ids)
        ex_rows = conn.execute(
            f"SELECT id, title, openalex_id, doi, arxiv_id FROM papers WHERE id IN ({ex_placeholders})",
            tuple(excluded_ids),
        ).fetchall()
        excluded_papers.extend(dict(r) for r in ex_rows)

    (
        excluded_title_keys,
        excluded_openalex_ids,
        excluded_dois,
        excluded_arxiv_ids,
    ) = _collect_identity_sets(excluded_papers)

    return {
        "topic": topic,
        "anchor_paper": anchor_paper,
        "reading_map": reading_map,
        "excluded_ids": excluded_ids,
        "excluded_title_keys": excluded_title_keys,
        "excluded_openalex_ids": excluded_openalex_ids,
        "excluded_dois": excluded_dois,
        "excluded_arxiv_ids": excluded_arxiv_ids,
        "negative_ids": negative_ids,
        "read_ids": read_ids,
        "mastered_ids": mastered_ids,
        "co_citers": co_citers,
    }


def _collect_local_candidates(
    conn: sqlite3.Connection,
    *,
    anchor_id: str,
    anchor_year: int | None,
    direction: str,
    ctx: dict[str, Any],
    question: dict[str, Any] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, set[str]]]:
    """Collect candidate papers and their relation_types relative to anchor."""
    excluded_ids: set[str] = ctx["excluded_ids"]
    co_citers: dict[str, set[str]] = ctx["co_citers"]
    rel_map: dict[str, set[str]] = {}

    def _add_rel(pid: str, rel: str) -> None:
        if pid in excluded_ids:
            return
        rel_map.setdefault(pid, set()).add(rel)

    if direction == "backward":
        rows = conn.execute(
            """
            SELECT target_paper_id, relation_type
            FROM citation_edges
            WHERE source_paper_id = ?
              AND relation_type IN ('backward_prereq', 'survey', 'co_citation')
            """,
            (anchor_id,),
        ).fetchall()
        for row in rows:
            _add_rel(row["target_paper_id"], row["relation_type"])

        # Reverse forward edges: papers that anchor cited (other -> anchor, forward_advance)
        rev_rows = conn.execute(
            """
            SELECT source_paper_id
            FROM citation_edges
            WHERE target_paper_id = ?
              AND relation_type = 'forward_advance'
            """,
            (anchor_id,),
        ).fetchall()
        for row in rev_rows:
            _add_rel(row["source_paper_id"], "backward_prereq")

        # Multi-paper co-citation recall across read papers in this topic
        for pid, citers in co_citers.items():
            if len(citers) >= 2:
                _add_rel(pid, "co_citation")

    elif direction == "forward":
        rows = conn.execute(
            """
            SELECT target_paper_id, relation_type
            FROM citation_edges
            WHERE source_paper_id = ?
              AND relation_type = 'forward_advance'
            """,
            (anchor_id,),
        ).fetchall()
        for row in rows:
            _add_rel(row["target_paper_id"], row["relation_type"])

        # Reverse backward edges: papers that list anchor as a prerequisite/reference
        rev_rows = conn.execute(
            """
            SELECT source_paper_id
            FROM citation_edges
            WHERE target_paper_id = ?
              AND relation_type IN ('backward_prereq', 'survey')
            """,
            (anchor_id,),
        ).fetchall()
        for row in rev_rows:
            _add_rel(row["source_paper_id"], "forward_advance")

    else:
        # question_branch
        q_dir = (question or {}).get("direction") or "both"
        direct_rows = conn.execute(
            """
            SELECT target_paper_id, relation_type
            FROM citation_edges
            WHERE source_paper_id = ?
            """,
            (anchor_id,),
        ).fetchall()
        for row in direct_rows:
            rel = row["relation_type"]
            if q_dir == "backward" and rel == "forward_advance":
                continue
            if q_dir == "forward" and rel in ("backward_prereq", "survey"):
                continue
            _add_rel(row["target_paper_id"], rel)

        # Also include reverse edges aligned with question direction
        if q_dir in ("backward", "both"):
            for row in conn.execute(
                "SELECT source_paper_id FROM citation_edges WHERE target_paper_id = ? AND relation_type = 'forward_advance'",
                (anchor_id,),
            ).fetchall():
                _add_rel(row["source_paper_id"], "backward_prereq")
            for pid, citers in co_citers.items():
                if len(citers) >= 2:
                    _add_rel(pid, "co_citation")
        if q_dir in ("forward", "both"):
            for row in conn.execute(
                "SELECT source_paper_id FROM citation_edges WHERE target_paper_id = ? AND relation_type IN ('backward_prereq', 'survey')",
                (anchor_id,),
            ).fetchall():
                _add_rel(row["source_paper_id"], "forward_advance")

        # Scan local papers with direct lexical overlap against the question
        q_tokens = extract_tokens(
            f"{(question or {}).get('text') or ''} {(question or {}).get('quote_snippet') or ''}"
        )
        if q_tokens:
            all_rows = conn.execute("SELECT id, title, abstract FROM papers").fetchall()
            for row in all_rows:
                pid = row["id"]
                if pid in excluded_ids or pid in rel_map:
                    continue
                t_toks = extract_tokens(row["title"])
                a_toks = extract_tokens(row["abstract"])
                if _overlap_score(q_tokens, t_toks, a_toks) >= 0.25:
                    rel_map.setdefault(pid, set())

    if not rel_map:
        return {}, {}

    placeholders = ",".join("?" for _ in rel_map)
    paper_rows = conn.execute(
        f"SELECT * FROM papers WHERE id IN ({placeholders})",
        tuple(rel_map.keys()),
    ).fetchall()

    candidates: dict[str, dict[str, Any]] = {}
    filtered_rels: dict[str, set[str]] = {}
    effective_dir = (question or {}).get("direction") if direction == "question_branch" else direction
    excluded_title_keys: set[str] = ctx.get("excluded_title_keys") or set()
    excluded_openalex_ids: set[str] = ctx.get("excluded_openalex_ids") or set()
    excluded_dois: set[str] = ctx.get("excluded_dois") or set()
    excluded_arxiv_ids: set[str] = ctx.get("excluded_arxiv_ids") or set()

    for row in paper_rows:
        paper = serialize_paper_row(row)
        pid = paper["id"]
        if _paper_matches_identity(
            paper,
            excluded_title_keys,
            excluded_openalex_ids,
            excluded_dois,
            excluded_arxiv_ids,
        ):
            continue
        cand_year = paper.get("year")
        if anchor_year is not None and cand_year is not None:
            if effective_dir == "backward" and cand_year > anchor_year + 1:
                continue
            if effective_dir == "forward" and cand_year < anchor_year - 1:
                continue
        candidates[pid] = paper
        filtered_rels[pid] = rel_map.get(pid, set())

    return candidates, filtered_rels


def _collect_recall_channels(
    conn: sqlite3.Connection,
    *,
    anchor_id: str,
    candidate_ids: Iterable[str],
) -> dict[str, str]:
    """Identify whether each candidate came from citation_graph, intent_search, or both."""
    cids = list(candidate_ids)
    if not cids:
        return {}
    placeholders = ",".join("?" for _ in cids)
    rows = conn.execute(
        f"""
        SELECT target_paper_id, reason
        FROM citation_edges
        WHERE source_paper_id = ? AND target_paper_id IN ({placeholders})
        """,
        (anchor_id, *cids),
    ).fetchall()
    sources_map: dict[str, set[str]] = {}
    for row in rows:
        pid = row["target_paper_id"]
        reason = (row["reason"] or "").strip()
        if reason.startswith(INTENT_EDGE_REASON_PREFIX) or reason == "近 18 个月前沿检索补足":
            sources_map.setdefault(pid, set()).add("intent_search")
        else:
            sources_map.setdefault(pid, set()).add("citation_graph")

    channels: dict[str, str] = {}
    for pid in cids:
        srcs = sources_map.get(pid)
        if not srcs:
            channels[pid] = "citation_graph"
        elif len(srcs) >= 2:
            channels[pid] = "both"
        else:
            channels[pid] = next(iter(srcs))
    return channels


def _rank_candidates(
    candidates: dict[str, dict[str, Any]],
    rel_map: dict[str, set[str]],
    *,
    direction: str,
    anchor_paper: dict[str, Any],
    topic_goal: str | None,
    ctx: dict[str, Any],
    config: RecommenderConfig,
    venue_config: dict[str, Any],
    now: datetime,
    limit: int,
    question: dict[str, Any] | None = None,
    avoid_paper_ids: set[str] | None = None,
    intent_profile: dict[str, Any] | None = None,
    recall_channels: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    if not candidates or limit <= 0:
        return []

    anchor_year = anchor_paper.get("year")
    anchor_title_tokens = extract_tokens(anchor_paper.get("title"))
    anchor_tokens = extract_tokens(
        f"{anchor_paper.get('title') or ''} {anchor_paper.get('abstract') or ''}"
    )
    resolved_intent = intent_profile
    if resolved_intent is None and topic_goal:
        resolved_intent = load_cached_or_fallback_intent(ctx.get("topic"), anchor_paper)

    goal_tokens = (
        set(resolved_intent.get("core_tokens") or [])
        if resolved_intent
        else extract_tokens(topic_goal)
    )
    has_intent = bool(resolved_intent and (resolved_intent.get("core_phrases") or resolved_intent.get("core_tokens")))

    question_text = (question or {}).get("text")
    question_direction = (question or {}).get("direction")
    question_tokens: set[str] | None = None
    if question:
        raw_q_tokens = extract_tokens(
            f"{question_text or ''} {(question or {}).get('quote_snippet') or ''}"
        )
        en_q_query = translate_question_to_english_query_sync(
            question_text,
            (question or {}).get("quote_snippet"),
            anchor_paper.get("title"),
        )
        question_tokens = raw_q_tokens | extract_tokens(en_q_query)

    reading_map: dict[str, dict[str, Any]] = ctx["reading_map"]
    co_citers: dict[str, set[str]] = ctx["co_citers"]
    mastered_ids: set[str] = ctx["mastered_ids"]
    weights = config.weights
    anchor_tkeys, anchor_oas, anchor_dois, anchor_arxivs = _collect_identity_sets([anchor_paper])
    channels_lookup = recall_channels or {}

    scored: list[dict[str, Any]] = []
    for pid, paper in candidates.items():
        if avoid_paper_ids and pid in avoid_paper_ids:
            continue
        if _paper_matches_identity(paper, anchor_tkeys, anchor_oas, anchor_dois, anchor_arxivs):
            continue
        rels = rel_map.get(pid, set())
        citers = co_citers.get(pid, set())
        co_citation_count = len(citers)
        has_mastered = bool(citers & mastered_ids)
        is_frontier = is_recent_arxiv_preprint(
            paper,
            now=now,
            window_months=config.frontier_window_months,
        )
        recall_channel = channels_lookup.get(pid, "citation_graph")

        topic_rel, intent_rel, anchor_rel, q_overlap, is_component = _compute_topic_relevance_detailed(
            paper,
            anchor_tokens=anchor_tokens,
            goal_tokens=goal_tokens,
            question_tokens=question_tokens,
            intent_profile=resolved_intent,
            anchor_title_tokens=anchor_title_tokens,
        )

        keep, rec_tier, tier_reason, component_penalty = _classify_recommendation_tier(
            paper,
            direction=direction,
            relation_types=rels,
            recall_channel=recall_channel,
            has_intent=has_intent,
            intent_rel=intent_rel,
            anchor_rel=anchor_rel,
            topic_rel=topic_rel,
            q_overlap=q_overlap,
            is_component=is_component,
            co_citation_count=co_citation_count,
            is_frontier=is_frontier,
        )
        if not keep:
            continue

        role_score = _compute_role_match(
            paper,
            direction=direction,
            relation_types=rels,
            co_citation_count=co_citation_count,
            anchor_year=anchor_year,
            is_frontier=is_frontier,
            question_direction=question_direction,
        )
        citation_score = _compute_citation_strength(
            paper,
            direction=direction,
            relation_types=rels,
            co_citation_count=co_citation_count,
            has_mastered_citer=has_mastered,
        )
        venue_score = _compute_venue_weight(paper, venue_config)
        time_score, minor_time_penalty = _compute_time_fit(
            paper,
            direction=direction,
            anchor_year=anchor_year,
            now=now,
            is_frontier=is_frontier,
            question_direction=question_direction,
        )

        penalties = minor_time_penalty + component_penalty
        state = reading_map.get(pid)
        if state and state.get("status") == "reading":
            penalties += config.reading_state_penalty

        penalties = round(penalties, 4)
        base_score = (
            weights.topic_relevance * topic_rel
            + weights.role_match * role_score
            + weights.citation_strength * citation_score
            + weights.venue_weight * venue_score
            + weights.time_fit * time_score
            - penalties
        )

        scored.append(
            {
                "paper": paper,
                "paper_id": pid,
                "title_tokens": _title_tokens(paper.get("title")),
                "relation_types": rels,
                "co_citation_count": co_citation_count,
                "is_arxiv_frontier": is_frontier,
                "frontier_protected": False,
                "question_overlap": q_overlap,
                "recommendation_tier": rec_tier,
                "tier_reason": tier_reason,
                "recall_channel": recall_channel,
                "is_component": is_component,
                "intent_relevance": intent_rel,
                "anchor_relevance": anchor_rel,
                "component_penalty": round(component_penalty, 4),
                "components": {
                    "topic_relevance": topic_rel,
                    "role_match": role_score,
                    "citation_strength": citation_score,
                    "venue_weight": venue_score,
                    "time_fit": time_score,
                    "penalties": penalties,
                },
                "score": round(base_score, 4),
            }
        )

    # Greedy selection: prioritize 'primary' over 'secondary' under normal topic weighting,
    # while still respecting explicit user overrides when topic_relevance is tuned very low (< 0.20).
    enforce_primary_first = weights.topic_relevance >= 0.20
    remaining = list(scored)
    selected: list[dict[str, Any]] = []
    selected_title_keys: set[str] = set()
    while remaining and len(selected) < limit:
        best_idx = 0
        best_adj_score = -1e9
        best_dup_pen = 0.0
        for idx, item in enumerate(remaining):
            dup_pen = 0.0
            for prev in selected:
                if _jaccard(item["title_tokens"], prev["title_tokens"]) >= 0.70:
                    dup_pen = config.duplicate_cluster_penalty
                    break
            adj_score = round(item["score"] - dup_pen, 4)
            tier_rank = (1 if item["recommendation_tier"] == "primary" else 0) if enforce_primary_first else 0
            tie_key = (
                tier_rank,
                adj_score,
                item["co_citation_count"],
                item["components"]["venue_weight"],
                int(item["paper"].get("citation_count") or 0),
                item["paper_id"],
            )
            best_item = remaining[best_idx]
            best_tier_rank = (
                (1 if best_item["recommendation_tier"] == "primary" else 0)
                if enforce_primary_first
                else 0
            )
            best_tie_key = (
                best_tier_rank,
                best_adj_score,
                best_item["co_citation_count"],
                best_item["components"]["venue_weight"],
                int(best_item["paper"].get("citation_count") or 0),
                best_item["paper_id"],
            )
            if idx == 0 or tie_key > best_tie_key:
                best_idx = idx
                best_adj_score = adj_score
                best_dup_pen = dup_pen

        chosen = remaining.pop(best_idx)
        chosen_tk = normalize_title_key(chosen["paper"].get("title"))
        if is_dedupable_title_key(chosen_tk) and chosen_tk in selected_title_keys:
            continue
        if is_dedupable_title_key(chosen_tk):
            selected_title_keys.add(chosen_tk)
        if best_dup_pen > 0:
            chosen["components"]["penalties"] = round(
                chosen["components"]["penalties"] + best_dup_pen, 4
            )
            chosen["score"] = best_adj_score
        selected.append(chosen)

    # Enforce recent 12-18 month arXiv frontier protection slot on forward recommendations
    # (only promote 'primary' frontier candidates so off-topic preprints never displace main-track papers)
    if (
        direction == "forward"
        and limit >= 2
        and config.enable_arxiv_frontier_slot
        and selected
        and not any(item["is_arxiv_frontier"] for item in selected)
    ):
        frontier_pool = [
            item
            for item in remaining
            if item["is_arxiv_frontier"]
            and not item["is_component"]
            and (
                item["recommendation_tier"] == "primary"
                or item["recall_channel"] in ("citation_graph", "both")
            )
            and not (
                is_dedupable_title_key(normalize_title_key(item["paper"].get("title")))
                and normalize_title_key(item["paper"].get("title")) in selected_title_keys
            )
        ]
        if frontier_pool:
            frontier_pool.sort(
                key=lambda it: (
                    it["score"],
                    it["components"]["topic_relevance"],
                    it["paper"].get("year") or 0,
                    it["paper_id"],
                ),
                reverse=True,
            )
            protected_item = frontier_pool[0]
            protected_item["frontier_protected"] = True
            if len(selected) >= limit:
                selected[-1] = protected_item
            else:
                selected.append(protected_item)

    weights_dict = weights.to_dict()
    results: list[dict[str, Any]] = []
    for item in selected:
        comp = item["components"]
        recomputed_score = round(
            weights.topic_relevance * comp["topic_relevance"]
            + weights.role_match * comp["role_match"]
            + weights.citation_strength * comp["citation_strength"]
            + weights.venue_weight * comp["venue_weight"]
            + weights.time_fit * comp["time_fit"]
            - comp["penalties"],
            4,
        )
        breakdown = {
            "topic_relevance": comp["topic_relevance"],
            "intent_relevance": item["intent_relevance"],
            "anchor_relevance": item["anchor_relevance"],
            "role_match": comp["role_match"],
            "citation_strength": comp["citation_strength"],
            "venue_weight": comp["venue_weight"],
            "time_fit": comp["time_fit"],
            "penalties": comp["penalties"],
            "component_penalty": item["component_penalty"],
            "recommendation_tier": item["recommendation_tier"],
            "tier_reason": item["tier_reason"],
            "recall_channel": item["recall_channel"],
            "co_citation_count": item["co_citation_count"],
            "is_arxiv_frontier": item["is_arxiv_frontier"],
            "frontier_protected": item["frontier_protected"],
            "weights": weights_dict,
        }
        reason = generate_reason(
            item["paper"],
            direction=direction,
            relation_types=item["relation_types"],
            co_citation_count=item["co_citation_count"],
            venue_weight=comp["venue_weight"],
            is_frontier=item["is_arxiv_frontier"],
            frontier_protected=item["frontier_protected"],
            question_text=question_text,
            question_direction=question_direction,
            recommendation_tier=item["recommendation_tier"],
            tier_reason=item["tier_reason"],
            recall_channel=item["recall_channel"],
        )
        results.append(
            {
                "paper": _format_paper_out(item["paper"]),
                "direction": direction,
                "score": recomputed_score,
                "score_breakdown": breakdown,
                "reason": reason,
                "recommendation_tier": item["recommendation_tier"],
                "tier_reason": item["tier_reason"],
                "log_id": None,
                "question_id": (question or {}).get("id"),
                "is_arxiv_frontier": item["is_arxiv_frontier"],
                "frontier_protected": item["frontier_protected"],
                "co_citation_count": item["co_citation_count"],
            }
        )
    return results


async def enrich_intent_candidates(
    *,
    db: Database,
    academic_client: AcademicClient,
    venue_config: dict[str, Any],
    anchor_paper: dict[str, Any],
    intent_profile: dict[str, Any] | None,
    direction: str,
    now: datetime,
    limit: int,
    warnings: list[str],
) -> int:
    """Channel B: actively retrieve main-track literature from OpenAlex using IntentProfile queries.

    Hard-filters returned candidates by intent_relevance >= 0.30 and excludes generic components
    before persisting to papers/citation_edges so noisy results never pollute the local graph.
    """
    if not intent_profile:
        return 0
    queries: list[str] = [q for q in (intent_profile.get("queries") or []) if isinstance(q, str) and q.strip()][:2]
    if not queries:
        return 0

    anchor_id = anchor_paper["id"]
    anchor_year = anchor_paper.get("year")
    exclude_components = list(intent_profile.get("exclude_components") or DEFAULT_GENERIC_COMPONENTS)
    raw_goal_short = (intent_profile.get("raw_goal") or "").strip()[:30]
    anchor_tkeys, anchor_oas, anchor_dois, anchor_arxivs = _collect_identity_sets([anchor_paper])

    directions = ("backward", "forward") if direction == "both" else (direction,)
    per_query_limit = max(limit * 2, 6)
    added_count = 0

    network_failed = False
    for d in directions:
        if d not in ("backward", "forward") or network_failed:
            continue
        from_year = anchor_year if (d == "forward" and anchor_year is not None) else None
        to_year = anchor_year if (d == "backward" and anchor_year is not None) else None

        found: list[ExternalPaper] = []
        seen_ext_keys: set[str] = set()
        for q in queries:
            try:
                batch = await academic_client.search_openalex_works(
                    q,
                    limit=per_query_limit,
                    from_year=from_year,
                    to_year=to_year,
                )
            except Exception as exc:
                warnings.append(f"研究意图主线检索暂不可用：{exc}")
                network_failed = True
                break
            for ext in batch:
                key = ext.openalex_id or normalize_title_key(ext.title)
                if key and key in seen_ext_keys:
                    continue
                if key:
                    seen_ext_keys.add(key)
                found.append(ext)

        if not found:
            continue

        with db.connection() as conn:
            for ext in found:
                ext_dict = {
                    "title": ext.title,
                    "abstract": ext.abstract,
                    "openalex_id": ext.openalex_id,
                    "doi": ext.doi,
                    "arxiv_id": ext.arxiv_id,
                }
                if _paper_matches_identity(ext_dict, anchor_tkeys, anchor_oas, anchor_dois, anchor_arxivs):
                    continue
                if anchor_year is not None and ext.year is not None:
                    if d == "backward" and ext.year > anchor_year + 1:
                        continue
                    if d == "forward" and ext.year < anchor_year - 1:
                        continue

                intent_rel = _compute_intent_relevance(ext_dict, intent_profile)
                if intent_rel < 0.30:
                    continue
                if _is_generic_component_paper(
                    ext_dict,
                    exclude_components=exclude_components,
                    intent_relevance=intent_rel,
                ):
                    continue

                is_surv = bool(_SURVEY_RE.search(ext.title))
                rel_type = (
                    "forward_advance"
                    if d == "forward"
                    else ("survey" if is_surv else "backward_prereq")
                )
                role_tag = (
                    "followup"
                    if d == "forward"
                    else ("survey" if is_surv else "prerequisite")
                )
                saved = upsert_paper(
                    conn,
                    _external_to_paper_record(ext, role_tag=role_tag, venue_config=venue_config),
                )
                if saved["id"] == anchor_id:
                    continue
                edge_reason = (
                    f"{INTENT_EDGE_REASON_PREFIX}：{raw_goal_short}"
                    if raw_goal_short
                    else INTENT_EDGE_REASON_PREFIX
                )
                upsert_citation_edge(
                    conn,
                    source_paper_id=anchor_id,
                    target_paper_id=saved["id"],
                    relation_type=rel_type,
                    reason=edge_reason,
                )
                added_count += 1

    return added_count


async def _enrich_forward_frontier(
    *,
    db: Database,
    academic_client: AcademicClient,
    venue_config: dict[str, Any],
    anchor_paper: dict[str, Any],
    topic_goal: str | None,
    now: datetime,
    limit: int,
    warnings: list[str],
    intent_profile: dict[str, Any] | None = None,
) -> None:
    intent_queries = [
        q for q in ((intent_profile or {}).get("queries") or [])
        if isinstance(q, str) and q.strip()
    ]
    query = intent_queries[0] if intent_queries else _build_search_query(anchor_paper.get("title"), topic_goal, max_terms=5)
    if not query:
        return

    found: list[ExternalPaper] = []
    try:
        found.extend(await academic_client.search_arxiv(query, limit=max(limit, 4)))
    except Exception as exc:  # pragma: no cover - defensive fallback
        warnings.append(f"arXiv 前沿补足检索暂不可用：{exc}")

    if not found:
        try:
            found.extend(
                await academic_client.search_openalex_works(
                    query,
                    limit=max(limit, 4),
                    from_year=now.year - 1,
                    sort="publication_date:desc",
                )
            )
        except Exception as exc:  # pragma: no cover - defensive fallback
            warnings.append(f"OpenAlex 前沿补足检索暂不可用：{exc}")

    if not found:
        return

    anchor_id = anchor_paper["id"]
    anchor_year = anchor_paper.get("year")
    anchor_tkeys, anchor_oas, anchor_dois, anchor_arxivs = _collect_identity_sets([anchor_paper])
    exclude_components = list((intent_profile or {}).get("exclude_components") or DEFAULT_GENERIC_COMPONENTS)

    with db.connection() as conn:
        for ext in found:
            ext_dict = {
                "title": ext.title,
                "abstract": ext.abstract,
                "openalex_id": ext.openalex_id,
                "doi": ext.doi,
                "arxiv_id": ext.arxiv_id,
            }
            if _paper_matches_identity(ext_dict, anchor_tkeys, anchor_oas, anchor_dois, anchor_arxivs):
                continue
            if anchor_year is not None and ext.year is not None and ext.year < anchor_year - 1:
                continue
            if intent_profile:
                intent_rel = _compute_intent_relevance(ext_dict, intent_profile)
                anchor_title_toks = extract_tokens(anchor_paper.get("title"))
                anchor_rel = _overlap_score(
                    anchor_title_toks,
                    extract_tokens(ext.title),
                    extract_tokens(ext.abstract),
                )
                if max(intent_rel, anchor_rel) < 0.20:
                    continue
                if _is_generic_component_paper(
                    ext_dict,
                    exclude_components=exclude_components,
                    intent_relevance=max(intent_rel, anchor_rel),
                ):
                    continue
            saved = upsert_paper(
                conn,
                _external_to_paper_record(ext, role_tag="followup", venue_config=venue_config),
            )
            if saved["id"] == anchor_id:
                continue
            upsert_citation_edge(
                conn,
                source_paper_id=anchor_id,
                target_paper_id=saved["id"],
                relation_type="forward_advance",
                reason="近 18 个月前沿检索补足",
            )


async def _enrich_question_candidates(
    *,
    db: Database,
    academic_client: AcademicClient,
    venue_config: dict[str, Any],
    anchor_paper: dict[str, Any],
    question: dict[str, Any],
    limit: int,
    warnings: list[str],
    llm_client: LLMClient | None = None,
) -> None:
    query = await translate_question_to_english_query(
        question.get("text"),
        question.get("quote_snippet"),
        anchor_paper.get("title"),
        llm_client=llm_client,
        max_terms=6,
    )
    if not query:
        return

    q_dir = question.get("direction") or "both"
    anchor_year = anchor_paper.get("year")
    from_year = anchor_year if (q_dir == "forward" and anchor_year is not None) else None
    to_year = anchor_year if (q_dir == "backward" and anchor_year is not None) else None

    found: list[ExternalPaper] = []
    try:
        found.extend(
            await academic_client.search_openalex_works(
                query,
                limit=max(limit * 2, 5),
                from_year=from_year,
                to_year=to_year,
            )
        )
    except Exception as exc:
        warnings.append(f"疑问分支 OpenAlex 检索暂不可用：{exc}")

    if len(found) < limit and q_dir != "backward":
        try:
            found.extend(await academic_client.search_arxiv(query, limit=max(limit, 3)))
        except Exception as exc:
            warnings.append(f"疑问分支 arXiv 检索暂不可用：{exc}")

    if not found:
        return

    anchor_id = anchor_paper["id"]
    anchor_tkeys, anchor_oas, anchor_dois, anchor_arxivs = _collect_identity_sets([anchor_paper])
    short_q = (question.get("text") or "").strip()[:40]
    q_match_tokens = (
        extract_tokens(query)
        | extract_tokens(f"{question.get('text') or ''} {question.get('quote_snippet') or ''}")
    )

    with db.connection() as conn:
        for ext in found:
            ext_dict = {
                "title": ext.title,
                "openalex_id": ext.openalex_id,
                "doi": ext.doi,
                "arxiv_id": ext.arxiv_id,
            }
            if _paper_matches_identity(ext_dict, anchor_tkeys, anchor_oas, anchor_dois, anchor_arxivs):
                continue
            if anchor_year is not None and ext.year is not None:
                if q_dir == "backward" and ext.year > anchor_year + 1:
                    continue
                if q_dir == "forward" and ext.year < anchor_year - 1:
                    continue
            # Hard filter unrelated search noise before persisting to citation_edges
            if q_match_tokens:
                q_sim = _overlap_score(
                    q_match_tokens,
                    extract_tokens(ext.title),
                    extract_tokens(ext.abstract),
                )
                if q_sim < 0.20:
                    continue
            role = "survey" if _SURVEY_RE.search(ext.title) else (
                "prerequisite" if q_dir == "backward" else "followup"
            )
            saved = upsert_paper(
                conn,
                _external_to_paper_record(ext, role_tag=role, venue_config=venue_config),
            )
            if saved["id"] == anchor_id:
                continue
            upsert_citation_edge(
                conn,
                source_paper_id=anchor_id,
                target_paper_id=saved["id"],
                relation_type="question_branch",
                reason=f"疑问分支：{short_q}",
            )


def _write_shown_logs(
    conn: sqlite3.Connection,
    *,
    topic_id: str,
    anchor_paper_id: str,
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    created_logs: list[dict[str, Any]] = []
    for item in items:
        log_id = new_id("rlog")
        now_iso = utc_now_iso()
        breakdown_json = json.dumps(item["score_breakdown"], ensure_ascii=False)
        conn.execute(
            """
            INSERT INTO recommendation_logs (
                id, topic_id, anchor_paper_id, question_id, candidate_paper_id,
                direction, score_breakdown, reason, action, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'shown', ?)
            """,
            (
                log_id,
                topic_id,
                anchor_paper_id,
                item.get("question_id"),
                item["paper"]["id"],
                item["direction"],
                breakdown_json,
                item["reason"],
                now_iso,
            ),
        )
        item["log_id"] = log_id
        created_logs.append(
            {
                "id": log_id,
                "topic_id": topic_id,
                "anchor_paper_id": anchor_paper_id,
                "question_id": item.get("question_id"),
                "candidate_paper_id": item["paper"]["id"],
                "direction": item["direction"],
                "score_breakdown": item["score_breakdown"],
                "reason": item["reason"],
                "action": "shown",
                "created_at": now_iso,
            }
        )
    return created_logs


async def get_topic_recommendations(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
    academic_client: AcademicClient | None = None,
    llm_client: LLMClient | None = None,
    limit: int = 4,
    question_limit: int = 3,
    include_logs: bool = True,
    write_logs: bool = True,
    enrich_frontier: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    current_now = now or datetime.now(timezone.utc)
    config = config_store.get()
    venue_config = load_venue_config(settings.venue_config_path)
    warnings: list[str] = []

    with db.connection() as conn:
        ctx = _load_topic_context(conn, topic_id)
        anchor_paper = ctx["anchor_paper"]
        if anchor_paper is None:
            return {
                "topic_id": topic_id,
                "anchor_paper_id": None,
                "anchor_paper": None,
                "backward": [],
                "forward": [],
                "question_branches": [],
                "logs": [],
                "warnings": warnings,
            }

        anchor_id = anchor_paper["id"]
        anchor_year = anchor_paper.get("year")
        topic_goal = ctx["topic"].get("goal")
        bwd_cands_init, bwd_rels_init = _collect_local_candidates(
            conn,
            anchor_id=anchor_id,
            anchor_year=anchor_year,
            direction="backward",
            ctx=ctx,
        )
        fwd_cands, fwd_rels_init = _collect_local_candidates(
            conn,
            anchor_id=anchor_id,
            anchor_year=anchor_year,
            direction="forward",
            ctx=ctx,
        )
        bwd_channels_init = _collect_recall_channels(
            conn, anchor_id=anchor_id, candidate_ids=bwd_cands_init.keys()
        )
        fwd_channels_init = _collect_recall_channels(
            conn, anchor_id=anchor_id, candidate_ids=fwd_cands.keys()
        )
        has_local_frontier = any(
            is_recent_arxiv_preprint(
                p, now=current_now, window_months=config.frontier_window_months
            )
            for p in fwd_cands.values()
        )

    intent_profile = await resolve_topic_intent(
        db=db,
        topic_id=topic_id,
        goal=topic_goal,
        anchor_paper=anchor_paper,
        llm_client=llm_client,
    )

    if enrich_frontier and academic_client is not None:
        if intent_profile:
            # Check whether local primary candidates already satisfy backward/forward demand
            pre_bwd = _rank_candidates(
                bwd_cands_init,
                bwd_rels_init,
                direction="backward",
                anchor_paper=anchor_paper,
                topic_goal=topic_goal,
                ctx=ctx,
                config=config,
                venue_config=venue_config,
                now=current_now,
                limit=limit,
                intent_profile=intent_profile,
                recall_channels=bwd_channels_init,
            )
            pre_fwd = _rank_candidates(
                fwd_cands,
                fwd_rels_init,
                direction="forward",
                anchor_paper=anchor_paper,
                topic_goal=topic_goal,
                ctx=ctx,
                config=config,
                venue_config=venue_config,
                now=current_now,
                limit=limit,
                intent_profile=intent_profile,
                recall_channels=fwd_channels_init,
            )
            bwd_primary_cnt = sum(1 for it in pre_bwd if it.get("recommendation_tier") == "primary")
            fwd_primary_cnt = sum(1 for it in pre_fwd if it.get("recommendation_tier") == "primary")
            if bwd_primary_cnt < limit or fwd_primary_cnt < limit:
                need_dir = (
                    "both"
                    if (bwd_primary_cnt < limit and fwd_primary_cnt < limit)
                    else ("backward" if bwd_primary_cnt < limit else "forward")
                )
                await enrich_intent_candidates(
                    db=db,
                    academic_client=academic_client,
                    venue_config=venue_config,
                    anchor_paper=anchor_paper,
                    intent_profile=intent_profile,
                    direction=need_dir,
                    now=current_now,
                    limit=limit,
                    warnings=warnings,
                )

        if not has_local_frontier or len(fwd_cands) < limit:
            await _enrich_forward_frontier(
                db=db,
                academic_client=academic_client,
                venue_config=venue_config,
                anchor_paper=anchor_paper,
                topic_goal=topic_goal,
                now=current_now,
                limit=limit,
                warnings=warnings,
                intent_profile=intent_profile,
            )

    with db.connection() as conn:
        ctx = _load_topic_context(conn, topic_id)
        anchor_paper = ctx["anchor_paper"]
        assert anchor_paper is not None
        anchor_id = anchor_paper["id"]
        anchor_year = anchor_paper.get("year")
        topic_goal = ctx["topic"].get("goal")

        bwd_cands, bwd_rels = _collect_local_candidates(
            conn,
            anchor_id=anchor_id,
            anchor_year=anchor_year,
            direction="backward",
            ctx=ctx,
        )
        bwd_channels = _collect_recall_channels(
            conn, anchor_id=anchor_id, candidate_ids=bwd_cands.keys()
        )
        backward_items = _rank_candidates(
            bwd_cands,
            bwd_rels,
            direction="backward",
            anchor_paper=anchor_paper,
            topic_goal=topic_goal,
            ctx=ctx,
            config=config,
            venue_config=venue_config,
            now=current_now,
            limit=limit,
            intent_profile=intent_profile,
            recall_channels=bwd_channels,
        )
        backward_chosen_ids = {item["paper"]["id"] for item in backward_items}

        fwd_cands, fwd_rels = _collect_local_candidates(
            conn,
            anchor_id=anchor_id,
            anchor_year=anchor_year,
            direction="forward",
            ctx=ctx,
        )
        fwd_channels = _collect_recall_channels(
            conn, anchor_id=anchor_id, candidate_ids=fwd_cands.keys()
        )
        forward_items = _rank_candidates(
            fwd_cands,
            fwd_rels,
            direction="forward",
            anchor_paper=anchor_paper,
            topic_goal=topic_goal,
            ctx=ctx,
            config=config,
            venue_config=venue_config,
            now=current_now,
            limit=limit,
            avoid_paper_ids=backward_chosen_ids,
            intent_profile=intent_profile,
            recall_channels=fwd_channels,
        )

        q_rows = conn.execute(
            """
            SELECT * FROM research_questions
            WHERE topic_id = ? AND anchor_paper_id = ? AND status = 'open'
            ORDER BY created_at DESC
            """,
            (topic_id, anchor_id),
        ).fetchall()

        question_branches: list[dict[str, Any]] = []
        all_items: list[dict[str, Any]] = [*backward_items, *forward_items]
        for q_row in q_rows:
            question = dict(q_row)
            q_cands, q_rels = _collect_local_candidates(
                conn,
                anchor_id=anchor_id,
                anchor_year=anchor_year,
                direction="question_branch",
                ctx=ctx,
                question=question,
            )
            q_items = _rank_candidates(
                q_cands,
                q_rels,
                direction="question_branch",
                anchor_paper=anchor_paper,
                topic_goal=topic_goal,
                ctx=ctx,
                config=config,
                venue_config=venue_config,
                now=current_now,
                limit=question_limit,
                question=question,
                intent_profile=intent_profile,
            )
            question_branches.append(
                {
                    "question": question,
                    "recommendations": q_items,
                }
            )
            all_items.extend(q_items)

        logs: list[dict[str, Any]] = []
        if write_logs and all_items:
            created_logs = _write_shown_logs(
                conn,
                topic_id=topic_id,
                anchor_paper_id=anchor_id,
                items=all_items,
            )
            if include_logs:
                logs = created_logs
        elif include_logs:
            recent_rows = conn.execute(
                """
                SELECT * FROM recommendation_logs
                WHERE topic_id = ? AND anchor_paper_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT 30
                """,
                (topic_id, anchor_id),
            ).fetchall()
            logs = [_serialize_log_row(r) for r in recent_rows]

    return {
        "topic_id": topic_id,
        "anchor_paper_id": anchor_id,
        "anchor_paper": _format_paper_out(anchor_paper),
        "backward": backward_items,
        "forward": forward_items,
        "question_branches": question_branches,
        "logs": logs if include_logs else [],
        "warnings": warnings,
    }


async def record_recommendation_feedback(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
    candidate_paper_id: str,
    direction: str,
    action: str,
    academic_client: AcademicClient | None = None,
    llm_client: LLMClient | None = None,
    question_id: str | None = None,
    log_id: str | None = None,
    limit: int = 4,
    question_limit: int = 3,
    now: datetime | None = None,
) -> dict[str, Any]:
    if action not in VALID_FEEDBACK_ACTIONS:
        raise ValueError(f"Unsupported feedback action: {action}")

    with db.connection() as conn:
        topic_row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        if topic_row is None:
            raise LookupError(f"Topic not found: {topic_id}")
        paper_row = conn.execute("SELECT id FROM papers WHERE id = ?", (candidate_paper_id,)).fetchone()
        if paper_row is None:
            raise LookupError(f"Candidate paper not found: {candidate_paper_id}")

        anchor_paper_id = topic_row["anchor_paper_id"]
        if not anchor_paper_id:
            raise ValueError("Topic has no active anchor paper")

        if question_id is not None:
            q_row = conn.execute(
                "SELECT id FROM research_questions WHERE id = ? AND topic_id = ?",
                (question_id, topic_id),
            ).fetchone()
            if q_row is None:
                raise LookupError(f"Question not found: {question_id}")

        inherited_breakdown = "{}"
        inherited_reason: str | None = None
        if log_id:
            ref_log = conn.execute(
                "SELECT score_breakdown, reason FROM recommendation_logs WHERE id = ? AND topic_id = ?",
                (log_id, topic_id),
            ).fetchone()
            if ref_log is not None:
                inherited_breakdown = ref_log["score_breakdown"] or "{}"
                inherited_reason = ref_log["reason"]
        if inherited_reason is None:
            ref_log = conn.execute(
                """
                SELECT score_breakdown, reason FROM recommendation_logs
                WHERE topic_id = ? AND anchor_paper_id = ? AND candidate_paper_id = ? AND direction = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
                """,
                (topic_id, anchor_paper_id, candidate_paper_id, direction),
            ).fetchone()
            if ref_log is not None:
                inherited_breakdown = ref_log["score_breakdown"] or "{}"
                inherited_reason = ref_log["reason"]

        fb_log_id = new_id("rlog")
        now_iso = utc_now_iso()
        conn.execute(
            """
            INSERT INTO recommendation_logs (
                id, topic_id, anchor_paper_id, question_id, candidate_paper_id,
                direction, score_breakdown, reason, action, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fb_log_id,
                topic_id,
                anchor_paper_id,
                question_id,
                candidate_paper_id,
                direction,
                inherited_breakdown,
                inherited_reason,
                action,
                now_iso,
            ),
        )
        fb_row = conn.execute(
            "SELECT * FROM recommendation_logs WHERE id = ?",
            (fb_log_id,),
        ).fetchone()
        assert fb_row is not None
        feedback_log = _serialize_log_row(fb_row)

        # Side-effect sync to reading_states where appropriate
        existing_state = conn.execute(
            "SELECT * FROM reading_states WHERE topic_id = ? AND paper_id = ?",
            (topic_id, candidate_paper_id),
        ).fetchone()

        new_status: str | None = None
        if action == "already_read":
            if existing_state and existing_state["status"] == "mastered":
                new_status = "mastered"
            else:
                new_status = "skimmed"
        elif action == "to_read":
            new_status = "to_read"
        elif action == "too_hard":
            new_status = "deferred"
        elif action == "accept" and existing_state is None:
            new_status = "to_read"

        reading_state_out: dict[str, Any] | None = None
        if new_status is not None:
            conn.execute(
                """
                INSERT INTO reading_states (topic_id, paper_id, status, last_page, updated_at)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(topic_id, paper_id) DO UPDATE SET
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (topic_id, candidate_paper_id, new_status, now_iso),
            )
            st_row = conn.execute(
                "SELECT * FROM reading_states WHERE topic_id = ? AND paper_id = ?",
                (topic_id, candidate_paper_id),
            ).fetchone()
            if st_row is not None:
                reading_state_out = _serialize_reading_state(st_row)
        elif existing_state is not None:
            reading_state_out = _serialize_reading_state(existing_state)

    is_negative = action in NEGATIVE_ACTIONS
    refreshed: dict[str, Any] | None = None
    if is_negative:
        refreshed = await get_topic_recommendations(
            db=db,
            settings=settings,
            config_store=config_store,
            topic_id=topic_id,
            academic_client=academic_client,
            llm_client=llm_client,
            limit=limit,
            question_limit=question_limit,
            include_logs=True,
            write_logs=True,
            enrich_frontier=False,
            now=now,
        )

    return {
        "feedback_log": feedback_log,
        "reading_state": reading_state_out,
        "is_negative": is_negative,
        "recommendations": refreshed,
    }


async def create_question_branch(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
    text: str,
    academic_client: AcademicClient | None = None,
    llm_client: LLMClient | None = None,
    anchor_paper_id: str | None = None,
    quote_snippet: str | None = None,
    direction: str = "both",
    limit: int = 3,
    now: datetime | None = None,
) -> dict[str, Any]:
    current_now = now or datetime.now(timezone.utc)
    config = config_store.get()
    venue_config = load_venue_config(settings.venue_config_path)
    warnings: list[str] = []

    cleaned_text = text.strip()
    if not cleaned_text:
        raise ValueError("Question text cannot be empty")
    cleaned_quote = quote_snippet.strip() if quote_snippet and quote_snippet.strip() else None

    with db.connection() as conn:
        topic_row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        if topic_row is None:
            raise LookupError(f"Topic not found: {topic_id}")

        target_anchor_id = anchor_paper_id or topic_row["anchor_paper_id"]
        if not target_anchor_id:
            raise ValueError("Topic has no anchor paper; provide anchor_paper_id or import a seed first")

        anchor_row = conn.execute("SELECT * FROM papers WHERE id = ?", (target_anchor_id,)).fetchone()
        if anchor_row is None:
            raise LookupError(f"Anchor paper not found: {target_anchor_id}")
        anchor_paper = serialize_paper_row(anchor_row)

        question_id = new_id("qst")
        created_at = utc_now_iso()
        conn.execute(
            """
            INSERT INTO research_questions (
                id, topic_id, anchor_paper_id, text, quote_snippet, direction, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'open', ?)
            """,
            (
                question_id,
                topic_id,
                target_anchor_id,
                cleaned_text,
                cleaned_quote,
                direction,
                created_at,
            ),
        )
        q_row = conn.execute("SELECT * FROM research_questions WHERE id = ?", (question_id,)).fetchone()
        assert q_row is not None
        question = dict(q_row)

        ctx = _load_topic_context(conn, topic_id)
        local_cands, _ = _collect_local_candidates(
            conn,
            anchor_id=target_anchor_id,
            anchor_year=anchor_paper.get("year"),
            direction="question_branch",
            ctx=ctx,
            question=question,
        )
        q_en_query = translate_question_to_english_query_sync(
            cleaned_text,
            cleaned_quote,
            anchor_paper.get("title"),
        )
        q_tokens = extract_tokens(f"{cleaned_text} {cleaned_quote or ''}") | extract_tokens(q_en_query)
        matched_local = sum(
            1
            for p in local_cands.values()
            if _overlap_score(q_tokens, extract_tokens(p.get("title")), extract_tokens(p.get("abstract")))
            >= 0.25
        )

    intent_profile = await resolve_topic_intent(
        db=db,
        topic_id=topic_id,
        goal=ctx["topic"].get("goal"),
        anchor_paper=anchor_paper,
        llm_client=llm_client,
    )

    if academic_client is not None and matched_local < limit:
        await _enrich_question_candidates(
            db=db,
            academic_client=academic_client,
            venue_config=venue_config,
            anchor_paper=anchor_paper,
            question=question,
            limit=limit,
            warnings=warnings,
            llm_client=llm_client,
        )

    with db.connection() as conn:
        ctx = _load_topic_context(conn, topic_id)
        q_cands, q_rels = _collect_local_candidates(
            conn,
            anchor_id=target_anchor_id,
            anchor_year=anchor_paper.get("year"),
            direction="question_branch",
            ctx=ctx,
            question=question,
        )
        q_items = _rank_candidates(
            q_cands,
            q_rels,
            direction="question_branch",
            anchor_paper=anchor_paper,
            topic_goal=ctx["topic"].get("goal"),
            ctx=ctx,
            config=config,
            venue_config=venue_config,
            now=current_now,
            limit=limit,
            question=question,
            intent_profile=intent_profile,
        )
        if q_items:
            _write_shown_logs(
                conn,
                topic_id=topic_id,
                anchor_paper_id=target_anchor_id,
                items=q_items,
            )

    from app.services.tree_service import sync_question_branch_to_tree

    sync_question_branch_to_tree(
        db=db,
        topic_id=topic_id,
        anchor_paper_id=target_anchor_id,
        question_id=question_id,
        question_text=cleaned_text,
        recommendations=q_items,
    )

    return {
        "question": question,
        "recommendations": q_items,
        "warnings": warnings,
    }


def list_topic_questions(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
    anchor_paper_id: str | None = None,
    status: str | None = None,
    include_recommendations: bool = True,
    limit: int = 3,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    current_now = now or datetime.now(timezone.utc)
    config = config_store.get()
    venue_config = load_venue_config(settings.venue_config_path)

    with db.connection() as conn:
        ctx = _load_topic_context(conn, topic_id)
        sql = "SELECT * FROM research_questions WHERE topic_id = ?"
        params: list[Any] = [topic_id]
        if anchor_paper_id:
            sql += " AND anchor_paper_id = ?"
            params.append(anchor_paper_id)
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC"
        rows = conn.execute(sql, tuple(params)).fetchall()

        results: list[dict[str, Any]] = []
        for row in rows:
            question = dict(row)
            recs: list[dict[str, Any]] = []
            if include_recommendations and question.get("status") != "dismissed":
                anchor_row = conn.execute(
                    "SELECT * FROM papers WHERE id = ?",
                    (question["anchor_paper_id"],),
                ).fetchone()
                if anchor_row is not None:
                    q_anchor = serialize_paper_row(anchor_row)
                    q_cands, q_rels = _collect_local_candidates(
                        conn,
                        anchor_id=q_anchor["id"],
                        anchor_year=q_anchor.get("year"),
                        direction="question_branch",
                        ctx=ctx,
                        question=question,
                    )
                    recs = _rank_candidates(
                        q_cands,
                        q_rels,
                        direction="question_branch",
                        anchor_paper=q_anchor,
                        topic_goal=ctx["topic"].get("goal"),
                        ctx=ctx,
                        config=config,
                        venue_config=venue_config,
                        now=current_now,
                        limit=limit,
                        question=question,
                    )
            results.append({"question": question, "recommendations": recs, "warnings": []})
    return results


def update_question_branch(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
    question_id: str,
    text: str | None = None,
    quote_snippet: str | None = None,
    direction: str | None = None,
    status: str | None = None,
    limit: int = 3,
    now: datetime | None = None,
) -> dict[str, Any]:
    current_now = now or datetime.now(timezone.utc)
    config = config_store.get()
    venue_config = load_venue_config(settings.venue_config_path)

    with db.connection() as conn:
        existing = conn.execute(
            "SELECT * FROM research_questions WHERE id = ? AND topic_id = ?",
            (question_id, topic_id),
        ).fetchone()
        if existing is None:
            raise LookupError(f"Question not found: {question_id}")
        current = dict(existing)

        new_text = text.strip() if text is not None else current["text"]
        if not new_text:
            raise ValueError("Question text cannot be empty")
        new_quote = quote_snippet.strip() if quote_snippet is not None else current["quote_snippet"]
        if new_quote == "":
            new_quote = None
        new_direction = direction if direction is not None else current["direction"]
        new_status = status if status is not None else current["status"]

        conn.execute(
            """
            UPDATE research_questions
            SET text = ?, quote_snippet = ?, direction = ?, status = ?
            WHERE id = ? AND topic_id = ?
            """,
            (new_text, new_quote, new_direction, new_status, question_id, topic_id),
        )
        updated_row = conn.execute(
            "SELECT * FROM research_questions WHERE id = ?",
            (question_id,),
        ).fetchone()
        assert updated_row is not None
        question = dict(updated_row)

        recs: list[dict[str, Any]] = []
        if question["status"] == "open":
            ctx = _load_topic_context(conn, topic_id)
            anchor_row = conn.execute(
                "SELECT * FROM papers WHERE id = ?",
                (question["anchor_paper_id"],),
            ).fetchone()
            if anchor_row is not None:
                q_anchor = serialize_paper_row(anchor_row)
                q_cands, q_rels = _collect_local_candidates(
                    conn,
                    anchor_id=q_anchor["id"],
                    anchor_year=q_anchor.get("year"),
                    direction="question_branch",
                    ctx=ctx,
                    question=question,
                )
                recs = _rank_candidates(
                    q_cands,
                    q_rels,
                    direction="question_branch",
                    anchor_paper=q_anchor,
                    topic_goal=ctx["topic"].get("goal"),
                    ctx=ctx,
                    config=config,
                    venue_config=venue_config,
                    now=current_now,
                    limit=limit,
                    question=question,
                )

    return {"question": question, "recommendations": recs, "warnings": []}


async def switch_topic_anchor(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
    paper_id: str,
    academic_client: AcademicClient | None = None,
    llm_client: LLMClient | None = None,
    fetch_citations: bool = True,
    limit: int = 4,
    question_limit: int = 3,
    now: datetime | None = None,
) -> dict[str, Any]:
    warnings: list[str] = []
    venue_config = load_venue_config(settings.venue_config_path)

    with db.connection() as conn:
        topic_row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        if topic_row is None:
            raise LookupError(f"Topic not found: {topic_id}")
        paper_row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if paper_row is None:
            raise LookupError(f"Paper not found: {paper_id}")
        previous_anchor_id = topic_row["anchor_paper_id"]
        anchor_paper = serialize_paper_row(paper_row)

        conn.execute(
            "UPDATE topics SET anchor_paper_id = ? WHERE id = ?",
            (paper_id, topic_id),
        )
        now_iso = utc_now_iso()
        existing_st = conn.execute(
            "SELECT status FROM reading_states WHERE topic_id = ? AND paper_id = ?",
            (topic_id, paper_id),
        ).fetchone()
        if existing_st is None:
            conn.execute(
                """
                INSERT INTO reading_states (topic_id, paper_id, status, last_page, updated_at)
                VALUES (?, ?, 'reading', 1, ?)
                """,
                (topic_id, paper_id, now_iso),
            )
        elif existing_st["status"] == "to_read":
            conn.execute(
                "UPDATE reading_states SET status = 'reading', updated_at = ? WHERE topic_id = ? AND paper_id = ?",
                (now_iso, topic_id, paper_id),
            )

        cached_edges = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM citation_edges
            WHERE source_paper_id = ?
              AND relation_type IN ('backward_prereq', 'survey', 'forward_advance')
            """,
            (paper_id,),
        ).fetchone()["cnt"]

    fetched_citations = False
    if fetch_citations and cached_edges == 0 and academic_client is not None:
        ext_anchor: ExternalPaper | None = None
        try:
            if anchor_paper.get("openalex_id"):
                ext_anchor = await academic_client.fetch_openalex_by_id(anchor_paper["openalex_id"])
            if ext_anchor is None and (
                anchor_paper.get("arxiv_id") or anchor_paper.get("doi") or anchor_paper.get("title")
            ):
                ext_anchor = await academic_client.resolve_paper(
                    arxiv_id=anchor_paper.get("arxiv_id"),
                    doi=anchor_paper.get("doi"),
                    title=anchor_paper.get("title"),
                )
        except Exception as exc:
            warnings.append(f"换锚点时外部元数据补全失败，已安全降级使用本地图谱：{exc}")

        if ext_anchor and ext_anchor.openalex_id:
            edge_limit = settings.max_citations_per_side
            ref_limit = max(edge_limit, 50)
            backward_ext: list[ExternalPaper] = []
            forward_ext: list[ExternalPaper] = []
            if ext_anchor.referenced_works:
                try:
                    backward_ext = await academic_client.fetch_references(
                        ext_anchor.referenced_works,
                        limit=ref_limit,
                    )
                except Exception as exc:
                    warnings.append(f"新锚点参考文献补全失败：{exc}")
            try:
                forward_ext = await academic_client.fetch_citations(
                    ext_anchor.openalex_id,
                    limit=edge_limit,
                )
            except Exception as exc:
                warnings.append(f"新锚点被引文献补全失败：{exc}")

            if backward_ext or forward_ext or not anchor_paper.get("openalex_id"):
                anchor_tkeys, anchor_oas, anchor_dois, anchor_arxivs = _collect_identity_sets([anchor_paper])
                with db.connection() as conn:
                    if not anchor_paper.get("openalex_id") and ext_anchor.openalex_id:
                        try:
                            conn.execute(
                                "UPDATE papers SET openalex_id = ? WHERE id = ?",
                                (ext_anchor.openalex_id, paper_id),
                            )
                        except sqlite3.IntegrityError:
                            pass

                    for ref in backward_ext:
                        if _paper_matches_identity(
                            {
                                "title": ref.title,
                                "openalex_id": ref.openalex_id,
                                "doi": ref.doi,
                                "arxiv_id": ref.arxiv_id,
                            },
                            anchor_tkeys,
                            anchor_oas,
                            anchor_dois,
                            anchor_arxivs,
                        ):
                            continue
                        is_surv = bool(_SURVEY_RE.search(ref.title))
                        rel = "survey" if is_surv else "backward_prereq"
                        ref_row = upsert_paper(
                            conn,
                            _external_to_paper_record(
                                ref,
                                role_tag="survey" if is_surv else "prerequisite",
                                venue_config=venue_config,
                            ),
                        )
                        if ref_row["id"] == paper_id:
                            continue
                        upsert_citation_edge(
                            conn,
                            source_paper_id=paper_id,
                            target_paper_id=ref_row["id"],
                            relation_type=rel,
                            reason="锚点参考文献（综述）" if is_surv else "锚点参考文献",
                        )

                    for cit in forward_ext:
                        if _paper_matches_identity(
                            {
                                "title": cit.title,
                                "openalex_id": cit.openalex_id,
                                "doi": cit.doi,
                                "arxiv_id": cit.arxiv_id,
                            },
                            anchor_tkeys,
                            anchor_oas,
                            anchor_dois,
                            anchor_arxivs,
                        ):
                            continue
                        cit_row = upsert_paper(
                            conn,
                            _external_to_paper_record(
                                cit,
                                role_tag="followup",
                                venue_config=venue_config,
                            ),
                        )
                        if cit_row["id"] == paper_id:
                            continue
                        upsert_citation_edge(
                            conn,
                            source_paper_id=paper_id,
                            target_paper_id=cit_row["id"],
                            relation_type="forward_advance",
                            reason="引用当前锚点的后续工作",
                        )
                fetched_citations = bool(backward_ext or forward_ext)

    recommendations = await get_topic_recommendations(
        db=db,
        settings=settings,
        config_store=config_store,
        topic_id=topic_id,
        academic_client=academic_client,
        llm_client=llm_client,
        limit=limit,
        question_limit=question_limit,
        include_logs=True,
        write_logs=True,
        enrich_frontier=False,
        now=now,
    )

    from app.services.tree_service import sync_anchor_switch_to_tree

    sync_anchor_switch_to_tree(
        db=db,
        settings=settings,
        config_store=config_store,
        topic_id=topic_id,
        previous_anchor_id=previous_anchor_id,
        new_anchor_id=paper_id,
        backward_items=recommendations.get("backward"),
        forward_items=recommendations.get("forward"),
        now=now,
    )

    with db.connection() as conn:
        topic_row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        paper_row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        bwd_cnt = conn.execute(
            """
            SELECT COUNT(DISTINCT target_paper_id) AS cnt
            FROM citation_edges
            WHERE source_paper_id = ? AND relation_type IN ('backward_prereq', 'survey')
            """,
            (paper_id,),
        ).fetchone()["cnt"]
        fwd_cnt = conn.execute(
            """
            SELECT COUNT(DISTINCT target_paper_id) AS cnt
            FROM citation_edges
            WHERE source_paper_id = ? AND relation_type = 'forward_advance'
            """,
            (paper_id,),
        ).fetchone()["cnt"]

    assert topic_row is not None and paper_row is not None
    all_warnings = [*warnings, *recommendations.get("warnings", [])]
    return {
        "topic": dict(topic_row),
        "anchor_paper": _format_paper_out(serialize_paper_row(paper_row)),
        "fetched_citations": fetched_citations,
        "citation_stats": {
            "backward_count": bwd_cnt,
            "forward_count": fwd_cnt,
            "total_papers": 1 + bwd_cnt + fwd_cnt,
        },
        "recommendations": recommendations,
        "warnings": all_warnings,
    }


def get_topic_timeline(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
    limit: int = 5,
    question_limit: int = 3,
    now: datetime | None = None,
) -> dict[str, Any]:
    current_now = now or datetime.now(timezone.utc)
    config = config_store.get()
    venue_config = load_venue_config(settings.venue_config_path)

    with db.connection() as conn:
        ctx = _load_topic_context(conn, topic_id)
        topic = ctx["topic"]
        anchor_paper = ctx["anchor_paper"]
        reading_map = ctx["reading_map"]

        status_counts = {
            "to_read": 0,
            "reading": 0,
            "skimmed": 0,
            "mastered": 0,
            "deferred": 0,
            "total": len(reading_map),
        }
        for st in reading_map.values():
            key = st.get("status")
            if key in status_counts:
                status_counts[key] += 1

        if anchor_paper is None:
            return {
                "topic": topic,
                "anchor": None,
                "backward": [],
                "forward": [],
                "question_branches": [],
                "status_counts": status_counts,
                "citation_stats": {"backward_count": 0, "forward_count": 0, "total_papers": 0},
            }

        anchor_id = anchor_paper["id"]
        anchor_year = anchor_paper.get("year")
        topic_goal = topic.get("goal")

        bwd_cands, bwd_rels = _collect_local_candidates(
            conn,
            anchor_id=anchor_id,
            anchor_year=anchor_year,
            direction="backward",
            ctx=ctx,
        )
        bwd_channels = _collect_recall_channels(
            conn, anchor_id=anchor_id, candidate_ids=bwd_cands.keys()
        )
        bwd_items = _rank_candidates(
            bwd_cands,
            bwd_rels,
            direction="backward",
            anchor_paper=anchor_paper,
            topic_goal=topic_goal,
            ctx=ctx,
            config=config,
            venue_config=venue_config,
            now=current_now,
            limit=limit,
            recall_channels=bwd_channels,
        )
        bwd_ids = {item["paper"]["id"] for item in bwd_items}

        fwd_cands, fwd_rels = _collect_local_candidates(
            conn,
            anchor_id=anchor_id,
            anchor_year=anchor_year,
            direction="forward",
            ctx=ctx,
        )
        fwd_channels = _collect_recall_channels(
            conn, anchor_id=anchor_id, candidate_ids=fwd_cands.keys()
        )
        fwd_items = _rank_candidates(
            fwd_cands,
            fwd_rels,
            direction="forward",
            anchor_paper=anchor_paper,
            topic_goal=topic_goal,
            ctx=ctx,
            config=config,
            venue_config=venue_config,
            now=current_now,
            limit=limit,
            avoid_paper_ids=bwd_ids,
            recall_channels=fwd_channels,
        )

        def _resolve_timeline_relation(
            item: dict[str, Any],
            rels: set[str],
            rel_fallback: str,
        ) -> str:
            if rel_fallback == "backward":
                if is_survey_paper(item["paper"], rels):
                    return "survey"
                if item.get("co_citation_count", 0) >= 2 or "co_citation" in rels:
                    return "co_citation"
                return "backward_prereq"
            if rel_fallback == "forward":
                return "forward_advance"
            return rel_fallback

        def _to_timeline_node(
            item: dict[str, Any],
            rel_fallback: str,
            rels_map: dict[str, set[str]] | None = None,
        ) -> dict[str, Any]:
            pid = item["paper"]["id"]
            rels = (rels_map or {}).get(pid, set())
            return {
                "paper": item["paper"],
                "title_zh": item["paper"].get("title_zh"),
                "reading_state": reading_map.get(pid),
                "relation_type": _resolve_timeline_relation(item, rels, rel_fallback),
                "score": item["score"],
                "reason": item["reason"],
                "recommendation_tier": item.get("recommendation_tier") or "primary",
                "tier_reason": item.get("tier_reason"),
                "co_citation_count": item["co_citation_count"],
                "is_arxiv_frontier": item["is_arxiv_frontier"],
                "frontier_protected": item["frontier_protected"],
            }

        backward_nodes = [_to_timeline_node(it, "backward", bwd_rels) for it in bwd_items]
        forward_nodes = [_to_timeline_node(it, "forward", fwd_rels) for it in fwd_items]

        q_rows = conn.execute(
            """
            SELECT * FROM research_questions
            WHERE topic_id = ? AND anchor_paper_id = ? AND status != 'dismissed'
            ORDER BY created_at DESC
            """,
            (topic_id, anchor_id),
        ).fetchall()

        question_branches: list[dict[str, Any]] = []
        for q_row in q_rows:
            question = dict(q_row)
            q_cands, q_rels = _collect_local_candidates(
                conn,
                anchor_id=anchor_id,
                anchor_year=anchor_year,
                direction="question_branch",
                ctx=ctx,
                question=question,
            )
            q_items = _rank_candidates(
                q_cands,
                q_rels,
                direction="question_branch",
                anchor_paper=anchor_paper,
                topic_goal=topic_goal,
                ctx=ctx,
                config=config,
                venue_config=venue_config,
                now=current_now,
                limit=question_limit,
                question=question,
            )
            question_branches.append(
                {
                    "question": question,
                    "nodes": [_to_timeline_node(it, "question_branch") for it in q_items],
                }
            )

        bwd_edge_count = len(bwd_cands)
        fwd_edge_count = len(fwd_cands)
        unique_total = len({anchor_id, *bwd_cands.keys(), *fwd_cands.keys()})

    return {
        "topic": topic,
        "anchor": {
            "paper": _format_paper_out(anchor_paper),
            "title_zh": anchor_paper.get("title_zh"),
            "reading_state": reading_map.get(anchor_id),
            "relation_type": "anchor",
            "score": None,
            "reason": "当前阅读锚点，脉络以此篇为中心向前后展开。",
            "recommendation_tier": "primary",
            "tier_reason": None,
            "co_citation_count": 0,
            "is_arxiv_frontier": False,
            "frontier_protected": False,
        },
        "backward": backward_nodes,
        "forward": forward_nodes,
        "question_branches": question_branches,
        "status_counts": status_counts,
        "citation_stats": {
            "backward_count": bwd_edge_count,
            "forward_count": fwd_edge_count,
            "total_papers": unique_total,
        },
    }
