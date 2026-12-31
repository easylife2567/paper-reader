from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from typing import Any

from app.db import Database, utc_now_iso
from app.llm import LLMClient, LLMNotConfiguredError, LLMServiceError

logger = logging.getLogger(__name__)

_EN_WORD_RE = re.compile(r"[a-z0-9][a-z0-9\-_]+")
_ZH_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")

_INTENT_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "into",
        "over",
        "under",
        "using",
        "used",
        "use",
        "based",
        "via",
        "towards",
        "toward",
        "paper",
        "papers",
        "study",
        "work",
        "method",
        "methods",
        "approach",
        "model",
        "models",
        "framework",
        "system",
        "systems",
        "hybrid",
        "accelerated",
        "efficient",
        "fast",
        "large",
        "scale",
        "large-scale",
        "deep",
        "neural",
        "learning",
        "network",
        "networks",
        "novel",
        "new",
        "problem",
        "problems",
        "issue",
        "issues",
        "analysis",
    }
)

# Built-in lightweight bilingual academic dictionary for zero-LLM / offline fallback.
# Ordered with longer, more specific phrases prioritized during matching.
_ZH_EN_PHRASE_DICT: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("个体异质性", ("individual heterogeneity", "heterogeneous agents", "persona heterogeneity", "behavioral diversity")),
    ("群体异质性", ("group heterogeneity", "population heterogeneity", "heterogeneous agents")),
    ("异质性", ("heterogeneity", "heterogeneous", "individual differences", "behavioral diversity")),
    ("异质", ("heterogeneous", "heterogeneity")),
    ("社会模拟", ("social simulation", "agent-based social simulation", "opinion dynamics", "social interaction")),
    ("社会仿真", ("social simulation", "agent-based social simulation", "social dynamics")),
    ("计算社会科学", ("computational social science", "social simulation")),
    ("观点动力学", ("opinion dynamics", "attitude change", "social influence")),
    ("态度演化", ("attitude change", "opinion dynamics", "societal dynamics")),
    ("舆情", ("public opinion", "opinion dynamics", "social media simulation")),
    ("舆论", ("public opinion", "opinion dynamics", "social influence")),
    ("社会网络", ("social network", "social interaction", "opinion dynamics")),
    ("社交网络", ("social network", "social media", "social interaction")),
    ("群体行为", ("collective behavior", "emergent behavior", "social dynamics")),
    ("社会动力学", ("societal dynamics", "social dynamics", "opinion dynamics")),
    ("多智能体", ("multi-agent", "multi-agent simulation", "llm agents")),
    ("智能体", ("llm agents", "agent-based", "autonomous agents")),
    ("主体建模", ("agent-based modeling", "agent-based simulation")),
    ("人格", ("persona", "personality", "role-playing")),
    ("角色扮演", ("role-playing", "persona", "human behavior")),
    ("人类行为", ("human behavior", "behavioral simulation")),
    ("推理资源优化", ("inference efficiency", "token reduction", "computational efficiency", "low-latency serving")),
    ("推理加速", ("inference acceleration", "inference efficiency", "speedup")),
    ("推理优化", ("inference efficiency", "inference optimization", "token reduction")),
    ("资源优化", ("resource efficiency", "computational efficiency", "cost reduction")),
    ("计算开销", ("computational cost", "computational efficiency", "latency reduction")),
    ("图注意力网络", ("graph attention network", "graph attention", "gat")),
    ("图注意力", ("graph attention", "graph attention network")),
    ("图神经网络", ("graph neural network", "message passing", "gnn")),
    ("消息传递", ("message passing", "graph neural network")),
    ("多头注意力", ("multi-head attention", "self-attention")),
    ("注意力机制", ("attention mechanism", "self-attention")),
    ("稀疏注意力", ("sparse attention", "efficient attention")),
    ("长上下文", ("long context", "long-context", "context window")),
    ("记忆机制", ("agent memory", "long-term memory", "memory retrieval")),
    ("检索增强", ("retrieval-augmented generation", "rag", "dense retrieval")),
    ("大语言模型", ("large language model", "llm")),
    ("强化学习", ("reinforcement learning", "policy optimization")),
    ("人类反馈", ("rlhf", "human feedback", "preference alignment")),
    ("偏好对齐", ("preference alignment", "dpo", "alignment")),
    ("思维链", ("chain-of-thought", "reasoning")),
    ("慢思考", ("test-time scaling", "deliberate reasoning")),
    ("知识图谱", ("knowledge graph", "temporal knowledge graph")),
    ("推荐系统", ("recommender system", "collaborative filtering")),
    ("机器翻译", ("machine translation", "multilingual translation")),
    ("幻觉", ("hallucination", "factuality", "truthfulness")),
    ("微调", ("fine-tuning", "parameter-efficient fine-tuning")),
    ("量化", ("quantization", "low-bit quantization")),
    ("剪枝", ("pruning", "model compression")),
    ("蒸馏", ("knowledge distillation", "model distillation")),
    ("多模态", ("multimodal", "vision-language")),
    ("扩散模型", ("diffusion model", "generative modeling")),
    ("因果推断", ("causal inference", "causal discovery")),
    ("联邦学习", ("federated learning", "distributed learning")),
    ("对比学习", ("contrastive learning", "representation learning")),
    ("自监督", ("self-supervised learning", "pre-training")),
)

