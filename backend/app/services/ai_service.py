from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db import Database, serialize_paper_row, utc_now_iso
from app.llm import LLMClient
from app.services.pdf_service import (
    extract_and_cache_pages,
    get_paper_page_text,
    summary_cache_path,
)

_EN_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9\-_]+")
_ZH_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_PAGE_REF_RE = re.compile(r"(?:\[\s*p\.?\s*(\d+)\s*\]|\bp\.?\s*(\d+)\b|第\s*(\d+)\s*页)", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)

_STOPWORDS = frozenset(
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
        "over",
        "under",
        "between",
        "about",
        "using",
        "used",
        "based",
        "are",
        "was",
        "were",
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
        "what",
        "which",
        "how",
        "why",
        "when",
        "where",
        "does",
        "did",
        "paper",
        "section",
        "figure",
        "table",
        "什么",
        "怎么",
        "为什么",
        "如何",
        "这篇",
        "论文",
        "意思",
        "一下",
        "请问",
    }
)


def _tokenize(text: str) -> set[str]:
    if not text:
        return set()
    lowered = text.lower()
    tokens: set[str] = set()
    for match in _EN_TOKEN_RE.findall(lowered):
        if len(match) >= 2 and match not in _STOPWORDS:
            tokens.add(match)
    for run in _ZH_RUN_RE.findall(text):
        if run not in _STOPWORDS:
            tokens.add(run)
        for i in range(len(run) - 1):
            bg = run[i : i + 2]
            if bg not in _STOPWORDS:
                tokens.add(bg)
    return tokens


def _load_paper(db: Database, paper_id: str) -> dict[str, Any]:
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None:
        raise LookupError("Paper not found")
    return serialize_paper_row(row)


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    cleaned = raw_text.strip()
    fence = _CODE_FENCE_RE.search(cleaned)
    if fence:
        cleaned = fence.group(1).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return None


def _coerce_str_list(value: Any) -> list[str]:
    if isinstance(value, list):
        items = [str(item).strip() for item in value if str(item).strip()]
        return items
    if isinstance(value, str) and value.strip():
        lines = [
            re.sub(r"^\s*(?:[-*•]|\d+[.)、])\s*", "", line).strip()
            for line in value.splitlines()
            if line.strip()
        ]
        return [line for line in lines if line]
    return []


def _normalize_summary_payload(
    paper_id: str,
    parsed: dict[str, Any] | None,
    raw_fallback: str,
) -> dict[str, Any]:
    if parsed is None:
        return {
            "paper_id": paper_id,
            "problem": "已生成阅读摘要（模型未按 JSON 格式返回，已保留原始内容）。",
            "method": raw_fallback.strip(),
            "contributions": [],
            "limitations": [],
            "prerequisites": [],
            "updated_at": utc_now_iso(),
        }

    return {
        "paper_id": paper_id,
        "problem": str(parsed.get("problem") or "").strip(),
        "method": str(parsed.get("method") or "").strip(),
        "contributions": _coerce_str_list(parsed.get("contributions")),
        "limitations": _coerce_str_list(parsed.get("limitations")),
        "prerequisites": _coerce_str_list(parsed.get("prerequisites")),
        "updated_at": utc_now_iso(),
    }


def get_cached_paper_summary(
    *,
    db: Database,
    settings: Settings,
    paper_id: str,
) -> dict[str, Any]:
    """Read-only lookup for a locally cached paper summary; never invokes the LLM."""
    _load_paper(db, paper_id)
    cache_file = summary_cache_path(settings.resolved_cache_dir, paper_id)
    if cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and cached.get("paper_id") == paper_id:
                return {
                    "cached": True,
                    "summary": {**cached, "cached": True},
                }
        except (OSError, json.JSONDecodeError):
            pass
    return {"cached": False, "summary": None}


