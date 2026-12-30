from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db import Database, serialize_paper_row, utc_now_iso
from app.llm import LLMClient, LLMServiceError
from app.services.figure_extract import extract_core_figures, figures_cache_dir
from app.services.pdf_service import (
    digest_cache_path,
    extract_and_cache_pages,
    sanitize_utf8_text,
)

logger = logging.getLogger(__name__)

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_INT_RE = re.compile(r"-?\d+")
_REFERENCES_HEADING_RE = re.compile(
    r"(?:^|\n)\s*(?:\d+\.?\s+)?(?:references|bibliography)\s*(?:\n|$)",
    re.IGNORECASE,
)
_REF_LINE_RE = re.compile(r"^\s*(?:\[\d+\]|\d+\.)\s+[A-Z]")

_FULL_TEXT_CHAR_BUDGET = 30000
_DIGEST_BASE_MAX_TOKENS = 8192
_DIGEST_RETRY_MAX_TOKENS = 16384
_DIGEST_MAX_RETRIES = 2
_RETRY_BASE_DELAY_SECONDS = 0.4

_VALID_DIRECTIONS = frozenset({"backward", "forward", "both"})
_VALID_FIGURE_SECTIONS = frozenset({"problem", "method", "results"})

_RESULTS_CAPTION_HINTS = (
    "result",
    "ablation",
    "comparison",
    "compare",
    "performance",
    "accuracy",
    "benchmark",
    "curve",
    "scaling",
    "trade-off",
    "tradeoff",
    "latency",
    "throughput",
    "bleu",
    "loss",
    "error",
    "evaluation",
    "quantitative",
    "qualitative",
)
_PROBLEM_CAPTION_HINTS = (
    "motivation",
    "bottleneck",
    "failure",
    "limitation",
    "problem",
    "challenge",
    "teaser",
)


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
    if isinstance(value, list):
        parts = [_coerce_str(item) for item in value]
        return "；".join(p for p in parts if p)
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


