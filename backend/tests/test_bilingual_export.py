from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.clients.academic import AcademicClient
from app.config import BACKEND_DIR, Settings
from app.db import Database, upsert_paper
from app.llm import LLMClient, LLMServiceError, LLMSettingsStore
from app.main import create_app
from app.services import bilingual_export_service as export_mod
from app.services.bilingual_export_service import TranslateBatchFn


def make_rich_multipage_pdf() -> bytes:
    """Create a 2-page PDF containing English prose, vector chart boxes, formulas, numbers, and tiny labels."""
    doc = pymupdf.open()
    try:
        # Page 1
        p1 = doc.new_page(width=595, height=842)
        p1.insert_textbox(
            pymupdf.Rect(50, 60, 540, 120),
            "Attention Is All You Need. We propose a simple neural network architecture based solely on attention mechanisms.",
            fontsize=12,
        )
        p1.insert_textbox(
            pymupdf.Rect(50, 145, 360, 175),
            "y = softmax(Q K^T / sqrt(d_k)) V",
            fontsize=11,
        )
        # Vector figure box + numeric axis / table values
        p1.draw_rect(pymupdf.Rect(50, 210, 320, 360), color=(0.1, 0.2, 0.6), width=1.5)
        p1.insert_textbox(pymupdf.Rect(60, 370, 160, 392), "98.4%", fontsize=10)
        p1.insert_textbox(pymupdf.Rect(60, 405, 220, 420), "tiny footnote marker", fontsize=5.0)
        # Page number at bottom
        p1.insert_textbox(pymupdf.Rect(280, 808, 320, 830), "1", fontsize=10)

        # Page 2
        p2 = doc.new_page(width=595, height=842)
        p2.insert_textbox(
            pymupdf.Rect(50, 70, 540, 140),
            "Experiments demonstrate that our model achieves superior translation quality while requiring significantly less training time.",
            fontsize=12,
        )
        p2.insert_textbox(
            pymupdf.Rect(50, 165, 540, 235),
            "Multi-head attention allows the model to jointly attend to information from different representation subspaces at different positions.",
            fontsize=11,
        )
        p2.draw_rect(pymupdf.Rect(50, 270, 360, 420), color=(0.2, 0.5, 0.2), width=1.2)
        p2.insert_textbox(pymupdf.Rect(280, 808, 320, 830), "2", fontsize=10)

        return doc.tobytes()
    finally:
        doc.close()


def _build_test_app(
    tmp_path: Path,
    *,
    llm_handler: Any = None,
    translate_fn: TranslateBatchFn | None = None,
) -> tuple[TestClient, Settings, Database]:
    settings = Settings(
        db_path=tmp_path / "paperreader.db",
        pdf_dir=tmp_path / "pdfs",
        venue_config_path=BACKEND_DIR / "config" / "venue_tiers.json",
        recommender_config_path=tmp_path / "recommender_config.json",
        cache_dir=tmp_path / "cache",
        exports_dir=tmp_path / "exports",
        llm_settings_path=tmp_path / "llm_settings.json",
        profile_path=tmp_path / "profile.json",
    )
    llm_store = LLMSettingsStore(settings.resolved_llm_settings_path)
    llm_transport = httpx.MockTransport(llm_handler) if llm_handler else None
    llm_client = LLMClient(llm_store, transport=llm_transport)
    academic_client = AcademicClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(404, json={}))
    )

    app = create_app(
        settings=settings,
        academic_client=academic_client,
        llm_settings_store=llm_store,
        llm_client=llm_client,
        bilingual_translate_fn=translate_fn,
    )
    return TestClient(app), settings, app.state.db


def _seed_paper(
    db: Database,
    *,
    title: str = "Attention Is All You Need",
    arxiv_id: str | None = "1706.03762",
    pdf_path: Path | None = None,
) -> dict[str, Any]:
    db.init()
    with db.connection() as conn:
        return upsert_paper(
            conn,
            {
                "title": title,
                "authors": ["Ashish Vaswani"],
                "year": 2017,
                "venue": "NeurIPS",
                "venue_tier": 1.0,
                "abstract": "Transformer architecture.",
                "arxiv_id": arxiv_id,
                "pdf_path": str(pdf_path) if pdf_path else None,
                "citation_count": 50000,
                "is_seed": True,
            },
        )


