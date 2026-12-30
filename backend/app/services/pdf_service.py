from __future__ import annotations

import json
import os
import re
import shutil
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
from pypdf import PdfReader

from app.config import Settings
from app.db import Database, serialize_paper_row

_MULTISPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_INVALID_UTF8_CHAR_RE = re.compile(r"[\ud800-\udfff\x00]")
_CHUNK_TARGET_CHARS = 750
_CHUNK_MAX_CHARS = 1000
_SNIPPET_MAX_CHARS = 220


class PDFDownloadError(RuntimeError):
    """Raised when downloading or validating a remote PDF fails."""


def sanitize_utf8_text(raw: str | None) -> str:
    """Strip lone UTF-16 surrogates (e.g. from broken PDF math CMap) and NUL bytes."""
    if not raw:
        return ""
    return _INVALID_UTF8_CHAR_RE.sub("", raw)


def _clean_page_text(raw: str) -> str:
    if not raw:
        return ""
    text = sanitize_utf8_text(raw).replace("\r\n", "\n").replace("\r", "\n")
    lines = [_MULTISPACE_RE.sub(" ", line).strip() for line in text.split("\n")]
    joined = "\n".join(lines)
    joined = _MULTI_NEWLINE_RE.sub("\n\n", joined)
    return joined.strip()


def _make_snippet(text: str, max_chars: int = _SNIPPET_MAX_CHARS) -> str:
    compact = " ".join(text.split())
    if len(compact) <= max_chars:
        return compact
    return compact[: max_chars - 1].rstrip() + "…"


def _split_page_into_chunks(page_num: int, text: str) -> list[dict[str, Any]]:
    if not text.strip():
        return []

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paragraphs:
        paragraphs = [text.strip()]

    raw_chunks: list[str] = []
    buffer = ""

    def flush() -> None:
        nonlocal buffer
        if buffer.strip():
            raw_chunks.append(buffer.strip())
            buffer = ""

    for para in paragraphs:
        if len(para) > _CHUNK_MAX_CHARS:
            flush()
            # Slice overly long single paragraphs cleanly along sentence/space boundaries.
            start = 0
            while start < len(para):
                end = min(len(para), start + _CHUNK_TARGET_CHARS)
                if end < len(para):
                    split_at = para.rfind(" ", start + _CHUNK_TARGET_CHARS // 2, end)
                    if split_at > start:
                        end = split_at
                piece = para[start:end].strip()
                if piece:
                    raw_chunks.append(piece)
                start = end
            continue

        if buffer and len(buffer) + 2 + len(para) > _CHUNK_TARGET_CHARS:
            flush()
        buffer = f"{buffer}\n\n{para}" if buffer else para

    flush()

    chunks: list[dict[str, Any]] = []
    for idx, chunk_text in enumerate(raw_chunks):
        chunks.append(
            {
                "page": page_num,
                "chunk_index": idx,
                "snippet": _make_snippet(chunk_text),
                "text": chunk_text,
            }
        )
    return chunks


def pages_cache_path(cache_dir: Path, paper_id: str) -> Path:
    return cache_dir / f"pages_{paper_id}.json"


def summary_cache_path(cache_dir: Path, paper_id: str) -> Path:
    return cache_dir / f"summary_{paper_id}.json"


def digest_cache_path(cache_dir: Path, paper_id: str) -> Path:
    return cache_dir / f"digest_{paper_id}.json"


def invalidate_paper_caches(cache_dir: Path, paper_id: str) -> None:
    targets = [
        pages_cache_path(cache_dir, paper_id),
        summary_cache_path(cache_dir, paper_id),
        digest_cache_path(cache_dir, paper_id),
        cache_dir / f"export_{paper_id}_side_by_side.json",
        cache_dir / f"export_{paper_id}_translated_only.json",
    ]
    for path in targets:
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass
    figures_dir = cache_dir / "figures" / paper_id
    if figures_dir.exists():
        shutil.rmtree(figures_dir, ignore_errors=True)


def validate_pdf_bytes(pdf_bytes: bytes) -> int:
    """Validate PDF magic bytes and readability via pypdf, returning page count."""
    if not pdf_bytes or len(pdf_bytes) < 16:
        raise ValueError("PDF 文件为空或内容不完整")
    header_window = pdf_bytes[:1024]
    if b"%PDF-" not in header_window:
        raise ValueError("文件内容不是有效的 PDF 文档")
    try:
        reader = PdfReader(BytesIO(pdf_bytes))
        page_count = len(reader.pages)
    except Exception as exc:
        raise ValueError("PDF 文件已损坏或无法解析") from exc
    if page_count <= 0:
        raise ValueError("PDF 文件不包含任何页面")
    return page_count


def extract_and_cache_pages(
    *,
    paper_id: str,
    pdf_path: Path,
    cache_dir: Path,
    force: bool = False,
) -> dict[str, Any]:
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF file does not exist: {pdf_path}")

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = pages_cache_path(cache_dir, paper_id)
    pdf_mtime = pdf_path.stat().st_mtime

    if not force and cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and cached.get("paper_id") == paper_id
                and cached.get("pdf_mtime") == pdf_mtime
                and isinstance(cached.get("pages"), list)
                and isinstance(cached.get("chunks"), list)
            ):
                return cached
        except (OSError, json.JSONDecodeError):
            pass

    reader = PdfReader(str(pdf_path))
    pages: list[dict[str, Any]] = []
    chunks: list[dict[str, Any]] = []

    for idx, page in enumerate(reader.pages, start=1):
        try:
            raw_text = page.extract_text() or ""
        except Exception:
            raw_text = ""
        cleaned = _clean_page_text(raw_text)
        pages.append({"page": idx, "text": cleaned})
        chunks.extend(_split_page_into_chunks(idx, cleaned))

    payload: dict[str, Any] = {
        "paper_id": paper_id,
        "pdf_mtime": pdf_mtime,
        "page_count": len(pages),
        "pages": pages,
        "chunks": chunks,
    }
    tmp_file = cache_file.with_suffix(".json.tmp")
    tmp_file.write_text(
        sanitize_utf8_text(json.dumps(payload, ensure_ascii=False, indent=2)),
        encoding="utf-8",
    )
    os.replace(tmp_file, cache_file)
    return payload