# Common infrastructure / generic algorithm building blocks that frequently appear in
# reference lists with very high citation counts, even when they are NOT the user's research focus.
DEFAULT_GENERIC_COMPONENTS: tuple[str, ...] = (
    "graph attention network",
    "graph attention networks",
    "graph neural network",
    "graph neural networks",
    "faiss",
    "attention is all you need",
    "adam: a method for stochastic optimization",
    "batch normalization",
    "deep residual learning",
    "dropout: a simple way",
    "bert: pre-training",
    "bart: denoising sequence-to-sequence",
    "lora: low-rank adaptation",
    "conversational memory",
    "agentic memory",
    "long-term memory",
    "video grounding",
    "human-object interaction",
    "slow thinking",
    "machine translation",
)

# Well-known abbreviation expansions to avoid bare acronym noise in OpenAlex queries.
_ACRONYM_EXPANSIONS: dict[str, str] = {
    "gat": "graph attention network",
    "gnn": "graph neural network",
    "gcn": "graph convolutional network",
    "abm": "agent-based modeling",
    "rag": "retrieval augmented generation",
    "llm": "large language model",
    "rlhf": "reinforcement learning human feedback",
    "dpo": "direct preference optimization",
    "cot": "chain of thought",
    "moe": "mixture of experts",
    "kv": "key value cache",
}


def _normalize_token(token: str) -> str:
    tok = token.lower().strip("-_")
    if len(tok) >= 5 and tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        tok = tok[:-1]
    return tok


def _extract_en_tokens(text: str | None) -> list[str]:
    if not text:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in _EN_WORD_RE.findall(text.lower()):
        norm = _normalize_token(raw)
        if len(norm) >= 2 and norm not in _INTENT_STOPWORDS and not norm.isdigit():
            if norm not in seen:
                seen.add(norm)
                out.append(norm)
            if "-" in norm:
                for part in norm.split("-"):
                    pnorm = _normalize_token(part)
                    if len(pnorm) >= 2 and pnorm not in _INTENT_STOPWORDS and not pnorm.isdigit() and pnorm not in seen:
                        seen.add(pnorm)
                        out.append(pnorm)
    return out


def compute_goal_hash(goal: str | None, seed_title: str | None = None) -> str:
    norm_goal = " ".join((goal or "").strip().lower().split())
    norm_title = " ".join((seed_title or "").strip().lower().split())
    digest = hashlib.sha256(f"{norm_goal}||{norm_title}".encode("utf-8")).hexdigest()
    return digest[:16]


def _clean_str_list(raw: Any, *, max_items: int = 20) -> list[str]:
    if not isinstance(raw, list):
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        val = " ".join(item.strip().lower().split())
        if len(val) < 2 or val in seen:
            continue
        seen.add(val)
        cleaned.append(val)
        if len(cleaned) >= max_items:
            break
    return cleaned