def _wait_for_export(
    client: TestClient,
    paper_id: str,
    mode: str = "side_by_side",
    timeout: float = 10.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = client.get(
            f"/api/papers/{paper_id}/export-bilingual/status",
            params={"mode": mode},
        )
        assert resp.status_code == 200
        last = resp.json()
        if last["status"] in ("completed", "failed"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"Export did not finish in time; last status: {last}")


def test_side_by_side_export_preserves_layout_and_skips_formulas_and_numbers(
    tmp_path: Path,
) -> None:
    translated_inputs: list[str] = []

    async def mock_translate(segments: list[str], _title: str) -> list[str]:
        translated_inputs.extend(segments)
        out: list[str] = []
        for seg in segments:
            if "Attention Is All You Need" in seg:
                out.append("注意力就是你所需要的一切。我们提出了一种完全基于注意力机制的简洁神经网络架构。")
            elif "Experiments demonstrate" in seg:
                out.append("实验表明，我们的模型在大幅缩短训练时间的同时取得了更优的翻译质量。")
            elif "Multi-head attention" in seg:
                out.append("多头注意力使模型能够同时关注来自不同位置的不同表示子空间信息。")
            else:
                out.append(f"中文译文：{seg[:24]}")
        return out

    client, settings, db = _build_test_app(tmp_path, translate_fn=mock_translate)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "paper.pdf"
    pdf_path.write_bytes(make_rich_multipage_pdf())
    paper = _seed_paper(db, pdf_path=pdf_path)

    with client:
        # Initially idle
        idle_resp = client.get(
            f"/api/papers/{paper['id']}/export-bilingual/status",
            params={"mode": "side_by_side"},
        )
        assert idle_resp.status_code == 200
        assert idle_resp.json()["status"] == "idle"

        # Trigger side_by_side export
        start_resp = client.post(
            f"/api/papers/{paper['id']}/export-bilingual",
            json={"mode": "side_by_side"},
        )
        assert start_resp.status_code == 200
        started = start_resp.json()
        assert started["job_id"]
        assert started["mode"] == "side_by_side"
        assert started["total_pages"] == 2

        final_status = _wait_for_export(client, paper["id"], mode="side_by_side")
        assert final_status["status"] == "completed"
        assert final_status["progress"] == 100
        assert final_status["current_page"] == 2
        assert final_status["total_pages"] == 2
        assert final_status["download_url"] == (
            f"/api/papers/{paper['id']}/export-bilingual/download?mode=side_by_side"
        )

        # Verify formulas, pure numeric cells, page numbers, and tiny labels were NOT sent to translation
        assert any("Attention Is All You Need" in s for s in translated_inputs)
        assert any("Multi-head attention" in s for s in translated_inputs)
        assert not any("softmax" in s for s in translated_inputs)
        assert not any("98.4%" in s for s in translated_inputs)
        assert not any("tiny footnote" in s for s in translated_inputs)
        assert not any(s.strip() in ("1", "2") for s in translated_inputs)

        # Verify export artifacts exist on disk
        export_pdf = settings.resolved_exports_dir / f"{paper['id']}_side_by_side.pdf"
        export_meta = settings.resolved_cache_dir / f"export_{paper['id']}_side_by_side.json"
        assert export_pdf.is_file()
        assert export_meta.is_file()

        # Download PDF and inspect page geometry + text + preserved elements
        dl_resp = client.get(final_status["download_url"])
        assert dl_resp.status_code == 200
        assert dl_resp.headers["content-type"].startswith("application/pdf")
        assert "Attention_Is_All_You_Need_bilingual.pdf" in dl_resp.headers.get(
            "content-disposition", ""
        )
        assert dl_resp.content.startswith(b"%PDF-")

        out_doc = pymupdf.open(stream=dl_resp.content, filetype="pdf")
        try:
            assert len(out_doc) == 2
            p1 = out_doc[0]
            assert abs(p1.rect.width - 595.0 * 2.0) < 1.0
            assert abs(p1.rect.height - 842.0) < 1.0

            p1_text = p1.get_text()
            # Left side keeps English, right side has Chinese, formula & percentage preserved
            assert "Attention Is All You Need" in p1_text
            assert "注意力就是你所需要的一切" in p1_text
            assert "softmax" in p1_text
            assert "98.4%" in p1_text
            assert len(p1.get_drawings()) >= 2

            p2_text = out_doc[1].get_text()
            assert "Multi-head attention" in p2_text
            assert "多头注意力" in p2_text
        finally:
            out_doc.close()


def test_translated_only_mode_and_cache_hit_without_retranslating(
    tmp_path: Path,
) -> None:
    call_count = 0

    async def mock_translate(segments: list[str], _title: str) -> list[str]:
        nonlocal call_count
        call_count += 1
        return [f"第{idx + 1}段译文：模型基于注意力机制实现高效建模。" for idx, _ in enumerate(segments)]

    client, settings, db = _build_test_app(tmp_path, translate_fn=mock_translate)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "paper_tr.pdf"
    pdf_path.write_bytes(make_rich_multipage_pdf())
    paper = _seed_paper(db, pdf_path=pdf_path)

    with client:
        r1 = client.post(
            f"/api/papers/{paper['id']}/export-bilingual",
            json={"mode": "translated_only"},
        )
        assert r1.status_code == 200
        done = _wait_for_export(client, paper["id"], mode="translated_only")
        assert done["status"] == "completed"
        first_calls = call_count
        assert first_calls >= 2  # 2 pages translated

        # Download and verify single-page width + Chinese translation + preserved formula
        dl = client.get(
            f"/api/papers/{paper['id']}/export-bilingual/download",
            params={"mode": "translated_only"},
        )
        assert dl.status_code == 200
        doc = pymupdf.open(stream=dl.content, filetype="pdf")
        try:
            assert len(doc) == 2
            assert abs(doc[0].rect.width - 595.0) < 1.0
            p1_text = doc[0].get_text()
            assert "第1段译文" in p1_text
            assert "Attention Is All You Need" not in p1_text
            assert "softmax" in p1_text
            assert len(doc[0].get_drawings()) >= 1
        finally:
            doc.close()

        # Second request without refresh hits cache and does NOT call translate again
        r_cached = client.post(
            f"/api/papers/{paper['id']}/export-bilingual",
            json={"mode": "translated_only", "refresh": False},
        )
        assert r_cached.status_code == 200
        cached_body = r_cached.json()
        assert cached_body["status"] == "completed"
        assert cached_body["cached"] is True
        assert call_count == first_calls

        # Explicit refresh re-runs translation
        r_refresh = client.post(
            f"/api/papers/{paper['id']}/export-bilingual",
            json={"mode": "translated_only", "refresh": True},
        )
        assert r_refresh.status_code == 200
        done2 = _wait_for_export(client, paper["id"], mode="translated_only")
        assert done2["status"] == "completed"
        assert call_count > first_calls


def test_export_validation_errors_missing_pdf_and_missing_api_key(
    tmp_path: Path,
) -> None:
    client, settings, db = _build_test_app(tmp_path)
    paper_no_pdf = _seed_paper(db, title="No PDF Paper", arxiv_id="2401.00001", pdf_path=None)

    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "with_pdf.pdf"
    pdf_path.write_bytes(make_rich_multipage_pdf())
    paper_with_pdf = _seed_paper(
        db,
        title="Has PDF Paper",
        arxiv_id="2401.00002",
        pdf_path=pdf_path,
    )

    with client:
        # 1. Paper without PDF -> 400 with Chinese message
        r_no_pdf = client.post(
            f"/api/papers/{paper_no_pdf['id']}/export-bilingual",
            json={"mode": "side_by_side"},
        )
        assert r_no_pdf.status_code == 400
        assert "PDF" in r_no_pdf.json()["detail"]

        # 2. Paper with PDF but missing API key -> 400 with Chinese API Key prompt
        r_no_key = client.post(
            f"/api/papers/{paper_with_pdf['id']}/export-bilingual",
            json={"mode": "side_by_side"},
        )
        assert r_no_key.status_code == 400
        assert "请先在设置中配置 API Key" in r_no_key.json()["detail"]

        # 3. Downloading before export exists -> 404
        r_dl = client.get(
            f"/api/papers/{paper_with_pdf['id']}/export-bilingual/download",
            params={"mode": "side_by_side"},
        )
        assert r_dl.status_code == 404


def test_export_with_llm_mock_transport_and_batch_fallback(tmp_path: Path) -> None:
    llm_requests: list[str] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_msg = body["messages"][-1]["content"]
        llm_requests.append(user_msg)

        # Page 2 has 2 prose blocks -> return invalid JSON first to exercise per-segment fallback
        if "严格返回长度为 2 的 JSON 数组" in user_msg:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "NOT_A_VALID_JSON_ARRAY"}}]},
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "这是通过 OpenAI 兼容接口翻译得到的中文段落。"
                        }
                    }
                ]
            },
        )

    client, settings, db = _build_test_app(tmp_path, llm_handler=llm_handler)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "llm_fallback.pdf"
    pdf_path.write_bytes(make_rich_multipage_pdf())
    paper = _seed_paper(db, pdf_path=pdf_path)

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://mock-llm.local/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-mock-export-5678",
            },
        )

        r = client.post(
            f"/api/papers/{paper['id']}/export-bilingual",
            json={"mode": "side_by_side"},
        )
        assert r.status_code == 200
        done = _wait_for_export(client, paper["id"], mode="side_by_side")
        assert done["status"] == "completed"
        # 1 call for page 1 single block + 1 failed batch call + 2 fallback single-segment calls = 4
        assert len(llm_requests) == 4


