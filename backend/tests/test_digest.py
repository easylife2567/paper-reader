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
from app.services.auth_service import AuthService
from tests.test_ai_and_pdf import make_multipage_pdf


def _build_digest_test_app(
    tmp_path: Path,
    *,
    llm_handler: Any = None,
) -> tuple[TestClient, Settings, Database]:
    settings = Settings(
        db_path=tmp_path / "paperreader.db",
        pdf_dir=tmp_path / "pdfs",
        venue_config_path=BACKEND_DIR / "config" / "venue_tiers.json",
        recommender_config_path=tmp_path / "recommender_config.json",
        cache_dir=tmp_path / "cache",
        llm_settings_path=tmp_path / "llm_settings.json",
        profile_path=tmp_path / "profile.json",
    )
    llm_store = LLMSettingsStore(settings.resolved_llm_settings_path)
    llm_transport = httpx.MockTransport(llm_handler) if llm_handler else None
    llm_client = LLMClient(llm_store, transport=llm_transport)
    academic_client = AcademicClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(404, json={}))
    )
    auth_service = AuthService(settings.resolved_profile_path)

    app = create_app(
        settings=settings,
        academic_client=academic_client,
        llm_settings_store=llm_store,
        llm_client=llm_client,
        auth_service=auth_service,
    )
    return TestClient(app), settings, app.state.db


def _seed_paper(
    db: Database,
    *,
    title: str = "Attention Is All You Need",
    abstract: str = "We propose the Transformer architecture based solely on attention mechanisms.",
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


def test_get_digest_readonly_without_key_and_cache_hit(tmp_path: Path) -> None:
    llm_calls: list[dict[str, Any]] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        llm_calls.append(body)
        payload = {
            "one_liner": "完全抛弃循环与卷积，仅靠多头自注意力实现高效并行序列建模。",
            "problem": {"text": "RNN 必须按时间步串行计算，长程依赖建模成本高。", "pages": [1]},
            "intuition": {"text": "任意两个词元之间直接建立注意力连接，将路径长度缩短为常数。", "pages": [2]},
            "method_steps": [
                {"title": "缩放点积注意力", "detail": "除以 sqrt(dk) 保持梯度稳定。", "pages": [2]},
            ],
            "key_results": [
                {"finding": "WMT14 英德翻译达到 28.4 BLEU", "evidence": "训练耗时显著低于既有 RNN 模型。", "pages": [3]},
            ],
            "limitations": [{"point": "自注意力随序列长度呈二次复杂度。", "pages": [3]}],
            "prerequisites": [{"concept": "Seq2Seq 注意力机制", "why": "理解编码器-解码器对齐思想。", "pages": [1]}],
            "follow_up_questions": [{"question": "如何降低长序列下的二次注意力复杂度？", "direction": "forward"}],
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]},
        )

    client, settings, db = _build_digest_test_app(tmp_path, llm_handler=llm_handler)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "transformer.pdf"
    pdf_path.write_bytes(
        make_multipage_pdf(
            [
                ["Page 1 Introduction", "Recurrent models process sequentially."],
                ["Page 2 Multi-Head Attention", "Scaled dot-product attention divides by sqrt dk."],
                ["Page 3 Experiments", "WMT14 En-De achieves 28.4 BLEU."],
            ]
        )
    )
    paper = _seed_paper(db, pdf_path=pdf_path)

    with client:
        # 1. No API key & no cache -> GET returns 200 cached=False, never calls LLM
        r_miss = client.get(f"/api/papers/{paper['id']}/digest")
        assert r_miss.status_code == 200
        assert r_miss.json() == {"cached": False, "digest": None}
        assert len(llm_calls) == 0

        # 2. Unknown paper returns 404
        assert client.get("/api/papers/pap_missing/digest").status_code == 404

        # 3. POST without API key returns friendly 400
        r_no_key = client.post(f"/api/papers/{paper['id']}/digest", json={"refresh": False})
        assert r_no_key.status_code == 400
        assert "API Key" in r_no_key.json()["detail"]

        # 4. Configure key and generate
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://mock-llm.local/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-digest-test",
            },
        )
        r_gen = client.post(f"/api/papers/{paper['id']}/digest", json={"refresh": False})
        assert r_gen.status_code == 200
        d = r_gen.json()
        assert d["source"] == "full_text"
        assert d["cached"] is False
        assert d["paper_id"] == paper["id"]
        assert len(llm_calls) == 1
        assert llm_calls[0]["max_tokens"] >= 4096
        assert (settings.resolved_cache_dir / f"digest_{paper['id']}.json").is_file()

        # 5. Clear API key; GET and POST(refresh=False) both serve from disk cache without calling LLM
        client.put("/api/settings/llm", json={"clear_api_key": True})

        r_hit_get = client.get(f"/api/papers/{paper['id']}/digest")
        assert r_hit_get.status_code == 200
        body_get = r_hit_get.json()
        assert body_get["cached"] is True
        assert body_get["digest"]["one_liner"] == d["one_liner"]
        assert body_get["digest"]["cached"] is True

        r_hit_post = client.post(f"/api/papers/{paper['id']}/digest", json={"refresh": False})
        assert r_hit_post.status_code == 200
        assert r_hit_post.json()["cached"] is True
        assert len(llm_calls) == 1


