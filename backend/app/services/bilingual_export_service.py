from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal

import pymupdf

from app.config import Settings
from app.db import Database, new_id, serialize_paper_row, utc_now_iso
from app.llm import LLMClient, LLMNotConfiguredError, LLMServiceError

logger = logging.getLogger(__name__)

ExportMode = Literal["side_by_side", "translated_only"]
ExportStatus = Literal["idle", "queued", "running", "completed", "failed"]
TranslateBatchFn = Callable[[list[str], str], Awaitable[list[str]]]

_VALID_MODES: frozenset[str] = frozenset({"side_by_side", "translated_only"})
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_EN_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_NATURAL_WORD_RE = re.compile(r"[A-Za-z]{3,}")
_ZH_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
_PAGE_LABEL_RE = re.compile(
    r"^(?:[-–—\s]*\d{1,4}[-–—\s]*|page\s*\d+(?:\s*/\s*\d+)?|\[\d+\]|\(\d+\)|\([a-zA-Z]\))$",
    re.IGNORECASE,
)
_PURE_NUMERIC_RE = re.compile(r"^[\d\s.,:%+\-–—/()\[\]=<>±×÷·]+$")
_MATH_FONT_HINTS = (
    "cmmi",
    "cmsy",
    "cmex",
    "cmr10",
    "msbm",
    "msam",
    "mtmi",
    "mtsyn",
    "mtex",
    "symbol",
    "math",
    "stix",
    "eufrak",
    "eufm",
    "txsy",
    "pxsy",
)
_MATH_SYMBOLS = set("=+−–*/^_{}[]<>|~∑∫∏√≤≥≠≈∈∉∀∃∂∇×÷±∞→←⇒⇔↔∝∧∨∪∩⊂⊃⊆⊇\\")
_GREEK_RANGE = range(0x0370, 0x0400)
_MATH_FUNC_WORDS = frozenset(
    {
        "sin",
        "cos",
        "tan",
        "cot",
        "sec",
        "csc",
        "exp",
        "log",
        "ln",
        "max",
        "min",
        "arg",
        "argmax",
        "argmin",
        "softmax",
        "sigmoid",
        "tanh",
        "relu",
        "gelu",
        "sqrt",
        "lim",
        "sup",
        "inf",
        "det",
        "dim",
        "var",
        "cov",
        "std",
        "avg",
        "sum",
        "prod",
        "diag",
        "norm",
        "concat",
        "attention",
    }
)
_LATEX_CMD_RE = re.compile(r"\\(?:frac|sum|int|prod|sqrt|alpha|beta|gamma|theta|lambda|sigma|left|right|cdot|times|leq|geq|neq|approx|mathbf|mathcal|mathbb|text)\b")

_CJK_FONT_CANDIDATES: tuple[str, ...] = (
    # macOS (prioritize TrueType-based TTC/TTF that subset cleanly and stay compact)
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    # Linux common CJK fonts
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSerifCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    "/usr/share/fonts/truetype/arphic/ukai.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
)

_BATCH_MAX_ITEMS = 10
_BATCH_MAX_CHARS = 2400
_SINGLE_MIN_MAX_TOKENS = 2048
_BATCH_MIN_MAX_TOKENS = 4096
_MAX_OUTPUT_TOKENS_CAP = 8192
_LLM_MAX_RETRIES = 2
_BATCH_MAX_RETRIES = 1
_RETRY_BASE_DELAY_SECONDS = 0.5


@dataclass(frozen=True)
class TextBlockCandidate:
    bbox: tuple[float, float, float, float]
    text: str
    fontsize: float
    color: tuple[float, float, float]


def export_pdf_path(exports_dir: Path, paper_id: str, mode: ExportMode) -> Path:
    return exports_dir / f"{paper_id}_{mode}.pdf"


def export_meta_path(cache_dir: Path, paper_id: str, mode: ExportMode) -> Path:
    return cache_dir / f"export_{paper_id}_{mode}.json"


def export_tx_cache_path(cache_dir: Path, paper_id: str) -> Path:
    return cache_dir / f"export_tx_{paper_id}.json"


def _translation_cache_key(model: str, text: str) -> str:
    digest = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()
    return f"{model.strip()}:{digest}"


def _load_tx_cache(cache_file: Path) -> dict[str, str]:
    if not cache_file.is_file():
        return {}
    try:
        raw = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    entries = raw.get("entries")
    if not isinstance(entries, dict):
        return {}
    return {
        k: v.strip()
        for k, v in entries.items()
        if isinstance(k, str) and isinstance(v, str) and v.strip()
    }


def _save_tx_cache_atomic(
    cache_file: Path,
    paper_id: str,
    entries: dict[str, str],
) -> None:
    clean_entries = {
        k: v.strip()
        for k, v in entries.items()
        if isinstance(k, str) and isinstance(v, str) and v.strip()
    }
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "paper_id": paper_id,
        "entries": clean_entries,
        "updated_at": utc_now_iso(),
    }
    tmp_path = cache_file.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp_path, cache_file)


