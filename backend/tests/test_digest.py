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
from tests.test_figure_extract import make_pdf_with_vector_figures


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


def test_v2_digest_rich_fields_figure_backfill_and_max_tokens(tmp_path: Path) -> None:
    captured_requests: list[dict[str, Any]] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append(body)
        # Deliberately include a forged figure id and wrong url/page to verify server-side backfill
        payload = {
            "one_liner": "这篇论文用稀疏路由编码器替代全局稠密注意力，将 64K 长上下文显存占用压低约一半。实验在三类长文本基准上保持接近稠密基线的准确率。",
            "problem": {
                "text": "标准自注意力的显存与计算量随长度二次增长，导致长文档推理难以扩展。",
                "pages": [1],
            },
            "innovations": [
                {
                    "title": "局部编码与全局稀疏路由解耦",
                    "detail": "先在局部窗口压缩记忆槽位，再只对高相关槽位执行跨段路由，避免全对全矩阵乘法。",
                    "vs_prior": "相较滑动窗口注意力保留了跨段长程信息，相较全局注意力把复杂度从二次降为近线性。",
                    "pages": [1],
                }
            ],
            "intuition": {
                "text": "大多数长文本依赖只需访问少量关键记忆槽，而非所有历史词元。",
                "pages": [1],
            },
            "method_steps": [
                {
                    "title": "压缩记忆缓存",
                    "detail": "将局部片段汇聚为固定数量的记忆槽，并在路由前做层归一化防坍缩。",
                    "pages": [1],
                }
            ],
            "experiment_design": {
                "datasets": "WMT14、PG-19 与 LongBench 长文本基准。",
                "baselines": "稠密自注意力、滑动窗口注意力与线性循环模型。",
                "metrics": "准确率（%）、困惑度与峰值显存占用。",
                "setup": "在相同词元预算和硬件下运行三组随机种子取均值。",
                "ablation_note": "分别移除记忆缓存与路由归一化以验证两者对长程精度与稳定性的独立贡献。",
                "pages": [2, 3],
            },
            "key_results": [
                {
                    "finding": "在 4K 至 64K 长度范围内保持稳定扩展趋势",
                    "evidence": "长上下文准确率曲线显著优于线性循环基线，且在 64K 下接近稠密注意力上限。",
                    "pages": [2],
                }
            ],
            "limitations": [
                {"point": "稀疏路由对超参和归一化较敏感，缺少极短序列收益。", "pages": [3]}
            ],
            "takeaways": {
                "text": "把局部细节与全局检索分层处理，是在受限显存下扩展上下文的实用路径。",
                "next_focus": "可进一步检验该路由结构在多模态长视频序列中的吞吐表现。",
            },
            "figures": [
                {
                    "id": "fig_1",
                    "section": "method",
                    "explanation": "展示输入编码器、记忆缓存与稀疏路由模块的数据流关系。",
                    "focus": "重点观察记忆缓存如何把局部特征汇聚后送入稀疏路由块。",
                    "url": "https://evil.example/fake.png",
                    "page": 99,
                },
                {
                    "id": "fig_2",
                    "section": "results",
                    "explanation": "对比 4K 到 64K 上下文长度下的准确率变化曲线。",
                    "focus": "关注 32K 之后两条曲线拉开差距的拐点。",
                },
                {
                    "id": "fig_99",
                    "section": "results",
                    "explanation": "模型编造的不存在插图，应当被服务端过滤。",
                    "focus": "无",
                },
            ],
            "prerequisites": [
                {"concept": "Sparse Attention", "why": "理解稀疏路由如何替代全连接注意力。", "pages": [1]}
            ],
            "follow_up_questions": [
                {"question": "稀疏路由与 KV Cache 压缩结合的效果如何？", "direction": "forward"}
            ],
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]},
        )

    client, settings, db = _build_digest_test_app(tmp_path, llm_handler=llm_handler)
    pdf_path = make_pdf_with_vector_figures(settings.pdf_dir / "rich_paper.pdf")
    paper = _seed_paper(db, title="Structured Representation Learning", pdf_path=pdf_path)

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://mock-llm.local/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-v2-test",
            },
        )
        r = client.post(f"/api/papers/{paper['id']}/digest", json={"refresh": False})
        assert r.status_code == 200
        d = r.json()

        # Verify upgraded max_tokens & communication principles in prompt
        assert len(captured_requests) == 1
        assert captured_requests[0]["max_tokens"] >= 8192
        sys_prompt = captured_requests[0]["messages"][0]["content"]
        assert "先给结论" in sys_prompt
        assert "delve" in sys_prompt
        user_prompt = captured_requests[0]["messages"][1]["content"]
        assert "id=fig_1" in user_prompt

        # Verify rich v2 fields
        assert len(d["innovations"]) == 1
        assert d["innovations"][0]["vs_prior"].startswith("相较滑动窗口")
        assert d["experiment_design"]["datasets"].startswith("WMT14")
        assert d["experiment_design"]["pages"] == [2, 3]
        assert "实用路径" in d["takeaways"]["text"]
        assert "多模态" in d["takeaways"]["next_focus"]

        # Verify figures were matched & server-backfilled (forged fig_99 dropped, fake url/page overwritten)
        assert [f["id"] for f in d["figures"]] == ["fig_1", "fig_2"]
        f1 = d["figures"][0]
        assert f1["url"] == f"/api/papers/{paper['id']}/figures/fig_1"
        assert f1["page"] == 1
        assert f1["section"] == "method"
        assert len(f1["bbox"]) == 4
        assert f1["page_width"] == 612.0
        assert f1["page_height"] == 792.0
        assert "Overall architecture" in f1["caption"]

        # Cached GET preserves all v2 fields including figures
        r_cached = client.get(f"/api/papers/{paper['id']}/digest")
        assert r_cached.status_code == 200
        assert r_cached.json()["cached"] is True
        assert [f["id"] for f in r_cached.json()["digest"]["figures"]] == ["fig_1", "fig_2"]


