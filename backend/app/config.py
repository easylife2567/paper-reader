from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent


@dataclass(frozen=True)
class Settings:
    db_path: Path
    pdf_dir: Path
    venue_config_path: Path
    recommender_config_path: Path | None = None
    max_citations_per_side: int = 25
    http_timeout_seconds: float = 15.0
    openalex_mailto: str | None = None


def get_settings() -> Settings:
    raw_db = os.getenv("PAPERREADER_DB_PATH")
    db_path = Path(raw_db).expanduser().resolve() if raw_db else (REPO_ROOT / "data" / "paperreader.db")

    raw_pdf_dir = os.getenv("PAPERREADER_PDF_DIR")
    pdf_dir = Path(raw_pdf_dir).expanduser().resolve() if raw_pdf_dir else (db_path.parent / "pdfs")

    raw_venue = os.getenv("PAPERREADER_VENUE_CONFIG")
    venue_config_path = (
        Path(raw_venue).expanduser().resolve()
        if raw_venue
        else (BACKEND_DIR / "config" / "venue_tiers.json")
    )

    raw_rec_cfg = os.getenv("PAPERREADER_RECOMMENDER_CONFIG")
    recommender_config_path = (
        Path(raw_rec_cfg).expanduser().resolve()
        if raw_rec_cfg
        else (db_path.parent / "recommender_config.json")
    )

    max_citations = int(os.getenv("PAPERREADER_MAX_CITATIONS", "25"))
    timeout = float(os.getenv("PAPERREADER_HTTP_TIMEOUT", "15.0"))
    mailto = os.getenv("PAPERREADER_OPENALEX_MAILTO")

    return Settings(
        db_path=db_path,
        pdf_dir=pdf_dir,
        venue_config_path=venue_config_path,
        recommender_config_path=recommender_config_path,
        max_citations_per_side=max_citations,
        http_timeout_seconds=timeout,
        openalex_mailto=mailto,
    )