def export_download_url(paper_id: str, mode: ExportMode) -> str:
    return f"/api/papers/{paper_id}/export-bilingual/download?mode={mode}"


def validate_export_mode(mode: str) -> ExportMode:
    if mode not in _VALID_MODES:
        raise ValueError("不支持的导出模式，仅支持 side_by_side 或 translated_only")
    return mode  # type: ignore[return-value]


@lru_cache(maxsize=1)
def discover_cjk_font_path() -> str | None:
    """Discover a usable local CJK font file across macOS and Linux."""
    env_font = (os.getenv("PAPERREADER_CJK_FONT_PATH") or "").strip()
    candidates = ([env_font] if env_font else []) + list(_CJK_FONT_CANDIDATES)
    for path in candidates:
        if not path or not os.path.isfile(path):
            continue
        try:
            font = pymupdf.Font(fontfile=path)
            if font.glyph_count > 1000:
                return path
        except Exception:
            continue
    return None


def _int_color_to_rgb(raw_color: Any) -> tuple[float, float, float]:
    if not isinstance(raw_color, int):
        return (0.11, 0.10, 0.09)
    r = ((raw_color >> 16) & 255) / 255.0
    g = ((raw_color >> 8) & 255) / 255.0
    b = (raw_color & 255) / 255.0
    # Avoid near-white text on white overlay background.
    if r > 0.85 and g > 0.85 and b > 0.85:
        return (0.11, 0.10, 0.09)
    return (r, g, b)


def _join_block_lines(lines: list[str]) -> str:
    merged = ""
    for raw_line in lines:
        line = re.sub(r"[ \t]+", " ", raw_line).strip()
        if not line:
            continue
        if not merged:
            merged = line
            continue
        # Rejoin soft hyphenated English words split across PDF lines.
        if (
            merged.endswith("-")
            and len(merged) >= 2
            and merged[-2].isalpha()
            and line[0].islower()
        ):
            merged = merged[:-1] + line
        else:
            merged = f"{merged} {line}"
    return merged.strip()


def should_translate_text_block(
    *,
    text: str,
    bbox: tuple[float, float, float, float],
    page_rect: pymupdf.Rect,
    avg_fontsize: float,
    math_char_ratio: float = 0.0,
) -> bool:
    """Decide whether a PDF text block is translatable prose vs protected formula/label/page number."""
    cleaned = text.strip()
    if len(cleaned) < 3:
        return False

    x0, y0, x1, y1 = bbox
    width = x1 - x0
    height = y1 - y0
    if width < 12.0 or height < 6.0:
        return False

    # Protect tiny superscripts / footnotes / axis ticks.
    if avg_fontsize < 6.5:
        return False

    # Protect page numbers, short numeric tokens, and pure numeric table cells.
    if _PAGE_LABEL_RE.match(cleaned) or _PURE_NUMERIC_RE.match(cleaned):
        return False

    # Protect very short header/footer strips (e.g. arXiv stamp, running short page numbers).
    page_h = max(page_rect.height, 1.0)
    if (y1 <= page_h * 0.05 or y0 >= page_h * 0.95) and len(cleaned) < 28:
        return False

    non_space = "".join(cleaned.split())
    if not non_space:
        return False

    # Skip blocks that are already primarily Chinese.
    zh_count = len(_ZH_CHAR_RE.findall(non_space))
    if zh_count / len(non_space) >= 0.35:
        return False

    # Skip pure/short symbol fragments with fewer than 2 multi-letter English words.
    en_words = _EN_WORD_RE.findall(cleaned)
    if len(en_words) < 2:
        return False

    # Skip dense numeric/table rows where digits + separators dominate.
    digit_punct_count = sum(1 for ch in non_space if ch.isdigit() or ch in ".,:%+-–—/()[]")
    if digit_punct_count / len(non_space) > 0.55 and len(en_words) < 4:
        return False

    # Protect explicit LaTeX commands.
    if _LATEX_CMD_RE.search(cleaned):
        return False

    # Protect math-font-heavy spans.
    if math_char_ratio >= 0.45 and len(en_words) < 6:
        return False

    # Protect equations & math-symbol-dense blocks.
    math_sym_count = sum(
        1 for ch in non_space if ch in _MATH_SYMBOLS or ord(ch) in _GREEK_RANGE
    )
    math_ratio = math_sym_count / len(non_space)
    natural_words = [
        w for w in _NATURAL_WORD_RE.findall(cleaned) if w.lower() not in _MATH_FUNC_WORDS
    ]
    if math_ratio >= 0.12 and len(cleaned) < 180 and len(natural_words) < 4:
        return False

    has_eq_op = any(op in cleaned for op in ("=", "≈", "≤", "≥", "∑", "∫", "∏", "→", "⇒"))
    if has_eq_op and len(cleaned) < 140 and len(natural_words) < 4:
        return False

    return True