def _normalize_innovations(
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
            title = _coerce_str(item.get("title") or item.get("name") or item.get("point"))
            detail = _coerce_str(item.get("detail") or item.get("why") or item.get("description") or item.get("text"))
            vs_prior = _coerce_str(item.get("vs_prior") or item.get("comparison") or item.get("delta"))
            pages = _normalize_pages(item.get("pages"), total_pages=total_pages, source=source)
            if not title and not detail and not vs_prior:
                continue
            items.append(
                {
                    "title": title,
                    "detail": detail,
                    "vs_prior": vs_prior,
                    "pages": pages,
                }
            )
        elif isinstance(item, str) and item.strip():
            items.append({"title": "", "detail": item.strip(), "vs_prior": "", "pages": []})
    return items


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


def _normalize_experiment_design(
    raw: Any,
    *,
    total_pages: int,
    source: str,
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    datasets = _coerce_str(raw.get("datasets") or raw.get("dataset") or raw.get("benchmarks"))
    baselines = _coerce_str(raw.get("baselines") or raw.get("baseline"))
    metrics = _coerce_str(raw.get("metrics") or raw.get("metric"))
    setup = _coerce_str(raw.get("setup") or raw.get("settings") or raw.get("implementation"))
    ablation_note = _coerce_str(raw.get("ablation_note") or raw.get("ablation") or raw.get("ablations"))
    pages = _normalize_pages(raw.get("pages"), total_pages=total_pages, source=source)

    if not any((datasets, baselines, metrics, setup, ablation_note)):
        return None
    return {
        "datasets": datasets,
        "baselines": baselines,
        "metrics": metrics,
        "setup": setup,
        "ablation_note": ablation_note,
        "pages": pages,
    }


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


def _normalize_takeaways(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        text = _coerce_str(raw.get("text") or raw.get("insight") or raw.get("summary"))
        next_focus = _coerce_str(raw.get("next_focus") or raw.get("next_steps") or raw.get("follow_up"))
        if not text and not next_focus:
            return None
        return {"text": text, "next_focus": next_focus}
    if isinstance(raw, str) and raw.strip():
        return {"text": raw.strip(), "next_focus": ""}
    return None


def _infer_figure_section(caption: str, page: int, total_pages: int) -> str:
    low = (caption or "").lower()
    if any(k in low for k in _RESULTS_CAPTION_HINTS):
        return "results"
    if any(k in low for k in _PROBLEM_CAPTION_HINTS):
        return "problem"
    if total_pages > 0 and page >= max(3, int(total_pages * 0.55)):
        return "results"
    return "method"


def _normalize_figures(
    raw: Any,
    *,
    extracted_figures: list[dict[str, Any]],
    source: str,
    total_pages: int,
) -> list[dict[str, Any]]:
    if source != "full_text" or not extracted_figures:
        return []

    by_key: dict[str, dict[str, Any]] = {}
    for ef in extracted_figures:
        fid = str(ef["id"]).strip().lower()
        label = str(ef["label"]).strip().lower()
        by_key[fid] = ef
        by_key[label] = ef
        m = _INT_RE.search(fid)
        if m:
            num = m.group(0)
            by_key[num] = ef
            by_key[f"fig.{num}"] = ef
            by_key[f"fig. {num}"] = ef
            by_key[f"fig {num}"] = ef
            by_key[f"figure {num}"] = ef
            by_key[f"图{num}"] = ef
            by_key[f"图 {num}"] = ef

    def build_figure_entry(
        ef: dict[str, Any],
        section_raw: str,
        explanation: str,
        focus: str,
    ) -> dict[str, Any]:
        sec = section_raw.lower().strip()
        if sec not in _VALID_FIGURE_SECTIONS:
            sec = _infer_figure_section(ef.get("caption", ""), int(ef.get("page", 1)), total_pages)
        return {
            "id": str(ef["id"]),
            "label": str(ef["label"]),
            "page": int(ef["page"]),
            "section": sec,
            "explanation": explanation or str(ef.get("caption") or ""),
            "focus": focus,
            "url": str(ef["url"]),
            "bbox": [float(v) for v in (ef.get("bbox") or [])],
            "page_width": float(ef.get("page_width") or 0.0),
            "page_height": float(ef.get("page_height") or 0.0),
            "caption": str(ef.get("caption") or ""),
        }

    matched: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            lookup_keys = [
                _coerce_str(item.get("id")).lower(),
                _coerce_str(item.get("label")).lower(),
            ]
            target: dict[str, Any] | None = None
            for k in lookup_keys:
                if k and k in by_key:
                    target = by_key[k]
                    break
            if target is None or target["id"] in seen_ids:
                continue
            seen_ids.add(target["id"])
            matched.append(
                build_figure_entry(
                    target,
                    _coerce_str(item.get("section")),
                    _coerce_str(item.get("explanation") or item.get("summary") or item.get("caption")),
                    _coerce_str(item.get("focus") or item.get("highlight") or item.get("takeaway")),
                )
            )

    # If the model omitted all figures even though real figures were extracted, backfill them gracefully.
    if not matched:
        for ef in extracted_figures:
            matched.append(
                build_figure_entry(
                    ef,
                    "",
                    str(ef.get("caption") or ""),
                    "",
                )
            )

    return matched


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
    extracted_figures: list[dict[str, Any]] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    one_liner = _coerce_str(parsed.get("one_liner") or parsed.get("tldr"))
    problem = _normalize_text_block(parsed.get("problem"), total_pages=total_pages, source=source)
    innovations = _normalize_innovations(
        parsed.get("innovations"), total_pages=total_pages, source=source
    )
    intuition = _normalize_text_block(
        parsed.get("intuition"), total_pages=total_pages, source=source
    )
    method_steps = _normalize_method_steps(
        parsed.get("method_steps"), total_pages=total_pages, source=source
    )
    experiment_design = _normalize_experiment_design(
        parsed.get("experiment_design"), total_pages=total_pages, source=source
    )
    key_results = _normalize_key_results(
        parsed.get("key_results"), total_pages=total_pages, source=source
    )
    limitations = _normalize_limitations(
        parsed.get("limitations"), total_pages=total_pages, source=source
    )
    takeaways = _normalize_takeaways(parsed.get("takeaways"))
    figures = _normalize_figures(
        parsed.get("figures"),
        extracted_figures=extracted_figures or [],
        source=source,
        total_pages=total_pages,
    )
    prerequisites = _normalize_prerequisites(
        parsed.get("prerequisites"), total_pages=total_pages, source=source
    )
    follow_up_questions = _normalize_follow_up_questions(parsed.get("follow_up_questions"))

    has_substantive_content = bool(
        one_liner
        or problem["text"]
        or innovations
        or intuition["text"]
        or method_steps
        or experiment_design is not None
        or key_results
        or limitations
        or takeaways is not None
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
        "innovations": innovations,
        "intuition": intuition,
        "method_steps": method_steps,
        "experiment_design": experiment_design,
        "key_results": key_results,
        "limitations": limitations,
        "takeaways": takeaways,
        "figures": figures,
        "prerequisites": prerequisites,
        "follow_up_questions": follow_up_questions,
        "generated_at": generated_at or utc_now_iso(),
    }


def _safe_cached_pages(raw_pages: Any) -> list[int]:
    if not isinstance(raw_pages, list):
        return []
    return [
        int(p)
        for p in raw_pages
        if isinstance(p, int) and not isinstance(p, bool) and p >= 1
    ]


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

    raw_exp = raw.get("experiment_design")
    exp_design: dict[str, Any] | None = None
    if isinstance(raw_exp, dict):
        exp_candidate = {
            "datasets": _coerce_str(raw_exp.get("datasets")),
            "baselines": _coerce_str(raw_exp.get("baselines")),
            "metrics": _coerce_str(raw_exp.get("metrics")),
            "setup": _coerce_str(raw_exp.get("setup")),
            "ablation_note": _coerce_str(raw_exp.get("ablation_note")),
            "pages": _safe_cached_pages(raw_exp.get("pages")),
        }
        if any(
            (
                exp_candidate["datasets"],
                exp_candidate["baselines"],
                exp_candidate["metrics"],
                exp_candidate["setup"],
                exp_candidate["ablation_note"],
            )
        ):
            exp_design = exp_candidate

    raw_takeaways = raw.get("takeaways")
    takeaways = _normalize_takeaways(raw_takeaways)

    cached_figures: list[dict[str, Any]] = []
    if isinstance(raw.get("figures"), list):
        for fig in raw["figures"]:
            if not isinstance(fig, dict):
                continue
            fid = _coerce_str(fig.get("id"))
            url = _coerce_str(fig.get("url"))
            if not fid or not url:
                continue
            sec = _coerce_str(fig.get("section")).lower()
            if sec not in _VALID_FIGURE_SECTIONS:
                sec = "method"
            raw_page = fig.get("page")
            page_num = int(raw_page) if isinstance(raw_page, int) and not isinstance(raw_page, bool) and raw_page >= 1 else 1
            bbox = (
                [float(v) for v in fig["bbox"] if isinstance(v, (int, float)) and not isinstance(v, bool)]
                if isinstance(fig.get("bbox"), list)
                else []
            )
            cached_figures.append(
                {
                    "id": fid,
                    "label": _coerce_str(fig.get("label")) or fid,
                    "page": page_num,
                    "section": sec,
                    "explanation": _coerce_str(fig.get("explanation")),
                    "focus": _coerce_str(fig.get("focus")),
                    "url": url,
                    "bbox": bbox if len(bbox) == 4 else [],
                    "page_width": float(fig.get("page_width") or 0.0),
                    "page_height": float(fig.get("page_height") or 0.0),
                    "caption": _coerce_str(fig.get("caption")),
                }
            )

    # Keep cached page numbers intact without re-reading PDF on read-only GET,
    # and seamlessly support legacy cached digests missing newer v2 fields.
    return {
        "paper_id": paper_id,
        "source": source,
        "one_liner": _coerce_str(raw.get("one_liner")),
        "problem": {
            "text": _coerce_str((raw.get("problem") or {}).get("text"))
            if isinstance(raw.get("problem"), dict)
            else _coerce_str(raw.get("problem")),
            "pages": _safe_cached_pages((raw.get("problem") or {}).get("pages"))
            if isinstance(raw.get("problem"), dict)
            else [],
        },
        "innovations": (
            raw.get("innovations") if isinstance(raw.get("innovations"), list) else []
        ),
        "intuition": {
            "text": _coerce_str((raw.get("intuition") or {}).get("text"))
            if isinstance(raw.get("intuition"), dict)
            else _coerce_str(raw.get("intuition")),
            "pages": _safe_cached_pages((raw.get("intuition") or {}).get("pages"))
            if isinstance(raw.get("intuition"), dict)
            else [],
        },
        "method_steps": raw.get("method_steps") if isinstance(raw.get("method_steps"), list) else [],
        "experiment_design": exp_design,
        "key_results": raw.get("key_results") if isinstance(raw.get("key_results"), list) else [],
        "limitations": raw.get("limitations") if isinstance(raw.get("limitations"), list) else [],
        "takeaways": takeaways,
        "figures": cached_figures,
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
        sanitize_utf8_text(json.dumps(payload, ensure_ascii=False, indent=2)),
        encoding="utf-8",
    )
    os.replace(tmp_path, cache_file)


def _is_reference_heavy_page(text: str) -> bool:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 6:
        return False
    ref_hits = sum(1 for ln in lines if _REF_LINE_RE.match(ln))
    return (ref_hits / len(lines)) >= 0.35


def _build_full_text_excerpt(pages: list[dict[str, Any]]) -> str:
    non_empty = [
        (int(entry["page"]), (entry.get("text") or "").strip())
        for entry in pages
        if (entry.get("text") or "").strip()
    ]
    if not non_empty:
        return ""

    # Trim trailing bibliography/references section when allocating budget so experiments,
    # ablations, limitations, and conclusions receive rich character coverage.
    body_pages: list[tuple[int, str]] = []
    in_references = False
    for idx, (page_num, text) in enumerate(non_empty):
        is_late_page = idx >= max(2, len(non_empty) // 2)
        if in_references:
            # Keep appendix pages if they resume after references
            if re.search(r"(?:^|\n)\s*Appendix\b", text, re.IGNORECASE):
                in_references = False
                body_pages.append((page_num, text))
            continue

        if is_late_page:
            ref_match = _REFERENCES_HEADING_RE.search(text)
            if ref_match:
                before = text[: ref_match.start()].strip()
                if len(before) >= 120:
                    body_pages.append((page_num, before))
                in_references = True
                continue
            if _is_reference_heavy_page(text):
                in_references = True
                continue

        body_pages.append((page_num, text))

    selected_pages = body_pages if body_pages else non_empty
    total_chars = sum(len(text) for _, text in selected_pages)
    if total_chars <= _FULL_TEXT_CHAR_BUDGET:
        return "\n\n".join(f"[p.{p}]\n{text}" for p, text in selected_pages)

    # Distribute budget proportionally across core pages while preserving every section
    # (abstract/intro, method, experiment setup, main results, ablation, limitations, conclusion).
    n = len(selected_pages)
    per_page_floor = max(1100, _FULL_TEXT_CHAR_BUDGET // max(n, 1))
    blocks: list[str] = []
    used = 0
    for idx, (page_num, text) in enumerate(selected_pages):
        remaining = _FULL_TEXT_CHAR_BUDGET - used
        if remaining <= 240:
            break
        remaining_pages = max(1, n - idx)
        fair_share = remaining // remaining_pages
        slice_len = min(len(text), max(per_page_floor, fair_share), remaining)
        snippet = text[:slice_len]
        if len(text) > slice_len:
            snippet = snippet.rstrip() + "…"
        block = f"[p.{page_num}]\n{snippet}"
        blocks.append(block)
        used += len(block) + 2
    return "\n\n".join(blocks)


def _format_extracted_figures_context(extracted_figures: list[dict[str, Any]]) -> str:
    if not extracted_figures:
        return ""
    lines = ["Extracted Figures From PDF (use exact `id` when referencing them):"]
    for fig in extracted_figures:
        caption_preview = (fig.get("caption") or "").strip()[:360]
        lines.append(
            f"- id={fig['id']} | label={fig['label']} | page={fig['page']} | caption={caption_preview}"
        )
    return "\n".join(lines)


def _build_digest_messages(
    *,
    paper: dict[str, Any],
    source: str,
    total_pages: int,
    full_text_excerpt: str,
    extracted_figures: list[dict[str, Any]] | None = None,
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
    fig_ctx = _format_extracted_figures_context(extracted_figures or [])
    if source == "full_text" and fig_ctx:
        context_parts.append(fig_ctx)

    writing_principles = (
        "【科研助理 · 为读者写作原则（必须严格遵守）】\n"
        "1. 先给结论：one_liner 用 2 到 3 句平实直白地说出核心结论、解决的真实问题与最关键的实证数字，不让读者去猜。\n"
        "2. 不堆术语：非必要不用专业黑话或新造词；关键英文缩写首次出现时写全称与中文释义，用具体、可感知的中文把机制讲明白。\n"
        "3. 主体是证据，不 overclaim：把绝大部分篇幅用于支撑核心结论——讲透创新点为什么成立、方法如何运作、实验如何设计以及具体数字/消融证据；不确定或依赖前提的结论必须加限定条件。\n"
        "4. 严禁自吹与 AI 套话：禁用“新颖 / 颠覆 / 开创性 / 极大提升 / 显著突破 / 里程碑 / delve / novel / critical / great / groundbreaking / revolutionary”等空泛夸张词，用具体对比和数字说话。\n"
        "5. 段落扎实统一：正文每段只围绕一个要点，保持约 3 到 6 句（避免满屏 1 到 2 行碎句，也避免密不透风的大字墙）；少用破折号；数字精度合适且口径一致（如统一保留一位小数 `81.2%`）；同类小标题简短具体、有信息量（1 到 4 词风格）。\n"
        "6. 诚实呈现局限与弱项：明确指出隐含假设、计算或数据开销、实验薄弱处及失败案例，不替作者遮掩。\n"
        "7. 收尾超出摘要：takeaways 不要复述摘要，而要提炼可迁移的设计启发、适用边界，以及接下来最值得跟进的研究线索。"
    )

    if source == "full_text":
        page_rule = (
            f"论文共有 {total_pages} 页，正文中已用 [p.N] 标注真实页码。"
            f"每一条带 pages 字段的论断都必须给出 1 到 {total_pages} 之间的真实整数页码数组（如 [2] 或 [4, 5]），"
            "只标注确实支撑该论断的页码，严禁编造超出页数范围的页码。"
        )
        figure_rule = (
            "若上下文提供了 Extracted Figures From PDF，请为每张有解读价值的插图在 figures 数组中生成中文图解："
            "id 必须原样使用给定的 id（如 fig_1，绝不编造不存在的 id 或路径），"
            "section 只能取 problem、method、results 三者之一（对应最适合嵌入的位置），"
            "explanation 用 2 到 4 句直白中文说清这张图展示了什么结构或结果、支撑了文中的哪条判断，"
            "focus 用 1 句话告诉读者看图时最该盯哪一块（如坐标轴趋势、关键模块或对比柱条）。"
            "若上下文未提供插图列表，figures 输出空数组 []。"
        )
        depth_rule = (
            "这是一篇杂志级深度中文科研精读，务必把【创新点为什么成立】【方法怎么设计】【实验设计与关键数字】讲透，切忌泛泛而谈：\n"
            "- one_liner：2 到 3 句平实直白的核心结论与关键结果。\n"
            "- problem：1 段 4 到 6 句，讲清现有做法具体卡在哪里、根因是什么，为什么简单修补不够。\n"
            "- innovations：2 到 4 条核心创新点与设计动机（每条含简短 title、详细阐述为何成立的 detail（3 到 5 句）、以及明确对比旧方案改了什么的 vs_prior）。\n"
            "- intuition：1 段 2 到 4 句，浓缩串联全文的底层直觉（兼容摘要视图）。\n"
            "- method_steps：3 到 5 个逻辑递进的方法模块/流程步骤（每步 title 简短具体，detail 用 3 到 5 句讲清输入输出、模块结构、数据流、损失函数或训练/推理细节）。\n"
            "- experiment_design：详细拆解实验设计——datasets（数据集与规模）、baselines（对比基线类别与代表方法）、metrics（评估指标与口径）、setup（训练/推理超参、算力或评测协议）、ablation_note（消融实验设计了哪些变量对照来验证核心假设）。\n"
            "- key_results：3 到 5 条核心实验发现（finding 给出具体判断，evidence 给出精确数字、对比差值、消融证据，并诚实包含弱项或失败案例）。\n"
            "- limitations：2 到 4 条真实局限、隐含假设与适用边界。\n"
            "- takeaways：text（3 到 5 句，讲清对同行的可借鉴之处与适用条件）与 next_focus（2 到 3 句，指出接下来值得验证或追踪的具体方向）。\n"
            "- prerequisites：2 到 4 个前置概念（concept + why）。\n"
            "- follow_up_questions：2 到 4 个延伸追踪问题（direction 只能为 backward、forward 或 both）。"
        )
    else:
        page_rule = "当前仅提供论文元数据与摘要，没有正文 PDF，所有 pages 字段必须严格输出空数组 []，figures 必须输出空数组 []。"
        figure_rule = "无 PDF，figures 严格输出 []。"
        depth_rule = (
            "当前为基于摘要的轻量中文导读，请忠实于给定标题与摘要，切勿编造未提及的实验数字或细节：\n"
            "- one_liner：2 句平实概括问题、思路与摘要提及的结论。\n"
            "- problem：简洁说明摘要指出的现有局限。\n"
            "- innovations：1 到 2 条摘要明确给出的核心改动及相对旧方案的差异。\n"
            "- intuition：简要说明核心思路。\n"
            "- method_steps：2 到 3 个核心思路步骤。\n"
            "- experiment_design：仅填写摘要明确提及的数据集/基线/指标，未提及的字段留空字符串 \"\"。\n"
            "- key_results：仅列出摘要明确提及的结论（若未提及可留空数组）。\n"
            "- limitations：1 到 2 条摘要未披露的待核查点或潜在边界。\n"
            "- takeaways：简述这篇工作的关注价值及阅读全文时重点核查什么。\n"
            "- prerequisites：2 到 3 个前置概念。\n"
            "- follow_up_questions：2 到 3 个延伸追踪疑问。"
        )

    system_prompt = (
        "你是严谨、克制的科研精读助理，负责把英文学术论文撰写为高信息密度、杂志级可读性的简体中文精读稿。"
        "除专有名词、方法/模型/数据集名称外，所有文字必须使用自然流畅的简体中文。\n\n"
        f"{writing_principles}\n\n"
        f"{depth_rule}\n\n"
        f"{page_rule}\n"
        f"{figure_rule}\n\n"
        "必须只输出一个合法 JSON 对象，不要输出任何额外说明或前后缀，键名严格如下：\n"
        "{\n"
        '  "one_liner": "2-3句平实直白的核心结论",\n'
        '  "problem": {"text": "扎实段落", "pages": [1]},\n'
        '  "innovations": [{"title": "简短标题", "detail": "为什么成立", "vs_prior": "对比旧方案改了什么", "pages": [2]}],\n'
        '  "intuition": {"text": "核心直觉", "pages": [2]},\n'
        '  "method_steps": [{"title": "模块名", "detail": "输入输出、结构与训练推理细节", "pages": [3]}],\n'
        '  "experiment_design": {\n'
        '    "datasets": "数据集与规模",\n'
        '    "baselines": "主要对比基线",\n'
        '    "metrics": "评估指标",\n'
        '    "setup": "训练/评测设置与算力条件",\n'
        '    "ablation_note": "消融实验如何验证关键设计",\n'
        '    "pages": [5]\n'
        "  },\n"
        '  "key_results": [{"finding": "具体发现", "evidence": "精确数字、对比差值与消融证据", "pages": [6]}],\n'
        '  "limitations": [{"point": "真实局限、假设或失败案例", "pages": [8]}],\n'
        '  "takeaways": {"text": "启发与适用边界", "next_focus": "接下来值得追什么"},\n'
        '  "figures": [{"id": "fig_1", "section": "problem|method|results", "explanation": "中文图解", "focus": "看图重点"}],\n'
        '  "prerequisites": [{"concept": "概念", "why": "为何需要了解", "pages": [2]}],\n'
        '  "follow_up_questions": [{"question": "延伸问题", "direction": "backward|forward|both"}]\n'
        "}"
    )

    user_prompt = "请为以下论文撰写深度结构化中文精读：\n\n" + "\n\n".join(context_parts)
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
    extracted_figures: list[dict[str, Any]] = []

    pdf_path_str = paper.get("pdf_path")
    if pdf_path_str and Path(pdf_path_str).is_file():
        pdf_file = Path(pdf_path_str)
        extracted = extract_and_cache_pages(
            paper_id=paper_id,
            pdf_path=pdf_file,
            cache_dir=cache_dir,
        )
        excerpt = _build_full_text_excerpt(extracted.get("pages") or [])
        if excerpt:
            source = "full_text"
            total_pages = int(extracted.get("page_count") or len(extracted.get("pages") or []))
            full_text_excerpt = excerpt
            try:
                extracted_figures = extract_core_figures(
                    pdf_path=pdf_file,
                    output_dir=figures_cache_dir(cache_dir, paper_id),
                    paper_id=paper_id,
                    max_figures=5,
                )
            except Exception as exc:
                logger.warning("Core figure extraction failed for %s: %s", paper_id, exc)
                extracted_figures = []

    messages = _build_digest_messages(
        paper=paper,
        source=source,
        total_pages=total_pages,
        full_text_excerpt=full_text_excerpt,
        extracted_figures=extracted_figures,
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
                disable_thinking=True,
            )
            parsed = _extract_json_object(raw_response)
            if parsed is None:
                raise LLMServiceError(
                    "模型返回的精读内容不是有效的 JSON 结构（可能被截断），请稍后重试",
                    code="invalid_response",
                    retryable=True,
                )
            digest_data = _normalize_digest_payload(
                paper_id=paper_id,
                parsed=parsed,
                source=source,
                total_pages=total_pages,
                extracted_figures=extracted_figures,
            )
            break
        except LLMServiceError as exc:
            last_error = exc
            if exc.code == "length_truncated" or not exc.retryable or attempt >= _DIGEST_MAX_RETRIES:
                raise
            await asyncio.sleep(_RETRY_BASE_DELAY_SECONDS * (attempt + 1))

    if digest_data is None:
        assert last_error is not None
        raise last_error

    _write_digest_cache_atomic(cache_file, digest_data)
    return {**digest_data, "cached": False}
