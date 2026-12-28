from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db import Database, serialize_paper_row, utc_now_iso
from app.llm import LLMClient, LLMServiceError
from app.services.pdf_service import digest_cache_path, extract_and_cache_pages

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_INT_RE = re.compile(r"-?\d+")

_FULL_TEXT_CHAR_BUDGET = 26000
_DIGEST_BASE_MAX_TOKENS = 4096
_DIGEST_RETRY_MAX_TOKENS = 6144
_DIGEST_MAX_RETRIES = 2
_RETRY_BASE_DELAY_SECONDS = 0.4

_VALID_DIRECTIONS = frozenset({"backward", "forward", "both"})


def _load_paper(db: Database, paper_id: str) -> dict[str, Any]:
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None:
        raise LookupError("Paper not found")
    return serialize_paper_row(row)


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    cleaned = (raw_text or "").strip()
    if not cleaned:
        return None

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


def _coerce_str(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value).strip()
    return ""


def _normalize_pages(
    raw_pages: Any,
    *,
    total_pages: int,
    source: str,
) -> list[int]:
    if source != "full_text" or total_pages <= 0:
        return []

    raw_items: list[Any]
    if isinstance(raw_pages, list):
        raw_items = raw_pages
    elif isinstance(raw_pages, (int, str)) and not isinstance(raw_pages, bool):
        raw_items = [raw_pages]
    else:
        return []

    result: set[int] = set()
    for item in raw_items:
        if isinstance(item, bool) or item is None:
            continue
        if isinstance(item, int):
            clamped = max(1, min(total_pages, item))
            result.add(clamped)
            continue
        if isinstance(item, float) and item.is_integer():
            clamped = max(1, min(total_pages, int(item)))
            result.add(clamped)
            continue
        if isinstance(item, str):
            for match in _INT_RE.findall(item):
                try:
                    num = int(match)
                except ValueError:
                    continue
                clamped = max(1, min(total_pages, num))
                result.add(clamped)

    return sorted(result)


def _normalize_text_block(
    raw: Any,
    *,
    total_pages: int,
    source: str,
) -> dict[str, Any]:
    if isinstance(raw, dict):
        text = _coerce_str(raw.get("text") or raw.get("summary") or raw.get("content"))
        pages = _normalize_pages(raw.get("pages"), total_pages=total_pages, source=source)
        return {"text": text, "pages": pages}
    if isinstance(raw, str):
        return {"text": raw.strip(), "pages": []}
    return {"text": "", "pages": []}


def _normalize_method_steps(
    raw: Any,
    *,
    total_pages: int,
    source: str,
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    steps: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, dict):
            title = _coerce_str(item.get("title") or item.get("step") or item.get("name"))
            detail = _coerce_str(item.get("detail") or item.get("description") or item.get("text"))
            pages = _normalize_pages(item.get("pages"), total_pages=total_pages, source=source)
            if not title and not detail:
                continue
            steps.append({"title": title, "detail": detail, "pages": pages})
        elif isinstance(item, str) and item.strip():
            steps.append({"title": "", "detail": item.strip(), "pages": []})
    return steps


def _normalize_key_results(
    raw: Any,
    *,
    total_pages: int,
    source: str,
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    results: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, dict):
            finding = _coerce_str(item.get("finding") or item.get("result") or item.get("claim"))
            evidence = _coerce_str(item.get("evidence") or item.get("detail") or item.get("metric"))
            pages = _normalize_pages(item.get("pages"), total_pages=total_pages, source=source)
            if not finding and not evidence:
                continue
            results.append({"finding": finding, "evidence": evidence, "pages": pages})
        elif isinstance(item, str) and item.strip():
            results.append({"finding": item.strip(), "evidence": "", "pages": []})
    return results


def _normalize_limitations(
    raw: Any,
    *,
    total_pages: int,
    source: str,
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    items: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, dict):
            point = _coerce_str(item.get("point") or item.get("text") or item.get("limitation"))
            pages = _normalize_pages(item.get("pages"), total_pages=total_pages, source=source)
            if not point:
                continue
            items.append({"point": point, "pages": pages})
        elif isinstance(item, str) and item.strip():
            items.append({"point": item.strip(), "pages": []})
    return items


