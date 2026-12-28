from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.llm import LLMClient, LLMServiceError, LLMSettingsStore
from tests.test_ai_and_pdf import _build_test_app, _seed_paper_record, make_multipage_pdf
from tests.test_digest import _build_digest_test_app, _seed_paper


def _make_client(
    tmp_path: Path,
    handler: Any,
    *,
    base_url: str = "https://api.deepseek.com",
    model: str = "deepseek-flash",
) -> tuple[LLMClient, LLMSettingsStore]:
    store = LLMSettingsStore(tmp_path / "llm_settings.json")
    store.update(base_url=base_url, model=model, api_key="sk-offline-mock")
    return LLMClient(store, transport=httpx.MockTransport(handler)), store


def test_reasoning_exhaustion_auto_retries_with_thinking_disabled(tmp_path: Path) -> None:
    """When reasoning exhausts max_tokens, chat_completion auto-retries with thinking disabled."""
    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_bodies.append(body)
        if len(seen_bodies) == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {
                                "content": "",
                                "reasoning_content": "Long internal chain of thought...",
                            },
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": "恢复后的正文回答。"},
                    }
                ]
            },
        )

    client, _ = _make_client(tmp_path, handler)
    result = asyncio.run(
        client.chat_completion(
            messages=[{"role": "user", "content": "Explain this paper."}],
            max_tokens=2048,
        )
    )

    assert result == "恢复后的正文回答。"
    assert len(seen_bodies) == 2
    assert "thinking" not in seen_bodies[0]
    assert seen_bodies[0]["max_tokens"] == 2048
    assert seen_bodies[1]["thinking"] == {"type": "disabled"}
    assert seen_bodies[1]["max_tokens"] == 16384


def test_thinking_unsupported_400_falls_back_and_caches_per_provider_model(
    tmp_path: Path,
) -> None:
    """HTTP 400 on `thinking` falls back cleanly and caches (base_url, model) to skip it later."""
    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_bodies.append(body)
        if "thinking" in body:
            return httpx.Response(
                400,
                json={"error": {"message": "Unrecognized request argument supplied: thinking"}},
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": f"ok:{body['model']}"},
                    }
                ]
            },
        )

    client, store = _make_client(
        tmp_path,
        handler,
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
    )

    # First call sends `thinking`, gets 400, retries without `thinking`, succeeds.
    r1 = asyncio.run(
        client.chat_completion(
            messages=[{"role": "user", "content": "First"}],
            max_tokens=1024,
            disable_thinking=True,
        )
    )
    assert r1 == "ok:gpt-4o-mini"
    assert len(seen_bodies) == 2
    assert seen_bodies[0]["thinking"] == {"type": "disabled"}
    assert "thinking" not in seen_bodies[1]

    # Second call for the same (base_url, model) remembers unsupported status and skips `thinking`.
    r2 = asyncio.run(
        client.chat_completion(
            messages=[{"role": "user", "content": "Second"}],
            max_tokens=1024,
            disable_thinking=True,
        )
    )
    assert r2 == "ok:gpt-4o-mini"
    assert len(seen_bodies) == 3
    assert "thinking" not in seen_bodies[2]

    # Switching to a different model tries `thinking` independently.
    store.update(model="gpt-4.1-mini")
    r3 = asyncio.run(
        client.chat_completion(
            messages=[{"role": "user", "content": "Third"}],
            max_tokens=1024,
            disable_thinking=True,
        )
    )
    assert r3 == "ok:gpt-4.1-mini"
    assert len(seen_bodies) == 5
    assert seen_bodies[3]["thinking"] == {"type": "disabled"}
    assert "thinking" not in seen_bodies[4]


def test_reasoning_exhaustion_400_fallback_retries_with_expanded_max_tokens(
    tmp_path: Path,
) -> None:
    """If retry with `thinking: disabled` hits HTTP 400, strip `thinking` and keep expanded max_tokens."""
    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_bodies.append(body)
        if len(seen_bodies) == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {
                                "content": "",
                                "reasoning_content": "Thinking consumed all 1024 tokens...",
                            },
                        }
                    ]
                },
            )
        if "thinking" in body:
            return httpx.Response(
                400,
                json={"error": {"message": "Unknown field: thinking"}},
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": "扩容后成功返回正文。"},
                    }
                ]
            },
        )

    client, _ = _make_client(
        tmp_path,
        handler,
        base_url="https://proxy.example.com/v1",
        model="custom-thinking-model",
    )
    result = asyncio.run(
        client.chat_completion(
            messages=[{"role": "user", "content": "Summarize."}],
            max_tokens=1024,
        )
    )

    assert result == "扩容后成功返回正文。"
    assert len(seen_bodies) == 3
    assert seen_bodies[0]["max_tokens"] == 1024
    assert "thinking" not in seen_bodies[0]
    assert seen_bodies[1]["thinking"] == {"type": "disabled"}
    assert seen_bodies[1]["max_tokens"] == 16384
    assert "thinking" not in seen_bodies[2]
    assert seen_bodies[2]["max_tokens"] == 16384


def test_persistent_length_truncation_raises_clear_error_without_infinite_loop(
    tmp_path: Path,
) -> None:
    """When retry still hits length truncation, raise a clear Chinese error and stop retrying."""
    call_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {
                            "content": "",
                            "reasoning_content": "Endless reasoning trace...",
                        },
                    }
                ]
            },
        )

    client, _ = _make_client(tmp_path, handler)
    with pytest.raises(LLMServiceError) as exc_info:
        asyncio.run(
            client.chat_completion(
                messages=[{"role": "user", "content": "Hard prompt."}],
                max_tokens=4096,
            )
        )

    assert call_count == 2
    assert exc_info.value.code == "length_truncated"
    assert exc_info.value.retryable is True
    assert exc_info.value.finish_reason == "length"
    assert "思考过程" in str(exc_info.value)
    assert "deepseek-chat" in str(exc_info.value)


