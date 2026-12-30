from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent


def _resolve_default_venue_config_path() -> Path:
    """Resolve venue_tiers.json across source checkout and PyInstaller frozen bundles."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass) / "config" / "venue_tiers.json"
            if bundled.is_file():
                return bundled.resolve()
        exe_adjacent = Path(sys.executable).resolve().parent / "config" / "venue_tiers.json"
        if exe_adjacent.is_file():
            return exe_adjacent.resolve()
    return (BACKEND_DIR / "config" / "venue_tiers.json").resolve()


@dataclass(frozen=True)
class Settings:
    db_path: Path
    pdf_dir: Path
    venue_config_path: Path
    recommender_config_path: Path | None = None
    cache_dir: Path | None = None
    exports_dir: Path | None = None
    llm_settings_path: Path | None = None
    profile_path: Path | None = None
    static_dir: Path | None = None
    max_citations_per_side: int = 25
    http_timeout_seconds: float = 15.0
    openalex_mailto: str | None = None

    @property
    def resolved_cache_dir(self) -> Path:
        if self.cache_dir is not None:
            return self.cache_dir
        return self.db_path.parent / "cache"

    @property
    def resolved_exports_dir(self) -> Path:
        if self.exports_dir is not None:
            return self.exports_dir
        return self.db_path.parent / "exports"

    @property
    def resolved_llm_settings_path(self) -> Path:
        if self.llm_settings_path is not None:
            return self.llm_settings_path
        return self.db_path.parent / "llm_settings.json"

    @property
    def resolved_profile_path(self) -> Path:
        if self.profile_path is not None:
            return self.profile_path
        return self.db_path.parent / "profile.json"


def get_settings() -> Settings:
    raw_data_dir = (os.getenv("PAPERREADER_DATA_DIR") or "").strip()
    default_data_dir = (
        Path(raw_data_dir).expanduser().resolve()
        if raw_data_dir
        else (REPO_ROOT / "data")
    )

    raw_db = (os.getenv("PAPERREADER_DB_PATH") or "").strip()
    db_path = (
        Path(raw_db).expanduser().resolve()
        if raw_db
        else (default_data_dir / "paperreader.db")
    )

    raw_pdf_dir = (os.getenv("PAPERREADER_PDF_DIR") or "").strip()
    pdf_dir = Path(raw_pdf_dir).expanduser().resolve() if raw_pdf_dir else (db_path.parent / "pdfs")

    raw_cache_dir = (os.getenv("PAPERREADER_CACHE_DIR") or "").strip()
    cache_dir = Path(raw_cache_dir).expanduser().resolve() if raw_cache_dir else (db_path.parent / "cache")

    raw_exports_dir = (os.getenv("PAPERREADER_EXPORTS_DIR") or "").strip()
    exports_dir = (
        Path(raw_exports_dir).expanduser().resolve()
        if raw_exports_dir
        else (db_path.parent / "exports")
    )

    raw_venue = (os.getenv("PAPERREADER_VENUE_CONFIG") or "").strip()
    venue_config_path = (
        Path(raw_venue).expanduser().resolve()
        if raw_venue
        else _resolve_default_venue_config_path()
    )

    raw_rec_cfg = (os.getenv("PAPERREADER_RECOMMENDER_CONFIG") or "").strip()
    recommender_config_path = (
        Path(raw_rec_cfg).expanduser().resolve()
        if raw_rec_cfg
        else (db_path.parent / "recommender_config.json")
    )

    raw_llm_cfg = (os.getenv("PAPERREADER_LLM_SETTINGS") or "").strip()
    llm_settings_path = (
        Path(raw_llm_cfg).expanduser().resolve()
        if raw_llm_cfg
        else (db_path.parent / "llm_settings.json")
    )

    raw_profile_cfg = (os.getenv("PAPERREADER_PROFILE_PATH") or "").strip()
    profile_path = (
        Path(raw_profile_cfg).expanduser().resolve()
        if raw_profile_cfg
        else (db_path.parent / "profile.json")
    )

    raw_static_dir = (os.getenv("PAPERREADER_STATIC_DIR") or "").strip()
    static_dir = Path(raw_static_dir).expanduser().resolve() if raw_static_dir else None

    max_citations = int(os.getenv("PAPERREADER_MAX_CITATIONS", "25"))
    timeout = float(os.getenv("PAPERREADER_HTTP_TIMEOUT", "15.0"))
    mailto = os.getenv("PAPERREADER_OPENALEX_MAILTO")

    return Settings(
        db_path=db_path,
        pdf_dir=pdf_dir,
        venue_config_path=venue_config_path,
        recommender_config_path=recommender_config_path,
        cache_dir=cache_dir,
        exports_dir=exports_dir,
        llm_settings_path=llm_settings_path,
        profile_path=profile_path,
        static_dir=static_dir,
        max_citations_per_side=max_citations,
        http_timeout_seconds=timeout,
        openalex_mailto=mailto,
    )
