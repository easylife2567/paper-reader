from __future__ import annotations

import json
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


def make_two_column_front_page_pdf(
    output_path: Path,
    *,
    include_vector_boxes: bool = True,
) -> Path:
    """Create a realistic two-column front page modeled after GASim:
    spanning title, authors, affiliations, emails, left-column abstract/body,
    and a right-column Figure 1 with top pills/icons and internal short labels.
    """
    doc = pymupdf.open()
    p1 = doc.new_page(width=612, height=792)

    # Spanning title (2 lines, large font)
    p1.insert_textbox(
        pymupdf.Rect(72, 54, 540, 102),
        "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation",
        fontsize=16,
        align=1,
    )
    # Spanning authors (2 lines)
    p1.insert_textbox(
        pymupdf.Rect(90, 108, 522, 138),
        "Alice Sun1, Hantao Yao1, Allen He2,\nBob Zhang1, Wu Liu1*",
        fontsize=10.5,
        align=1,
    )
    # Spanning affiliations (2 lines)
    p1.insert_textbox(
        pymupdf.Rect(95, 144, 517, 172),
        "1 University of Science and Technology of China,\n2 School Park Lane Harbour",
        fontsize=9.5,
        align=1,
    )
    # Spanning emails (2 lines, y: 176..204)
    p1.insert_textbox(
        pymupdf.Rect(95, 176, 517, 206),
        "{asun, htyao}@mail.ustc.edu.cn, allenhethis@outlook.com,\n{bzhang3, liuwu}@ustc.edu.cn",
        fontsize=9.0,
        align=1,
    )

    # Left column: Abstract + Introduction
    p1.insert_text(pymupdf.Point(56, 232), "Abstract", fontsize=11.5)
    p1.insert_textbox(
        pymupdf.Rect(56, 240, 290, 420),
        (
            "Large-scale social simulation combines LLM-driven core agents with lightweight "
            "agent-based modeling. However, existing hybrid frameworks suffer from severe "
            "retrieval and sequential execution bottlenecks. Figure 1 illustrates how GASim "
            "replaces sequential retrieval and ABM execution with graph-accelerated pipelines "
            "for substantially lower latency."
        ),
        fontsize=9.5,
    )
    p1.insert_text(pymupdf.Point(56, 442), "1. Introduction", fontsize=11.5)
    p1.insert_textbox(
        pymupdf.Rect(56, 450, 290, 620),
        (
            "Simulating realistic social dynamics requires modeling both deliberative reasoning "
            "and large populations of background agents. Previous hybrid systems invoke LLM "
            "retrieval on every step and update background agents sequentially."
        ),
        fontsize=9.5,
    )

    # Right column: Figure 1 below emails (y: 232..386)
    if include_vector_boxes:
        # Top center icon cluster (y: 232..252)
        p1.draw_circle(pymupdf.Point(432, 242), 8.0, color=(0.2, 0.3, 0.5), fill=(0.9, 0.94, 1.0), width=1.0)
        # Slow / Fast pills (y: 254..269)
        p1.draw_rect(pymupdf.Rect(334, 254, 412, 269), color=(0.5, 0.1, 0.1), fill=(0.55, 0.12, 0.12), width=1.0)
        p1.insert_text(pymupdf.Point(358, 264), "Slow", fontsize=8.0)
        p1.draw_rect(pymupdf.Rect(452, 254, 530, 269), color=(0.1, 0.3, 0.6), fill=(0.15, 0.38, 0.68), width=1.0)
        p1.insert_text(pymupdf.Point(478, 264), "Fast", fontsize=8.0)
        # Left sub-frame (traditional hybrid)
        p1.draw_rect(pymupdf.Rect(318, 272, 428, 384), color=(0.85, 0.65, 0.6), fill=(0.99, 0.96, 0.95), width=1.2)
        p1.insert_text(pymupdf.Point(332, 286), "LLM-based Retrieval", fontsize=7.5)
        p1.insert_text(pymupdf.Point(336, 336), "Sequential ABM", fontsize=7.5)
        # Right sub-frame (GASim)
        p1.draw_rect(pymupdf.Rect(436, 272, 546, 384), color=(0.45, 0.68, 0.88), fill=(0.95, 0.98, 1.0), width=1.2)
        p1.insert_text(pymupdf.Point(456, 286), "Graph Retrieval", fontsize=7.5)
        p1.insert_text(pymupdf.Point(448, 318), "Graph Propagation", fontsize=7.5)
        p1.insert_text(pymupdf.Point(444, 336), "Graph-Parallel ABM", fontsize=7.5)
    else:
        # Fallback-only case: no large visual cluster, only diagram short labels & tiny arrows
        p1.insert_text(pymupdf.Point(345, 264), "Slow", fontsize=8.0)
        p1.insert_text(pymupdf.Point(475, 264), "Fast", fontsize=8.0)
        p1.insert_text(pymupdf.Point(332, 300), "LLM-based Retrieval", fontsize=8.0)
        p1.insert_text(pymupdf.Point(452, 300), "Graph Retrieval", fontsize=8.0)
        p1.insert_text(pymupdf.Point(336, 348), "Sequential ABM", fontsize=8.0)
        p1.insert_text(pymupdf.Point(444, 348), "Graph-Parallel ABM", fontsize=8.0)

    # Right column caption below Figure 1 (y: 396..436)
    p1.insert_textbox(
        pymupdf.Rect(314, 396, 550, 440),
        (
            "Figure 1: Comparison between traditional hybrid social simulation frameworks "
            "and our graph-accelerated GASim pipeline."
        ),
        fontsize=9.0,
    )

    # Right column body below caption
    p1.insert_textbox(
        pymupdf.Rect(314, 452, 550, 620),
        (
            "As shown in Figure 1, core agents retrieve memory via lightweight graph lookup "
            "instead of repeated LLM calls, while background agents execute in parallel."
        ),
        fontsize=9.5,
    )

    # Page 2: Running header + side-by-side spanning Figure 2 + single-column Figure 3
    p2 = doc.new_page(width=612, height=792)
    p2.insert_textbox(
        pymupdf.Rect(140, 38, 472, 52),
        "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation",
        fontsize=9.0,
        align=1,
    )
    p2.draw_line(pymupdf.Point(56, 55), pymupdf.Point(556, 55), color=(0.2, 0.2, 0.2), width=0.8)

    # Side-by-side panels (a) and (b) for spanning Figure 2 (y: 72..188)
    p2.draw_rect(pymupdf.Rect(72, 72, 260, 188), color=(0.2, 0.3, 0.5), fill=(0.95, 0.97, 1.0), width=1.2)
    p2.insert_text(pymupdf.Point(110, 130), "(a) Latency", fontsize=8.5)
    p2.draw_rect(pymupdf.Rect(352, 72, 540, 188), color=(0.2, 0.5, 0.3), fill=(0.95, 1.0, 0.97), width=1.2)
    p2.insert_text(pymupdf.Point(390, 130), "(b) Throughput", fontsize=8.5)
    p2.insert_textbox(
        pymupdf.Rect(68, 200, 544, 226),
        "Figure 2: Side-by-side scaling comparison across latency and throughput.",
        fontsize=9.0,
    )

    # Body paragraph separating Figure 2 and right-column Figure 3
    p2.insert_textbox(
        pymupdf.Rect(314, 240, 550, 320),
        (
            "We further evaluate memory overhead under dense interaction graphs and observe "
            "that graph propagation stays linear with respect to active agent count across "
            "all tested population sizes."
        ),
        fontsize=9.5,
    )

    # Right-column Figure 3 below body paragraph (y: 340..445)
    p2.draw_rect(pymupdf.Rect(326, 340, 538, 445), color=(0.3, 0.3, 0.3), fill=(0.97, 0.97, 0.97), width=1.2)
    p2.insert_text(pymupdf.Point(360, 392), "Memory Usage", fontsize=8.5)
    p2.insert_textbox(
        pymupdf.Rect(314, 456, 550, 488),
        "Figure 3: Peak memory consumption in the right column.",
        fontsize=9.0,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    doc.close()
    return output_path


def test_two_column_front_page_excludes_title_authors_emails_and_keeps_full_figure(tmp_path: Path) -> None:
    pdf_path = make_two_column_front_page_pdf(tmp_path / "gasim_like.pdf", include_vector_boxes=True)
    out_dir = tmp_path / "cache" / "figures" / "pap_gasim"

    figures = extract_core_figures(pdf_path, out_dir, "pap_gasim", max_figures=5)
    by_id = {f["id"]: f for f in figures}
    assert {"fig_1", "fig_2", "fig_3"} <= set(by_id.keys())

    fig1 = by_id["fig_1"]
    x0, y0, x1, y1 = fig1["bbox"]
    # Strictly below spanning title/authors/affiliations/emails (email ends ~y=206)
    assert y0 > 206.0, f"Figure 1 y0={y0} intruded into title/author/email front-matter"
    # Must stay inside right column and above caption (caption starts y=396)
    assert x0 >= 295.0, f"Figure 1 x0={x0} spilled into left column"
    assert y1 <= 396.0
    # Must include top icon (y=234) and full bottom sub-frames (y=384, x=318..546)
    assert y0 <= 236.0, f"Figure 1 y0={y0} clipped top icon/pills"
    assert y1 >= 384.0, f"Figure 1 y1={y1} clipped bottom of sub-frames"
    assert x0 <= 318.0 and x1 >= 546.0

    # Verify clipped PDF text inside Figure 1 bbox contains all diagram labels and ZERO front-matter text
    with pymupdf.open(str(pdf_path)) as doc:
        clipped_text = doc[0].get_text("text", clip=pymupdf.Rect(x0, y0, x1, y1))
    for forbidden in ("GASim:", "Framework", "Hantao Yao", "University", "ustc.edu.cn", "outlook.com", "Abstract"):
        assert forbidden not in clipped_text, f"Forbidden front-matter text {forbidden!r} leaked into fig_1"
    for expected in ("Slow", "Fast", "LLM-based Retrieval", "Graph Retrieval", "Sequential ABM", "Graph-Parallel ABM"):
        assert expected in clipped_text, f"Diagram label {expected!r} was clipped out of fig_1"

    # Page 2 spanning Figure 2: excludes running header (y<=55) and merges both side-by-side sub-panels
    fig2 = by_id["fig_2"]
    f2x0, f2y0, f2x1, f2y1 = fig2["bbox"]
    assert f2y0 > 55.0, f"Figure 2 y0={f2y0} intruded into running header"
    assert f2x0 <= 72.0 and f2x1 >= 540.0, f"Figure 2 failed to merge side-by-side sub-panels: {fig2['bbox']}"
    assert f2y1 <= 200.0

    # Page 2 right-column Figure 3: stays strictly below body paragraph (y<=320) and in right column
    fig3 = by_id["fig_3"]
    assert fig3["bbox"][0] >= 300.0
    assert fig3["bbox"][1] >= 320.0
    assert fig3["bbox"][3] <= 456.0


def test_two_column_front_page_fallback_never_crosses_email_or_title_barriers(tmp_path: Path) -> None:
    pdf_path = make_two_column_front_page_pdf(tmp_path / "gasim_fallback.pdf", include_vector_boxes=False)
    out_dir = tmp_path / "cache" / "figures" / "pap_gasim_fb"

    figures = extract_core_figures(pdf_path, out_dir, "pap_gasim_fb", max_figures=5)
    by_id = {f["id"]: f for f in figures}
    assert "fig_1" in by_id

    x0, y0, x1, y1 = by_id["fig_1"]["bbox"]
    # Even under fallback_above, y0 must stay strictly below email/affiliation/title barriers
    assert y0 > 206.0, f"Fallback Figure 1 y0={y0} crossed front-matter email barrier"
    assert x0 >= 290.0
    assert y1 <= 396.0
    with pymupdf.open(str(pdf_path)) as doc:
        clipped_text = doc[0].get_text("text", clip=pymupdf.Rect(x0, y0, x1, y1))
    for forbidden in ("GASim:", "Hantao Yao", "University", "ustc.edu.cn", "outlook.com"):
        assert forbidden not in clipped_text
    assert "Slow" in clipped_text and "Graph-Parallel ABM" in clipped_text


def test_stale_manifest_version_auto_reextracts_on_read_and_file_resolve(tmp_path: Path) -> None:
    client, settings, db = _build_test_app(tmp_path)
    pdf_path = make_two_column_front_page_pdf(settings.pdf_dir / "gasim_cache.pdf", include_vector_boxes=True)
    paper = _seed_paper(db, pdf_path=pdf_path)

    # Seed a legacy v1/unversioned manifest with a bad cropped bbox and dummy PNG bytes
    out_dir = settings.resolved_cache_dir / "figures" / paper["id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    stale_png = out_dir / "fig_1.png"
    stale_png.write_bytes(b"STALE_OLD_CROPPED_PNG")
    (out_dir / "manifest.json").write_text(
        json.dumps(
            {
                "paper_id": paper["id"],
                "pdf_mtime": pdf_path.stat().st_mtime,
                "figures": [
                    {
                        "id": "fig_1",
                        "label": "Figure 1",
                        "page": 1,
                        "bbox": [290.0, 40.0, 560.0, 390.0],
                        "page_width": 612.0,
                        "page_height": 792.0,
                        "caption": "Figure 1: stale",
                        "filename": "fig_1.png",
                        "width": 10,
                        "height": 10,
                        "url": f"/api/papers/{paper['id']}/figures/fig_1",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with client:
        # Direct image endpoint must detect legacy manifest and transparently re-extract
        r_img = client.get(f"/api/papers/{paper['id']}/figures/fig_1")
        assert r_img.status_code == 200
        assert r_img.content[:8] == b"\x89PNG\r\n\x1a\n"
        assert r_img.content != b"STALE_OLD_CROPPED_PNG"

        # Manifest on disk is upgraded with extractor_version >= 2 and clean bbox
        refreshed_manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
        assert refreshed_manifest.get("extractor_version", 0) >= 2
        fig1_meta = next(f for f in refreshed_manifest["figures"] if f["id"] == "fig_1")
        assert fig1_meta["bbox"][1] > 206.0