def test_legacy_v1_digest_cache_remains_compatible(tmp_path: Path) -> None:
    client, settings, db = _build_digest_test_app(tmp_path)
    paper = _seed_paper(db, title="Legacy Cached Paper", arxiv_id="2305.00001", pdf_path=None)

    # Write a v1 cache file missing innovations, experiment_design, takeaways, figures
    legacy_payload = {
        "paper_id": paper["id"],
        "source": "full_text",
        "one_liner": "旧版精简缓存的一句话总结。",
        "problem": {"text": "旧版问题描述。", "pages": [1]},
        "intuition": {"text": "旧版核心直觉。", "pages": [2]},
        "method_steps": [{"title": "旧版步骤", "detail": "旧版细节。", "pages": [3]}],
        "key_results": [{"finding": "旧版结论", "evidence": "旧版证据", "pages": [5]}],
        "limitations": [{"point": "旧版局限", "pages": [7]}],
        "prerequisites": [{"concept": "旧版概念", "why": "基础", "pages": [1]}],
        "follow_up_questions": [{"question": "旧版问题？", "direction": "both"}],
        "generated_at": "2026-01-01T00:00:00Z",
    }
    cache_file = settings.resolved_cache_dir / f"digest_{paper['id']}.json"
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(legacy_payload, ensure_ascii=False), encoding="utf-8")

    with client:
        r_get = client.get(f"/api/papers/{paper['id']}/digest")
        assert r_get.status_code == 200
        body = r_get.json()
        assert body["cached"] is True
        d = body["digest"]
        assert d["one_liner"] == "旧版精简缓存的一句话总结。"
        assert d["innovations"] == []
        assert d["experiment_design"] is None
        assert d["takeaways"] is None
        assert d["figures"] == []

        r_post = client.post(f"/api/papers/{paper['id']}/digest", json={"refresh": False})
        assert r_post.status_code == 200
        assert r_post.json()["cached"] is True
        assert r_post.json()["figures"] == []


def test_abstract_only_digest_has_empty_figures(tmp_path: Path) -> None:
    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = {
            "one_liner": "无 PDF 时基于摘要生成导读。",
            "problem": {"text": "问题。", "pages": [1]},
            "innovations": [{"title": "改动", "detail": "说明", "vs_prior": "差异", "pages": [2]}],
            "experiment_design": {"datasets": "ImageNet", "pages": [4]},
            "figures": [{"id": "fig_1", "section": "method", "explanation": "编造图"}],
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]},
        )

    client, _settings, db = _build_digest_test_app(tmp_path, llm_handler=llm_handler)
    paper = _seed_paper(db, title="Abstract Only V2", arxiv_id=None, pdf_path=None)

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://mock-llm.local/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-abstract-v2",
            },
        )
        r = client.post(f"/api/papers/{paper['id']}/digest", json={"refresh": False})
        assert r.status_code == 200
        d = r.json()
        assert d["source"] == "abstract_only"
        assert d["figures"] == []
        assert d["innovations"][0]["pages"] == []
        assert d["experiment_design"]["pages"] == []
