from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

import pymupdf

from app.config import Settings
from app.db import Database, serialize_paper_row
from app.services.pdf_service import sanitize_utf8_text

_FIGURE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_CAPTION_STRONG_RE = re.compile(
    r"^(?:Figure|Fig\.?)\s+(\d+)\s*(?:[:.\-—–])\s*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_CAPTION_WEAK_RE = re.compile(
    r"^(?:Figure|Fig\.?)\s+(\d+)(?:\s+(.*))?$",
    re.IGNORECASE | re.DOTALL,
)
_OTHER_FLOAT_START_RE = re.compile(
    r"^(?:Figure|Fig\.?|Table|Tab\.?|Algorithm|Alg\.?|Listing)\s+\d+\b",
    re.IGNORECASE,
)
_SECTION_HEADING_RE = re.compile(
    r"^(?:Abstract\b|\d+(?:\.\d+)*\.?\s+[A-Z]|Appendix\b|References\b|Acknowledgm?ents?\b)"
)
_EMAIL_OR_URL_RE = re.compile(
    r"(?:[\w.+\-}]@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|mailto:|https?://|www\.[A-Za-z0-9.-]+\.[A-Za-z]{2,}|github\.com/)",
    re.IGNORECASE,
)
_AFFILIATION_RE = re.compile(
    r"\b(?:university|institute|department|college|school|laboratory|academy|correspond\w*|affiliation|key\s+lab|research\s+center|research\s+centre|polytechnic)\b",
    re.IGNORECASE,
)
_PURE_PAGE_NUM_RE = re.compile(r"^\d{1,4}$")
_ARXIV_STAMP_RE = re.compile(r"\barXiv:\s*\d{4}\.\d{4,5}", re.IGNORECASE)
_BODY_REF_VERBS = frozenset(
    {
        "shows",
        "show",
        "illustrates",
        "illustrate",
        "presents",
        "present",
        "compares",
        "compare",
        "demonstrates",
        "demonstrate",
        "depicts",
        "depict",
        "summarizes",
        "summarize",
        "indicates",
        "indicate",
        "reports",
        "report",
        "plots",
        "plot",
        "gives",
        "give",
        "lists",
        "list",
        "displays",
        "display",
        "highlights",
        "highlight",
        "is",
        "are",
        "was",
        "were",
        "can",
        "may",
        "will",
        "and",
        "or",
        "to",
        "of",
        "in",
        "for",
        "as",
        "with",
        "on",
        "at",
        "from",
        "by",
    }
)

_EXTRACTOR_VERSION = 2
_DEFAULT_ZOOM = 2.0
_MAX_IMAGE_SIDE_PX = 1800
_CROP_PADDING_PT = 6.0
_MIN_FIGURE_WIDTH_PT = 70.0
_MIN_FIGURE_HEIGHT_PT = 36.0
_MIN_CLUSTER_AREA_PT2 = 2500.0


def is_valid_figure_id(figure_id: str) -> bool:
    return bool(figure_id and _FIGURE_ID_RE.match(figure_id))


def figures_cache_dir(cache_dir: Path, paper_id: str) -> Path:
    return cache_dir / "figures" / paper_id


def invalidate_figures_cache(cache_dir: Path, paper_id: str) -> None:
    target = figures_cache_dir(cache_dir, paper_id)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)


def _clean_block_text(raw: str) -> str:
    text = sanitize_utf8_text(raw).replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"-\n([a-z])", r"\1", text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return " ".join(line for line in lines if line).strip()


def _parse_caption_start(text: str) -> tuple[int, str] | None:
    cleaned = text.strip()
    if not cleaned:
        return None

    m = _CAPTION_STRONG_RE.match(cleaned)
    if m:
        num = int(m.group(1))
        if 1 <= num <= 99:
            return num, cleaned
        return None

    m2 = _CAPTION_WEAK_RE.match(cleaned)
    if not m2:
        return None
    num = int(m2.group(1))
    if not (1 <= num <= 99):
        return None
    rest = (m2.group(2) or "").strip()
    if not rest:
        return num, cleaned
    first_word = re.split(r"[\s,;()]+", rest, maxsplit=1)[0]
    if first_word.lower() in _BODY_REF_VERBS:
        return None
    # Weak match without punctuation must start with an uppercase/title token or CJK
    if not (first_word[0].isupper() or "\u4e00" <= first_word[0] <= "\u9fff" or first_word[0] in "(["):
        return None
    return num, cleaned


