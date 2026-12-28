from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pymupdf
from fastapi.testclient import TestClient

from app.clients.academic import AcademicClient
from app.config import BACKEND_DIR, Settings
from app.db import Database, upsert_paper
from app.llm import LLMClient, LLMSettingsStore
from app.main import create_app
from app.services.auth_service import AuthService
from app.services.figure_extract import (
    extract_core_figures,
    resolve_paper_figure_file,
)


def make_pdf_with_vector_figures(output_path: Path) -> Path:
    """Create a realistic multi-page academic PDF with vector diagrams and captions."""
    doc = pymupdf.open()

    # Page 1: Title, abstract, header rule, Figure 1 (architecture diagram) + multiline caption
    p1 = doc.new_page(width=612, height=792)
    # Thin top header divider (should be ignored by figure clustering)
    p1.draw_line(pymupdf.Point(54, 30), pymupdf.Point(558, 30), color=(0.7, 0.7, 0.7), width=0.8)
    p1.insert_text(pymupdf.Point(72, 60), "Sample Paper Title: Structured Representation Learning", fontsize=14)
    p1.insert_textbox(
        pymupdf.Rect(72, 74, 540, 150),
        (
            "Abstract: Modern sequence models face memory bottlenecks when processing long contexts. "
            "Figure 1 shows our proposed routing layer in the overview below. "
            "We evaluate this design across multiple benchmarks and compare against strong baselines "
            "to demonstrate consistent accuracy and latency improvements."
        ),
        fontsize=10,
    )

    # Vector diagram for Figure 1 (y: 185..345)
    p1.draw_rect(pymupdf.Rect(90, 190, 220, 250), color=(0.15, 0.25, 0.45), fill=(0.92, 0.94, 0.98), width=1.5)
    p1.insert_text(pymupdf.Point(115, 224), "Input Encoder", fontsize=10)
    p1.draw_line(pymupdf.Point(220, 220), pymupdf.Point(280, 220), color=(0.2, 0.2, 0.2), width=1.5)
    p1.draw_rect(pymupdf.Rect(280, 190, 460, 330), color=(0.2, 0.45, 0.35), fill=(0.92, 0.97, 0.94), width=1.5)
    p1.insert_text(pymupdf.Point(312, 260), "Sparse Routing Block", fontsize=10)
    p1.draw_rect(pymupdf.Rect(90, 280, 220, 330), color=(0.4, 0.3, 0.2), fill=(0.97, 0.95, 0.91), width=1.5)
    p1.insert_text(pymupdf.Point(112, 308), "Memory Cache", fontsize=10)
    p1.draw_line(pymupdf.Point(220, 305), pymupdf.Point(280, 305), color=(0.2, 0.2, 0.2), width=1.5)

    # Multiline caption below Figure 1 (y: 362..398)
    p1.insert_textbox(
        pymupdf.Rect(85, 362, 520, 405),
        (
            "Figure 1: Overall architecture of our sparse routing encoder. "
            "Input tokens interact with the compressed memory cache before entering the routing block."
        ),
        fontsize=9.5,
    )

    # Body paragraph below caption
    p1.insert_textbox(
        pymupdf.Rect(72, 425, 540, 560),
        (
            "1. Introduction. Previous approaches attend densely across all tokens, incurring quadratic "
            "computation overhead with respect to sequence length. By decoupling local context encoding "
            "from sparse global routing, we preserve fine-grained locality while bounding peak memory. "
            "We further analyze gradient stability and show that normalization prevents routing collapse."
        ),
        fontsize=10,
    )

    # Page 2: Figure 2 (experimental plot with axes and curves) + caption
    p2 = doc.new_page(width=612, height=792)
    p2.insert_textbox(
        pymupdf.Rect(72, 55, 540, 145),
        (
            "4. Experiments. We evaluate our method on WMT14, PG-19, and LongBench under identical "
            "token budgets and hardware settings. Each experiment is averaged across three random seeds "
            "and compared against dense attention, sliding-window attention, and linear recurrence baselines."
        ),
        fontsize=10,
    )

    # Vector chart for Figure 2 (y: 170..360)
    p2.draw_rect(pymupdf.Rect(100, 175, 490, 350), color=(0.2, 0.2, 0.2), width=1.2)
    p2.draw_polyline(
        [
            pymupdf.Point(120, 330),
            pymupdf.Point(210, 290),
            pymupdf.Point(320, 240),
            pymupdf.Point(460, 200),
        ],
        color=(0.15, 0.35, 0.65),
        width=2.0,
    )
    p2.draw_polyline(
        [
            pymupdf.Point(120, 335),
            pymupdf.Point(210, 315),
            pymupdf.Point(320, 295),
            pymupdf.Point(460, 278),
        ],
        color=(0.65, 0.25, 0.2),
        width=1.8,
    )
    p2.insert_text(pymupdf.Point(110, 192), "Accuracy (%)", fontsize=9)
    p2.insert_text(pymupdf.Point(410, 342), "Context Length", fontsize=9)

    p2.insert_textbox(
        pymupdf.Rect(95, 368, 510, 412),
        "Fig. 2. Scaling performance across context lengths from 4K to 64K tokens compared with dense baselines.",
        fontsize=9.5,
    )

    # Page 3: Figure 3 (ablation bar chart)
    p3 = doc.new_page(width=612, height=792)
    p3.draw_rect(pymupdf.Rect(110, 120, 470, 280), color=(0.25, 0.25, 0.25), width=1.0)
    p3.draw_rect(pymupdf.Rect(140, 180, 190, 280), color=(0.2, 0.3, 0.5), fill=(0.4, 0.5, 0.7), width=1.0)
    p3.draw_rect(pymupdf.Rect(230, 155, 280, 280), color=(0.2, 0.3, 0.5), fill=(0.3, 0.45, 0.65), width=1.0)
    p3.draw_rect(pymupdf.Rect(320, 140, 370, 280), color=(0.2, 0.3, 0.5), fill=(0.2, 0.35, 0.55), width=1.0)
    p3.insert_textbox(
        pymupdf.Rect(105, 298, 490, 335),
        "Figure 3: Ablation study removing memory cache and routing normalization.",
        fontsize=9.5,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    doc.close()
    return output_path


def _build_test_app(tmp_path: Path) -> tuple[TestClient, Settings, Database]:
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
    llm_client = LLMClient(llm_store)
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


def _seed_paper(db: Database, pdf_path: Path | None) -> dict[str, Any]:
    db.init()
    with db.connection() as conn:
        return upsert_paper(
            conn,
            {
                "title": "Structured Representation Learning",
                "authors": ["Alice Chen", "Bob Lin"],
                "year": 2025,
                "venue": "ICML",
                "venue_tier": 1.0,
                "abstract": "Sparse routing encoder for long-context modeling.",
                "arxiv_id": "2501.12345",
                "pdf_path": str(pdf_path) if pdf_path else None,
                "citation_count": 42,
                "is_seed": True,
            },
        )


def test_extract_core_figures_crops_png_and_persists_manifest(tmp_path: Path) -> None:
    pdf_path = make_pdf_with_vector_figures(tmp_path / "sample.pdf")
    out_dir = tmp_path / "cache" / "figures" / "pap_demo"

    figures = extract_core_figures(pdf_path, out_dir, "pap_demo", max_figures=5)
    assert len(figures) == 3

    fig1, fig2, fig3 = figures
    assert fig1["id"] == "fig_1"
    assert fig1["label"] == "Figure 1"
    assert fig1["page"] == 1
    assert "Overall architecture" in fig1["caption"]
    assert fig1["page_width"] == 612.0
    assert fig1["page_height"] == 792.0
    assert fig1["url"] == "/api/papers/pap_demo/figures/fig_1"
    # Caption sits at y=362..405; cropped figure bbox must stay above caption
    assert len(fig1["bbox"]) == 4
    assert fig1["bbox"][3] <= 362.0
    assert fig1["bbox"][1] >= 160.0
    assert fig1["width"] > 100 and fig1["height"] > 80

    assert fig2["id"] == "fig_2"
    assert fig2["page"] == 2
    assert "Scaling performance" in fig2["caption"]
    assert fig2["bbox"][3] <= 368.0

    assert fig3["id"] == "fig_3"
    assert fig3["page"] == 3
    assert "Ablation study" in fig3["caption"]

    # Manifest and PNG files exist on disk with valid PNG magic header
    manifest_file = out_dir / "manifest.json"
    assert manifest_file.is_file()
    for fig in figures:
        png_file = out_dir / fig["filename"]
        assert png_file.is_file()
        assert png_file.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    # max_figures cap works cleanly
    capped = extract_core_figures(pdf_path, tmp_path / "capped", "pap_demo", max_figures=2)
    assert [f["id"] for f in capped] == ["fig_1", "fig_2"]


def test_figure_api_endpoints_png_traversal_and_passcode_guard(tmp_path: Path) -> None:
    client, settings, db = _build_test_app(tmp_path)
    pdf_path = make_pdf_with_vector_figures(settings.pdf_dir / "fig_paper.pdf")
    paper = _seed_paper(db, pdf_path=pdf_path)

    with client:
        # 1. List figures extracts on demand and returns metadata
        r_list = client.get(f"/api/papers/{paper['id']}/figures")
        assert r_list.status_code == 200
        body = r_list.json()
        assert body["paper_id"] == paper["id"]
        assert len(body["figures"]) == 3
        first = body["figures"][0]
        assert first["id"] == "fig_1"
        assert first["page"] == 1
        assert first["url"] == f"/api/papers/{paper['id']}/figures/fig_1"

        # 2. Fetch figure PNG returns image/png
        r_img = client.get(first["url"])
        assert r_img.status_code == 200
        assert r_img.headers["content-type"].startswith("image/png")
        assert r_img.content[:8] == b"\x89PNG\r\n\x1a\n"

        # 3. Path traversal / invalid figure IDs are strictly rejected
        for bad_id in ["..%2Fmanifest", "fig_1.png", "%2e%2e", "bad.id", "sub%5Cfig_1"]:
            r_bad = client.get(f"/api/papers/{paper['id']}/figures/{bad_id}")
            assert r_bad.status_code in (400, 404), f"Unexpected {r_bad.status_code} for {bad_id}"

        # Direct service-level traversal check (for raw '..' and '../' before HTTP URL normalization)
        for raw_bad in ["..", "../manifest", "fig_1/../../etc/passwd", "fig_1.png", ""]:
            try:
                resolve_paper_figure_file(
                    db=db,
                    settings=settings,
                    paper_id=paper["id"],
                    figure_id=raw_bad,
                )
            except ValueError:
                pass
            else:
                raise AssertionError(f"Expected ValueError for raw figure_id={raw_bad!r}")

        # Missing figure returns 404
        assert client.get(f"/api/papers/{paper['id']}/figures/fig_99").status_code == 404
        # Missing paper returns 404
        assert client.get("/api/papers/pap_nonexistent/figures").status_code == 404

        # 4. Passcode guard protects both figure endpoints
        r_setup = client.post(
            "/api/auth/setup",
            json={"display_name": "研究员", "passcode": "guard-fig-88"},
        )
        assert r_setup.status_code == 200
        assert client.post("/api/auth/logout").status_code == 200

        assert client.get(f"/api/papers/{paper['id']}/figures").status_code == 401
        assert client.get(first["url"]).status_code == 401

        assert client.post("/api/auth/login", json={"passcode": "guard-fig-88"}).status_code == 200
        assert client.get(f"/api/papers/{paper['id']}/figures").status_code == 200
        assert client.get(first["url"]).status_code == 200
