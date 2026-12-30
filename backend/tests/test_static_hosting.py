from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import BACKEND_DIR, Settings, get_settings
from app.main import create_app


def _make_settings(tmp_path: Path, *, static_dir: Path | None = None) -> Settings:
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
        static_dir=static_dir,
    )


def test_data_dir_env_redirects_all_runtime_paths(tmp_path: Path, monkeypatch) -> None:
    custom_data = tmp_path / "desktop-data"
    custom_static = tmp_path / "frontend-dist"
    custom_static.mkdir(parents=True)

    for key in (
        "PAPERREADER_DB_PATH",
        "PAPERREADER_PDF_DIR",
        "PAPERREADER_CACHE_DIR",
        "PAPERREADER_EXPORTS_DIR",
        "PAPERREADER_RECOMMENDER_CONFIG",
        "PAPERREADER_LLM_SETTINGS",
        "PAPERREADER_PROFILE_PATH",
        "PAPERREADER_VENUE_CONFIG",
    ):
        monkeypatch.delenv(key, raising=False)

    monkeypatch.setenv("PAPERREADER_DATA_DIR", str(custom_data))
    monkeypatch.setenv("PAPERREADER_STATIC_DIR", str(custom_static))

    cfg = get_settings()
    resolved_data = custom_data.resolve()
    assert cfg.db_path == resolved_data / "paperreader.db"
    assert cfg.pdf_dir == resolved_data / "pdfs"
    assert cfg.resolved_cache_dir == resolved_data / "cache"
    assert cfg.resolved_exports_dir == resolved_data / "exports"
    assert cfg.recommender_config_path == resolved_data / "recommender_config.json"
    assert cfg.resolved_llm_settings_path == resolved_data / "llm_settings.json"
    assert cfg.resolved_profile_path == resolved_data / "profile.json"
    assert cfg.static_dir == custom_static.resolve()
    assert cfg.venue_config_path.is_file()

    app = create_app(settings=cfg)
    assert app.state.auth_service.sessions_path == resolved_data / "profile_sessions.json"


def test_static_hosting_disabled_by_default(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path, static_dir=None))
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/").status_code == 404
        assert client.get("/tree").status_code == 404


def test_static_hosting_serves_assets_spa_fallback_and_preserves_api(tmp_path: Path) -> None:
    static_dir = tmp_path / "dist"
    assets_dir = static_dir / "assets"
    assets_dir.mkdir(parents=True)
    (static_dir / "index.html").write_text(
        "<!doctype html><html><body><div id='root'>PaperReader SPA</div></body></html>",
        encoding="utf-8",
    )
    (assets_dir / "app.js").write_text("console.log('paperreader');", encoding="utf-8")
    (assets_dir / "pdf.worker.min.mjs").write_text("export default {};", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("outside static root", encoding="utf-8")

    app = create_app(settings=_make_settings(tmp_path, static_dir=static_dir))
    with TestClient(app) as client:
        # Root & SPA deep-links return index.html
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "PaperReader SPA" in root_resp.text
        assert "text/html" in root_resp.headers["content-type"]

        deep_resp = client.get("/tree")
        assert deep_resp.status_code == 200
        assert "PaperReader SPA" in deep_resp.text

        nested_resp = client.get("/topics/top_123/paper/pap_456")
        assert nested_resp.status_code == 200
        assert "PaperReader SPA" in nested_resp.text

        # Static assets return file with proper JS MIME type (including .mjs)
        js_resp = client.get("/assets/app.js")
        assert js_resp.status_code == 200
        assert "console.log('paperreader');" in js_resp.text

        mjs_resp = client.get("/assets/pdf.worker.min.mjs")
        assert mjs_resp.status_code == 200
        assert "javascript" in mjs_resp.headers["content-type"]

        # Existing API endpoints remain untouched
        health_resp = client.get("/api/health")
        assert health_resp.status_code == 200
        assert health_resp.json()["status"] == "ok"

        venues_resp = client.get("/api/settings/venues")
        assert venues_resp.status_code == 200
        assert "venues" in venues_resp.json()

        # Unknown /api/* endpoints are NOT swallowed by SPA fallback
        unknown_api = client.get("/api/does-not-exist")
        assert unknown_api.status_code == 404
        assert unknown_api.json()["detail"] == "Not Found"

        # Path traversal outside static_dir never leaks parent files
        traversal = client.get("/../secret.txt")
        assert "outside static root" not in traversal.text

        # Passcode protection still allows frontend assets to load
        setup_resp = client.post(
            "/api/auth/setup",
            json={"display_name": "Reader", "passcode": "secret123"},
        )
        assert setup_resp.status_code == 200
        client.cookies.clear()
        assert client.get("/api/topics").status_code == 401
        assert client.get("/").status_code == 200
        assert client.get("/assets/app.js").status_code == 200