def _horiz_overlap_ratio(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    x0 = max(a[0], b[0])
    x1 = min(a[2], b[2])
    if x1 <= x0:
        return 0.0
    min_w = min(a[2] - a[0], b[2] - b[0])
    if min_w <= 1e-3:
        return 0.0
    return (x1 - x0) / min_w


def _rects_touch(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    gap: float,
) -> bool:
    return not (
        a[2] + gap < b[0]
        or b[2] + gap < a[0]
        or a[3] + gap < b[1]
        or b[3] + gap < a[1]
    )


def _union_rect(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _cluster_rects(
    rects: list[tuple[float, float, float, float]],
    *,
    gap: float = 16.0,
) -> list[tuple[float, float, float, float]]:
    if not rects:
        return []
    n = len(rects)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    for i in range(n):
        for j in range(i + 1, n):
            if _rects_touch(rects[i], rects[j], gap):
                union(i, j)

    groups: dict[int, tuple[float, float, float, float]] = {}
    for idx, rect in enumerate(rects):
        root = find(idx)
        if root in groups:
            groups[root] = _union_rect(groups[root], rect)
        else:
            groups[root] = rect

    # Run a second merge pass on group bounding boxes in case merged extents now touch
    merged = list(groups.values())
    changed = True
    while changed and len(merged) > 1:
        changed = False
        next_merged: list[tuple[float, float, float, float]] = []
        used = [False] * len(merged)
        for i in range(len(merged)):
            if used[i]:
                continue
            cur = merged[i]
            used[i] = True
            for j in range(i + 1, len(merged)):
                if not used[j] and _rects_touch(cur, merged[j], gap):
                    cur = _union_rect(cur, merged[j])
                    used[j] = True
                    changed = True
            next_merged.append(cur)
        merged = next_merged

    return merged


def _extract_page_text_blocks(page: pymupdf.Page) -> list[dict[str, Any]]:
    raw_dict = page.get_text("dict") or {}
    items: list[dict[str, Any]] = []
    for blk in raw_dict.get("blocks") or []:
        if blk.get("type") != 0:
            continue
        bbox = blk.get("bbox")
        if not bbox or len(bbox) != 4:
            continue
        x0, y0, x1, y1 = float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])

        line_texts: list[str] = []
        weighted_size_sum = 0.0
        weighted_chars = 0
        max_size = 0.0
        for ln in blk.get("lines") or []:
            spans_text: list[str] = []
            for sp in ln.get("spans") or []:
                s_text = str(sp.get("text") or "")
                if not s_text:
                    continue
                spans_text.append(s_text)
                stripped = s_text.strip()
                if stripped:
                    sz = float(sp.get("size") or 0.0)
                    if sz > 0.0:
                        max_size = max(max_size, sz)
                        n_chars = len(stripped)
                        weighted_size_sum += sz * n_chars
                        weighted_chars += n_chars
            joined_line = "".join(spans_text).strip()
            if joined_line:
                line_texts.append(joined_line)

        if not line_texts:
            continue
        cleaned = _clean_block_text("\n".join(line_texts))
        if not cleaned:
            continue
        avg_size = (weighted_size_sum / weighted_chars) if weighted_chars > 0 else max_size
        word_count = len(cleaned.split())
        items.append(
            {
                "rect": (x0, y0, x1, y1),
                "text": cleaned,
                "lines": len(line_texts),
                "avg_size": avg_size,
                "max_size": max_size,
                "word_count": word_count,
            }
        )
    items.sort(key=lambda b: (round(b["rect"][1], 1), round(b["rect"][0], 1)))
    return items


def _estimate_body_font_size(text_blocks: list[dict[str, Any]]) -> float:
    sizes = [
        float(b["avg_size"])
        for b in text_blocks
        if len(b["text"]) >= 40 and float(b.get("avg_size") or 0.0) >= 6.0
    ]
    if not sizes:
        sizes = [
            float(b["avg_size"])
            for b in text_blocks
            if float(b.get("avg_size") or 0.0) >= 6.0
        ]
    if not sizes:
        return 10.0
    sizes.sort()
    return sizes[len(sizes) // 2]


def _find_page_captions(
    text_blocks: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], set[int]]:
    captions: list[dict[str, Any]] = []
    used_indices: set[int] = set()

    for idx, blk in enumerate(text_blocks):
        if idx in used_indices:
            continue
        parsed = _parse_caption_start(blk["text"])
        if parsed is None:
            continue
        fig_num, cap_text = parsed
        cap_rect = blk["rect"]
        used_indices.add(idx)

        # Merge closely following continuation lines that belong to the same caption.
        for nxt_idx in range(idx + 1, len(text_blocks)):
            if nxt_idx in used_indices:
                continue
            nxt = text_blocks[nxt_idx]
            nr = nxt["rect"]
            v_gap = nr[1] - cap_rect[3]
            if v_gap > 10.0:
                continue
            if v_gap < -4.0:
                continue
            if _OTHER_FLOAT_START_RE.match(nxt["text"]) or _SECTION_HEADING_RE.match(nxt["text"]):
                continue
            overlap = _horiz_overlap_ratio(cap_rect, nr)
            left_aligned = abs(nr[0] - cap_rect[0]) <= 20.0
            if overlap < 0.35 and not left_aligned:
                continue
            merged_rect = _union_rect(cap_rect, nr)
            if (merged_rect[3] - merged_rect[1]) > 145.0:
                continue
            if len(cap_text) + 1 + len(nxt["text"]) > 900:
                continue
            cap_rect = merged_rect
            cap_text = f"{cap_text} {nxt['text']}".strip()
            used_indices.add(nxt_idx)

        captions.append(
            {
                "fig_num": fig_num,
                "caption": cap_text,
                "rect": cap_rect,
            }
        )

    return captions, used_indices


