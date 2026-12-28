from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.clients.academic import AcademicClient
from app.config import BACKEND_DIR, Settings
from app.db import Database, upsert_paper
from app.llm import LLMClient, LLMSettingsStore
from app.main import create_app


def make_multipage_pdf(pages: list[list[str]]) -> bytes:
    """Build a valid multi-page PDF with extractable ASCII text on each page."""
    objects: list[bytes] = []
    # Object 1: Catalog
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")

    # Reserve object 2 for Pages tree, object 3 for Helvetica Font
    page_obj_ids: list[int] = []
    next_id = 4
    page_and_content_objs: list[bytes] = []

    for lines in pages:
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        page_obj_ids.append(page_id)

        escaped = [
            line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            for line in lines
        ]
        ops = ["BT", "/F1 12 Tf", "72 740 Td", "16 TL"]
        for idx, text in enumerate(escaped):
            ops.append(f"({text}) Tj" if idx == 0 else f"T* ({text}) Tj")
        ops.append("ET")
        stream_bytes = "\n".join(ops).encode("ascii")

        page_and_content_objs.append(
            (
                f"{page_id} 0 obj\n"
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>\n"
                f"endobj\n"
            ).encode("ascii")
        )
        page_and_content_objs.append(
            f"{content_id} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        )

    kids = " ".join(f"{pid} 0 R" for pid in page_obj_ids)
    objects.append(
        f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {len(page_obj_ids)} >>\nendobj\n".encode(
            "ascii"
        )
    )
    objects.append(
        b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
    )
    objects.extend(page_and_content_objs)

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _build_test_app(
    tmp_path: Path,
    *,
    llm_handler: Any = None,
    pdf_handler: Any = None,
) -> tuple[TestClient, Settings, Database]:
    settings = Settings(
        db_path=tmp_path / "paperreader.db",
        pdf_dir=tmp_path / "pdfs",
        venue_config_path=BACKEND_DIR / "config" / "venue_tiers.json",
        recommender_config_path=tmp_path / "recommender_config.json",
        cache_dir=tmp_path / "cache",
        llm_settings_path=tmp_path / "llm_settings.json",
    )
    llm_store = LLMSettingsStore(settings.resolved_llm_settings_path)
    llm_transport = httpx.MockTransport(llm_handler) if llm_handler else None
    llm_client = LLMClient(llm_store, transport=llm_transport)
    pdf_transport = httpx.MockTransport(pdf_handler) if pdf_handler else None
    academic_client = AcademicClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(404, json={}))
    )

    app = create_app(
        settings=settings,
        academic_client=academic_client,
        llm_settings_store=llm_store,
        llm_client=llm_client,
        pdf_download_transport=pdf_transport,
    )
    client = TestClient(app)
    return client, settings, app.state.db


def _seed_paper_record(
    db: Database,
    *,
    title: str = "Attention Is All You Need",
    abstract: str = "We propose the Transformer based solely on attention mechanisms.",
    arxiv_id: str | None = "1706.03762",
    pdf_path: Path | None = None,
) -> dict[str, Any]:
    db.init()
    with db.connection() as conn:
        return upsert_paper(
            conn,
            {
                "title": title,
                "authors": ["Ashish Vaswani", "Noam Shazeer"],
                "year": 2017,
                "venue": "NeurIPS",
                "venue_tier": 1.0,
                "abstract": abstract,
                "arxiv_id": arxiv_id,
                "pdf_path": str(pdf_path) if pdf_path else None,
                "citation_count": 100000,
                "is_seed": True,
            },
        )


