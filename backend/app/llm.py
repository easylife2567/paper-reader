from __future__ import annotations

import json
import logging
import os
import ssl
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
_TRUNCATION_RETRY_MAX_TOKENS_CAP = 16384


class LLMNotConfiguredError(RuntimeError):
    """Raised when no API key is configured for LLM requests."""


class LLMServiceError(RuntimeError):
    """Raised when an upstream OpenAI-compatible LLM request fails."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "upstream_error",
        retryable: bool = False,
        status_code: int | None = None,
        finish_reason: str | None = None,
        has_reasoning: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.status_code = status_code
        self.finish_reason = finish_reason
        self.has_reasoning = has_reasoning


def _extract_message_text(content: Any) -> str:
    """Normalize OpenAI-compatible message.content (str or multipart list) into plain text."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                if part.strip():
                    parts.append(part.strip())
                continue
            if not isinstance(part, dict):
                continue
            raw_text = part.get("text")
            if isinstance(raw_text, dict):
                raw_text = raw_text.get("value")
            if not isinstance(raw_text, str):
                raw_text = part.get("content") if isinstance(part.get("content"), str) else None
            if isinstance(raw_text, str) and raw_text.strip():
                parts.append(raw_text.strip())
        return "\n".join(parts).strip()
    return ""


@dataclass(frozen=True)
class LLMSettings:
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    api_key: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        key = self.api_key.strip()
        has_key = bool(key)
        hint: str | None = None
        if has_key:
            hint = f"...{key[-4:]}" if len(key) >= 4 else "****"
        return {
            "base_url": self.base_url,
            "model": self.model,
            "has_api_key": has_key,
            "api_key_hint": hint,
        }


def _normalize_base_url(raw: str | None, fallback: str = DEFAULT_BASE_URL) -> str:
    if not raw or not raw.strip():
        return fallback
    cleaned = raw.strip().rstrip("/")
    return cleaned or fallback


class LLMSettingsStore:
    """Local JSON store for OpenAI-compatible LLM configuration."""

    def __init__(self, settings_path: Path | None = None) -> None:
        self.settings_path = settings_path
        self._settings = self._load()

    def _load(self) -> LLMSettings:
        base_url = _normalize_base_url(os.getenv("PAPERREADER_LLM_BASE_URL"), DEFAULT_BASE_URL)
        model = (os.getenv("PAPERREADER_LLM_MODEL") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
        api_key = (os.getenv("PAPERREADER_LLM_API_KEY") or "").strip()

        if self.settings_path and self.settings_path.is_file():
            try:
                raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                raw = None
            if isinstance(raw, dict):
                if isinstance(raw.get("base_url"), str) and raw["base_url"].strip():
                    base_url = _normalize_base_url(raw["base_url"], base_url)
                if isinstance(raw.get("model"), str) and raw["model"].strip():
                    model = raw["model"].strip()
                if isinstance(raw.get("api_key"), str):
                    api_key = raw["api_key"].strip()

        return LLMSettings(base_url=base_url, model=model, api_key=api_key)

    def get(self) -> LLMSettings:
        return self._settings

    def update(
        self,
        *,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        clear_api_key: bool = False,
    ) -> LLMSettings:
        next_base_url = (
            _normalize_base_url(base_url, self._settings.base_url)
            if base_url is not None and base_url.strip()
            else self._settings.base_url
        )
        next_model = (
            model.strip()
            if model is not None and model.strip()
            else self._settings.model
        )

        if clear_api_key:
            next_api_key = ""
        elif api_key is not None and api_key.strip():
            next_api_key = api_key.strip()
        else:
            # Empty string or None preserves the existing stored key.
            next_api_key = self._settings.api_key

        self._settings = LLMSettings(
            base_url=next_base_url,
            model=next_model,
            api_key=next_api_key,
        )

        if self.settings_path is not None:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "base_url": self._settings.base_url,
                "model": self._settings.model,
                "api_key": self._settings.api_key,
            }
            self.settings_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            try:
                os.chmod(self.settings_path, 0o600)
            except OSError:
                pass

        return self._settings