async def generate_paper_summary(
    *,
    db: Database,
    settings: Settings,
    llm_client: LLMClient,
    paper_id: str,
    refresh: bool = False,
) -> dict[str, Any]:
    paper = _load_paper(db, paper_id)
    cache_dir = settings.resolved_cache_dir
    cache_file = summary_cache_path(cache_dir, paper_id)

    if not refresh and cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and cached.get("paper_id") == paper_id:
                return {**cached, "cached": True}
        except (OSError, json.JSONDecodeError):
            pass

    excerpt_parts: list[str] = []
    meta_lines = [f"Title: {paper['title']}"]
    if paper.get("authors"):
        meta_lines.append("Authors: " + ", ".join(paper["authors"][:8]))
    if paper.get("year") or paper.get("venue"):
        meta_lines.append(
            f"Publication: {paper.get('year') or ''} {paper.get('venue') or ''}".strip()
        )
    excerpt_parts.append("\n".join(meta_lines))

    if paper.get("abstract"):
        excerpt_parts.append(f"Abstract:\n{paper['abstract']}")

    pdf_path_str = paper.get("pdf_path")
    if pdf_path_str and Path(pdf_path_str).is_file():
        extracted = extract_and_cache_pages(
            paper_id=paper_id,
            pdf_path=Path(pdf_path_str),
            cache_dir=cache_dir,
        )
        budget = 9000
        collected: list[str] = []
        for page_entry in extracted["pages"][:4]:
            page_text = (page_entry.get("text") or "").strip()
            if not page_text:
                continue
            chunk = f"[p.{page_entry['page']}]\n{page_text[:3000]}"
            if sum(len(x) for x in collected) + len(chunk) > budget:
                remaining = budget - sum(len(x) for x in collected)
                if remaining > 300:
                    collected.append(chunk[:remaining])
                break
            collected.append(chunk)
        if collected:
            excerpt_parts.append("Full-text Excerpt:\n" + "\n\n".join(collected))

    context_text = "\n\n".join(excerpt_parts)
    messages = [
        {
            "role": "system",
            "content": (
                "你是严谨的学术论文精读助手。请根据提供的论文内容生成简洁、准确的简体中文结构化阅读卡。"
                "必须只输出合法 JSON 对象，不要包含额外解释，键名严格为："
                '{"problem": "字符串", "method": "字符串", "contributions": ["字符串"], '
                '"limitations": ["字符串"], "prerequisites": ["字符串"]}。'
                "其中 contributions、limitations、prerequisites 各列 2 到 4 条精炼要点；"
                "若材料未明确提及局限性，可结合文章内容如实说明未充分披露之处。"
            ),
        },
        {
            "role": "user",
            "content": f"请为以下论文生成结构化阅读卡：\n\n{context_text}",
        },
    ]

    raw_response = await llm_client.chat_completion(
        messages=messages,
        temperature=0.2,
        max_tokens=2048,
        disable_thinking=True,
    )
    parsed = _extract_json_object(raw_response)
    summary_data = _normalize_summary_payload(paper_id, parsed, raw_response)

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(
        json.dumps(summary_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {**summary_data, "cached": False}


async def translate_paper_content(
    *,
    db: Database,
    settings: Settings,
    llm_client: LLMClient,
    paper_id: str,
    text: str | None = None,
    page: int | None = None,
) -> dict[str, Any]:
    paper = _load_paper(db, paper_id)

    source_text = (text or "").strip()
    resolved_page: int | None = page

    if not source_text:
        if page is None:
            raise ValueError("请提供需要翻译的选中文本或页码")
        page_data = get_paper_page_text(
            db=db,
            settings=settings,
            paper_id=paper_id,
            page=page,
        )
        source_text = page_data["text"].strip()
        if not source_text:
            raise ValueError(f"第 {page} 页暂无可提取文本")
        source_text = source_text[:6000]

    messages = [
        {
            "role": "system",
            "content": (
                "你是学术论文翻译专家。请将给定学术片段翻译为自然、克制、准确的简体中文。"
                "保留关键专业术语的英文原文（可用括号附注），保留段落结构与公式符号，不要添加多余寒暄。"
            ),
        },
        {
            "role": "user",
            "content": f"论文标题：{paper['title']}\n\n请翻译以下内容：\n{source_text}",
        },
    ]

    translation = await llm_client.chat_completion(
        messages=messages,
        temperature=0.1,
        max_tokens=4096,
        disable_thinking=True,
    )
    return {
        "paper_id": paper_id,
        "source_text": source_text,
        "translation": translation,
        "page": resolved_page,
    }


def retrieve_relevant_chunks(
    *,
    chunks: list[dict[str, Any]],
    question: str,
    quote_snippet: str | None = None,
    top_k: int = 4,
) -> list[dict[str, Any]]:
    if not chunks:
        return []

    q_tokens = _tokenize(question)
    quote_tokens = _tokenize(quote_snippet or "")
    normalized_quote = " ".join((quote_snippet or "").lower().split())
    quote_probe = normalized_quote[:64].strip() if len(normalized_quote) >= 12 else ""

    scored: list[tuple[float, int, dict[str, Any]]] = []
    for idx, chunk in enumerate(chunks):
        chunk_text = str(chunk.get("text") or "")
        if not chunk_text.strip():
            continue
        c_tokens = _tokenize(chunk_text)
        score = 0.0
        if q_tokens and c_tokens:
            overlap = len(q_tokens & c_tokens)
            score += (overlap / len(q_tokens)) * 2.0 + overlap * 0.15
        if quote_tokens and c_tokens:
            q_overlap = len(quote_tokens & c_tokens)
            score += (q_overlap / len(quote_tokens)) * 2.5
        if quote_probe:
            normalized_chunk = " ".join(chunk_text.lower().split())
            if quote_probe in normalized_chunk:
                score += 4.0
        scored.append((score, idx, chunk))

    if not scored:
        return []

    scored.sort(key=lambda item: (-item[0], item[1]))
    if scored[0][0] <= 0.0:
        # Fallback to early pages when lexical overlap is zero.
        return [item[2] for item in sorted(scored, key=lambda it: it[1])[:top_k]]

    selected: list[dict[str, Any]] = []
    for score, _idx, chunk in scored:
        if len(selected) >= top_k:
            break
        if score > 0.0 or len(selected) < 2:
            selected.append(chunk)
    return selected


def _extract_referenced_pages(answer: str, valid_pages: set[int]) -> list[int]:
    ordered: list[int] = []
    seen: set[int] = set()
    for match in _PAGE_REF_RE.finditer(answer):
        raw_num = match.group(1) or match.group(2) or match.group(3)
        if not raw_num:
            continue
        page_num = int(raw_num)
        if page_num in valid_pages and page_num not in seen:
            seen.add(page_num)
            ordered.append(page_num)
    return ordered


async def ask_paper_question(
    *,
    db: Database,
    settings: Settings,
    llm_client: LLMClient,
    paper_id: str,
    question: str,
    quote_snippet: str | None = None,
    top_k: int = 4,
) -> dict[str, Any]:
    cleaned_question = question.strip()
    if not cleaned_question:
        raise ValueError("请输入你的问题")

    paper = _load_paper(db, paper_id)
    cleaned_quote = quote_snippet.strip() if quote_snippet and quote_snippet.strip() else None

    selected_chunks: list[dict[str, Any]] = []
    pdf_path_str = paper.get("pdf_path")
    if pdf_path_str and Path(pdf_path_str).is_file():
        extracted = extract_and_cache_pages(
            paper_id=paper_id,
            pdf_path=Path(pdf_path_str),
            cache_dir=settings.resolved_cache_dir,
        )
        selected_chunks = retrieve_relevant_chunks(
            chunks=extracted["chunks"],
            question=cleaned_question,
            quote_snippet=cleaned_quote,
            top_k=max(1, min(top_k, 6)),
        )

    context_blocks: list[str] = [f"论文标题：{paper['title']}"]
    if paper.get("abstract"):
        context_blocks.append(f"摘要：{paper['abstract']}")
    if selected_chunks:
        chunk_lines = [
            f"[p.{chunk['page']}] {chunk['text']}"
            for chunk in selected_chunks
        ]
        context_blocks.append("检索到的论文原文片段：\n" + "\n\n".join(chunk_lines))
    if cleaned_quote:
        context_blocks.append(f"读者划选的原文片段：\n{cleaned_quote}")

    system_prompt = (
        "你是克制、准确的学术论文阅读助手。请用简体中文回答读者关于当前论文的问题。"
        "严格依据提供的原文片段与摘要作答，不要编造论文未提及的事实或页码。"
        "当你引用原文片段中的内容时，请在句末使用方括号标注对应页码，例如 [p.3]。"
    )
    user_prompt = "\n\n".join(context_blocks) + f"\n\n读者问题：{cleaned_question}"

    answer = await llm_client.chat_completion(
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.2,
        max_tokens=2048,
    )

    citations: list[dict[str, Any]] = []
    if selected_chunks:
        chunk_by_page: dict[int, dict[str, Any]] = {}
        for chunk in selected_chunks:
            page_num = int(chunk["page"])
            if page_num >= 1 and page_num not in chunk_by_page:
                chunk_by_page[page_num] = chunk

        referenced_pages = _extract_referenced_pages(answer, set(chunk_by_page.keys()))
        if referenced_pages:
            chosen_pages = referenced_pages
        else:
            chosen_pages = list(chunk_by_page.keys())[:3]

        for page_num in chosen_pages:
            chunk = chunk_by_page[page_num]
            citations.append(
                {
                    "page": page_num,
                    "snippet": str(chunk["snippet"]),
                }
            )

    return {
        "paper_id": paper_id,
        "question": cleaned_question,
        "answer": answer,
        "citations": citations,
    }
