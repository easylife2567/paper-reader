from __future__ import annotations

import json
import ssl
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.config import BACKEND_DIR, Settings
from app.llm import LLMClient, LLMSettingsStore
from app.main import create_app
from app.services.pdf_service import extract_and_cache_pages, sanitize_utf8_text
from tests.test_api_and_seed import make_minimal_pdf


def _make_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    return Settings(
        db_path=data_dir / "paperreader.db",
        pdf_dir=data_dir / "pdfs",
        venue_config_path=BACKEND_DIR / "config" / "venue_tiers.json",
        recommender_config_path=data_dir / "recommender_config.json",
        cache_dir=data_dir / "cache",
        exports_dir=data_dir / "exports",
        llm_settings_path=data_dir / "llm_settings.json",
        profile_path=data_dir / "profile.json",
    )


def test_sanitize_utf8_text_strips_lone_surrogates_and_nul() -> None:
    dirty = "Equation \ud835\udc65 and lone \ud835 plus \udfff and nul\x00end"
    cleaned = sanitize_utf8_text(dirty)
    assert "\ud835" not in cleaned
    assert "\udc65" not in cleaned
    assert "\udfff" not in cleaned
    assert "\x00" not in cleaned
    assert cleaned.encode("utf-8") == b"Equation  and lone  plus  and nulend"


def test_digest_handles_pdf_text_with_lone_surrogates(tmp_path: Path, monkeypatch) -> None:
    """Reproduces real-world LaTeX PDF math CMap extracting lone surrogate \\ud835."""
    pdf_bytes = make_minimal_pdf(["Attention Mechanism", "Math symbols follow."])

    class _FakePage:
        def extract_text(self) -> str:
            return "Attention Mechanism\nLet \ud835 be a matrix with \udc00 token."

    class _FakeReader:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            self.pages = [_FakePage()]

    monkeypatch.setattr("app.services.pdf_service.PdfReader", _FakeReader)

    settings = _make_settings(tmp_path)
    llm_store = LLMSettingsStore(settings.resolved_llm_settings_path)
    llm_store.update(
        base_url="https://mock.llm.local/v1",
        model="mock-model",
        api_key="sk-test-surrogate",
    )

    digest_json = {
        "one_liner": "这篇论文验证了孤立代理字符不会破坏精读生成。",
        "problem": {"text": "部分论文 PDF 的数学字体 CMap 会产生非法 UTF-16 代理字符。", "pages": [1]},
        "innovations": [],
        "intuition": {"text": "在文本提取源头清理孤立代理字符。", "pages": [1]},
        "method_steps": [],
        "experiment_design": None,
        "key_results": [],
        "limitations": [],
        "takeaways": {"text": "清理后缓存与接口调用均稳定。", "next_focus": "继续测试真实论文。"},
        "figures": [],
        "prerequisites": [],
        "follow_up_questions": [],
    }

    def _mock_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(digest_json, ensure_ascii=False)}}]},
        )

    llm_client = LLMClient(
        llm_store,
        transport=httpx.MockTransport(_mock_handler),
    )
    app = create_app(settings=settings, llm_settings_store=llm_store, llm_client=llm_client)

    with TestClient(app) as client:
        topic_id = client.post("/api/topics", json={"name": "Surrogate Test"}).json()["id"]
        seed_resp = client.post(
            f"/api/topics/{topic_id}/seed",
            files={"file": ("math_surrogate.pdf", pdf_bytes, "application/pdf")},
        )
        assert seed_resp.status_code == 200
        paper_id = seed_resp.json()["seed_paper"]["id"]

        # Direct page extraction writes valid UTF-8 cache without UnicodeEncodeError
        extracted = extract_and_cache_pages(
            paper_id=paper_id,
            pdf_path=settings.pdf_dir / f"{paper_id}.pdf",
            cache_dir=settings.resolved_cache_dir,
            force=True,
        )
        assert "Attention Mechanism" in extracted["pages"][0]["text"]
        assert "\ud835" not in extracted["pages"][0]["text"]

        # Full POST /api/papers/{id}/digest succeeds with 200
        digest_resp = client.post(f"/api/papers/{paper_id}/digest", json={"refresh": True})
        assert digest_resp.status_code == 200, digest_resp.text
        data = digest_resp.json()
        assert data["source"] == "full_text"
        assert "孤立代理字符" in data["one_liner"]


def test_llm_ssl_error_returns_chinese_502_not_raw_500(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    llm_store = LLMSettingsStore(settings.resolved_llm_settings_path)
    llm_store.update(
        base_url="https://mock.tls.local/v1",
        model="mock-model",
        api_key="sk-test-tls",
    )

    def _ssl_fail_handler(_request: httpx.Request) -> httpx.Response:
        raise ssl.SSLCertVerificationError("certificate verify failed")

    llm_client = LLMClient(
        llm_store,
        transport=httpx.MockTransport(_ssl_fail_handler),
    )
    app = create_app(settings=settings, llm_settings_store=llm_store, llm_client=llm_client)

    with TestClient(app) as client:
        topic_id = client.post("/api/topics", json={"name": "TLS Test"}).json()["id"]
        pdf_bytes = make_minimal_pdf(["TLS verification test paper"])
        paper_id = client.post(
            f"/api/topics/{topic_id}/seed",
            files={"file": ("tls.pdf", pdf_bytes, "application/pdf")},
        ).json()["seed_paper"]["id"]

        resp = client.post(f"/api/papers/{paper_id}/digest", json={"refresh": True})
        assert resp.status_code == 502
        assert "证书校验失败" in resp.json()["detail"]
