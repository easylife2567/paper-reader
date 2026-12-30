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
_SECTION_HEADING_RE = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s+[A-Z]|Appendix\b|References\b)")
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

_DEFAULT_ZOOM = 2.0
_MAX_IMAGE_SIDE_PX = 1800
_CROP_PADDING_PT = 8.0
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
    raw_blocks = page.get_text("blocks") or []
    items: list[dict[str, Any]] = []
    for blk in raw_blocks:
        if len(blk) < 7 or blk[6] != 0:
            continue
        x0, y0, x1, y1 = float(blk[0]), float(blk[1]), float(blk[2]), float(blk[3])
        raw_text = str(blk[4] or "")
        cleaned = _clean_block_text(raw_text)
        if not cleaned:
            continue
        line_count = len([ln for ln in raw_text.splitlines() if ln.strip()])
        items.append(
            {
                "rect": (x0, y0, x1, y1),
                "text": cleaned,
                "lines": line_count,
            }
        )
    items.sort(key=lambda b: (round(b["rect"][1], 1), round(b["rect"][0], 1)))
    return items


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


def _collect_visual_clusters(
    page: pymupdf.Page,
    page_w: float,
    page_h: float,
) -> list[tuple[float, float, float, float]]:
    page_area = max(page_w * page_h, 1.0)
    raw_rects: list[tuple[float, float, float, float]] = []

    # 1. Embedded raster images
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
        if w < 14.0 or h < 14.0 or area < 300.0:
            continue
        if area > 0.88 * page_area:
            continue
        raw_rects.append((x0, y0, x1, y1))

    # 2. Vector drawings (diagrams, plots, flowcharts, axes)
    try:
        drawings = page.get_drawings() or []
    except Exception:
        drawings = []

    for drw in drawings:
        rect = drw.get("rect")
        if rect is None:
            continue
        x0 = max(0.0, float(rect.x0))
        y0 = max(0.0, float(rect.y0))
        x1 = min(page_w, float(rect.x1))
        y1 = min(page_h, float(rect.y1))
        w, h = x1 - x0, y1 - y0
        if w < 0.5 and h < 0.5:
            continue
        # Filter header/footer rules
        if y1 < page_h * 0.042 or y0 > page_h * 0.958:
            continue
        # Filter full-page borders/backgrounds
        if w > page_w * 0.92 and h > page_h * 0.88:
            continue
        # Filter long thin horizontal/vertical page divider rules
        if w > page_w * 0.48 and h < 3.0:
            continue
        if h > page_h * 0.50 and w < 3.0:
            continue
        raw_rects.append((x0, y0, x1, y1))

    clusters = _cluster_rects(raw_rects, gap=16.0)
    filtered: list[tuple[float, float, float, float]] = []
    for r in clusters:
        w = r[2] - r[0]
        h = r[3] - r[1]
        if w >= 55.0 and h >= 30.0 and (w * h) >= _MIN_CLUSTER_AREA_PT2:
            filtered.append(r)
    return filtered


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