def _sanitize_exclude_components(
    exclude_components: list[str],
    *,
    core_phrases: list[str],
    core_tokens: list[str],
) -> list[str]:
    """Never exclude a component term if the user's own goal explicitly targets it."""
    core_phrase_set = {p.lower() for p in core_phrases}
    core_token_set = {_normalize_token(t) for t in core_tokens}
    safe: list[str] = []
    seen: set[str] = set()
    for comp in exclude_components:
        comp_l = " ".join(comp.strip().lower().split())
        if len(comp_l) < 2 or comp_l in seen:
            continue
        if comp_l in core_phrase_set:
            continue
        if any(comp_l in cp or cp in comp_l for cp in core_phrase_set if len(cp) >= 4):
            continue
        comp_toks = _extract_en_tokens(comp_l)
        if comp_toks and all(t in core_token_set for t in comp_toks):
            continue
        seen.add(comp_l)
        safe.append(comp_l)
    return safe


def _derive_tokens_from_phrases(phrases: list[str], extra_tokens: list[str] | None = None) -> list[str]:
    tokens: list[str] = []
    seen: set[str] = set()
    for ph in phrases:
        for tok in _extract_en_tokens(ph):
            if tok not in seen:
                seen.add(tok)
                tokens.append(tok)
    for tok in extra_tokens or []:
        norm = _normalize_token(tok)
        if len(norm) >= 2 and norm not in _INTENT_STOPWORDS and not norm.isdigit() and norm not in seen:
            seen.add(norm)
            tokens.append(norm)
    return tokens


def _infer_anchor_exclude_components(
    anchor_paper: dict[str, Any] | None,
    *,
    core_phrases: list[str],
    core_tokens: list[str],
) -> list[str]:
    """Identify generic component modules mentioned in anchor paper that are outside user's goal."""
    candidates: list[str] = list(DEFAULT_GENERIC_COMPONENTS)
    if anchor_paper:
        title_l = (anchor_paper.get("title") or "").lower()
        abs_l = (anchor_paper.get("abstract") or "").lower()
        for comp in ("graph message passing", "memory retrieval", "kv cache", "vector search"):
            # Only treat as auxiliary component when mentioned in abstract and NOT the anchor's title focus
            if comp in abs_l and comp not in title_l:
                candidates.append(comp)
    return _sanitize_exclude_components(
        candidates,
        core_phrases=core_phrases,
        core_tokens=core_tokens,
    )