def test_llm_settings_masking_preserve_and_clear(tmp_path: Path) -> None:
    client, settings, _db = _build_test_app(tmp_path)
    with client:
        r0 = client.get("/api/settings/llm")
        assert r0.status_code == 200
        body0 = r0.json()
        assert body0["has_api_key"] is False
        assert body0["api_key_hint"] is None
        assert "api_key" not in body0

        r1 = client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://api.example.com/v1/",
                "model": "gpt-4.1-mini",
                "api_key": "sk-test-secret-9876",
            },
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["base_url"] == "https://api.example.com/v1"
        assert body1["model"] == "gpt-4.1-mini"
        assert body1["has_api_key"] is True
        assert body1["api_key_hint"] == "...9876"
        assert "api_key" not in body1
        assert "sk-test-secret-9876" not in json.dumps(body1)

        # Persisted on disk
        assert settings.resolved_llm_settings_path.is_file()

        # Empty api_key preserves stored key while updating model
        r2 = client.put(
            "/api/settings/llm",
            json={"model": "deepseek-chat", "api_key": ""},
        )
        assert r2.status_code == 200
        body2 = r2.json()
        assert body2["model"] == "deepseek-chat"
        assert body2["has_api_key"] is True
        assert body2["api_key_hint"] == "...9876"

        # Explicit clear_api_key wipes the stored key
        r3 = client.put("/api/settings/llm", json={"clear_api_key": True})
        assert r3.status_code == 200
        body3 = r3.json()
        assert body3["has_api_key"] is False
        assert body3["api_key_hint"] is None


def test_ai_endpoints_return_friendly_error_when_key_missing(tmp_path: Path) -> None:
    client, _settings, db = _build_test_app(tmp_path)
    paper = _seed_paper_record(db)

    with client:
        for path, payload in (
            (f"/api/papers/{paper['id']}/summary", {}),
            (f"/api/papers/{paper['id']}/translate", {"text": "Scaled dot-product attention"}),
            (f"/api/papers/{paper['id']}/ask", {"question": "What is multi-head attention?"}),
        ):
            resp = client.post(path, json=payload)
            assert resp.status_code == 400
            assert "请先在设置中配置 API Key" in resp.json()["detail"]


def test_pdf_page_extraction_cache_and_page_text_endpoint(tmp_path: Path) -> None:
    client, settings, db = _build_test_app(tmp_path)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "sample.pdf"
    pdf_path.write_bytes(
        make_multipage_pdf(
            [
                ["Introduction to Transformer", "Self-attention replaces recurrence."],
                ["Scaled Dot-Product Attention", "We divide by square root of dk to stabilize gradients."],
                ["Experiments and BLEU Scores", "Achieves 28.4 BLEU on WMT14 English-German."],
            ]
        )
    )
    paper = _seed_paper_record(db, pdf_path=pdf_path)

    with client:
        resp = client.get(f"/api/papers/{paper['id']}/page-text?page=2")
        assert resp.status_code == 200
        data = resp.json()
        assert data["page"] == 2
        assert data["page_count"] == 3
        assert "Scaled Dot-Product Attention" in data["text"]

        cache_file = settings.resolved_cache_dir / f"pages_{paper['id']}.json"
        assert cache_file.is_file()
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        assert cached["page_count"] == 3
        assert any(chunk["page"] == 2 for chunk in cached["chunks"])

        out_of_range = client.get(f"/api/papers/{paper['id']}/page-text?page=9")
        assert out_of_range.status_code == 400