def test_digest_end_to_end_recovers_from_first_round_reasoning_exhaustion(
    tmp_path: Path,
) -> None:
    """End-to-end POST /digest recovers automatically when deepseek-flash truncates on round 1."""
    seen_bodies: list[dict[str, Any]] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_bodies.append(body)
        if len(seen_bodies) == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {
                                "content": "",
                                "reasoning_content": "Thinking about every section in detail...",
                            },
                        }
                    ]
                },
            )
        payload = {
            "one_liner": "通过关闭思考并放宽输出上限，成功完成长论文结构化精读。",
            "problem": {"text": "思考型模型在默认配置下容易把输出预算消耗在思考链中。", "pages": [1]},
            "innovations": [
                {
                    "title": "自动回退机制",
                    "detail": "对结构化任务主动请求关闭思考，遇截断自动扩容重试。",
                    "vs_prior": "避免直接报错中断阅读体验。",
                    "pages": [1],
                }
            ],
            "intuition": {"text": "把有限输出预算留给正文 JSON。", "pages": [1]},
            "method_steps": [
                {"title": "关闭思考", "detail": "兼容传递 thinking disabled 并支持 400 回退。", "pages": [1]}
            ],
            "key_results": [
                {"finding": "首轮截断后自动恢复成功", "evidence": "第 2 次请求返回完整 JSON。", "pages": [2]}
            ],
            "limitations": [{"point": "部分强思考模型可能忽略关闭参数。", "pages": [2]}],
            "takeaways": {"text": "面向结构化抽取优先关闭冗余思考。", "next_focus": "补充更多兼容端点观测。"},
            "prerequisites": [{"concept": "Chat Completions", "why": "理解请求参数结构。", "pages": [1]}],
            "follow_up_questions": [{"question": "如何控制输出长度？", "direction": "forward"}],
        }
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload, ensure_ascii=False)}}]},
        )

    client, settings, db = _build_digest_test_app(tmp_path, llm_handler=llm_handler)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = settings.pdf_dir / "reasoning_recovery.pdf"
    pdf_path.write_bytes(
        make_multipage_pdf(
            [
                ["Page 1 Introduction", "We study efficient structured paper reading."],
                ["Page 2 Experiments", "Recovery succeeds on the second attempt."],
            ]
        )
    )
    paper = _seed_paper(db, title="Reasoning Recovery Paper", pdf_path=pdf_path)

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://api.deepseek.com",
                "model": "deepseek-flash",
                "api_key": "sk-digest-mock",
            },
        )
        resp = client.post(f"/api/papers/{paper['id']}/digest", json={"refresh": False})
        assert resp.status_code == 200
        data = resp.json()
        assert data["source"] == "full_text"
        assert "成功完成长论文结构化精读" in data["one_liner"]
        assert len(seen_bodies) == 2
        assert seen_bodies[0]["thinking"] == {"type": "disabled"}
        assert seen_bodies[0]["max_tokens"] == 8192
        assert seen_bodies[1]["thinking"] == {"type": "disabled"}
        assert seen_bodies[1]["max_tokens"] == 16384


def test_ai_services_use_disable_thinking_and_ask_recovers_on_truncation(
    tmp_path: Path,
) -> None:
    """Verify summary/translate send disable_thinking and ask recovers from reasoning truncation."""
    seen_bodies: list[dict[str, Any]] = []
    ask_first_failed = False

    def llm_handler(request: httpx.Request) -> httpx.Response:
        nonlocal ask_first_failed
        body = json.loads(request.content.decode("utf-8"))
        seen_bodies.append(body)
        user_msg = body["messages"][-1]["content"]

        if "结构化阅读卡" in user_msg:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": json.dumps(
                                    {
                                        "problem": "问题",
                                        "method": "方法",
                                        "contributions": ["贡献1"],
                                        "limitations": ["局限1"],
                                        "prerequisites": ["前置1"],
                                    },
                                    ensure_ascii=False,
                                )
                            },
                        }
                    ]
                },
            )
        if "请翻译以下内容" in user_msg:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"finish_reason": "stop", "message": {"content": "中文译文内容。"}}
                    ]
                },
            )
        if not ask_first_failed:
            ask_first_failed = True
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {
                                "content": "",
                                "reasoning_content": "Overthinking the reader question...",
                            },
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": "回答：模型仅依赖注意力机制 [p.1]。"},
                    }
                ]
            },
        )

    client, _settings, db = _build_test_app(tmp_path, llm_handler=llm_handler)
    paper = _seed_paper_record(db)

    with client:
        client.put(
            "/api/settings/llm",
            json={
                "base_url": "https://api.deepseek.com",
                "model": "deepseek-flash",
                "api_key": "sk-ai-mock",
            },
        )

        r_sum = client.post(f"/api/papers/{paper['id']}/summary", json={"refresh": True})
        assert r_sum.status_code == 200
        assert seen_bodies[0]["thinking"] == {"type": "disabled"}

        r_tr = client.post(
            f"/api/papers/{paper['id']}/translate",
            json={"text": "Attention is all you need."},
        )
        assert r_tr.status_code == 200
        assert seen_bodies[1]["thinking"] == {"type": "disabled"}

        r_ask = client.post(
            f"/api/papers/{paper['id']}/ask",
            json={"question": "What is the core idea?"},
        )
        assert r_ask.status_code == 200
        assert "仅依赖注意力机制" in r_ask.json()["answer"]
        assert "thinking" not in seen_bodies[2]
        assert seen_bodies[3]["thinking"] == {"type": "disabled"}
        assert seen_bodies[3]["max_tokens"] == 16384