class LLMClient:
    """Thin OpenAI-compatible Chat Completions client via httpx."""

    def __init__(
        self,
        settings_store: LLMSettingsStore,
        *,
        timeout: float = 45.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings_store = settings_store
        self.timeout = timeout
        self.transport = transport
        # Cache (normalized_base_url, model) pairs whose upstream rejects the `thinking` field.
        self._thinking_unsupported: set[tuple[str, str]] = set()

    def _chat_endpoint(self, base_url: str) -> str:
        cleaned = base_url.strip().rstrip("/")
        if cleaned.endswith("/chat/completions"):
            return cleaned
        return f"{cleaned}/chat/completions"

    @staticmethod
    def _provider_model_key(base_url: str, model: str) -> tuple[str, str]:
        return (_normalize_base_url(base_url), model.strip())

    @staticmethod
    def _expanded_max_tokens(current: int | None) -> int:
        if current is None:
            return _TRUNCATION_RETRY_MAX_TOKENS_CAP
        if current >= _TRUNCATION_RETRY_MAX_TOKENS_CAP:
            return current
        return min(
            _TRUNCATION_RETRY_MAX_TOKENS_CAP,
            max(current * 2, _TRUNCATION_RETRY_MAX_TOKENS_CAP),
        )

    async def _post_chat(
        self,
        *,
        endpoint: str,
        headers: dict[str, str],
        payload: dict[str, Any],
    ) -> httpx.Response:
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout,
                transport=self.transport,
            ) as client:
                return await client.post(endpoint, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise LLMServiceError(
                "模型接口请求超时，请检查网络或 Base URL 设置",
                code="timeout",
                retryable=True,
            ) from exc
        except ssl.SSLError as exc:
            raise LLMServiceError(
                f"模型接口 HTTPS 证书校验失败：{exc}",
                code="ssl_error",
                retryable=False,
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMServiceError(
                f"无法连接到模型接口：{exc}",
                code="connection_error",
                retryable=True,
            ) from exc
        except UnicodeEncodeError as exc:
            raise LLMServiceError(
                "请求内容包含无法编码的异常字符，请重新上传或重试",
                code="encoding_error",
                retryable=False,
            ) from exc
        except OSError as exc:
            raise LLMServiceError(
                f"请求模型接口发生网络错误：{exc}",
                code="connection_error",
                retryable=True,
            ) from exc

    @staticmethod
    def _raise_for_http_error(resp: httpx.Response) -> None:
        if resp.status_code in (401, 403):
            raise LLMServiceError(
                "API Key 无效或无权限，请在设置中检查后重试",
                code="auth_error",
                retryable=False,
                status_code=resp.status_code,
            )
        if resp.status_code >= 400:
            detail = ""
            try:
                err_json = resp.json()
                if isinstance(err_json, dict):
                    err_obj = err_json.get("error")
                    if isinstance(err_obj, dict) and err_obj.get("message"):
                        detail = str(err_obj["message"])
                    elif err_json.get("message"):
                        detail = str(err_json["message"])
            except ValueError:
                detail = resp.text[:200]
            suffix = f"：{detail}" if detail else ""
            if resp.status_code == 429:
                raise LLMServiceError(
                    f"模型接口请求过于频繁 (429){suffix}",
                    code="rate_limit",
                    retryable=True,
                    status_code=resp.status_code,
                )
            is_transient = resp.status_code >= 500 or resp.status_code in (408, 409)
            raise LLMServiceError(
                f"模型接口返回错误 ({resp.status_code}){suffix}",
                code="server_error" if is_transient else "client_error",
                retryable=is_transient,
                status_code=resp.status_code,
            )

    @staticmethod
    def _parse_completion_response(resp: httpx.Response) -> str:
        try:
            data = resp.json()
            choices = data.get("choices") or []
            choice = choices[0]
            message = choice.get("message") or {}
            content = message.get("content")
            finish_reason_raw = choice.get("finish_reason")
            finish_reason = (
                str(finish_reason_raw).strip().lower()
                if isinstance(finish_reason_raw, str) and finish_reason_raw.strip()
                else None
            )
            reasoning_raw = message.get("reasoning_content")
            if not (isinstance(reasoning_raw, str) and reasoning_raw.strip()):
                reasoning_raw = message.get("reasoning")
            has_reasoning = bool(
                isinstance(reasoning_raw, str) and reasoning_raw.strip()
            )
        except (ValueError, KeyError, IndexError, AttributeError, TypeError) as exc:
            raise LLMServiceError(
                "模型接口返回格式无法解析",
                code="invalid_response",
                retryable=True,
            ) from exc

        extracted = _extract_message_text(content)
        if not extracted:
            if finish_reason == "content_filter":
                raise LLMServiceError(
                    "模型触发内容安全过滤，未返回内容",
                    code="content_filter",
                    retryable=False,
                    finish_reason=finish_reason,
                )
            if finish_reason == "length":
                msg = (
                    "模型思考过程耗尽输出长度上限，未返回正文内容；"
                    "当前模型可能仍强制开启长思考，建议切换非思考模型（如 deepseek-chat）或稍后重试"
                    if has_reasoning
                    else "模型输出因长度上限被截断，未返回有效内容，请稍后重试"
                )
                raise LLMServiceError(
                    msg,
                    code="length_truncated",
                    retryable=True,
                    finish_reason=finish_reason,
                    has_reasoning=has_reasoning,
                )
            raise LLMServiceError(
                "模型返回了空内容，请稍后重试",
                code="empty_response",
                retryable=True,
                finish_reason=finish_reason,
                has_reasoning=has_reasoning,
            )

        return extracted

    async def _execute_once(
        self,
        *,
        cfg: LLMSettings,
        endpoint: str,
        headers: dict[str, str],
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int | None,
        try_disable_thinking: bool,
    ) -> tuple[str, bool]:
        provider_key = self._provider_model_key(cfg.base_url, cfg.model)
        sent_thinking = (
            try_disable_thinking and provider_key not in self._thinking_unsupported
        )

        payload: dict[str, Any] = {
            "model": cfg.model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if sent_thinking:
            payload["thinking"] = {"type": "disabled"}

        resp = await self._post_chat(endpoint=endpoint, headers=headers, payload=payload)

        if sent_thinking and resp.status_code in (400, 422):
            logger.info(
                "Upstream rejected `thinking` parameter (%s) for %s/%s; retrying without it.",
                resp.status_code,
                provider_key[0],
                provider_key[1],
            )
            fallback_payload = {k: v for k, v in payload.items() if k != "thinking"}
            fallback_resp = await self._post_chat(
                endpoint=endpoint,
                headers=headers,
                payload=fallback_payload,
            )
            if fallback_resp.status_code not in (400, 422):
                self._thinking_unsupported.add(provider_key)
            resp = fallback_resp
            sent_thinking = False

        self._raise_for_http_error(resp)
        return self._parse_completion_response(resp), sent_thinking

    async def chat_completion(
        self,
        *,
        messages: list[dict[str, str]],
        temperature: float = 0.2,
        max_tokens: int | None = None,
        disable_thinking: bool = False,
    ) -> str:
        cfg = self.settings_store.get()
        if not cfg.api_key.strip():
            raise LLMNotConfiguredError("请先在设置中配置 API Key")

        endpoint = self._chat_endpoint(cfg.base_url)
        headers = {
            "Authorization": f"Bearer {cfg.api_key.strip()}",
            "Content-Type": "application/json",
        }
        provider_key = self._provider_model_key(cfg.base_url, cfg.model)
        first_tried_thinking = (
            disable_thinking and provider_key not in self._thinking_unsupported
        )

        try:
            text, _ = await self._execute_once(
                cfg=cfg,
                endpoint=endpoint,
                headers=headers,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                try_disable_thinking=disable_thinking,
            )
            return text
        except LLMServiceError as exc:
            if exc.code != "length_truncated":
                raise

            retry_max_tokens = self._expanded_max_tokens(max_tokens)
            can_try_disable_thinking = (
                exc.has_reasoning
                and not first_tried_thinking
                and provider_key not in self._thinking_unsupported
            )
            can_increase_tokens = max_tokens is None or retry_max_tokens > max_tokens

            if not (can_try_disable_thinking or can_increase_tokens):
                raise

            logger.warning(
                "LLM response truncated (has_reasoning=%s, max_tokens=%s); "
                "retrying once with disable_thinking=%s, max_tokens=%s",
                exc.has_reasoning,
                max_tokens,
                bool(disable_thinking or exc.has_reasoning),
                retry_max_tokens,
            )
            text, _ = await self._execute_once(
                cfg=cfg,
                endpoint=endpoint,
                headers=headers,
                messages=messages,
                temperature=temperature,
                max_tokens=retry_max_tokens,
                try_disable_thinking=bool(disable_thinking or exc.has_reasoning),
            )
            return text