def extract_translatable_blocks(page: pymupdf.Page) -> list[TextBlockCandidate]:
    """Extract ordered translatable prose blocks from a single PyMuPDF page."""
    raw = page.get_text("dict", sort=True)
    page_rect = page.rect
    candidates: list[TextBlockCandidate] = []

    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue

        lines = block.get("lines") or []
        line_texts: list[str] = []
        total_chars = 0
        weighted_size = 0.0
        math_font_chars = 0
        primary_color: tuple[float, float, float] = (0.11, 0.10, 0.09)
        max_color_chars = -1

        for line in lines:
            span_pieces: list[str] = []
            for span in line.get("spans") or []:
                span_text = str(span.get("text") or "")
                if not span_text:
                    continue
                span_pieces.append(span_text)
                stripped = span_text.strip()
                if not stripped:
                    continue
                n_chars = len(stripped)
                size = float(span.get("size") or 10.0)
                total_chars += n_chars
                weighted_size += size * n_chars

                font_lower = str(span.get("font") or "").lower()
                if any(hint in font_lower for hint in _MATH_FONT_HINTS):
                    math_font_chars += n_chars

                if n_chars > max_color_chars:
                    max_color_chars = n_chars
                    primary_color = _int_color_to_rgb(span.get("color"))

            joined_line = "".join(span_pieces).strip()
            if joined_line:
                line_texts.append(joined_line)

        if total_chars == 0:
            continue

        merged_text = _join_block_lines(line_texts)
        avg_size = weighted_size / total_chars
        math_ratio = math_font_chars / total_chars
        raw_bbox = block.get("bbox")
        if not raw_bbox or len(raw_bbox) != 4:
            continue
        bbox = (
            float(raw_bbox[0]),
            float(raw_bbox[1]),
            float(raw_bbox[2]),
            float(raw_bbox[3]),
        )

        if should_translate_text_block(
            text=merged_text,
            bbox=bbox,
            page_rect=page_rect,
            avg_fontsize=avg_size,
            math_char_ratio=math_ratio,
        ):
            candidates.append(
                TextBlockCandidate(
                    bbox=bbox,
                    text=merged_text,
                    fontsize=avg_size,
                    color=primary_color,
                )
            )

    return candidates


def _compute_safe_target_rect(
    idx: int,
    blocks: list[TextBlockCandidate],
    page_rect: pymupdf.Rect,
) -> pymupdf.Rect:
    block = blocks[idx]
    x0, y0, x1, y1 = block.bbox
    rect = pymupdf.Rect(
        max(page_rect.x0 + 2.0, x0 - 1.0),
        max(page_rect.y0 + 2.0, y0 - 0.5),
        min(page_rect.x1 - 2.0, x1 + 1.0),
        min(page_rect.y1 - 2.0, y1 + 0.5),
    )

    # Allow slight downward breathing room (up to 4.5pt) if it does not collide with another block below.
    extra_bottom = min(block.fontsize * 0.45, 4.5)
    max_y1 = min(page_rect.y1 - 2.0, rect.y1 + extra_bottom)
    for other_idx, other in enumerate(blocks):
        if other_idx == idx:
            continue
        ox0, oy0, ox1, _oy1 = other.bbox
        horizontal_overlap = min(rect.x1, ox1) - max(rect.x0, ox0) > 2.0
        if horizontal_overlap and oy0 >= rect.y1 - 1.0:
            max_y1 = min(max_y1, max(rect.y1, oy0 - 1.5))

    return pymupdf.Rect(rect.x0, rect.y0, rect.x1, max_y1)


def _insert_fitted_chinese_text(
    page: pymupdf.Page,
    rect: pymupdf.Rect,
    text: str,
    *,
    base_fontsize: float,
    color: tuple[float, float, float],
    font_path: str | None,
) -> None:
    cleaned = text.strip()
    if not cleaned:
        return

    fontname = "cjk_body" if font_path else "china-s"
    kwargs: dict[str, Any] = {
        "fontname": fontname,
        "color": color,
        "lineheight": 1.15,
        "align": pymupdf.TEXT_ALIGN_LEFT,
        "overlay": True,
    }
    if font_path:
        kwargs["fontfile"] = font_path

    start_size = max(5.5, min(base_fontsize, 22.0))
    min_size = 5.0

    size = start_size
    while size >= min_size - 0.01:
        rc = page.insert_textbox(rect, cleaned, fontsize=round(size, 2), **kwargs)
        if rc >= 0:
            return
        step = 0.75 if size > 11.0 else 0.5
        size -= step

    # Extreme fallback: progressively trim with ellipsis so text always renders cleanly inside bbox.
    max_len = len(cleaned)
    while max_len > 8:
        max_len = max(8, int(max_len * 0.82))
        trimmed = cleaned[:max_len].rstrip() + "…"
        rc = page.insert_textbox(rect, trimmed, fontsize=min_size, **kwargs)
        if rc >= 0:
            return


