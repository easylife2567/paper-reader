from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
from typing import Any

from fastapi import Request

SESSION_COOKIE_NAME = "paperreader_session"
SESSION_HEADER_NAME = "X-Session-Token"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 30  # 30 days

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_SALT_BYTES = 16


class AuthError(RuntimeError):
    """Base error raised by AuthService with an HTTP status code."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class LocalProfile:
    display_name: str
    email: str | None
    passcode_enabled: bool
    passcode_hash: str | None
    passcode_salt: str | None
    created_at: str
    updated_at: str


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now().replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _hash_passcode(passcode: str, salt_hex: str | None = None) -> tuple[str, str]:
    salt_bytes = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(_SALT_BYTES)
    derived = hashlib.scrypt(
        passcode.encode("utf-8"),
        salt=salt_bytes,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return derived.hex(), salt_bytes.hex()


def _verify_passcode(passcode: str, stored_hash: str | None, stored_salt: str | None) -> bool:
    if not stored_hash or not stored_salt:
        return False
    try:
        computed, _ = _hash_passcode(passcode, salt_hex=stored_salt)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(computed, stored_hash)


def _write_private_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    tmp_path.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


class AuthService:
    """Single-user local profile and lightweight session token store."""

    def __init__(self, profile_path: Path, *, sessions_path: Path | None = None) -> None:
        self.profile_path = profile_path
        self.sessions_path = sessions_path or profile_path.with_name(
            f"{profile_path.stem}_sessions.json"
        )
        self._sessions: dict[str, float] = self._load_sessions()

    def _load_sessions(self) -> dict[str, float]:
        if not self.sessions_path.is_file():
            return {}
        try:
            raw = json.loads(self.sessions_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        now_ts = _utc_now().timestamp()
        loaded: dict[str, float] = {}
        for token, expires_at in raw.items():
            if isinstance(token, str) and token and isinstance(expires_at, (int, float)):
                if float(expires_at) > now_ts:
                    loaded[token] = float(expires_at)
        return loaded

    def _persist_sessions(self) -> None:
        if not self._sessions:
            try:
                if self.sessions_path.exists():
                    self.sessions_path.unlink()
            except OSError:
                pass
            return
        _write_private_json(self.sessions_path, self._sessions)

    def _purge_expired_sessions(self) -> None:
        now_ts = _utc_now().timestamp()
        expired = [tok for tok, exp in self._sessions.items() if exp <= now_ts]
        if expired:
            for tok in expired:
                self._sessions.pop(tok, None)
            self._persist_sessions()

    def _create_session(self) -> str:
        self._purge_expired_sessions()
        token = secrets.token_urlsafe(32)
        expires_at = (_utc_now() + timedelta(seconds=SESSION_TTL_SECONDS)).timestamp()
        self._sessions[token] = expires_at
        self._persist_sessions()
        return token

    def load_profile(self) -> LocalProfile | None:
        if not self.profile_path.is_file():
            return None
        try:
            raw = json.loads(self.profile_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(raw, dict):
            return None
        display_name = str(raw.get("display_name") or "").strip()
        if not display_name:
            return None
        email = _clean_optional_text(raw.get("email") if isinstance(raw.get("email"), str) else None)
        passcode_hash = raw.get("passcode_hash") if isinstance(raw.get("passcode_hash"), str) else None
        passcode_salt = raw.get("passcode_salt") if isinstance(raw.get("passcode_salt"), str) else None
        passcode_enabled = bool(raw.get("passcode_enabled")) and bool(passcode_hash and passcode_salt)
        now_iso = _utc_now_iso()
        return LocalProfile(
            display_name=display_name,
            email=email,
            passcode_enabled=passcode_enabled,
            passcode_hash=passcode_hash if passcode_enabled else None,
            passcode_salt=passcode_salt if passcode_enabled else None,
            created_at=str(raw.get("created_at") or now_iso),
            updated_at=str(raw.get("updated_at") or now_iso),
        )

    def _save_profile(self, profile: LocalProfile) -> None:
        payload: dict[str, Any] = {
            "display_name": profile.display_name,
            "email": profile.email,
            "passcode_enabled": profile.passcode_enabled,
            "hash_algorithm": "scrypt" if profile.passcode_enabled else None,
            "passcode_hash": profile.passcode_hash if profile.passcode_enabled else None,
            "passcode_salt": profile.passcode_salt if profile.passcode_enabled else None,
            "created_at": profile.created_at,
            "updated_at": profile.updated_at,
        }
        _write_private_json(self.profile_path, payload)

    def is_passcode_required(self) -> bool:
        profile = self.load_profile()
        return bool(profile and profile.passcode_enabled)

    def extract_tokens(self, request: Request) -> list[str]:
        tokens: list[str] = []
        header_token = (request.headers.get(SESSION_HEADER_NAME) or "").strip()
        if header_token:
            tokens.append(header_token)
        cookie_token = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
        if cookie_token and cookie_token not in tokens:
            tokens.append(cookie_token)
        return tokens

    def find_valid_token(self, request: Request) -> str | None:
        self._purge_expired_sessions()
        now_ts = _utc_now().timestamp()
        for token in self.extract_tokens(request):
            expires_at = self._sessions.get(token)
            if expires_at is not None and expires_at > now_ts:
                return token
        return None

    def is_request_authenticated(self, request: Request) -> bool:
        if self.load_profile() is None:
            return False
        return self.find_valid_token(request) is not None

    def _public_status(self, profile: LocalProfile | None, authenticated: bool) -> dict[str, Any]:
        if profile is None:
            return {
                "initialized": False,
                "authenticated": False,
                "passcode_enabled": False,
                "display_name": None,
                "email": None,
            }
        return {
            "initialized": True,
            "authenticated": authenticated,
            "passcode_enabled": profile.passcode_enabled,
            "display_name": profile.display_name,
            "email": profile.email,
        }

    def get_status(self, request: Request) -> dict[str, Any]:
        profile = self.load_profile()
        if profile is None:
            return self._public_status(None, False)
        return self._public_status(profile, self.find_valid_token(request) is not None)

    def setup(
        self,
        *,
        display_name: str,
        email: str | None = None,
        passcode: str | None = None,
    ) -> tuple[dict[str, Any], str]:
        if self.load_profile() is not None:
            raise AuthError("本地档案已存在，请直接登录", status_code=400)

        cleaned_name = display_name.strip()
        if not cleaned_name:
            raise AuthError("请填写你的称呼", status_code=400)

        cleaned_email = _clean_optional_text(email)
        cleaned_passcode = _clean_optional_text(passcode)

        if cleaned_passcode:
            passcode_hash, passcode_salt = _hash_passcode(cleaned_passcode)
            passcode_enabled = True
        else:
            passcode_hash = None
            passcode_salt = None
            passcode_enabled = False

        now_iso = _utc_now_iso()
        profile = LocalProfile(
            display_name=cleaned_name,
            email=cleaned_email,
            passcode_enabled=passcode_enabled,
            passcode_hash=passcode_hash,
            passcode_salt=passcode_salt,
            created_at=now_iso,
            updated_at=now_iso,
        )
        self._save_profile(profile)
        token = self._create_session()
        return self._public_status(profile, True), token

    def login(
        self,
        *,
        passcode: str | None = None,
        display_name: str | None = None,
        email: str | None = None,
        email_provided: bool = False,
    ) -> tuple[dict[str, Any], str]:
        profile = self.load_profile()
        if profile is None:
            raise AuthError("尚未初始化本地档案，请先完成首次设置", status_code=400)

        if profile.passcode_enabled:
            candidate = _clean_optional_text(passcode)
            if not candidate or not _verify_passcode(
                candidate, profile.passcode_hash, profile.passcode_salt
            ):
                raise AuthError("口令不正确", status_code=401)
        else:
            # Allow optional profile update during passcode-free login
            next_name = profile.display_name
            next_email = profile.email
            changed = False
            if display_name is not None and display_name.strip():
                next_name = display_name.strip()
                changed = changed or (next_name != profile.display_name)
            if email_provided:
                next_email = _clean_optional_text(email)
                changed = changed or (next_email != profile.email)
            if changed:
                profile = LocalProfile(
                    display_name=next_name,
                    email=next_email,
                    passcode_enabled=False,
                    passcode_hash=None,
                    passcode_salt=None,
                    created_at=profile.created_at,
                    updated_at=_utc_now_iso(),
                )
                self._save_profile(profile)

        token = self._create_session()
        return self._public_status(profile, True), token

    def logout(self, request: Request) -> dict[str, Any]:
        removed = False
        for token in self.extract_tokens(request):
            if token in self._sessions:
                self._sessions.pop(token, None)
                removed = True
        if removed:
            self._persist_sessions()
        profile = self.load_profile()
        return self._public_status(profile, False)

    def update_profile(
        self,
        *,
        request: Request,
        display_name: str | None = None,
        email: str | None = None,
        email_provided: bool = False,
        passcode: str | None = None,
        passcode_provided: bool = False,
        disable_passcode: bool = False,
        current_passcode: str | None = None,
    ) -> dict[str, Any]:
        profile = self.load_profile()
        if profile is None:
            raise AuthError("尚未初始化本地档案，请先完成首次设置", status_code=400)

        active_token = self.find_valid_token(request)
        if profile.passcode_enabled and active_token is None:
            raise AuthError("请先登录", status_code=401)

        next_name = profile.display_name
        if display_name is not None:
            cleaned_name = display_name.strip()
            if not cleaned_name:
                raise AuthError("称呼不能为空", status_code=400)
            next_name = cleaned_name

        next_email = profile.email
        if email_provided:
            next_email = _clean_optional_text(email)

        cleaned_new_passcode = _clean_optional_text(passcode) if passcode_provided else None
        wants_disable = disable_passcode or (passcode_provided and cleaned_new_passcode is None)
        wants_set_passcode = (not disable_passcode) and bool(cleaned_new_passcode)

        next_passcode_enabled = profile.passcode_enabled
        next_passcode_hash = profile.passcode_hash
        next_passcode_salt = profile.passcode_salt
        passcode_changed = False

        if wants_disable or wants_set_passcode:
            if profile.passcode_enabled:
                cleaned_current = _clean_optional_text(current_passcode)
                if not cleaned_current or not _verify_passcode(
                    cleaned_current, profile.passcode_hash, profile.passcode_salt
                ):
                    raise AuthError("当前口令不正确", status_code=400)

            if wants_disable:
                next_passcode_enabled = False
                next_passcode_hash = None
                next_passcode_salt = None
                passcode_changed = True
            elif wants_set_passcode and cleaned_new_passcode:
                next_passcode_hash, next_passcode_salt = _hash_passcode(cleaned_new_passcode)
                next_passcode_enabled = True
                passcode_changed = True

        updated = LocalProfile(
            display_name=next_name,
            email=next_email,
            passcode_enabled=next_passcode_enabled,
            passcode_hash=next_passcode_hash,
            passcode_salt=next_passcode_salt,
            created_at=profile.created_at,
            updated_at=_utc_now_iso(),
        )
        self._save_profile(updated)

        if passcode_changed and active_token is not None:
            # Keep the current session alive while revoking other old sessions.
            current_exp = self._sessions.get(active_token)
            self._sessions = {active_token: current_exp} if current_exp else {}
            self._persist_sessions()

        return self._public_status(updated, active_token is not None)