def test_export_endpoints_respect_passcode_auth_guard(tmp_path: Path) -> None:
    client, settings, db = _build_test_app(tmp_path)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "auth_paper.pdf"
    pdf_path.write_bytes(make_rich_multipage_pdf())
    paper = _seed_paper(db, pdf_path=pdf_path)

    with client:
        # Setup local passcode auth then logout
        setup_resp = client.post(
            "/api/auth/setup",
            json={"display_name": "研究员", "passcode": "secret-123"},
        )
        assert setup_resp.status_code == 200
        client.post("/api/auth/logout")

        for method, url in (
            ("GET", f"/api/papers/{paper['id']}/export-bilingual/status"),
            ("POST", f"/api/papers/{paper['id']}/export-bilingual"),
            ("GET", f"/api/papers/{paper['id']}/export-bilingual/download"),
        ):
            resp = client.request(method, url)
            assert resp.status_code == 401
            assert "请先登录" in resp.json()["detail"]

        # Login restores access
        login_resp = client.post("/api/auth/login", json={"passcode": "secret-123"})
        assert login_resp.status_code == 200
        status_resp = client.get(f"/api/papers/{paper['id']}/export-bilingual/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == "idle"


def test_export_max_pages_and_failure_status_persistence(tmp_path: Path) -> None:
    async def ok_translate(segments: list[str], _title: str) -> list[str]:
        return [f"译文：{s[:18]}" for s in segments]

    client, settings, db = _build_test_app(tmp_path, translate_fn=ok_translate)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "max_pages.pdf"
    pdf_path.write_bytes(make_rich_multipage_pdf())
    paper = _seed_paper(db, title="Max Pages Paper", arxiv_id="2402.00001", pdf_path=pdf_path)

    with client:
        r = client.post(
            f"/api/papers/{paper['id']}/export-bilingual",
            json={"mode": "side_by_side", "max_pages": 1},
        )
        assert r.status_code == 200
        done = _wait_for_export(client, paper["id"], mode="side_by_side")
        assert done["status"] == "completed"
        assert done["total_pages"] == 1
        assert done["current_page"] == 1

        dl = client.get(done["download_url"])
        assert dl.status_code == 200
        out_doc = pymupdf.open(stream=dl.content, filetype="pdf")
        try:
            assert len(out_doc) == 1
        finally:
            out_doc.close()

    # Separate app with failing LLM upstream -> persists failed status with Chinese error
    def fail_llm(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Invalid API key"}})

    fail_client, fail_settings, fail_db = _build_test_app(
        tmp_path / "fail_case",
        llm_handler=fail_llm,
    )
    fail_settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    fail_pdf = fail_settings.pdf_dir / "fail.pdf"
    fail_pdf.write_bytes(make_rich_multipage_pdf())
    fail_paper = _seed_paper(
        fail_db,
        title="Fail Export Paper",
        arxiv_id="2402.00002",
        pdf_path=fail_pdf,
    )

    with fail_client:
        fail_client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://mock-llm.local/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-bad-key",
            },
        )
        r_fail = fail_client.post(
            f"/api/papers/{fail_paper['id']}/export-bilingual",
            json={"mode": "side_by_side"},
        )
        assert r_fail.status_code == 200
        failed_status = _wait_for_export(fail_client, fail_paper["id"], mode="side_by_side")
        assert failed_status["status"] == "failed"
        assert failed_status["error"] and "API Key" in failed_status["error"]
        assert failed_status["download_url"] is None