def apply_page_translations(
    page: pymupdf.Page,
    blocks: list[TextBlockCandidate],
    translations: list[str],
    *,
    font_path: str | None,
) -> None:
    """Erase original prose blocks (preserving images/graphics/formulas) and render Chinese text."""
    if not blocks:
        return

    page_rect = page.rect
    active_items: list[tuple[int, TextBlockCandidate, str]] = []
    for idx, (block, zh) in enumerate(zip(blocks, translations)):
        cleaned = (zh or "").strip()
        if not cleaned:
            continue
        active_items.append((idx, block, cleaned))

    if not active_items:
        return

    # 1. Selectively redact only translated text blocks; keep images & vector drawings intact.
    for _idx, block, _zh in active_items:
        x0, y0, x1, y1 = block.bbox
        redact_rect = pymupdf.Rect(
            max(page_rect.x0, x0 - 0.5),
            max(page_rect.y0, y0 - 0.5),
            min(page_rect.x1, x1 + 0.5),
            min(page_rect.y1, y1 + 0.5),
        )
        page.add_redact_annot(redact_rect, fill=(1, 1, 1))

    page.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_NONE,
        graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
    )

    # 2. Write auto-fitted Chinese translations into the original bounding boxes.
    for idx, block, zh in active_items:
        target_rect = _compute_safe_target_rect(idx, blocks, page_rect)
        _insert_fitted_chinese_text(
            page,
            target_rect,
            zh,
            base_fontsize=block.fontsize,
            color=block.color,
            font_path=font_path,
        )


def _extract_json_array(raw_text: str) -> list[str] | None:
    cleaned = raw_text.strip()
    fence = _CODE_FENCE_RE.search(cleaned)
    if fence:
        cleaned = fence.group(1).strip()

    candidates = [cleaned]
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start != -1 and end > start:
        candidates.append(cleaned[start : end + 1])

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, list) and all(isinstance(item, str) for item in parsed):
            return [item.strip() for item in parsed]
    return None


def _is_fatal_llm_error(exc: LLMServiceError) -> bool:
    """Errors that indicate invalid config/credentials and should abort the job immediately."""
    return exc.code in ("auth_error", "client_error")


async def _call_llm_with_retry(
    llm_client: LLMClient,
    *,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
    max_retries: int = _LLM_MAX_RETRIES,
) -> str:
    current_max_tokens = max_tokens
    for attempt in range(max_retries + 1):
        try:
            return (
                await llm_client.chat_completion(
                    messages=messages,
                    temperature=temperature,
                    max_tokens=current_max_tokens,
                )
            ).strip()
        except LLMServiceError as exc:
            if not exc.retryable or attempt >= max_retries:
                raise
            if exc.code == "length_truncated":
                current_max_tokens = min(
                    _MAX_OUTPUT_TOKENS_CAP,
                    max(current_max_tokens * 2, _BATCH_MIN_MAX_TOKENS),
                )
            delay = _RETRY_BASE_DELAY_SECONDS * (2**attempt)
            logger.warning(
                "LLM translation call failed on attempt %d/%d (code=%s): %s; retrying in %.2fs",
                attempt + 1,
                max_retries + 1,
                exc.code,
                exc,
                delay,
            )
            if delay > 0:
                await asyncio.sleep(delay)
    raise LLMServiceError("模型返回了空内容，请稍后重试", code="empty_response", retryable=True)


async def _translate_single_segment(
    llm_client: LLMClient,
    text: str,
    paper_title: str,
) -> str:
    messages = [
        {
            "role": "system",
            "content": (
                "你是学术论文翻译专家。请将给定英文学术段落精准翻译为简洁、自然的简体中文，"
                "适合排版回原论文段落框内。保留关键专业术语、数学符号与引用编号（如 [1]），"
                "只输出译文，不要任何解释或前后缀。"
            ),
        },
        {
            "role": "user",
            "content": f"论文标题：{paper_title}\n\n待翻译文本：\n{text}",
        },
    ]
    max_tokens = min(
        _MAX_OUTPUT_TOKENS_CAP,
        max(_SINGLE_MIN_MAX_TOKENS, len(text) * 2),
    )
    return await _call_llm_with_retry(
        llm_client,
        messages=messages,
        temperature=0.1,
        max_tokens=max_tokens,
        max_retries=_LLM_MAX_RETRIES,
    )