def test_full_text_digest_clamps_pages_and_supports_refresh(tmp_path: Path) -> None:
    call_count = 0

    def llm_handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        payload = {
            "one_liner": f"第 {call_count} 版精读：通过缩放点积注意力替代循环结构。",
            "problem": {"text": "串行计算难以扩展。", "pages": [0, -3, 1, 99]},
            "intuition": {"text": "全连接注意力一步建模长距离依赖。", "pages": ["p.2", "12", "invalid"]},
            "method_steps": [
                {"title": "编码器堆叠", "detail": "残差连接配合层归一化。", "pages": [2, 2, 10]},
            ],
            "key_results": [
                {"finding": "显著提升翻译质量", "evidence": "28.4 BLEU", "pages": [42]},
            ],
            "limitations": [{"point": "显存占用较高。", "pages": [-1, 5]}],
            "prerequisites": [{"concept": "注意力机制", "why": "基础组件。", "pages": [1, 8]}],
            "follow_up_questions": [
                {"question": "稀疏注意力如何改进？", "direction": "forward"},
                {"question": "无效方向应兜底", "direction": "sideways"},
            ],
        }
        wrapped = f"下面是为您生成的精读：\n```json\n{json.dumps(payload, ensure_ascii=False)}\n```"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": wrapped}}]},
        )

    client, settings, db = _build_digest_test_app(tmp_path, llm_handler=llm_handler)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "three_pages.pdf"
    pdf_path.write_bytes(
        make_multipage_pdf(
            [
                ["Page 1 Problem"],
                ["Page 2 Method"],
                ["Page 3 Results"],
            ]
        )
    )
    paper = _seed_paper(db, pdf_path=pdf_path)

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://mock-llm.local/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-clamp-test",
            },
        )
        r1 = client.post(f"/api/papers/{paper['id']}/digest", json={"refresh": False})
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["source"] == "full_text"
        # Total pages = 3 -> all page references must be clamped into [1, 3], sorted & deduplicated
        assert d1["problem"]["pages"] == [1, 3]
        assert d1["intuition"]["pages"] == [2, 3]
        assert d1["method_steps"][0]["pages"] == [2, 3]
        assert d1["key_results"][0]["pages"] == [3]
        assert d1["limitations"][0]["pages"] == [1, 3]
        assert d1["prerequisites"][0]["pages"] == [1, 3]
        assert d1["follow_up_questions"][1]["direction"] == "both"
        assert "第 1 版精读" in d1["one_liner"]

        # refresh=True regenerates via LLM and overwrites cache
        r2 = client.post(f"/api/papers/{paper['id']}/digest", json={"refresh": True})
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["cached"] is False
        assert "第 2 版精读" in d2["one_liner"]
        assert call_count == 2


def test_abstract_only_fallback_clears_pages(tmp_path: Path) -> None:
    def llm_handler(request: httpx.Request) -> httpx.Response:
        # Even if model hallucinates pages on an abstract-only paper, backend must force pages=[]
        payload = {
            "one_liner": "基于摘要的轻量导读：用纯注意力取代循环网络。",
            "problem": {"text": "传统序列模型难以并行。", "pages": [1, 2]},
            "intuition": {"text": "用自注意力建立全局依赖。", "pages": [3]},
            "method_steps": [{"title": "多头注意力", "detail": "多子空间并行对齐。", "pages": [4]}],
            "key_results": [],
            "limitations": [{"point": "摘要未披露完整消融实验细节。", "pages": [5]}],
            "prerequisites": [{"concept": "Encoder-Decoder", "why": "理解模型框架。", "pages": [1]}],
            "follow_up_questions": [{"question": "后续如何改进位置编码？", "direction": "forward"}],
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]},
        )

    client, _settings, db = _build_digest_test_app(tmp_path, llm_handler=llm_handler)
    paper = _seed_paper(db, pdf_path=None)

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://mock-llm.local/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-abstract-test",
            },
        )
        r = client.post(f"/api/papers/{paper['id']}/digest", json={"refresh": False})
        assert r.status_code == 200
        d = r.json()
        assert d["source"] == "abstract_only"
        assert d["problem"]["pages"] == []
        assert d["intuition"]["pages"] == []
        assert d["method_steps"][0]["pages"] == []
        assert d["limitations"][0]["pages"] == []
        assert d["prerequisites"][0]["pages"] == []