def test_summary_translate_and_ask_with_real_page_citations(tmp_path: Path) -> None:
    llm_calls: list[dict[str, Any]] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        llm_calls.append({"url": str(request.url), "body": body})
        user_msg = body["messages"][-1]["content"]

        if "结构化阅读卡" in user_msg:
            card = {
                "problem": "循环神经网络难以并行训练且长程依赖建模受限。",
                "method": "提出完全基于多头自注意力机制的 Transformer 编码器-解码器架构。",
                "contributions": ["提出 Scaled Dot-Product 与 Multi-Head Attention", "在 WMT14 翻译任务上显著提升 BLEU"],
                "limitations": ["自注意力复杂度随序列长度呈二次增长"],
                "prerequisites": ["Seq2Seq 编码器-解码器框架", "Bahdanau 注意力机制"],
            }
            content = f"```json\n{json.dumps(card, ensure_ascii=False)}\n```"
        elif "请翻译以下内容" in user_msg:
            content = "我们通过除以维度平方根来缩放点积注意力，以稳定梯度。"
        else:
            content = "论文在第 2 页指出，缩放点积注意力通过除以 sqrt(dk) 来避免点积过大导致 softmax 梯度消失 [p.2]。"

        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": content}}]},
        )

    client, settings, db = _build_test_app(tmp_path, llm_handler=llm_handler)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "transformer.pdf"
    pdf_path.write_bytes(
        make_multipage_pdf(
            [
                ["Page 1 Abstract and Introduction", "Recurrent models compute sequentially."],
                [
                    "Page 2 Scaled Dot-Product Attention",
                    "We divide the dot products by sqrt dk to prevent vanishing softmax gradients.",
                ],
                ["Page 3 Positional Encoding", "Sinusoidal positional encodings inject order information."],
            ]
        )
    )
    paper = _seed_paper_record(db, pdf_path=pdf_path)

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://mock-llm.local/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-mock-1234",
            },
        )

        # 1. Summary generation + cache hit + forced refresh
        s1 = client.post(f"/api/papers/{paper['id']}/summary", json={"refresh": False})
        assert s1.status_code == 200
        d1 = s1.json()
        assert d1["cached"] is False
        assert "Transformer" in d1["method"]
        assert len(d1["contributions"]) == 2
        assert len(llm_calls) == 1

        s2 = client.post(f"/api/papers/{paper['id']}/summary", json={"refresh": False})
        assert s2.status_code == 200
        assert s2.json()["cached"] is True
        assert len(llm_calls) == 1  # served from cache

        s3 = client.post(f"/api/papers/{paper['id']}/summary", json={"refresh": True})
        assert s3.status_code == 200
        assert s3.json()["cached"] is False
        assert len(llm_calls) == 2

        # 2. Translate by selection and by page
        t_sel = client.post(
            f"/api/papers/{paper['id']}/translate",
            json={"text": "We divide the dot products by sqrt dk."},
        )
        assert t_sel.status_code == 200
        assert "缩放点积注意力" in t_sel.json()["translation"]

        t_page = client.post(
            f"/api/papers/{paper['id']}/translate",
            json={"page": 2},
        )
        assert t_page.status_code == 200
        assert t_page.json()["page"] == 2
        assert "Scaled Dot-Product Attention" in t_page.json()["source_text"]

        # 3. Ask with real page citations
        ask_resp = client.post(
            f"/api/papers/{paper['id']}/ask",
            json={
                "question": "Why divide dot products by sqrt dk?",
                "quote_snippet": "divide the dot products by sqrt dk",
            },
        )
        assert ask_resp.status_code == 200
        ask_data = ask_resp.json()
        assert "[p.2]" in ask_data["answer"]
        assert len(ask_data["citations"]) >= 1
        assert ask_data["citations"][0]["page"] == 2
        assert "sqrt dk" in ask_data["citations"][0]["snippet"]