def _normalize_prerequisites(
    raw: Any,
    *,
    total_pages: int,
    source: str,
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    items: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, dict):
            concept = _coerce_str(item.get("concept") or item.get("name") or item.get("term"))
            why = _coerce_str(item.get("why") or item.get("reason") or item.get("detail"))
            pages = _normalize_pages(item.get("pages"), total_pages=total_pages, source=source)
            if not concept and not why:
                continue
            items.append({"concept": concept, "why": why, "pages": pages})
        elif isinstance(item, str) and item.strip():
            items.append({"concept": item.strip(), "why": "", "pages": []})
    return items


def _normalize_follow_up_questions(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    items: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, dict):
            question = _coerce_str(item.get("question") or item.get("text"))
            raw_dir = _coerce_str(item.get("direction")).lower()
            direction = raw_dir if raw_dir in _VALID_DIRECTIONS else "both"
            if not question:
                continue
            items.append({"question": question, "direction": direction})
        elif isinstance(item, str) and item.strip():
            items.append({"question": item.strip(), "direction": "both"})
    return items


def _normalize_digest_payload(
    *,
    paper_id: str,
    parsed: dict[str, Any],
    source: str,
    total_pages: int,
    generated_at: str | None = None,
) -> dict[str, Any]:
    one_liner = _coerce_str(parsed.get("one_liner") or parsed.get("tldr"))
    problem = _normalize_text_block(parsed.get("problem"), total_pages=total_pages, source=source)
    intuition = _normalize_text_block(
        parsed.get("intuition"), total_pages=total_pages, source=source
    )
    method_steps = _normalize_method_steps(
        parsed.get("method_steps"), total_pages=total_pages, source=source
    )
    key_results = _normalize_key_results(
        parsed.get("key_results"), total_pages=total_pages, source=source
    )
    limitations = _normalize_limitations(
        parsed.get("limitations"), total_pages=total_pages, source=source
    )
    prerequisites = _normalize_prerequisites(
        parsed.get("prerequisites"), total_pages=total_pages, source=source
    )
    follow_up_questions = _normalize_follow_up_questions(parsed.get("follow_up_questions"))

    has_substantive_content = bool(
        one_liner
        or problem["text"]
        or intuition["text"]
        or method_steps
        or key_results
        or limitations
        or prerequisites
        or follow_up_questions
    )
    if not has_substantive_content:
        raise LLMServiceError(
            "模型返回的精读内容为空，请稍后重试",
            code="empty_response",
            retryable=True,
        )

    return {
        "paper_id": paper_id,
        "source": source,
        "one_liner": one_liner,
        "problem": problem,
        "intuition": intuition,
        "method_steps": method_steps,
        "key_results": key_results,
        "limitations": limitations,
        "prerequisites": prerequisites,
        "follow_up_questions": follow_up_questions,
        "generated_at": generated_at or utc_now_iso(),
    }


def _read_cached_digest_file(cache_file: Path, paper_id: str) -> dict[str, Any] | None:
    if not cache_file.is_file():
        return None
    try:
        raw = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    cached_pid = raw.get("paper_id")
    if cached_pid is not None and cached_pid != paper_id:
        return None
    source = raw.get("source")
    if source not in ("full_text", "abstract_only"):
        return None
    generated_at = _coerce_str(raw.get("generated_at")) or utc_now_iso()
    # Keep cached page numbers intact without re-reading PDF on read-only GET.
    return {
        "paper_id": paper_id,
        "source": source,
        "one_liner": _coerce_str(raw.get("one_liner")),
        "problem": {
            "text": _coerce_str((raw.get("problem") or {}).get("text"))
            if isinstance(raw.get("problem"), dict)
            else _coerce_str(raw.get("problem")),
            "pages": [
                int(p)
                for p in ((raw.get("problem") or {}).get("pages") or [])
                if isinstance(p, int) and not isinstance(p, bool) and p >= 1
            ]
            if isinstance(raw.get("problem"), dict)
            else [],
        },
        "intuition": {
            "text": _coerce_str((raw.get("intuition") or {}).get("text"))
            if isinstance(raw.get("intuition"), dict)
            else _coerce_str(raw.get("intuition")),
            "pages": [
                int(p)
                for p in ((raw.get("intuition") or {}).get("pages") or [])
                if isinstance(p, int) and not isinstance(p, bool) and p >= 1
            ]
            if isinstance(raw.get("intuition"), dict)
            else [],
        },
        "method_steps": raw.get("method_steps") if isinstance(raw.get("method_steps"), list) else [],
        "key_results": raw.get("key_results") if isinstance(raw.get("key_results"), list) else [],
        "limitations": raw.get("limitations") if isinstance(raw.get("limitations"), list) else [],
        "prerequisites": (
            raw.get("prerequisites") if isinstance(raw.get("prerequisites"), list) else []
        ),
        "follow_up_questions": (
            raw.get("follow_up_questions")
            if isinstance(raw.get("follow_up_questions"), list)
            else []
        ),
        "generated_at": generated_at,
    }