async def _translate_single_with_fallback(
    llm_client: LLMClient,
    text: str,
    paper_title: str,
) -> tuple[str, bool]:
    """Translate a single segment; on non-fatal failure after retries, fall back to original text."""
    try:
        translated = await _translate_single_segment(llm_client, text, paper_title)
        if translated.strip():
            return translated.strip(), False
        logger.warning("Single-segment translation returned empty string; keeping original text.")
        return "", True
    except LLMServiceError as exc:
        if _is_fatal_llm_error(exc):
            raise
        logger.warning(
            "Single-segment translation failed after retries (code=%s, finish_reason=%s): %s; "
            "keeping original text.",
            exc.code,
            exc.finish_reason,
            exc,
        )
        return "", True


async def translate_segments_with_llm_detailed(
    llm_client: LLMClient,
    segments: list[str],
    paper_title: str,
) -> tuple[list[str], int]:
    """Batch-translate prose blocks with retry, split-batch downgrade, and per-segment fallback."""
    if not segments:
        return [], 0

    async def flush_batch(items: list[str]) -> tuple[list[str], int]:
        if len(items) == 1:
            zh, fell_back = await _translate_single_with_fallback(
                llm_client, items[0], paper_title
            )
            return [zh], (1 if fell_back else 0)

        payload_json = json.dumps(items, ensure_ascii=False)
        messages = [
            {
                "role": "system",
                "content": (
                    "你是学术论文翻译专家。输入是一个包含英文学术段落的 JSON 字符串数组。"
                    "请逐条将其精准、简洁地翻译为简体中文（控制措辞精炼以适配原 PDF 版式），"
                    "保留数学符号、专有名词缩写与引用标记（如 [1]）。"
                    "你必须且只能输出一个合法的 JSON 字符串数组，元素个数与顺序必须与输入完全一致，"
                    "禁止输出多余解释或 Markdown 说明。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"论文标题：{paper_title}\n"
                    f"请翻译以下 {len(items)} 个段落并严格返回长度为 {len(items)} 的 JSON 数组：\n"
                    f"{payload_json}"
                ),
            },
        ]
        batch_max_tokens = min(
            _MAX_OUTPUT_TOKENS_CAP,
            max(_BATCH_MIN_MAX_TOKENS, sum(len(item) for item in items) * 2),
        )
        try:
            raw = await _call_llm_with_retry(
                llm_client,
                messages=messages,
                temperature=0.1,
                max_tokens=batch_max_tokens,
                max_retries=_BATCH_MAX_RETRIES,
            )
            parsed = _extract_json_array(raw)
            if parsed is not None and len(parsed) == len(items) and all(parsed):
                return parsed, 0
            logger.warning(
                "Batch translation (%d items) returned mismatched/unparseable JSON; downgrading.",
                len(items),
            )
        except LLMServiceError as exc:
            if _is_fatal_llm_error(exc):
                raise
            logger.warning(
                "Batch translation (%d items) failed (code=%s): %s; downgrading to smaller chunks.",
                len(items),
                exc.code,
                exc,
            )

        # Split larger batches in half to isolate problematic blocks; fall back to single-segment for pairs.
        if len(items) > 2:
            mid = len(items) // 2
            left_out, left_fb = await flush_batch(items[:mid])
            right_out, right_fb = await flush_batch(items[mid:])
            return left_out + right_out, left_fb + right_fb

        fallback_out: list[str] = []
        fallback_count = 0
        for item in items:
            zh, fell_back = await _translate_single_with_fallback(
                llm_client, item, paper_title
            )
            fallback_out.append(zh)
            if fell_back:
                fallback_count += 1
        return fallback_out, fallback_count

    results: list[str] = []
    total_fallbacks = 0
    batch: list[str] = []
    batch_chars = 0

    for seg in segments:
        if batch and (len(batch) >= _BATCH_MAX_ITEMS or batch_chars + len(seg) > _BATCH_MAX_CHARS):
            out, fb = await flush_batch(batch)
            results.extend(out)
            total_fallbacks += fb
            batch = []
            batch_chars = 0
        batch.append(seg)
        batch_chars += len(seg)

    if batch:
        out, fb = await flush_batch(batch)
        results.extend(out)
        total_fallbacks += fb

    return results, total_fallbacks


async def translate_segments_with_llm(
    llm_client: LLMClient,
    segments: list[str],
    paper_title: str,
) -> list[str]:
    """Batch-translate prose blocks via JSON array with retry and per-segment fallback."""
    translations, _fallbacks = await translate_segments_with_llm_detailed(
        llm_client, segments, paper_title
    )
    return translations


def _build_download_filename(title: str | None, paper_id: str, mode: ExportMode) -> str:
    suffix = "bilingual" if mode == "side_by_side" else "translated"
    ascii_slug = re.sub(r"[^A-Za-z0-9]+", "_", (title or "").strip()).strip("_")
    if len(ascii_slug) >= 4:
        return f"{ascii_slug[:60]}_{suffix}.pdf"
    return f"{paper_id}_{suffix}.pdf"