def test_fetch_arxiv_pdf_and_manual_pdf_upload(tmp_path: Path) -> None:
    valid_pdf = make_multipage_pdf([["Fetched from arXiv", "Attention paper body text."]])

    def pdf_handler(request: httpx.Request) -> httpx.Response:
        if "1706.03762.pdf" in str(request.url):
            return httpx.Response(
                200,
                content=valid_pdf,
                headers={"content-type": "application/pdf"},
            )
        if "9999.00001.pdf" in str(request.url):
            return httpx.Response(
                200,
                content=b"<html><body>Not a PDF captcha page</body></html>",
                headers={"content-type": "text/html"},
            )
        return httpx.Response(404, text="Not Found")

    client, settings, db = _build_test_app(tmp_path, pdf_handler=pdf_handler)
    paper_ok = _seed_paper_record(db, arxiv_id="1706.03762")
    paper_bad_html = _seed_paper_record(
        db,
        title="Corrupted Remote PDF",
        arxiv_id="9999.00001",
    )
    paper_no_arxiv = _seed_paper_record(
        db,
        title="No Arxiv Paper",
        arxiv_id=None,
    )

    with client:
        # Successful arXiv PDF download + validation
        r_ok = client.post(f"/api/papers/{paper_ok['id']}/fetch-pdf")
        assert r_ok.status_code == 200
        data_ok = r_ok.json()
        assert data_ok["has_pdf"] is True
        assert Path(data_ok["pdf_path"]).is_file()

        # Can now stream PDF & extract page text
        r_pdf = client.get(f"/api/papers/{paper_ok['id']}/pdf")
        assert r_pdf.status_code == 200
        assert r_pdf.content.startswith(b"%PDF-")

        r_text = client.get(f"/api/papers/{paper_ok['id']}/page-text?page=1")
        assert r_text.status_code == 200
        assert "Fetched from arXiv" in r_text.json()["text"]

        # HTML payload rejected cleanly
        r_html = client.post(f"/api/papers/{paper_bad_html['id']}/fetch-pdf")
        assert r_html.status_code == 502
        assert "不是有效的 PDF" in r_html.json()["detail"]

        # Missing arxiv_id returns 400
        r_no_arxiv = client.post(f"/api/papers/{paper_no_arxiv['id']}/fetch-pdf")
        assert r_no_arxiv.status_code == 400
        assert "没有 arXiv ID" in r_no_arxiv.json()["detail"]

        # Manual upload rejects invalid file and accepts valid PDF
        r_bad_upload = client.post(
            f"/api/papers/{paper_no_arxiv['id']}/pdf",
            files={"file": ("broken.pdf", b"not a pdf", "application/pdf")},
        )
        assert r_bad_upload.status_code == 400

        manual_pdf = make_multipage_pdf([["Manually uploaded paper page 1"]])
        r_good_upload = client.post(
            f"/api/papers/{paper_no_arxiv['id']}/pdf",
            files={"file": ("manual.pdf", manual_pdf, "application/pdf")},
        )
        assert r_good_upload.status_code == 200
        assert r_good_upload.json()["has_pdf"] is True
        assert (settings.pdf_dir / f"{paper_no_arxiv['id']}.pdf").is_file()


def test_get_paper_summary_readonly_cache_endpoint(tmp_path: Path) -> None:
    llm_calls: list[str] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        llm_calls.append(str(request.url))
        card = {
            "problem": "长序列注意力计算复杂度过高。",
            "method": "提出分块在线 softmax 降低显存访问。",
            "contributions": ["显著减少 HBM 读写", "保持精确注意力结果"],
            "limitations": ["依赖特定硬件 SRAM 容量"],
            "prerequisites": ["Transformer 自注意力机制"],
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(card, ensure_ascii=False)}}]},
        )

    client, settings, db = _build_test_app(tmp_path, llm_handler=llm_handler)
    paper = _seed_paper_record(db)

    with client:
        # 1. Without API key and without cache: returns 200 cached=False and NEVER invokes LLM
        r_miss = client.get(f"/api/papers/{paper['id']}/summary")
        assert r_miss.status_code == 200
        assert r_miss.json() == {"cached": False, "summary": None}
        assert len(llm_calls) == 0

        # 2. Unknown paper returns 404
        r_404 = client.get("/api/papers/pap_nonexistent/summary")
        assert r_404.status_code == 404

        # 3. Generate summary via POST, then clear API key and verify GET returns cached summary without LLM call
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://mock-llm.local/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-mock-cache-test",
            },
        )
        r_gen = client.post(f"/api/papers/{paper['id']}/summary", json={"refresh": False})
        assert r_gen.status_code == 200
        assert len(llm_calls) == 1
        assert (settings.resolved_cache_dir / f"summary_{paper['id']}.json").is_file()

        # Clear key so any accidental LLM call would fail
        client.put("/api/settings/llm", json={"clear_api_key": True})

        r_hit = client.get(f"/api/papers/{paper['id']}/summary")
        assert r_hit.status_code == 200
        hit_body = r_hit.json()
        assert hit_body["cached"] is True
        assert hit_body["summary"] is not None
        assert hit_body["summary"]["paper_id"] == paper["id"]
        assert hit_body["summary"]["cached"] is True
        assert "分块在线 softmax" in hit_body["summary"]["method"]
        assert len(llm_calls) == 1  # no additional LLM call on GET