def get_paper_page_text(
    *,
    db: Database,
    settings: Settings,
    paper_id: str,
    page: int,
) -> dict[str, Any]:
    if page < 1:
        raise ValueError("页码必须大于等于 1")

    with db.connection() as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None:
        raise LookupError("Paper not found")

    paper = serialize_paper_row(row)
    pdf_path_str = paper.get("pdf_path")
    if not pdf_path_str or not Path(pdf_path_str).is_file():
        raise FileNotFoundError("该论文尚未关联本地 PDF")

    extracted = extract_and_cache_pages(
        paper_id=paper_id,
        pdf_path=Path(pdf_path_str),
        cache_dir=settings.resolved_cache_dir,
    )
    page_count = int(extracted["page_count"])
    if page > page_count:
        raise ValueError(f"页码超出范围（共 {page_count} 页）")

    page_entry = extracted["pages"][page - 1]
    return {
        "paper_id": paper_id,
        "page": page,
        "page_count": page_count,
        "text": page_entry["text"],
    }


def save_uploaded_paper_pdf(
    *,
    db: Database,
    settings: Settings,
    paper_id: str,
    pdf_bytes: bytes,
) -> dict[str, Any]:
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None:
        raise LookupError("Paper not found")

    validate_pdf_bytes(pdf_bytes)

    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    target_path = settings.pdf_dir / f"{paper_id}.pdf"
    target_path.write_bytes(pdf_bytes)

    with db.connection() as conn:
        conn.execute(
            "UPDATE papers SET pdf_path = ? WHERE id = ?",
            (str(target_path), paper_id),
        )
        updated = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()

    invalidate_paper_caches(settings.resolved_cache_dir, paper_id)
    assert updated is not None
    paper_dict = serialize_paper_row(updated)
    return {
        **paper_dict,
        "has_pdf": target_path.is_file(),
    }


async def fetch_arxiv_paper_pdf(
    *,
    db: Database,
    settings: Settings,
    paper_id: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None:
        raise LookupError("Paper not found")

    paper = serialize_paper_row(row)
    arxiv_id = (paper.get("arxiv_id") or "").strip()
    if not arxiv_id:
        raise ValueError("该论文没有 arXiv ID，请手动上传本地 PDF")

    url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
    headers = {"User-Agent": "PaperReader/0.3 (+local-research-reader)"}

    try:
        async with httpx.AsyncClient(
            timeout=max(settings.http_timeout_seconds, 30.0),
            follow_redirects=True,
            transport=transport,
        ) as client:
            resp = await client.get(url, headers=headers)
    except httpx.TimeoutException as exc:
        raise PDFDownloadError("从 arXiv 下载 PDF 超时，请稍后重试或手动上传本地 PDF") from exc
    except httpx.HTTPError as exc:
        raise PDFDownloadError(f"从 arXiv 下载 PDF 失败：{exc}") from exc

    if resp.status_code != 200:
        raise PDFDownloadError(
            f"从 arXiv 下载 PDF 失败（状态码 {resp.status_code}），请稍后重试或手动上传本地 PDF"
        )

    pdf_bytes = resp.content
    try:
        validate_pdf_bytes(pdf_bytes)
    except ValueError as exc:
        raise PDFDownloadError(f"arXiv 返回的内容不是有效的 PDF：{exc}") from exc

    return save_uploaded_paper_pdf(
        db=db,
        settings=settings,
        paper_id=paper_id,
        pdf_bytes=pdf_bytes,
    )