def _save_final_pdf(
    src_doc: pymupdf.Document,
    translated_doc: pymupdf.Document,
    page_count: int,
    mode: ExportMode,
    output_path: Path,
) -> None:
    try:
        translated_doc.subset_fonts()
    except Exception:
        pass

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".pdf.tmp")

    if mode == "translated_only":
        out_doc = pymupdf.open()
        try:
            out_doc.insert_pdf(translated_doc, from_page=0, to_page=page_count - 1)
            out_doc.save(str(tmp_path), garbage=3, deflate=True)
        finally:
            out_doc.close()
    else:
        out_doc = pymupdf.open()
        try:
            for idx in range(page_count):
                orig_rect = src_doc[idx].rect
                w, h = orig_rect.width, orig_rect.height
                new_page = out_doc.new_page(width=w * 2.0, height=h)
                new_page.show_pdf_page(pymupdf.Rect(0, 0, w, h), src_doc, idx)
                new_page.show_pdf_page(pymupdf.Rect(w, 0, w * 2.0, h), translated_doc, idx)
                new_page.draw_line(
                    pymupdf.Point(w, 0),
                    pymupdf.Point(w, h),
                    color=(0.88, 0.86, 0.83),
                    width=0.5,
                )
            out_doc.save(str(tmp_path), garbage=3, deflate=True)
        finally:
            out_doc.close()

    os.replace(tmp_path, output_path)