def test_batch_empty_response_retries_and_downgrades_to_succeed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Batch returns empty content -> retries & downgrades to single-segment and finishes cleanly."""
    monkeypatch.setattr(export_mod, "_RETRY_BASE_DELAY_SECONDS", 0.0)
    batch_attempts = 0
    single_calls: list[str] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        nonlocal batch_attempts
        body = json.loads(request.content.decode("utf-8"))
        user_msg = body["messages"][-1]["content"]

        # Page 2 batch consistently returns empty content -> triggers batch retry then single-segment fallback
        if "严格返回长度为 2 的 JSON 数组" in user_msg:
            batch_attempts += 1
            return httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"content": ""}}]},
            )

        single_calls.append(user_msg)
        if "Attention Is All You Need" in user_msg:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "注意力就是你所需要的一切。"}}]},
            )
        if "Experiments demonstrate" in user_msg:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "实验表明模型翻译质量更优。"}}]},
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "多头注意力支持多子空间并行建模。"}}]},
        )

    client, settings, db = _build_test_app(tmp_path, llm_handler=llm_handler)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "batch_empty.pdf"
    pdf_path.write_bytes(make_rich_multipage_pdf())
    paper = _seed_paper(db, title="Batch Empty Recovery", arxiv_id="2403.00001", pdf_path=pdf_path)

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://api.deepseek.com",
                "model": "deepseek-flash",
                "api_key": "sk-mock-deepseek-1111",
            },
        )
        r = client.post(
            f"/api/papers/{paper['id']}/export-bilingual",
            json={"mode": "translated_only"},
        )
        assert r.status_code == 200
        done = _wait_for_export(client, paper["id"], mode="translated_only")
        assert done["status"] == "completed"
        assert done["error"] is None
        assert done["warning"] is None
        assert batch_attempts == 2  # initial + 1 batch retry before downgrading
        assert len(single_calls) == 3  # page 1 (1 block) + page 2 (2 downgraded blocks)

        dl = client.get(done["download_url"])
        assert dl.status_code == 200
        out_doc = pymupdf.open(stream=dl.content, filetype="pdf")
        try:
            assert "注意力就是你所需要的一切" in out_doc[0].get_text()
            p2_text = out_doc[1].get_text()
            assert "实验表明模型翻译质量更优" in p2_text
            assert "多头注意力支持多子空间并行建模" in p2_text
        finally:
            out_doc.close()


def test_persistent_empty_segment_keeps_original_text_with_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When one block stays empty after retries, keep its original English and complete with warning."""
    monkeypatch.setattr(export_mod, "_RETRY_BASE_DELAY_SECONDS", 0.0)
    empty_block_attempts = 0

    def llm_handler(request: httpx.Request) -> httpx.Response:
        nonlocal empty_block_attempts
        body = json.loads(request.content.decode("utf-8"))
        user_msg = body["messages"][-1]["content"]

        # Page 2 batch fails with empty content -> downgrades to single-segment
        if "严格返回长度为 2 的 JSON 数组" in user_msg:
            return httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"content": ""}}]},
            )

        # Second block on page 2 always returns empty even after retries
        if "Multi-head attention" in user_msg:
            empty_block_attempts += 1
            return httpx.Response(
                200,
                json={"choices": [{"finish_reason": "stop", "message": {"content": "   "}}]},
            )

        if "Attention Is All You Need" in user_msg:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "第一页中文译文成功。"}}]},
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "第二页首段中文译文成功。"}}]},
        )

    client, settings, db = _build_test_app(tmp_path, llm_handler=llm_handler)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "partial_fallback.pdf"
    pdf_path.write_bytes(make_rich_multipage_pdf())
    paper = _seed_paper(
        db,
        title="Partial Fallback Paper",
        arxiv_id="2403.00002",
        pdf_path=pdf_path,
    )

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://api.deepseek.com",
                "model": "deepseek-flash",
                "api_key": "sk-mock-deepseek-2222",
            },
        )
        r = client.post(
            f"/api/papers/{paper['id']}/export-bilingual",
            json={"mode": "translated_only"},
        )
        assert r.status_code == 200
        done = _wait_for_export(client, paper["id"], mode="translated_only")
        assert done["status"] == "completed"
        assert done["error"] is None
        assert done["warning"] == "有 1 处段落翻译为空，已保留原文"
        assert empty_block_attempts == 3  # 1 initial + 2 retries

        dl = client.get(done["download_url"])
        assert dl.status_code == 200
        out_doc = pymupdf.open(stream=dl.content, filetype="pdf")
        try:
            assert "第一页中文译文成功" in out_doc[0].get_text()
            p2_text = out_doc[1].get_text()
            assert "第二页首段中文译文成功" in p2_text
            # Original English text is preserved intact for the failed block
            assert "Multi-head attention" in p2_text
        finally:
            out_doc.close()

        # Verify empty/failed block was NOT persisted into the segment translation cache
        tx_cache_file = settings.resolved_cache_dir / f"export_tx_{paper['id']}.json"
        assert tx_cache_file.is_file()
        tx_cache_data = json.loads(tx_cache_file.read_text(encoding="utf-8"))
        entries = tx_cache_data["entries"]
        assert len(entries) == 2
        assert all(isinstance(v, str) and v.strip() for v in entries.values())