def _write_digest_cache_atomic(cache_file: Path, payload: dict[str, Any]) -> None:
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cache_file.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp_path, cache_file)


def _build_full_text_excerpt(pages: list[dict[str, Any]]) -> str:
    non_empty = [
        (int(entry["page"]), (entry.get("text") or "").strip())
        for entry in pages
        if (entry.get("text") or "").strip()
    ]
    if not non_empty:
        return ""

    total_chars = sum(len(text) for _, text in non_empty)
    if total_chars <= _FULL_TEXT_CHAR_BUDGET:
        return "\n\n".join(f"[p.{p}]\n{text}" for p, text in non_empty)

    # Distribute budget across pages so early core sections and later experiments/limitations are both covered.
    per_page_limit = max(900, _FULL_TEXT_CHAR_BUDGET // len(non_empty))
    blocks: list[str] = []
    used = 0
    for page_num, text in non_empty:
        remaining = _FULL_TEXT_CHAR_BUDGET - used
        if remaining <= 200:
            break
        slice_len = min(per_page_limit, remaining)
        snippet = text[:slice_len]
        if len(text) > slice_len:
            snippet = snippet.rstrip() + "…"
        block = f"[p.{page_num}]\n{snippet}"
        blocks.append(block)
        used += len(block) + 2
    return "\n\n".join(blocks)


def _build_digest_messages(
    *,
    paper: dict[str, Any],
    source: str,
    total_pages: int,
    full_text_excerpt: str,
) -> list[dict[str, str]]:
    meta_lines = [f"Title: {paper['title']}"]
    if paper.get("authors"):
        meta_lines.append("Authors: " + ", ".join(paper["authors"][:10]))
    if paper.get("year") or paper.get("venue"):
        meta_lines.append(
            f"Publication: {paper.get('year') or ''} {paper.get('venue') or ''}".strip()
        )
    if source == "full_text":
        meta_lines.append(f"Total Pages: {total_pages}")

    context_parts = ["\n".join(meta_lines)]
    if paper.get("abstract"):
        context_parts.append(f"Abstract:\n{paper['abstract']}")
    if source == "full_text" and full_text_excerpt:
        context_parts.append(f"Full Text With Page Markers:\n{full_text_excerpt}")

    if source == "full_text":
        page_rule = (
            f"论文共有 {total_pages} 页，正文中已用 [p.N] 标注真实页码。"
            f"每一条带 pages 字段的论断都必须给出 1 到 {total_pages} 之间的真实整数页码数组（如 [2] 或 [3, 4]），"
            "只标注确实支撑该论断的页码，严禁编造超出页数范围的页码。"
        )
        depth_rule = (
            "这是一篇杂志级深度中文精读稿，请写出有洞察力、结构严谨、娓娓道来的学术中文："
            "one_liner 用一句话点透解决什么问题及核心解法；"
            "problem 与 intuition 各写 1 段凝练清晰的分析；"
            "method_steps 拆解 3 到 5 个逻辑递进的方法步骤（每步含 title 与 detail）；"
            "key_results 提炼 2 到 4 条关键实验发现与具体数据/对比证据（finding + evidence）；"
            "limitations 列出 2 到 3 条局限或隐含假设；"
            "prerequisites 列出 2 到 4 个读者需要了解的前置概念及原因（concept + why）；"
            "follow_up_questions 提出 2 到 4 个值得进一步追踪文献的延伸疑问，direction 只能为 backward、forward 或 both。"
        )
    else:
        page_rule = "当前仅提供论文元数据与摘要，没有正文 PDF，所有 pages 字段必须严格输出空数组 []。"
        depth_rule = (
            "当前为基于摘要的轻量中文导读，请忠实于给定标题与摘要，切勿编造未提及的实验数字或细节："
            "one_liner 概括问题与思路；problem 与 intuition 简洁阐述研究动机与直觉；"
            "method_steps 提炼 2 到 3 个核心思路步骤；key_results 仅列出摘要明确提及的结论（若未提及可留空数组）；"
            "limitations 指出摘要未披露的待核查点或潜在边界（1 到 2 条）；"
            "prerequisites 列出 2 到 3 个前置概念；"
            "follow_up_questions 提出 2 到 3 个延伸追踪疑问，direction 为 backward、forward 或 both。"
        )

    system_prompt = (
        "你是顶刊学术精读编辑，擅长把英文论文提炼为克制、准确、富有洞察力的简体中文结构化精读。"
        "除专有名词、方法/模型/数据集名称外，所有文字必须使用自然流畅的简体中文。"
        f"{depth_rule}\n{page_rule}\n"
        "必须只输出一个合法 JSON 对象，不要输出任何额外说明或前后缀，键名严格如下：\n"
        "{\n"
        '  "one_liner": "字符串",\n'
        '  "problem": {"text": "字符串", "pages": [1]},\n'
        '  "intuition": {"text": "字符串", "pages": [2]},\n'
        '  "method_steps": [{"title": "字符串", "detail": "字符串", "pages": [3]}],\n'
        '  "key_results": [{"finding": "字符串", "evidence": "字符串", "pages": [5]}],\n'
        '  "limitations": [{"point": "字符串", "pages": [7]}],\n'
        '  "prerequisites": [{"concept": "字符串", "why": "字符串", "pages": [2]}],\n'
        '  "follow_up_questions": [{"question": "字符串", "direction": "backward|forward|both"}]\n'
        "}"
    )

    user_prompt = "请为以下论文撰写结构化中文精读：\n\n" + "\n\n".join(context_parts)
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def get_cached_paper_digest(
    *,
    db: Database,
    settings: Settings,
    paper_id: str,
) -> dict[str, Any]:
    """Read-only lookup for a locally cached paper digest; never invokes the LLM."""
    _load_paper(db, paper_id)
    cache_file = digest_cache_path(settings.resolved_cache_dir, paper_id)
    cached = _read_cached_digest_file(cache_file, paper_id)
    if cached is not None:
        return {
            "cached": True,
            "digest": {**cached, "cached": True},
        }
    return {"cached": False, "digest": None}


async def generate_paper_digest(
    *,
    db: Database,
    settings: Settings,
    llm_client: LLMClient,
    paper_id: str,
    refresh: bool = False,
) -> dict[str, Any]:
    paper = _load_paper(db, paper_id)
    cache_dir = settings.resolved_cache_dir
    cache_file = digest_cache_path(cache_dir, paper_id)

    if not refresh:
        cached = _read_cached_digest_file(cache_file, paper_id)
        if cached is not None:
            return {**cached, "cached": True}

    source = "abstract_only"
    total_pages = 0
    full_text_excerpt = ""

    pdf_path_str = paper.get("pdf_path")
    if pdf_path_str and Path(pdf_path_str).is_file():
        extracted = extract_and_cache_pages(
            paper_id=paper_id,
            pdf_path=Path(pdf_path_str),
            cache_dir=cache_dir,
        )
        excerpt = _build_full_text_excerpt(extracted.get("pages") or [])
        if excerpt:
            source = "full_text"
            total_pages = int(extracted.get("page_count") or len(extracted.get("pages") or []))
            full_text_excerpt = excerpt

    messages = _build_digest_messages(
        paper=paper,
        source=source,
        total_pages=total_pages,
        full_text_excerpt=full_text_excerpt,
    )

    last_error: LLMServiceError | None = None
    digest_data: dict[str, Any] | None = None

    for attempt in range(_DIGEST_MAX_RETRIES + 1):
        max_tokens = (
            _DIGEST_BASE_MAX_TOKENS
            if attempt == 0
            else _DIGEST_RETRY_MAX_TOKENS
        )
        try:
            raw_response = await llm_client.chat_completion(
                messages=messages,
                temperature=0.2,
                max_tokens=max_tokens,
            )
            parsed = _extract_json_object(raw_response)
            if parsed is None:
                raise LLMServiceError(
                    "模型返回的精读内容不是有效的 JSON 结构，请稍后重试",
                    code="invalid_response",
                    retryable=True,
                )
            digest_data = _normalize_digest_payload(
                paper_id=paper_id,
                parsed=parsed,
                source=source,
                total_pages=total_pages,
            )
            break
        except LLMServiceError as exc:
            last_error = exc
            if not exc.retryable or attempt >= _DIGEST_MAX_RETRIES:
                raise
            await asyncio.sleep(_RETRY_BASE_DELAY_SECONDS * (attempt + 1))

    if digest_data is None:
        assert last_error is not None
        raise last_error

    _write_digest_cache_atomic(cache_file, digest_data)
    return {**digest_data, "cached": False}