def test_partial_json_tolerance_and_malformed_json_error(tmp_path: Path) -> None:
    mode = {"kind": "partial"}

    def llm_handler(request: httpx.Request) -> httpx.Response:
        if mode["kind"] == "partial":
            # Missing several optional lists and string-typed problem/intuition
            partial = {
                "one_liner": "极简容错精读。",
                "problem": "直接返回了纯字符串问题。",
            }
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": f"```json\n{json.dumps(partial, ensure_ascii=False)}\n```"}}]},
            )
        # Completely malformed non-JSON text
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "抱歉，这里没有返回任何 JSON 结构。"}}]},
        )

    client, _settings, db = _build_digest_test_app(tmp_path, llm_handler=llm_handler)
    paper_partial = _seed_paper(db, title="Partial Paper", arxiv_id="2401.00001", pdf_path=None)
    paper_bad = _seed_paper(db, title="Malformed Paper", arxiv_id="2401.00002", pdf_path=None)

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://mock-llm.local/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-tolerant-test",
            },
        )

        # Partial JSON succeeds with safe defaults instead of 500
        r_ok = client.post(f"/api/papers/{paper_partial['id']}/digest", json={"refresh": False})
        assert r_ok.status_code == 200
        body_ok = r_ok.json()
        assert body_ok["one_liner"] == "极简容错精读。"
        assert body_ok["problem"] == {"text": "直接返回了纯字符串问题。", "pages": []}
        assert body_ok["method_steps"] == []
        assert body_ok["key_results"] == []
        assert body_ok["limitations"] == []
        assert body_ok["prerequisites"] == []
        assert body_ok["follow_up_questions"] == []

        # Completely malformed JSON returns clean Chinese error (502), never 500
        mode["kind"] = "malformed"
        r_bad = client.post(f"/api/papers/{paper_bad['id']}/digest", json={"refresh": False})
        assert r_bad.status_code == 502
        assert "JSON" in r_bad.json()["detail"] or "解析" in r_bad.json()["detail"]


def test_digest_endpoints_protected_by_passcode_guard(tmp_path: Path) -> None:
    client, _settings, db = _build_digest_test_app(tmp_path)
    paper = _seed_paper(db, pdf_path=None)

    with client:
        # Setup local passcode and logout so session is unauthenticated
        r_setup = client.post(
            "/api/auth/setup",
            json={"display_name": "研究员", "passcode": "secret-pass-42"},
        )
        assert r_setup.status_code == 200
        r_logout = client.post("/api/auth/logout")
        assert r_logout.status_code == 200

        # Both GET and POST /digest must be blocked with 401
        assert client.get(f"/api/papers/{paper['id']}/digest").status_code == 401
        assert (
            client.post(f"/api/papers/{paper['id']}/digest", json={"refresh": False}).status_code
            == 401
        )

        # After login, GET /digest succeeds
        r_login = client.post("/api/auth/login", json={"passcode": "secret-pass-42"})
        assert r_login.status_code == 200
        r_get = client.get(f"/api/papers/{paper['id']}/digest")
        assert r_get.status_code == 200
        assert r_get.json() == {"cached": False, "digest": None}


def test_digest_retries_transient_empty_and_invalidates_on_pdf_upload(tmp_path: Path) -> None:
    attempts = 0

    def llm_handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}]},
            )
        payload = {
            "one_liner": "重试后成功生成的精读。",
            "problem": {"text": "核心问题分析。", "pages": [1]},
            "intuition": {"text": "核心直觉。", "pages": [1]},
            "method_steps": [],
            "key_results": [],
            "limitations": [],
            "prerequisites": [],
            "follow_up_questions": [],
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]},
        )

    client, settings, db = _build_digest_test_app(tmp_path, llm_handler=llm_handler)
    paper = _seed_paper(db, title="Retry Paper", arxiv_id=None, pdf_path=None)

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://mock-llm.local/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-retry-test",
            },
        )
        r_gen = client.post(f"/api/papers/{paper['id']}/digest", json={"refresh": False})
        assert r_gen.status_code == 200
        assert attempts == 2
        assert r_gen.json()["source"] == "abstract_only"
        cache_file = settings.resolved_cache_dir / f"digest_{paper['id']}.json"
        assert cache_file.is_file()

        # Uploading a PDF invalidates the stale abstract_only digest cache
        pdf_bytes = make_multipage_pdf([["Uploaded PDF full text page 1"]])
        r_up = client.post(
            f"/api/papers/{paper['id']}/pdf",
            files={"file": ("uploaded.pdf", pdf_bytes, "application/pdf")},
        )
        assert r_up.status_code == 200
        assert not cache_file.is_file()
        r_after = client.get(f"/api/papers/{paper['id']}/digest")
        assert r_after.status_code == 200
        assert r_after.json() == {"cached": False, "digest": None}