def test_checkpoint_tx_cache_reuses_completed_pages_after_fatal_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Page 1 succeeds & persists cache, Page 2 hits fatal 401; retry skips Page 1 via cache."""
    monkeypatch.setattr(export_mod, "_RETRY_BASE_DELAY_SECONDS", 0.0)
    phase = {"fail_page2": True}
    seen_page1_calls = 0
    seen_page2_calls = 0

    def llm_handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_page1_calls, seen_page2_calls
        body = json.loads(request.content.decode("utf-8"))
        user_msg = body["messages"][-1]["content"]

        if "Attention Is All You Need" in user_msg:
            seen_page1_calls += 1
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "第1页已缓存的中文译文。"}}]},
            )

        seen_page2_calls += 1
        if phase["fail_page2"]:
            return httpx.Response(
                401,
                json={"error": {"message": "Unauthorized on page 2"}},
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                ["第2页首段译文。", "第2页次段译文。"],
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            },
        )

    client, settings, db = _build_test_app(tmp_path, llm_handler=llm_handler)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "checkpoint_resume.pdf"
    pdf_path.write_bytes(make_rich_multipage_pdf())
    paper = _seed_paper(
        db,
        title="Checkpoint Resume Paper",
        arxiv_id="2403.00003",
        pdf_path=pdf_path,
    )

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://api.deepseek.com",
                "model": "deepseek-flash",
                "api_key": "sk-mock-deepseek-3333",
            },
        )

        # First attempt fails on page 2 with fatal 401
        r1 = client.post(
            f"/api/papers/{paper['id']}/export-bilingual",
            json={"mode": "side_by_side", "refresh": False},
        )
        assert r1.status_code == 200
        st1 = _wait_for_export(client, paper["id"], mode="side_by_side")
        assert st1["status"] == "failed"
        assert "API Key" in (st1["error"] or "")
        assert seen_page1_calls == 1
        assert seen_page2_calls == 1

        # Page 1 translation is already checkpointed on disk
        tx_cache_file = settings.resolved_cache_dir / f"export_tx_{paper['id']}.json"
        assert tx_cache_file.is_file()
        cached_entries = json.loads(tx_cache_file.read_text(encoding="utf-8"))["entries"]
        assert len(cached_entries) == 1

        # Fix upstream and retry with refresh=False -> Page 1 hits cache (0 new calls for Page 1)
        phase["fail_page2"] = False
        r2 = client.post(
            f"/api/papers/{paper['id']}/export-bilingual",
            json={"mode": "side_by_side", "refresh": False},
        )
        assert r2.status_code == 200
        st2 = _wait_for_export(client, paper["id"], mode="side_by_side")
        assert st2["status"] == "completed"
        assert seen_page1_calls == 1  # Page 1 was NOT re-translated
        assert seen_page2_calls == 2  # Only Page 2 was called on retry


def test_llm_multipart_list_content_and_length_truncation_handling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify multipart list message.content parsing and finish_reason='length' with reasoning_content."""
    monkeypatch.setattr(export_mod, "_RETRY_BASE_DELAY_SECONDS", 0.0)
    seen_max_tokens: list[int | None] = []
    call_idx = 0
    fail_until_call = 2

    def llm_handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        body = json.loads(request.content.decode("utf-8"))
        seen_max_tokens.append(body.get("max_tokens"))

        if call_idx <= fail_until_call:
            # Simulate reasoning model exhausting max_tokens -> empty content + finish_reason='length'
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {
                                "content": "",
                                "reasoning_content": "Let me think carefully about this translation...",
                            },
                        }
                    ]
                },
            )
        # Retry succeeds with OpenAI multipart list content format
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": [
                                {"type": "text", "text": "多段列表译文第一句。"},
                                {"type": "text", "text": "多段列表译文第二句。"},
                            ]
                        },
                    }
                ]
            },
        )

    store = LLMSettingsStore(tmp_path / "llm_settings.json")
    store.update(
        base_url="https://api.deepseek.com",
        model="deepseek-flash",
        api_key="sk-mock-list-4444",
    )
    client = LLMClient(store, transport=httpx.MockTransport(llm_handler))

    # 1. Direct LLMClient call raises clear length_truncated retryable error if retry also truncates
    import asyncio

    with pytest.raises(LLMServiceError) as exc_info:
        asyncio.run(
            client.chat_completion(
                messages=[{"role": "user", "content": "Translate this."}],
                max_tokens=1024,
            )
        )
    assert exc_info.value.code == "length_truncated"
    assert exc_info.value.retryable is True
    assert exc_info.value.finish_reason == "length"
    assert "思考过程" in str(exc_info.value)

    # 2. Next direct call parses multipart list content cleanly
    text = asyncio.run(
        client.chat_completion(
            messages=[{"role": "user", "content": "Translate this."}],
            max_tokens=2048,
        )
    )
    assert "多段列表译文第一句。" in text
    assert "多段列表译文第二句。" in text

    # 3. End-to-end helper retries on length_truncated with increased max_tokens
    call_idx = 0
    fail_until_call = 1
    seen_max_tokens.clear()
    translations, fallbacks = asyncio.run(
        export_mod.translate_segments_with_llm_detailed(
            client,
            ["Attention is a key mechanism in modern transformers."],
            "Test Paper",
        )
    )
    assert fallbacks == 0
    assert len(translations) == 1
    assert "多段列表译文第一句。" in translations[0]
    assert len(seen_max_tokens) == 2
    assert (seen_max_tokens[1] or 0) > (seen_max_tokens[0] or 0)


def test_fatal_auth_error_401_aborts_immediately_without_retries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fatal 401 auth errors must abort immediately without retrying or falling back to English."""
    monkeypatch.setattr(export_mod, "_RETRY_BASE_DELAY_SECONDS", 0.0)
    call_count = 0

    def auth_fail_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        return httpx.Response(401, json={"error": {"message": "Invalid API Key"}})

    client, settings, db = _build_test_app(tmp_path, llm_handler=auth_fail_handler)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "fatal_401.pdf"
    pdf_path.write_bytes(make_rich_multipage_pdf())
    paper = _seed_paper(db, title="Fatal 401 Paper", arxiv_id="2403.00004", pdf_path=pdf_path)

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://api.deepseek.com",
                "model": "deepseek-flash",
                "api_key": "sk-invalid-key",
            },
        )
        r = client.post(
            f"/api/papers/{paper['id']}/export-bilingual",
            json={"mode": "side_by_side"},
        )
        assert r.status_code == 200
        st = _wait_for_export(client, paper["id"], mode="side_by_side")
        assert st["status"] == "failed"
        assert "API Key" in (st["error"] or "")
        assert st["warning"] is None
        assert call_count == 1  # Aborted immediately on the very first 401