def _is_body_paragraph(
    blk: dict[str, Any],
    col_width: float,
) -> bool:
    r = blk["rect"]
    w = r[2] - r[0]
    text_len = len(blk["text"])
    lines = int(blk["lines"])
    if text_len >= 120 and (lines >= 3 or w >= col_width * 0.58):
        return True
    if text_len >= 85 and lines >= 3 and w >= col_width * 0.45:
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
        if br[3] <= y_top + 4.0 or br[1] >= y_bottom - 4.0:
            continue
        overlap_x = min(x_span[1], br[2]) - max(x_span[0], br[0])
        if overlap_x > 24.0:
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
) -> tuple[tuple[float, float, float, float], str] | None:
    col_x0, col_x1 = _column_bounds_for_caption(cap_rect, page_w)
    col_w = max(col_x1 - col_x0, 1.0)
    cx0, cy0, cx1, cy1 = cap_rect

    body_rects: list[tuple[float, float, float, float]] = []
    short_label_rects: list[tuple[float, float, float, float]] = []
    for idx, blk in enumerate(text_blocks):
        if idx in caption_block_indices:
            continue
        if _is_body_paragraph(blk, col_w):
            body_rects.append(blk["rect"])
        else:
            short_label_rects.append(blk["rect"])

    other_caps = [r for r in all_caption_rects if r != cap_rect]
    blockers = body_rects + other_caps

    def select_clusters(direction: str) -> tuple[float, float, float, float] | None:
        candidates: list[tuple[float, tuple[float, float, float, float]]] = []
        for cl in visual_clusters:
            overlap_col = min(col_x1, cl[2]) - max(col_x0, cl[0])
            if overlap_col < min(40.0, (cl[2] - cl[0]) * 0.35):
                continue
            if direction == "above":
                if cl[3] > cy0 + 8.0:
                    continue
                dist = max(0.0, cy0 - cl[3])
                if dist > page_h * 0.62:
                    continue
                if _has_blocker_between(cl[3], cy0, (min(col_x0, cl[0]), max(col_x1, cl[2])), blockers):
                    continue
                candidates.append((dist, cl))
            else:
                if cl[1] < cy1 - 8.0:
                    continue
                dist = max(0.0, cl[1] - cy1)
                if dist > page_h * 0.55:
                    continue
                if _has_blocker_between(cy1, cl[1], (min(col_x0, cl[0]), max(col_x1, cl[2])), blockers):
                    continue
                candidates.append((dist, cl))

        if not candidates:
            return None

        candidates.sort(key=lambda item: item[0])
        chosen = candidates[0][1]

        # Expand to include adjacent sub-panels that belong to the same figure.
        for _, cl in candidates[1:]:
            if direction == "above":
                v_gap = chosen[1] - cl[3] if cl[3] <= chosen[1] else cl[1] - chosen[3]
                if v_gap <= 36.0 and not _has_blocker_between(
                    min(chosen[1], cl[1]),
                    max(chosen[3], cl[3]),
                    (min(chosen[0], cl[0]), max(chosen[2], cl[2])),
                    blockers,
                ):
                    chosen = _union_rect(chosen, cl)
            else:
                v_gap = cl[1] - chosen[3] if cl[1] >= chosen[3] else chosen[1] - cl[3]
                if v_gap <= 36.0 and not _has_blocker_between(
                    min(chosen[1], cl[1]),
                    max(chosen[3], cl[3]),
                    (min(chosen[0], cl[0]), max(chosen[2], cl[2])),
                    blockers,
                ):
                    chosen = _union_rect(chosen, cl)

        # Include short diagram labels inside or immediately bordering the visual bbox.
        for lr in short_label_rects:
            if direction == "above" and lr[3] > cy0 - 1.5:
                continue
            if direction == "below" and lr[1] < cy1 + 1.5:
                continue
            if _rects_touch(chosen, lr, gap=14.0):
                # Ensure label doesn't push past a body blocker
                candidate_union = _union_rect(chosen, lr)
                if direction == "above" and not _has_blocker_between(
                    candidate_union[1], cy0, (candidate_union[0], candidate_union[2]), blockers
                ):
                    chosen = candidate_union
                elif direction == "below" and not _has_blocker_between(
                    cy1, candidate_union[3], (candidate_union[0], candidate_union[2]), blockers
                ):
                    chosen = candidate_union

        # Apply clean padding while excluding caption and body text overlap.
        px0 = max(0.0, chosen[0] - _CROP_PADDING_PT)
        py0 = max(0.0, chosen[1] - _CROP_PADDING_PT)
        px1 = min(page_w, chosen[2] + _CROP_PADDING_PT)
        py1 = min(page_h, chosen[3] + _CROP_PADDING_PT)
        if direction == "above":
            py1 = min(py1, cy0 - 2.0)
        else:
            py0 = max(py0, cy1 + 2.0)

        if (px1 - px0) < _MIN_FIGURE_WIDTH_PT or (py1 - py0) < _MIN_FIGURE_HEIGHT_PT:
            return None
        return (px0, py0, px1, py1)

    above_bbox = select_clusters("above")
    if above_bbox is not None:
        return above_bbox, "visual_above"

    below_bbox = select_clusters("below")
    if below_bbox is not None:
        return below_bbox, "visual_below"

    # Conservative fallback above caption when no explicit drawing/image bbox was clustered
    header_floor = max(18.0, page_h * 0.045)
    safe_top = header_floor
    for br in blockers:
        overlap_col = min(col_x1, br[2]) - max(col_x0, br[0])
        if overlap_col > 24.0 and br[3] <= cy0 - 4.0:
            safe_top = max(safe_top, br[3] + 4.0)

    avail_h = (cy0 - 4.0) - safe_top
    if avail_h >= 65.0:
        crop_top = max(safe_top, (cy0 - 4.0) - page_h * 0.48)
        fx0 = max(12.0, col_x0 + 6.0)
        fx1 = min(page_w - 12.0, col_x1 - 6.0)
        fy0 = crop_top
        fy1 = cy0 - 3.0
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
    if raw.get("paper_id") != paper_id or raw.get("pdf_mtime") != pdf_mtime:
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

            visual_clusters = _collect_visual_clusters(page, page_w, page_h)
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

    if not target.is_file():
        pdf_path_str = row["pdf_path"]
        if pdf_path_str and Path(pdf_path_str).is_file():
            extract_core_figures(
                pdf_path=Path(pdf_path_str),
                output_dir=out_dir,
                paper_id=paper_id,
            )

    if not target.is_file():
        raise FileNotFoundError("Figure image not found")
    return target