class BilingualExportService:
    """Async layout-preserving bilingual PDF export service with local caching."""

    def __init__(
        self,
        *,
        db: Database,
        settings: Settings,
        llm_client: LLMClient,
        translate_fn: TranslateBatchFn | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.llm_client = llm_client
        self.translate_fn = translate_fn
        self._jobs: dict[tuple[str, ExportMode], dict[str, Any]] = {}
        self._tasks: dict[tuple[str, ExportMode], asyncio.Task[Any]] = {}

    def _load_paper(self, paper_id: str) -> dict[str, Any]:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if row is None:
            raise LookupError("Paper not found")
        return serialize_paper_row(row)

    def _idle_status(self, mode: ExportMode) -> dict[str, Any]:
        return {
            "job_id": None,
            "status": "idle",
            "progress": 0,
            "current_page": 0,
            "total_pages": 0,
            "mode": mode,
            "cached": False,
            "error": None,
            "warning": None,
            "download_url": None,
            "updated_at": None,
        }

    def _public_status(self, record: dict[str, Any], *, cached: bool) -> dict[str, Any]:
        return {
            "job_id": record.get("job_id"),
            "status": record.get("status", "idle"),
            "progress": int(record.get("progress") or 0),
            "current_page": int(record.get("current_page") or 0),
            "total_pages": int(record.get("total_pages") or 0),
            "mode": record.get("mode", "side_by_side"),
            "cached": cached,
            "error": record.get("error"),
            "warning": record.get("warning"),
            "download_url": record.get("download_url"),
            "updated_at": record.get("updated_at"),
        }

    def _write_meta(self, paper_id: str, mode: ExportMode, payload: dict[str, Any]) -> None:
        meta_file = export_meta_path(self.settings.resolved_cache_dir, paper_id, mode)
        meta_file.parent.mkdir(parents=True, exist_ok=True)
        meta_file.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _read_meta(self, paper_id: str, mode: ExportMode) -> dict[str, Any] | None:
        meta_file = export_meta_path(self.settings.resolved_cache_dir, paper_id, mode)
        if not meta_file.is_file():
            return None
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        return data

    def _get_valid_cached_meta(
        self,
        paper: dict[str, Any],
        mode: ExportMode,
        *,
        max_pages: int | None = None,
    ) -> dict[str, Any] | None:
        paper_id = str(paper["id"])
        meta = self._read_meta(paper_id, mode)
        if not meta or meta.get("status") != "completed":
            return None

        pdf_out = export_pdf_path(self.settings.resolved_exports_dir, paper_id, mode)
        if not pdf_out.is_file():
            return None

        src_pdf_str = paper.get("pdf_path")
        if src_pdf_str and Path(src_pdf_str).is_file():
            src_mtime = Path(src_pdf_str).stat().st_mtime
            if meta.get("pdf_mtime") is not None and meta.get("pdf_mtime") != src_mtime:
                return None

        if max_pages is not None and meta.get("requested_max_pages") != max_pages:
            return None

        return meta

    def get_status(self, paper_id: str, mode: str = "side_by_side") -> dict[str, Any]:
        resolved_mode = validate_export_mode(mode)
        paper = self._load_paper(paper_id)
        key = (paper_id, resolved_mode)

        in_mem = self._jobs.get(key)
        task = self._tasks.get(key)
        if in_mem is not None and task is not None and not task.done():
            return self._public_status(in_mem, cached=False)

        cached_meta = self._get_valid_cached_meta(paper, resolved_mode)
        if cached_meta is not None:
            return self._public_status(cached_meta, cached=True)

        meta = self._read_meta(paper_id, resolved_mode)
        if meta and meta.get("status") == "failed":
            return self._public_status(meta, cached=False)

        if in_mem is not None and in_mem.get("status") in ("completed", "failed"):
            is_cached = (
                in_mem.get("status") == "completed"
                and export_pdf_path(self.settings.resolved_exports_dir, paper_id, resolved_mode).is_file()
            )
            if in_mem.get("status") == "failed" or is_cached:
                return self._public_status(in_mem, cached=is_cached)

        return self._idle_status(resolved_mode)

    async def start_export(
        self,
        paper_id: str,
        *,
        mode: str = "side_by_side",
        refresh: bool = False,
        max_pages: int | None = None,
    ) -> dict[str, Any]:
        resolved_mode = validate_export_mode(mode)
        paper = self._load_paper(paper_id)

        pdf_path_str = paper.get("pdf_path")
        if not pdf_path_str or not Path(pdf_path_str).is_file():
            raise ValueError("该论文尚未关联本地 PDF，请先获取或上传 PDF")

        src_pdf_path = Path(pdf_path_str)
        key = (paper_id, resolved_mode)

        if not refresh:
            cached_meta = self._get_valid_cached_meta(paper, resolved_mode, max_pages=max_pages)
            if cached_meta is not None:
                return self._public_status(cached_meta, cached=True)

            existing_task = self._tasks.get(key)
            existing_job = self._jobs.get(key)
            if existing_task is not None and not existing_task.done() and existing_job is not None:
                return self._public_status(existing_job, cached=False)

        # Validate LLM API key upfront unless a custom translate_fn was injected.
        if self.translate_fn is None:
            cfg = self.llm_client.settings_store.get()
            if not cfg.api_key.strip():
                raise LLMNotConfiguredError("请先在设置中配置 API Key")

        def _inspect_source() -> tuple[int, float]:
            doc = pymupdf.open(str(src_pdf_path))
            try:
                count = len(doc)
            finally:
                doc.close()
            return count, src_pdf_path.stat().st_mtime

        source_pages, pdf_mtime = await asyncio.to_thread(_inspect_source)
        if source_pages <= 0:
            raise ValueError("PDF 文件不包含任何页面")

        target_pages = min(source_pages, max_pages) if max_pages is not None else source_pages

        # Cancel an existing task if user explicitly requested refresh while running.
        prev_task = self._tasks.get(key)
        if prev_task is not None and not prev_task.done():
            prev_task.cancel()

        # Clear persisted segment translation cache only on explicit refresh.
        if refresh:
            tx_cache_file = export_tx_cache_path(self.settings.resolved_cache_dir, paper_id)
            try:
                if tx_cache_file.is_file():
                    tx_cache_file.unlink()
            except OSError:
                pass

        job_id = new_id("exp")
        job_record: dict[str, Any] = {
            "job_id": job_id,
            "paper_id": paper_id,
            "status": "queued",
            "progress": 0,
            "current_page": 0,
            "total_pages": target_pages,
            "mode": resolved_mode,
            "cached": False,
            "error": None,
            "warning": None,
            "download_url": None,
            "pdf_mtime": pdf_mtime,
            "requested_max_pages": max_pages,
            "updated_at": utc_now_iso(),
        }
        self._jobs[key] = job_record
        self._write_meta(paper_id, resolved_mode, job_record)

        task = asyncio.create_task(
            self._run_export_job(
                paper=paper,
                src_pdf_path=src_pdf_path,
                mode=resolved_mode,
                target_pages=target_pages,
                job_record=job_record,
            )
        )
        self._tasks[key] = task
        return self._public_status(job_record, cached=False)

    def _current_cache_model(self) -> str:
        if self.translate_fn is not None:
            return "__custom__"
        return self.llm_client.settings_store.get().model.strip() or "default"

    async def _translate_segments_with_cache(
        self,
        segments: list[str],
        paper_title: str,
        tx_cache: dict[str, str],
        model_key: str,
    ) -> tuple[list[str], int, bool]:
        if not segments:
            return [], 0, False

        resolved: list[str] = [""] * len(segments)
        missing_indices: list[int] = []
        missing_segments: list[str] = []

        for idx, seg in enumerate(segments):
            cache_key = _translation_cache_key(model_key, seg)
            cached_val = tx_cache.get(cache_key)
            if cached_val:
                resolved[idx] = cached_val
            else:
                missing_indices.append(idx)
                missing_segments.append(seg)

        if not missing_segments:
            return resolved, 0, False

        if self.translate_fn is not None:
            translated = await self.translate_fn(missing_segments, paper_title)
            if len(translated) != len(missing_segments):
                raise RuntimeError("自定义翻译函数返回的译文数量与输入段数不一致")
            fallback_count = 0
            clean_translated: list[str] = []
            for item in translated:
                cleaned = (item or "").strip() if isinstance(item, str) else ""
                if not cleaned:
                    fallback_count += 1
                clean_translated.append(cleaned)
        else:
            clean_translated, fallback_count = await translate_segments_with_llm_detailed(
                self.llm_client,
                missing_segments,
                paper_title,
            )

        cache_dirty = False
        for idx, seg, zh in zip(missing_indices, missing_segments, clean_translated):
            resolved[idx] = zh
            if zh:
                tx_cache[_translation_cache_key(model_key, seg)] = zh
                cache_dirty = True

        return resolved, fallback_count, cache_dirty

    async def _run_export_job(
        self,
        *,
        paper: dict[str, Any],
        src_pdf_path: Path,
        mode: ExportMode,
        target_pages: int,
        job_record: dict[str, Any],
    ) -> None:
        paper_id = str(paper["id"])
        paper_title = str(paper.get("title") or paper_id)
        output_path = export_pdf_path(self.settings.resolved_exports_dir, paper_id, mode)
        tx_cache_file = export_tx_cache_path(self.settings.resolved_cache_dir, paper_id)
        font_path = discover_cjk_font_path()
        model_key = self._current_cache_model()
        tx_cache = await asyncio.to_thread(_load_tx_cache, tx_cache_file)
        total_fallbacks = 0

        src_doc: pymupdf.Document | None = None
        translated_doc: pymupdf.Document | None = None
        try:
            job_record["status"] = "running"
            job_record["updated_at"] = utc_now_iso()

            def _open_docs() -> tuple[pymupdf.Document, pymupdf.Document]:
                return pymupdf.open(str(src_pdf_path)), pymupdf.open(str(src_pdf_path))

            src_doc, translated_doc = await asyncio.to_thread(_open_docs)

            for page_idx in range(target_pages):
                blocks = await asyncio.to_thread(extract_translatable_blocks, translated_doc[page_idx])
                if blocks:
                    segments = [b.text for b in blocks]
                    translations, page_fallbacks, cache_dirty = (
                        await self._translate_segments_with_cache(
                            segments,
                            paper_title,
                            tx_cache,
                            model_key,
                        )
                    )
                    total_fallbacks += page_fallbacks
                    if cache_dirty:
                        await asyncio.to_thread(
                            _save_tx_cache_atomic,
                            tx_cache_file,
                            paper_id,
                            tx_cache,
                        )
                    await asyncio.to_thread(
                        apply_page_translations,
                        translated_doc[page_idx],
                        blocks,
                        translations,
                        font_path=font_path,
                    )

                job_record["current_page"] = page_idx + 1
                job_record["progress"] = min(95, int(((page_idx + 1) / target_pages) * 95))
                job_record["updated_at"] = utc_now_iso()

            await asyncio.to_thread(
                _save_final_pdf,
                src_doc,
                translated_doc,
                target_pages,
                mode,
                output_path,
            )

            job_record["status"] = "completed"
            job_record["progress"] = 100
            job_record["current_page"] = target_pages
            job_record["error"] = None
            job_record["warning"] = (
                f"有 {total_fallbacks} 处段落翻译为空，已保留原文"
                if total_fallbacks > 0
                else None
            )
            job_record["download_url"] = export_download_url(paper_id, mode)
            job_record["updated_at"] = utc_now_iso()
            self._write_meta(paper_id, mode, job_record)

        except asyncio.CancelledError:
            raise
        except (LLMNotConfiguredError, LLMServiceError, ValueError) as exc:
            job_record["status"] = "failed"
            job_record["error"] = str(exc)
            job_record["warning"] = None
            job_record["download_url"] = None
            job_record["updated_at"] = utc_now_iso()
            self._write_meta(paper_id, mode, job_record)
        except Exception as exc:
            job_record["status"] = "failed"
            job_record["error"] = f"双语 PDF 导出失败：{exc}"
            job_record["warning"] = None
            job_record["download_url"] = None
            job_record["updated_at"] = utc_now_iso()
            self._write_meta(paper_id, mode, job_record)
        finally:
            if src_doc is not None:
                try:
                    src_doc.close()
                except Exception:
                    pass
            if translated_doc is not None:
                try:
                    translated_doc.close()
                except Exception:
                    pass

    def get_download_info(self, paper_id: str, mode: str = "side_by_side") -> tuple[Path, str]:
        resolved_mode = validate_export_mode(mode)
        paper = self._load_paper(paper_id)
        pdf_file = export_pdf_path(self.settings.resolved_exports_dir, paper_id, resolved_mode)
        if not pdf_file.is_file():
            raise FileNotFoundError("尚未生成双语 PDF，请先发起导出")
        filename = _build_download_filename(paper.get("title"), paper_id, resolved_mode)
        return pdf_file, filename

    async def shutdown(self) -> None:
        tasks = [task for task in self._tasks.values() if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