def build_fallback_intent_profile(
    goal: str | None,
    anchor_paper: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Zero-LLM deterministic fallback that maps Chinese/English topic.goal into an IntentProfile."""
    cleaned_goal = " ".join((goal or "").strip().split())
    if not cleaned_goal:
        return None

    seed_title = (anchor_paper or {}).get("title") or ""
    goal_hash = compute_goal_hash(cleaned_goal, seed_title)

    matched_phrases: list[str] = []
    seen_phrases: set[str] = set()

    # 1. Bilingual dictionary matching for Chinese goal text
    for zh_term, en_equivalents in _ZH_EN_PHRASE_DICT:
        if zh_term in cleaned_goal:
            for en_ph in en_equivalents:
                en_l = en_ph.lower().strip()
                if en_l not in seen_phrases:
                    seen_phrases.add(en_l)
                    matched_phrases.append(en_l)

    # 2. Direct English tokens & bigrams from goal itself
    goal_en_tokens = _extract_en_tokens(cleaned_goal)
    if len(goal_en_tokens) >= 2:
        for idx in range(len(goal_en_tokens) - 1):
            bg = f"{goal_en_tokens[idx]} {goal_en_tokens[idx + 1]}"
            if bg not in seen_phrases:
                seen_phrases.add(bg)
                matched_phrases.append(bg)

    # 3. Expand standalone acronyms present in goal (e.g. "GAT", "ABM")
    for raw_tok in _EN_WORD_RE.findall(cleaned_goal.lower()):
        exp = _ACRONYM_EXPANSIONS.get(raw_tok)
        if exp and exp not in seen_phrases:
            seen_phrases.add(exp)
            matched_phrases.append(exp)

    # 4. If pure Chinese goal matched nothing in dictionary, salvage domain terms from anchor title
    anchor_title_tokens = _extract_en_tokens(seed_title)
    if not matched_phrases and not goal_en_tokens and anchor_title_tokens:
        # Keep non-component domain tokens from anchor title
        filtered = [t for t in anchor_title_tokens if t not in {"graph", "attention", "gnn", "gat", "memory"}]
        use_toks = filtered or anchor_title_tokens
        if len(use_toks) >= 2:
            matched_phrases.append(" ".join(use_toks[:2]))
        goal_en_tokens = use_toks[:6]

    core_phrases = matched_phrases[:14]
    core_tokens = _derive_tokens_from_phrases(core_phrases, goal_en_tokens)[:24]

    # Build 2-3 clean English queries for OpenAlex / arXiv
    queries: list[str] = []
    if core_phrases:
        # Primary query combines top distinct phrases
        q1_parts: list[str] = []
        q1_seen: set[str] = set()
        for ph in core_phrases[:4]:
            for w in ph.split():
                if w not in q1_seen:
                    q1_seen.add(w)
                    q1_parts.append(w)
            if len(q1_parts) >= 6:
                break
        if q1_parts:
            queries.append(" ".join(q1_parts[:6]))

        # Secondary query mixes later phrases with primary domain phrase for breadth
        if len(core_phrases) >= 3:
            q2_parts: list[str] = []
            q2_seen: set[str] = set()
            for ph in [core_phrases[0], *core_phrases[2:5]]:
                for w in ph.split():
                    if w not in q2_seen:
                        q2_seen.add(w)
                        q2_parts.append(w)
                if len(q2_parts) >= 6:
                    break
            q2 = " ".join(q2_parts[:6])
            if q2 and q2 not in queries:
                queries.append(q2)

    if not queries and core_tokens:
        queries.append(" ".join(core_tokens[:6]))

    exclude_components = _infer_anchor_exclude_components(
        anchor_paper,
        core_phrases=core_phrases,
        core_tokens=core_tokens,
    )

    return {
        "goal_hash": goal_hash,
        "raw_goal": cleaned_goal,
        "queries": queries[:3],
        "core_phrases": core_phrases,
        "core_tokens": core_tokens,
        "exclude_components": exclude_components,
        "source": "fallback",
        "updated_at": utc_now_iso(),
    }


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = raw_text.strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def parse_cached_intent_profile(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        data = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return None
    else:
        return None
    if not isinstance(data, dict):
        return None
    if not data.get("goal_hash"):
        return None
    return data


def load_cached_or_fallback_intent(
    topic: dict[str, Any] | None,
    anchor_paper: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Synchronous helper: read matching cached IntentProfile from topic row, else compute fallback."""
    if not topic:
        return None
    goal = (topic.get("goal") or "").strip()
    if not goal:
        return None

    seed_title = (anchor_paper or {}).get("title") or ""
    expected_hash = compute_goal_hash(goal, seed_title)
    cached = parse_cached_intent_profile(topic.get("intent_profile"))
    if cached and cached.get("goal_hash") == expected_hash:
        return cached
    return build_fallback_intent_profile(goal, anchor_paper)


def _persist_intent_profile(
    conn: sqlite3.Connection,
    topic_id: str,
    profile: dict[str, Any],
) -> None:
    conn.execute(
        "UPDATE topics SET intent_profile = ? WHERE id = ?",
        (json.dumps(profile, ensure_ascii=False), topic_id),
    )


def _llm_has_key(llm_client: LLMClient | None) -> bool:
    if llm_client is None:
        return False
    try:
        return bool(llm_client.settings_store.get().api_key.strip())
    except Exception:
        return False


async def resolve_topic_intent(
    *,
    db: Database,
    topic_id: str,
    goal: str | None,
    anchor_paper: dict[str, Any] | None = None,
    llm_client: LLMClient | None = None,
) -> dict[str, Any] | None:
    """Resolve and persist a topic's structured IntentProfile with hash-based caching.

    - Calls LLM at most once per (goal, seed_title) when API key is configured.
    - Falls back deterministically to the bilingual dictionary when offline/unconfigured.
    - Automatically upgrades a cached fallback profile to LLM once an API key becomes available.
    """
    cleaned_goal = " ".join((goal or "").strip().split())
    if not cleaned_goal:
        return None

    seed_title = (anchor_paper or {}).get("title") or ""
    expected_hash = compute_goal_hash(cleaned_goal, seed_title)

    cached: dict[str, Any] | None = None
    with db.connection() as conn:
        row = conn.execute(
            "SELECT intent_profile FROM topics WHERE id = ?",
            (topic_id,),
        ).fetchone()
        if row is not None:
            cached = parse_cached_intent_profile(row["intent_profile"])

    has_llm = _llm_has_key(llm_client)
    if cached and cached.get("goal_hash") == expected_hash:
        if cached.get("source") == "llm" or not has_llm:
            return cached

    fallback = build_fallback_intent_profile(cleaned_goal, anchor_paper)
    assert fallback is not None

    if has_llm and llm_client is not None:
        abstract_snippet = " ".join(((anchor_paper or {}).get("abstract") or "").split())[:600]
        system_prompt = (
            "You are an academic literature search assistant. Convert the user's research goal "
            "(often in Chinese) and seed paper context into clean English academic retrieval signals. "
            "Output STRICT JSON only with keys: "
            "queries (2-3 concise English academic search queries, 4-8 words each), "
            "core_phrases (6-12 lowercase English domain/problem phrases directly matching the user's goal), "
            "core_tokens (8-18 single lowercase English keywords central to the goal), "
            "exclude_components (generic algorithm/tool modules mentioned in the seed paper that are NOT the user's goal, "
            "e.g. 'graph attention', 'faiss', 'agentic memory'; NEVER exclude anything explicitly requested by the user's goal)."
        )
        user_prompt = (
            f"User research goal: {cleaned_goal}\n"
            f"Seed paper title: {seed_title or 'N/A'}\n"
            f"Seed paper abstract snippet: {abstract_snippet or 'N/A'}\n"
            "Return JSON only."
        )
        try:
            raw_reply = await llm_client.chat_completion(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.1,
                max_tokens=512,
                disable_thinking=True,
            )
            parsed = _extract_json_object(raw_reply)
            if parsed:
                queries = _clean_str_list(parsed.get("queries"), max_items=4)
                core_phrases = _clean_str_list(parsed.get("core_phrases"), max_items=16)
                raw_tokens = _clean_str_list(parsed.get("core_tokens"), max_items=24)
                core_tokens = _derive_tokens_from_phrases(
                    core_phrases,
                    [*raw_tokens, *fallback["core_tokens"]],
                )[:28]

                # Merge fallback phrases so domain recall never degrades below dictionary baseline
                merged_phrases = list(core_phrases)
                for ph in fallback["core_phrases"]:
                    if ph not in merged_phrases:
                        merged_phrases.append(ph)

                llm_excludes = _clean_str_list(parsed.get("exclude_components"), max_items=20)
                merged_excludes = _sanitize_exclude_components(
                    [*llm_excludes, *DEFAULT_GENERIC_COMPONENTS],
                    core_phrases=merged_phrases,
                    core_tokens=core_tokens,
                )

                if queries or merged_phrases:
                    llm_profile = {
                        "goal_hash": expected_hash,
                        "raw_goal": cleaned_goal,
                        "queries": (queries or fallback["queries"])[:3],
                        "core_phrases": merged_phrases[:16],
                        "core_tokens": core_tokens,
                        "exclude_components": merged_excludes,
                        "source": "llm",
                        "updated_at": utc_now_iso(),
                    }
                    with db.connection() as conn:
                        _persist_intent_profile(conn, topic_id, llm_profile)
                    return llm_profile
        except (LLMNotConfiguredError, LLMServiceError, Exception) as exc:
            logger.info("Intent LLM expansion unavailable, using deterministic fallback: %s", exc)

    with db.connection() as conn:
        _persist_intent_profile(conn, topic_id, fallback)
    return fallback


def translate_question_to_english_query_sync(
    question_text: str | None,
    quote_snippet: str | None = None,
    anchor_title: str | None = None,
    *,
    max_terms: int = 6,
) -> str:
    """Deterministic Chinese/English question -> clean English academic search query.

    Fixes the v1 bug where Chinese text was stripped and bare acronyms ('gat gmp') were
    concatenated with unrelated anchor title words to produce nonsense OpenAlex queries.
    """
    q_text = " ".join((question_text or "").strip().split())
    q_quote = " ".join((quote_snippet or "").strip().split())
    combined = f"{q_quote} {q_text}".strip()

    terms: list[str] = []
    seen: set[str] = set()

    def _add_words(phrase: str) -> None:
        for w in phrase.lower().split():
            cleaned = w.strip(".,:;()[]\"'").strip()
            if len(cleaned) >= 2 and cleaned not in _INTENT_STOPWORDS and cleaned not in seen:
                seen.add(cleaned)
                terms.append(cleaned)

    # 1. Prioritize Chinese academic phrases in quote_snippet first, then question_text
    for segment in (q_quote, q_text):
        if not segment:
            continue
        for zh_term, en_equivalents in _ZH_EN_PHRASE_DICT:
            if zh_term in segment:
                _add_words(en_equivalents[0])
                if len(terms) >= max_terms:
                    return " ".join(terms[:max_terms])

    # 2. Expand known acronyms in quote/question (e.g. GAT -> graph attention network)
    for segment in (q_quote, q_text):
        if not segment:
            continue
        for raw_tok in _EN_WORD_RE.findall(segment.lower()):
            if raw_tok in _ACRONYM_EXPANSIONS:
                _add_words(_ACRONYM_EXPANSIONS[raw_tok])
                if raw_tok not in seen and len(terms) < max_terms:
                    seen.add(raw_tok)
                    terms.append(raw_tok)
            elif len(raw_tok) >= 3 and raw_tok not in _INTENT_STOPWORDS and not raw_tok.isdigit():
                # Skip short mysterious internal abbreviations like 'gmp' when we already have clear terms
                if len(raw_tok) <= 3 and terms:
                    continue
                if raw_tok not in seen:
                    seen.add(raw_tok)
                    terms.append(raw_tok)
            if len(terms) >= max_terms:
                return " ".join(terms[:max_terms])

    # 3. Only borrow anchor title terms if question itself yielded fewer than 2 clean English terms
    if len(terms) < 2 and anchor_title:
        for tok in _extract_en_tokens(anchor_title):
            if tok not in seen:
                seen.add(tok)
                terms.append(tok)
            if len(terms) >= max_terms:
                break

    if terms:
        return " ".join(terms[:max_terms])
    return combined[:80]


async def translate_question_to_english_query(
    question_text: str | None,
    quote_snippet: str | None = None,
    anchor_title: str | None = None,
    *,
    llm_client: LLMClient | None = None,
    max_terms: int = 6,
) -> str:
    """Translate a (possibly Chinese) research question into a clean English academic query."""
    fallback_query = translate_question_to_english_query_sync(
        question_text,
        quote_snippet,
        anchor_title,
        max_terms=max_terms,
    )
    combined = f"{quote_snippet or ''} {question_text or ''}".strip()
    has_chinese = bool(_ZH_CHAR_RE.search(combined))

    if not has_chinese or not _llm_has_key(llm_client) or llm_client is None:
        return fallback_query

    system_prompt = (
        "Convert the user's Chinese academic reading question into ONE concise English "
        "academic search query (3 to 7 English words, no quotes, no punctuation, no explanation). "
        "Focus on the exact concept or problem asked; do NOT copy unrelated paper acronyms."
    )
    user_prompt = (
        f"Question: {question_text or ''}\n"
        f"Quoted concept: {quote_snippet or ''}\n"
        f"Context paper title: {anchor_title or ''}\n"
        "Output only the English search query."
    )
    try:
        reply = await llm_client.chat_completion(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            max_tokens=96,
            disable_thinking=True,
        )
        cleaned = re.sub(r"[^a-zA-Z0-9\-\s]+", " ", reply)
        words = [w for w in cleaned.split() if len(w) >= 2]
        if 2 <= len(words) <= 10:
            return " ".join(words[: max_terms + 1])
    except (LLMNotConfiguredError, LLMServiceError, Exception) as exc:
        logger.info("Question query LLM translation failed, using fallback: %s", exc)

    return fallback_query