def _is_near_white_color(color: Any) -> bool:
    if not isinstance(color, (tuple, list)) or not color:
        return False
    return all(isinstance(c, (int, float)) and c >= 0.97 for c in color)


def _collect_visual_elements(
    page: pymupdf.Page,
    page_w: float,
    page_h: float,
) -> tuple[list[tuple[float, float, float, float]], list[tuple[float, float, float, float]]]:
    page_area = max(page_w * page_h, 1.0)
    raw_rects: list[tuple[float, float, float, float]] = []

    # 1. Embedded raster images (including small diagram icons)
    try:
        image_infos = page.get_image_info(xrefs=True) or []
    except Exception:
        image_infos = []

    for info in image_infos:
        bbox = info.get("bbox")
        if not bbox or len(bbox) != 4:
            continue
        x0, y0, x1, y1 = (
            max(0.0, float(bbox[0])),
            max(0.0, float(bbox[1])),
            min(page_w, float(bbox[2])),
            min(page_h, float(bbox[3])),
        )
        w, h = x1 - x0, y1 - y0
        area = w * h
        if w < 8.0 or h < 8.0 or area < 64.0:
            continue
        if area > 0.88 * page_area:
            continue
        raw_rects.append((x0, y0, x1, y1))

    # 2. Vector drawings with PDF clip-path scissor clamping so out-of-frame paths
    #    cannot pull a figure's top boundary upward into headers/titles.
    try:
        drawings = page.get_drawings(extended=True) or []
    except Exception:
        try:
            drawings = page.get_drawings() or []
        except Exception:
            drawings = []

    page_box = (0.0, 0.0, page_w, page_h)
    clip_stack: list[tuple[int, tuple[float, float, float, float]]] = []

    def _intersect_box(
        a: tuple[float, float, float, float],
        b: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float] | None:
        ix0 = max(a[0], b[0])
        iy0 = max(a[1], b[1])
        ix1 = min(a[2], b[2])
        iy1 = min(a[3], b[3])
        if ix1 < ix0 or iy1 < iy0:
            return None
        return (ix0, iy0, ix1, iy1)

    for drw in drawings:
        level = int(drw.get("level") or 0)
        while clip_stack and clip_stack[-1][0] >= level:
            clip_stack.pop()

        drw_type = drw.get("type")
        if drw_type == "clip":
            sc = drw.get("scissor")
            if sc is not None:
                sc_box = _intersect_box(
                    (float(sc.x0), float(sc.y0), float(sc.x1), float(sc.y1)),
                    clip_stack[-1][1] if clip_stack else page_box,
                )
                if sc_box is not None:
                    clip_stack.append((level, sc_box))
            continue
        if drw_type == "group":
            continue

        rect = drw.get("rect")
        if rect is None:
            continue
        color = drw.get("color")
        fill = drw.get("fill")
        if color is None and fill is None:
            continue

        raw_box = (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
        clipped = _intersect_box(raw_box, clip_stack[-1][1] if clip_stack else page_box)
        if clipped is None:
            continue

        x0, y0, x1, y1 = clipped
        w, h = x1 - x0, y1 - y0
        if w < 0.5 and h < 0.5:
            continue
        # Filter header/footer rules & decorative bars
        if y1 < page_h * 0.042 or y0 > page_h * 0.958:
            continue
        if y1 < page_h * 0.088 and h < 3.0:
            continue
        # Filter full-page borders/backgrounds
        if w > page_w * 0.92 and h > page_h * 0.88:
            continue
        # Filter large borderless white canvas fills that could bridge separate regions
        if color is None and _is_near_white_color(fill) and (w * h) > 0.40 * page_area:
            continue
        # Filter long thin horizontal/vertical page divider rules
        if w > page_w * 0.42 and h < 3.0:
            continue
        if h > page_h * 0.45 and w < 3.0:
            continue
        raw_rects.append((x0, y0, x1, y1))

    # Tighter gap (10pt) keeps adjacent figure primitives together without bridging
    # typical 15-20pt two-column gutters or distant page decorations.
    clusters = _cluster_rects(raw_rects, gap=10.0)
    filtered: list[tuple[float, float, float, float]] = []
    for r in clusters:
        w = r[2] - r[0]
        h = r[3] - r[1]
        if w >= 55.0 and h >= 30.0 and (w * h) >= _MIN_CLUSTER_AREA_PT2:
            filtered.append(r)
    return filtered, raw_rects


def _collect_visual_clusters(
    page: pymupdf.Page,
    page_w: float,
    page_h: float,
) -> list[tuple[float, float, float, float]]:
    clusters, _ = _collect_visual_elements(page, page_w, page_h)
    return clusters


def _column_bounds_for_caption(
    cap_rect: tuple[float, float, float, float],
    page_w: float,
) -> tuple[float, float]:
    cap_w = cap_rect[2] - cap_rect[0]
    if cap_w < 0.56 * page_w:
        if cap_rect[2] <= 0.56 * page_w:
            return (0.0, 0.53 * page_w)
        if cap_rect[0] >= 0.44 * page_w:
            return (0.47 * page_w, page_w)
    return (0.0, page_w)


def _is_point_inside_any(
    x: float,
    y: float,
    rects: list[tuple[float, float, float, float]],
    *,
    margin: float = 0.0,
) -> bool:
    for r in rects:
        if (r[0] - margin) <= x <= (r[2] + margin) and (r[1] - margin) <= y <= (r[3] + margin):
            return True
    return False


def _is_body_paragraph(
    blk: dict[str, Any],
    col_width: float,
    *,
    body_size: float = 10.0,
) -> bool:
    r = blk["rect"]
    w = r[2] - r[0]
    text_len = len(blk["text"])
    lines = int(blk["lines"])
    avg_size = float(blk.get("avg_size") or body_size)
    word_count = int(blk.get("word_count") or len(blk["text"].split()))

    # Small diagram annotations (noticeably smaller than body font) should stay as labels
    # unless they are very long multi-line paragraphs.
    is_body_scale = avg_size >= body_size * 0.82
    if text_len >= 120 and (lines >= 3 or w >= col_width * 0.58) and (is_body_scale or text_len >= 180):
        return True
    if text_len >= 85 and lines >= 3 and w >= col_width * 0.45 and is_body_scale:
        return True
    # Shorter 1-2 line prose paragraphs at normal body font size (exclude numeric chart/table rows)
    if avg_size >= body_size * 0.88 and w >= col_width * 0.68 and word_count >= 10:
        tokens = blk["text"].split()
        alpha_words = sum(1 for tok in tokens if any(ch.isalpha() for ch in tok) and not any(ch.isdigit() for ch in tok))
        if alpha_words >= 9 and (alpha_words / max(len(tokens), 1)) >= 0.65:
            return True
    return False


def _is_text_barrier(
    blk: dict[str, Any],
    *,
    col_width: float,
    page_w: float,
    page_h: float,
    page_num: int,
    body_size: float,
    visual_clusters: list[tuple[float, float, float, float]],
) -> bool:
    r = blk["rect"]
    w = r[2] - r[0]
    h = r[3] - r[1]
    text = blk["text"]
    text_len = len(text)
    avg_size = float(blk.get("avg_size") or body_size)
    max_size = float(blk.get("max_size") or avg_size)
    word_count = int(blk.get("word_count") or len(text.split()))

    # 1. Running headers, footers, page numbers, and side arXiv stamps
    if r[3] <= page_h * 0.088 and (w >= page_w * 0.20 or text_len >= 18 or _PURE_PAGE_NUM_RE.match(text)):
        return True
    if r[1] >= page_h * 0.915:
        return True
    if _ARXIV_STAMP_RE.search(text):
        return True
    if (r[2] <= page_w * 0.08 or r[0] >= page_w * 0.92) and h > max(w * 3.5, 40.0):
        return True

    # 2. Emails, correspondence links, and URLs are never diagram labels
    if _EMAIL_OR_URL_RE.search(text):
        return True

    # 3. Other float captions (Table / Algorithm / Listing) and section/abstract headings
    if _OTHER_FLOAT_START_RE.match(text):
        return True
    if _SECTION_HEADING_RE.match(text) and avg_size >= body_size * 0.88:
        return True

    # 4. Prominent title headings (large font in upper half of page)
    if max_size >= body_size * 1.25 and text_len >= 8 and r[1] <= page_h * (0.50 if page_num == 1 else 0.40):
        return True

    # 5. First-page front matter: affiliations, centered/wide title & author lines
    if page_num == 1 and r[1] <= page_h * 0.40:
        if _AFFILIATION_RE.search(text) and word_count >= 2:
            return True
        spans_midline = r[0] < page_w * 0.44 and r[2] > page_w * 0.56 and w >= page_w * 0.24
        if spans_midline and avg_size >= body_size * 0.80:
            cx, cy = (r[0] + r[2]) * 0.5, (r[1] + r[3]) * 0.5
            # Guard against diagram sub-captions inside a wide first-page figure
            if not _is_point_inside_any(cx, cy, visual_clusters, margin=2.0):
                has_visual_above = any(
                    cl[3] <= r[1] + 4.0 and (cl[2] - cl[0]) >= page_w * 0.35
                    for cl in visual_clusters
                )
                if not has_visual_above:
                    return True

    # 6. Normal prose paragraphs
    if _is_body_paragraph(blk, col_width, body_size=body_size):
        return True

    return False


def _rect_overlaps_any(
    rect: tuple[float, float, float, float],
    blockers: list[tuple[float, float, float, float]],
    *,
    min_ox: float = 10.0,
    min_oy: float = 3.0,
) -> bool:
    for br in blockers:
        ox = min(rect[2], br[2]) - max(rect[0], br[0])
        oy = min(rect[3], br[3]) - max(rect[1], br[1])
        if ox > min_ox and oy > min_oy:
            return True
    return False


def _has_blocker_between(
    y_top: float,
    y_bottom: float,
    x_span: tuple[float, float],
    blockers: list[tuple[float, float, float, float]],
) -> bool:
    if y_bottom <= y_top + 4.0:
        return False
    for br in blockers:
        # Blocker must lie vertically between y_top and y_bottom and overlap horizontally
        if br[3] <= y_top + 3.0 or br[1] >= y_bottom - 3.0:
            continue
        overlap_x = min(x_span[1], br[2]) - max(x_span[0], br[0])
        if overlap_x > 16.0:
            return True
    return False


def _locate_figure_bbox(
    *,
    cap_rect: tuple[float, float, float, float],
    all_caption_rects: list[tuple[float, float, float, float]],
    text_blocks: list[dict[str, Any]],
    caption_block_indices: set[int],
    visual_clusters: list[tuple[float, float, float, float]],
    page_w: float,
    page_h: float,
    page_num: int = 1,
    raw_visual_rects: list[tuple[float, float, float, float]] | None = None,
) -> tuple[tuple[float, float, float, float], str] | None:
    col_x0, col_x1 = _column_bounds_for_caption(cap_rect, page_w)
    col_w = max(col_x1 - col_x0, 1.0)
    is_single_col = col_w < 0.75 * page_w
    cx0, cy0, cx1, cy1 = cap_rect
    body_size = _estimate_body_font_size(text_blocks)

    barrier_rects: list[tuple[float, float, float, float]] = []
    short_label_rects: list[tuple[float, float, float, float]] = []
    title_bottom_p1 = 0.0
    for idx, blk in enumerate(text_blocks):
        if idx in caption_block_indices:
            continue
        if _is_text_barrier(
            blk,
            col_width=col_w,
            page_w=page_w,
            page_h=page_h,
            page_num=page_num,
            body_size=body_size,
            visual_clusters=visual_clusters,
        ):
            barrier_rects.append(blk["rect"])
            br = blk["rect"]
            if (
                page_num == 1
                and float(blk.get("max_size") or 0.0) >= body_size * 1.25
                and br[1] <= page_h * 0.35
                and (br[2] - br[0]) > (br[3] - br[1])
                and not _ARXIV_STAMP_RE.search(blk["text"])
            ):
                title_bottom_p1 = max(title_bottom_p1, br[3])
        else:
            short_label_rects.append(blk["rect"])

    # On page 1, expand the front-matter zone to also cover short author/org/metadata lines
    # sandwiched below the title or immediately centered underneath the title/author block
    # (e.g., short company affiliations like "Stability AI" / "OpenAI").
    if page_num == 1 and title_bottom_p1 > 0.0:
        front_matter_floor = max(
            (br[3] for br in barrier_rects if br[1] >= title_bottom_p1 - 4.0 and br[3] <= page_h * 0.42),
            default=title_bottom_p1,
        )
        # Iteratively absorb centered non-visual metadata lines directly below front_matter_floor
        short_label_meta = [
            blk for idx, blk in enumerate(text_blocks)
            if idx not in caption_block_indices and blk["rect"] in short_label_rects
        ]
        moved_rects: set[tuple[float, float, float, float]] = set()
        changed_fm = True
        while changed_fm:
            changed_fm = False
            for blk in short_label_meta:
                lr = blk["rect"]
                if lr in moved_rects:
                    continue
                if lr[3] > page_h * 0.42:
                    continue
                cx, cy = (lr[0] + lr[2]) * 0.5, (lr[1] + lr[3]) * 0.5
                if _is_point_inside_any(cx, cy, visual_clusters, margin=2.0):
                    continue
                sandwiched = title_bottom_p1 - 2.0 <= lr[1] and lr[3] <= front_matter_floor + 2.0
                directly_below_centered = (
                    0.0 <= (lr[1] - front_matter_floor) <= 16.0
                    and abs(cx - page_w * 0.5) <= page_w * 0.12
                    and float(blk.get("avg_size") or body_size) >= body_size * 0.85
                    and not any(cl[3] <= lr[1] + 2.0 and (cl[2] - cl[0]) >= page_w * 0.30 for cl in visual_clusters)
                )
                if sandwiched or directly_below_centered:
                    barrier_rects.append(lr)
                    moved_rects.add(lr)
                    front_matter_floor = max(front_matter_floor, lr[3])
                    changed_fm = True
        if moved_rects:
            short_label_rects = [lr for lr in short_label_rects if lr not in moved_rects]

    other_caps = [r for r in all_caption_rects if r != cap_rect]
    blockers = barrier_rects + other_caps

    def _cluster_matches_column(cl: tuple[float, float, float, float]) -> bool:
        cl_w = max(cl[2] - cl[0], 1.0)
        overlap_col = min(col_x1, cl[2]) - max(col_x0, cl[0])
        if is_single_col:
            if overlap_col < min(36.0, cl_w * 0.60):
                return False
            # Do not pull wide cross-column or opposite-column graphics into a single-column figure
            if cl[0] < col_x0 - 24.0 or cl[2] > col_x1 + 24.0:
                return False
            return True
        return overlap_col >= min(40.0, cl_w * 0.35)

    def select_clusters(direction: str) -> tuple[float, float, float, float] | None:
        candidates: list[tuple[float, tuple[float, float, float, float]]] = []
        for cl in visual_clusters:
            if not _cluster_matches_column(cl):
                continue
            if direction == "above":
                if cl[3] > cy0 + 8.0:
                    continue
                dist = max(0.0, cy0 - cl[3])
                if dist > page_h * 0.62:
                    continue
                check_x = (max(col_x0, min(cx0, cl[0])), min(col_x1, max(cx1, cl[2])))
                if _has_blocker_between(cl[3], cy0, check_x, blockers):
                    continue
                candidates.append((dist, cl))
            else:
                if cl[1] < cy1 - 8.0:
                    continue
                dist = max(0.0, cl[1] - cy1)
                if dist > page_h * 0.55:
                    continue
                check_x = (max(col_x0, min(cx0, cl[0])), min(col_x1, max(cx1, cl[2])))
                if _has_blocker_between(cy1, cl[1], check_x, blockers):
                    continue
                candidates.append((dist, cl))

        if not candidates:
            return None

        candidates.sort(key=lambda item: item[0])
        chosen = candidates[0][1]
        remaining = [cl for _, cl in candidates[1:]]

        # Iteratively merge only nearby sub-panels connected horizontally (side-by-side)
        # or vertically (stacked sub-blocks) without crossing any text barrier.
        max_h_gap = 32.0 if is_single_col else page_w * 0.28
        max_v_gap = 48.0
        changed = True
        while changed and remaining:
            changed = False
            next_remaining: list[tuple[float, float, float, float]] = []
            for cl in remaining:
                h_gap = max(0.0, max(chosen[0] - cl[2], cl[0] - chosen[2]))
                v_gap = max(0.0, max(chosen[1] - cl[3], cl[1] - chosen[3]))
                v_overlap = min(chosen[3], cl[3]) - max(chosen[1], cl[1])
                same_band = (v_overlap > 0.0 or v_gap <= 14.0) and h_gap <= max_h_gap
                stacked_aligned = h_gap <= 24.0 and v_gap <= max_v_gap
                if same_band or stacked_aligned:
                    cand_union = _union_rect(chosen, cl)
                    if direction == "above":
                        blocked = _has_blocker_between(
                            cand_union[1], cy0, (cand_union[0], cand_union[2]), blockers
                        ) or _rect_overlaps_any(cand_union, blockers)
                    else:
                        blocked = _has_blocker_between(
                            cy1, cand_union[3], (cand_union[0], cand_union[2]), blockers
                        ) or _rect_overlaps_any(cand_union, blockers)
                    if not blocked:
                        chosen = cand_union
                        changed = True
                        continue
                next_remaining.append(cl)
            remaining = next_remaining

        # Include short diagram labels inside or immediately bordering the visual bbox,
        # strictly staying inside column bounds and outside all text barriers.
        absorbed = [False] * len(short_label_rects)
        changed = True
        while changed:
            changed = False
            for i, lr in enumerate(short_label_rects):
                if absorbed[i]:
                    continue
                if direction == "above" and lr[3] > cy0 - 1.5:
                    continue
                if direction == "below" and lr[1] < cy1 + 1.5:
                    continue
                if is_single_col and (lr[0] < col_x0 - 16.0 or lr[2] > col_x1 + 16.0):
                    continue
                if not _rects_touch(chosen, lr, gap=14.0):
                    continue
                cand_union = _union_rect(chosen, lr)
                if _rect_overlaps_any(cand_union, blockers):
                    continue
                if direction == "above" and _has_blocker_between(
                    cand_union[1], cy0, (cand_union[0], cand_union[2]), blockers
                ):
                    continue
                if direction == "below" and _has_blocker_between(
                    cy1, cand_union[3], (cand_union[0], cand_union[2]), blockers
                ):
                    continue
                chosen = cand_union
                absorbed[i] = True
                changed = True

        # Apply clean padding while strictly clamping against caption and text barriers.
        px0 = max(0.0, chosen[0] - _CROP_PADDING_PT)
        py0 = max(0.0, chosen[1] - _CROP_PADDING_PT)
        px1 = min(page_w, chosen[2] + _CROP_PADDING_PT)
        py1 = min(page_h, chosen[3] + _CROP_PADDING_PT)
        if direction == "above":
            py1 = min(py1, cy0 - 2.0)
            for br in blockers:
                ox = min(px1, br[2]) - max(px0, br[0])
                if ox > 10.0 and br[3] <= chosen[1] + 6.0:
                    py0 = max(py0, br[3] + 3.0)
        else:
            py0 = max(py0, cy1 + 2.0)
            for br in blockers:
                ox = min(px1, br[2]) - max(px0, br[0])
                if ox > 10.0 and br[1] >= chosen[3] - 6.0:
                    py1 = min(py1, br[1] - 3.0)

        if (px1 - px0) < _MIN_FIGURE_WIDTH_PT or (py1 - py0) < _MIN_FIGURE_HEIGHT_PT:
            return None
        return (px0, py0, px1, py1)

    above_bbox = select_clusters("above")
    if above_bbox is not None:
        return above_bbox, "visual_above"

    below_bbox = select_clusters("below")
    if below_bbox is not None:
        return below_bbox, "visual_below"

    # Conservative fallback above caption: strictly bounded below the nearest text barrier
    # (titles, authors, affiliations, emails, headers, prose, other captions).
    header_floor = max(24.0, page_h * 0.08)
    safe_top = header_floor
    for br in blockers:
        overlap_col = min(col_x1, br[2]) - max(col_x0, br[0])
        if overlap_col > 12.0 and br[3] <= cy0 - 4.0:
            safe_top = max(safe_top, br[3] + 4.0)

    avail_h = (cy0 - 4.0) - safe_top
    if avail_h >= 50.0:
        crop_top = max(safe_top, (cy0 - 4.0) - page_h * 0.38)
        fx0 = max(12.0, col_x0 + 6.0)
        fx1 = min(page_w - 12.0, col_x1 - 6.0)
        fy0 = crop_top
        fy1 = cy0 - 3.0

        # Tighten fallback bounds around any small visual/label elements inside the safe zone
        in_zone: list[tuple[float, float, float, float]] = []
        for elem in (raw_visual_rects or []) + short_label_rects:
            if elem[1] >= safe_top - 2.0 and elem[3] <= fy1 + 2.0:
                if elem[2] >= fx0 and elem[0] <= fx1:
                    if not is_single_col or (elem[0] >= col_x0 - 16.0 and elem[2] <= col_x1 + 16.0):
                        in_zone.append(elem)
        if in_zone:
            ux0 = min(e[0] for e in in_zone)
            uy0 = min(e[1] for e in in_zone)
            ux1 = max(e[2] for e in in_zone)
            uy1 = max(e[3] for e in in_zone)
            tight_x0 = max(fx0, ux0 - _CROP_PADDING_PT)
            tight_y0 = max(safe_top, uy0 - _CROP_PADDING_PT)
            tight_x1 = min(fx1, ux1 + _CROP_PADDING_PT)
            tight_y1 = min(fy1, uy1 + _CROP_PADDING_PT)
            if (tight_x1 - tight_x0) >= _MIN_FIGURE_WIDTH_PT and (tight_y1 - tight_y0) >= _MIN_FIGURE_HEIGHT_PT:
                return (tight_x0, tight_y0, tight_x1, tight_y1), "fallback_above"

        if (fx1 - fx0) >= _MIN_FIGURE_WIDTH_PT and (fy1 - fy0) >= _MIN_FIGURE_HEIGHT_PT:
            return (fx0, fy0, fx1, fy1), "fallback_above"

    return None


def _is_pixmap_blank(pix: pymupdf.Pixmap) -> bool:
    samples = pix.samples
    if not samples:
        return True
    n = pix.n
    total_pixels = pix.width * pix.height
    if total_pixels <= 0:
        return True
    # Sample uniformly (up to ~12,000 pixels) to check for non-white content quickly.
    step_pixels = max(1, total_pixels // 12000)
    stride = step_pixels * n
    non_white = 0
    checked = 0
    mv = memoryview(samples)
    for offset in range(0, len(mv) - n + 1, stride):
        checked += 1
        r = mv[offset]
        g = mv[offset + 1] if n >= 2 else r
        b = mv[offset + 2] if n >= 3 else r
        if r < 245 or g < 245 or b < 245:
            non_white += 1
    if checked == 0:
        return True
    return (non_white / checked) < 0.001


def _write_manifest_atomic(manifest_path: Path, payload: dict[str, Any]) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = manifest_path.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp_path, manifest_path)


def _load_cached_manifest(
    output_dir: Path,
    paper_id: str,
    pdf_mtime: float,
) -> list[dict[str, Any]] | None:
    manifest_path = output_dir / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    if (
        raw.get("extractor_version") != _EXTRACTOR_VERSION
        or raw.get("paper_id") != paper_id
        or raw.get("pdf_mtime") != pdf_mtime
    ):
        return None
    figures = raw.get("figures")
    if not isinstance(figures, list):
        return None
    for fig in figures:
        if not isinstance(fig, dict):
            return None
        filename = fig.get("filename")
        if not isinstance(filename, str) or not (output_dir / filename).is_file():
            return None
    return figures


def extract_core_figures(
    pdf_path: Path | str,
    output_dir: Path | str,
    paper_id: str,
    max_figures: int = 5,
    *,
    force: bool = False,
) -> list[dict[str, Any]]:
    """Extract up to `max_figures` informative figures from a PDF using pure PyMuPDF heuristics."""
    pdf_file = Path(pdf_path)
    out_dir = Path(output_dir)
    if not pdf_file.is_file():
        return []

    pdf_mtime = pdf_file.stat().st_mtime
    if not force:
        cached = _load_cached_manifest(out_dir, paper_id, pdf_mtime)
        if cached is not None:
            return cached[:max_figures]

    out_dir.mkdir(parents=True, exist_ok=True)

    candidates_by_num: dict[int, dict[str, Any]] = {}

    with pymupdf.open(str(pdf_file)) as doc:
        for page_idx in range(len(doc)):
            page = doc[page_idx]
            page_num = page_idx + 1
            page_w = float(page.rect.width)
            page_h = float(page.rect.height)
            if page_w <= 0 or page_h <= 0:
                continue

            text_blocks = _extract_page_text_blocks(page)
            captions, caption_indices = _find_page_captions(text_blocks)
            if not captions:
                continue

            visual_clusters, raw_visual_rects = _collect_visual_elements(page, page_w, page_h)
            all_cap_rects = [c["rect"] for c in captions]

            for cap in captions:
                fig_num = int(cap["fig_num"])
                located = _locate_figure_bbox(
                    cap_rect=cap["rect"],
                    all_caption_rects=all_cap_rects,
                    text_blocks=text_blocks,
                    caption_block_indices=caption_indices,
                    visual_clusters=visual_clusters,
                    page_w=page_w,
                    page_h=page_h,
                    page_num=page_num,
                    raw_visual_rects=raw_visual_rects,
                )
                if located is None:
                    continue
                bbox, mode = located
                bw = bbox[2] - bbox[0]
                bh = bbox[3] - bbox[1]
                score = (2.0 if mode.startswith("visual_") else 1.0) * (bw * bh)

                existing = candidates_by_num.get(fig_num)
                if existing is not None and existing["score"] >= score:
                    continue

                candidates_by_num[fig_num] = {
                    "fig_num": fig_num,
                    "page": page_num,
                    "bbox": bbox,
                    "page_width": page_w,
                    "page_height": page_h,
                    "caption": cap["caption"],
                    "mode": mode,
                    "score": score,
                }

        selected = [
            candidates_by_num[num]
            for num in sorted(candidates_by_num.keys())
        ]

        extracted_figures: list[dict[str, Any]] = []
        for item in selected:
            if len(extracted_figures) >= max_figures:
                break
            page = doc[item["page"] - 1]
            x0, y0, x1, y1 = item["bbox"]
            bw = max(x1 - x0, 1.0)
            bh = max(y1 - y0, 1.0)
            max_side = max(bw, bh)
            zoom = _DEFAULT_ZOOM
            if max_side * zoom > _MAX_IMAGE_SIDE_PX:
                zoom = max(1.0, _MAX_IMAGE_SIDE_PX / max_side)

            clip_rect = pymupdf.Rect(x0, y0, x1, y1)
            pix = page.get_pixmap(
                matrix=pymupdf.Matrix(zoom, zoom),
                clip=clip_rect,
                alpha=False,
            )
            if pix.width < 40 or pix.height < 25 or _is_pixmap_blank(pix):
                continue

            fig_num = item["fig_num"]
            fig_id = f"fig_{fig_num}"
            filename = f"{fig_id}.png"
            target_file = out_dir / filename
            tmp_img = out_dir / f".tmp_{filename}"
            pix.save(str(tmp_img), output="png")
            os.replace(tmp_img, target_file)

            extracted_figures.append(
                {
                    "id": fig_id,
                    "label": f"Figure {fig_num}",
                    "page": int(item["page"]),
                    "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                    "page_width": round(float(item["page_width"]), 2),
                    "page_height": round(float(item["page_height"]), 2),
                    "caption": item["caption"],
                    "filename": filename,
                    "width": int(pix.width),
                    "height": int(pix.height),
                    "url": f"/api/papers/{paper_id}/figures/{fig_id}",
                }
            )

    _write_manifest_atomic(
        out_dir / "manifest.json",
        {
            "extractor_version": _EXTRACTOR_VERSION,
            "paper_id": paper_id,
            "pdf_mtime": pdf_mtime,
            "figures": extracted_figures,
        },
    )
    return extracted_figures


def get_or_extract_paper_figures(
    *,
    db: Database,
    settings: Settings,
    paper_id: str,
    max_figures: int = 5,
    force: bool = False,
) -> dict[str, Any]:
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None:
        raise LookupError("Paper not found")

    paper = serialize_paper_row(row)
    pdf_path_str = paper.get("pdf_path")
    if not pdf_path_str or not Path(pdf_path_str).is_file():
        return {"paper_id": paper_id, "figures": []}

    out_dir = figures_cache_dir(settings.resolved_cache_dir, paper_id)
    figures = extract_core_figures(
        pdf_path=Path(pdf_path_str),
        output_dir=out_dir,
        paper_id=paper_id,
        max_figures=max_figures,
        force=force,
    )
    return {"paper_id": paper_id, "figures": figures}


def resolve_paper_figure_file(
    *,
    db: Database,
    settings: Settings,
    paper_id: str,
    figure_id: str,
) -> Path:
    if not is_valid_figure_id(figure_id):
        raise ValueError("Invalid figure id")

    with db.connection() as conn:
        row = conn.execute("SELECT id, pdf_path FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None:
        raise LookupError("Paper not found")

    out_dir = figures_cache_dir(settings.resolved_cache_dir, paper_id).resolve()
    target = (out_dir / f"{figure_id}.png").resolve()
    if target.parent != out_dir:
        raise ValueError("Invalid figure id")

    pdf_path_str = row["pdf_path"]
    if pdf_path_str and Path(pdf_path_str).is_file():
        pdf_file = Path(pdf_path_str)
        pdf_mtime = pdf_file.stat().st_mtime
        if not target.is_file() or _load_cached_manifest(out_dir, paper_id, pdf_mtime) is None:
            extract_core_figures(
                pdf_path=pdf_file,
                output_dir=out_dir,
                paper_id=paper_id,
            )

    if not target.is_file():
        raise FileNotFoundError("Figure image not found")
    return target
