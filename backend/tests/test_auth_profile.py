from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import BACKEND_DIR, Settings, get_settings
from app.main import create_app
from app.services.auth_service import SESSION_COOKIE_NAME, SESSION_HEADER_NAME


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=tmp_path / "paperreader.db",
        pdf_dir=tmp_path / "pdfs",
        venue_config_path=BACKEND_DIR / "config" / "venue_tiers.json",
        recommender_config_path=tmp_path / "recommender_config.json",
        cache_dir=tmp_path / "cache",
        llm_settings_path=tmp_path / "llm_settings.json",
        profile_path=tmp_path / "profile.json",
    )


def _assert_no_secret_fields(payload: dict) -> None:
    forbidden = {"passcode", "passcode_hash", "passcode_salt", "hash", "salt", "password"}
    assert forbidden.isdisjoint(payload.keys())
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "passcode_hash" not in serialized
    assert "passcode_salt" not in serialized


def test_profile_path_env_override(monkeypatch, tmp_path: Path) -> None:
    custom_profile = tmp_path / "custom" / "my_profile.json"
    monkeypatch.setenv("PAPERREADER_PROFILE_PATH", str(custom_profile))
    cfg = get_settings()
    assert cfg.resolved_profile_path == custom_profile.resolve()


def test_uninitialized_status_and_non_blocking_apis(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    with TestClient(app) as client:
        status_resp = client.get("/api/auth/status")
        assert status_resp.status_code == 200
        status_data = status_resp.json()
        assert status_data == {
            "initialized": False,
            "authenticated": False,
            "passcode_enabled": False,
            "display_name": None,
            "email": None,
        }
        _assert_no_secret_fields(status_data)

        # Login before setup returns 400 with Chinese message
        login_resp = client.post("/api/auth/login", json={})
        assert login_resp.status_code == 400
        assert "尚未初始化" in login_resp.json()["detail"]

        # Existing business APIs remain unblocked when uninitialized
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/topics").status_code == 200


def test_passwordless_setup_login_logout_flow(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_app(settings=cfg)
    with TestClient(app) as client:
        setup_resp = client.post(
            "/api/auth/setup",
            json={"display_name": "林清", "email": "lin@example.com"},
        )
        assert setup_resp.status_code == 200
        setup_data = setup_resp.json()
        assert setup_data == {
            "initialized": True,
            "authenticated": True,
            "passcode_enabled": False,
            "display_name": "林清",
            "email": "lin@example.com",
        }
        _assert_no_secret_fields(setup_data)
        assert SESSION_COOKIE_NAME in setup_resp.cookies
        assert setup_resp.headers.get(SESSION_HEADER_NAME)

        # Status reflects authenticated session via cookie
        status_resp = client.get("/api/auth/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["authenticated"] is True

        # Repeated setup is rejected
        dup_resp = client.post("/api/auth/setup", json={"display_name": "其他人"})
        assert dup_resp.status_code == 400

        # Logout destroys session and clears cookie
        logout_resp = client.post("/api/auth/logout")
        assert logout_resp.status_code == 200
        assert logout_resp.json()["authenticated"] is False

        after_logout = client.get("/api/auth/status")
        assert after_logout.status_code == 200
        assert after_logout.json()["initialized"] is True
        assert after_logout.json()["authenticated"] is False

        # Business APIs are still accessible without passcode enabled
        assert client.get("/api/topics").status_code == 200

        # Passwordless login works and can optionally update display_name/email
        login_resp = client.post(
            "/api/auth/login",
            json={"display_name": "清河", "email": "qinghe@example.com"},
        )
        assert login_resp.status_code == 200
        login_data = login_resp.json()
        assert login_data["authenticated"] is True
        assert login_data["display_name"] == "清河"
        assert login_data["email"] == "qinghe@example.com"
        _assert_no_secret_fields(login_data)


def test_passcode_setup_guard_login_and_header_auth(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_app(settings=cfg)
    raw_passcode = "paper-secret-2026"

    with TestClient(app) as client:
        setup_resp = client.post(
            "/api/auth/setup",
            json={
                "display_name": "研究者",
                "email": "researcher@lab.edu",
                "passcode": raw_passcode,
            },
        )
        assert setup_resp.status_code == 200
        setup_data = setup_resp.json()
        assert setup_data["initialized"] is True
        assert setup_data["authenticated"] is True
        assert setup_data["passcode_enabled"] is True
        _assert_no_secret_fields(setup_data)

        # Stored profile.json must never contain plaintext passcode
        stored_text = cfg.resolved_profile_path.read_text(encoding="utf-8")
        assert raw_passcode not in stored_text
        stored_json = json.loads(stored_text)
        assert stored_json["passcode_enabled"] is True
        assert stored_json["passcode_hash"]
        assert stored_json["passcode_salt"]

        # Authenticated client can call business APIs
        assert client.get("/api/topics").status_code == 200

        # Logout revokes session
        assert client.post("/api/auth/logout").status_code == 200

        # Unauthenticated business APIs are blocked with 401
        topics_blocked = client.get("/api/topics")
        assert topics_blocked.status_code == 401
        assert topics_blocked.json()["detail"] == "请先登录"

        llm_blocked = client.get("/api/settings/llm")
        assert llm_blocked.status_code == 401
        assert llm_blocked.json()["detail"] == "请先登录"

        # Health and auth status stay accessible
        assert client.get("/api/health").status_code == 200
        status_unauth = client.get("/api/auth/status")
        assert status_unauth.status_code == 200
        assert status_unauth.json()["authenticated"] is False
        assert status_unauth.json()["passcode_enabled"] is True
        _assert_no_secret_fields(status_unauth.json())

        # Wrong passcode is rejected with 401
        bad_login = client.post("/api/auth/login", json={"passcode": "wrong-code"})
        assert bad_login.status_code == 401
        assert bad_login.json()["detail"] == "口令不正确"

        # Missing passcode is rejected with 401
        empty_login = client.post("/api/auth/login", json={})
        assert empty_login.status_code == 401
        assert empty_login.json()["detail"] == "口令不正确"

        # Correct passcode restores access via cookie
        good_login = client.post("/api/auth/login", json={"passcode": raw_passcode})
        assert good_login.status_code == 200
        assert good_login.json()["authenticated"] is True
        _assert_no_secret_fields(good_login.json())
        token = good_login.headers.get(SESSION_HEADER_NAME)
        assert token

        assert client.get("/api/topics").status_code == 200

    # A fresh client without cookies can authenticate using X-Session-Token header
    with TestClient(app) as header_client:
        assert header_client.get("/api/topics").status_code == 401
        resp = header_client.get("/api/topics", headers={SESSION_HEADER_NAME: token})
        assert resp.status_code == 200
        status_resp = header_client.get(
            "/api/auth/status", headers={SESSION_HEADER_NAME: token}
        )
        assert status_resp.status_code == 200
        assert status_resp.json()["authenticated"] is True


def test_update_and_disable_passcode_requires_current_passcode(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_app(settings=cfg)

    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/setup",
                json={"display_name": "初始名", "passcode": "old-pass"},
            ).status_code
            == 200
        )

        # Updating display_name / email alone works while authenticated
        rename_resp = client.put(
            "/api/auth/profile",
            json={"display_name": "新称呼", "email": "new@lab.org"},
        )
        assert rename_resp.status_code == 200
        rename_data = rename_resp.json()
        assert rename_data["display_name"] == "新称呼"
        assert rename_data["email"] == "new@lab.org"
        assert rename_data["passcode_enabled"] is True
        _assert_no_secret_fields(rename_data)

        # Changing passcode without current_passcode fails
        no_curr = client.put("/api/auth/profile", json={"passcode": "new-pass"})
        assert no_curr.status_code == 400
        assert "当前口令" in no_curr.json()["detail"]

        # Changing passcode with wrong current_passcode fails
        wrong_curr = client.put(
            "/api/auth/profile",
            json={"passcode": "new-pass", "current_passcode": "bad-old"},
        )
        assert wrong_curr.status_code == 400
        assert "当前口令" in wrong_curr.json()["detail"]

        # Changing passcode with right current_passcode succeeds
        change_ok = client.put(
            "/api/auth/profile",
            json={"passcode": "new-pass", "current_passcode": "old-pass"},
        )
        assert change_ok.status_code == 200
        assert change_ok.json()["passcode_enabled"] is True
        _assert_no_secret_fields(change_ok.json())

        # Verify old passcode rejected and new passcode accepted after logout
        assert client.post("/api/auth/logout").status_code == 200
        assert client.post("/api/auth/login", json={"passcode": "old-pass"}).status_code == 401
        assert client.post("/api/auth/login", json={"passcode": "new-pass"}).status_code == 200

        # Disabling passcode requires current_passcode
        disable_fail = client.put(
            "/api/auth/profile",
            json={"disable_passcode": True, "current_passcode": "wrong"},
        )
        assert disable_fail.status_code == 400

        disable_ok = client.put(
            "/api/auth/profile",
            json={"disable_passcode": True, "current_passcode": "new-pass"},
        )
        assert disable_ok.status_code == 200
        assert disable_ok.json()["passcode_enabled"] is False
        _assert_no_secret_fields(disable_ok.json())

        # After disabling passcode and logging out, business APIs are unblocked again
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/topics").status_code == 200


def test_enable_passcode_from_profile_and_reject_unauthenticated_profile_update(
    tmp_path: Path,
) -> None:
    cfg = _make_settings(tmp_path)
    app = create_app(settings=cfg)

    with TestClient(app) as client:
        assert (
            client.post("/api/auth/setup", json={"display_name": "无口令用户"}).status_code
            == 200
        )

        # Enable passcode via profile update while keeping current session active
        enable_resp = client.put(
            "/api/auth/profile",
            json={"passcode": "first-secret"},
        )
        assert enable_resp.status_code == 200
        assert enable_resp.json()["passcode_enabled"] is True
        assert enable_resp.json()["authenticated"] is True
        assert client.get("/api/topics").status_code == 200

        # Unauthenticated client cannot update profile or read topics
        with TestClient(app) as anon:
            assert anon.get("/api/topics").status_code == 401
            unauth_put = anon.put(
                "/api/auth/profile",
                json={"display_name": "入侵者"},
            )
            assert unauth_put.status_code == 401
            assert unauth_put.json()["detail"] == "请先登录"

        # Disabling passcode by passing empty string also requires current_passcode
        assert client.put("/api/auth/profile", json={"passcode": ""}).status_code == 400
        disable_resp = client.put(
            "/api/auth/profile",
            json={"passcode": "", "current_passcode": "first-secret"},
        )
        assert disable_resp.status_code == 200
        assert disable_resp.json()["passcode_enabled"] is False
