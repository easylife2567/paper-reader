from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.clients.academic import AcademicClient
from app.config import BACKEND_DIR, Settings
from app.db import Database, upsert_citation_edge, upsert_paper, utc_now_iso
from app.identifiers import normalize_title_key
from app.main import create_app
from app.pdf_extract import extract_pdf_hints
from app.recommender_config import RecommenderConfigStore
from app.services.recommendation_service import get_topic_recommendations
from app.services.tree_service import expand_tree_node, get_topic_tree, seed_topic_tree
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
        max_citations_per_side=20,
    )


def test_pdf_extract_strips_acl_header_date_copyright_and_authors(monkeypatch) -> None:
    # Exact real-world feedback string with Unicode copyright symbol ©2026 (both multiline and glued)
    class _FakePage:
        def __init__(self, text: str) -> None:
            self._text = text

        def extract_text(self) -> str:
            return self._text

    class _FakeReader:
        text = ""
        metadata = None

        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            self.pages = [_FakePage(self.text)]

    # Glued exact feedback case: "July 2-7, 2026 ©2026 Association for Computational Linguistics GASim: ..."
    _FakeReader.text = (
        "July 2-7, 2026 ©2026 Association for Computational Linguistics "
        "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation\n"
        "Alice Zhang, Bob Li\nAbstract\nWe propose GASim."
    )
    monkeypatch.setattr("app.pdf_extract.PdfReader", _FakeReader)
    hint_unicode_glued = extract_pdf_hints(b"%PDF-1.4\n", filename="gasim_unicode.pdf")
    assert hint_unicode_glued.title == "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation"
    assert hint_unicode_glued.venue == "ACL"
    assert hint_unicode_glued.year == 2026

    # Multi-line Unicode ©2026 case
    _FakeReader.text = (
        "Proceedings of the 64th Annual Meeting of the Association for Computational Linguistics\n"
        "July 2-7, 2026 ©2026 Association for Computational Linguistics\n"
        "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation\n"
        "Alice Zhang, Bob Li, Carol Wang\nTsinghua University\nAbstract\n"
    )
    hint_unicode_multi = extract_pdf_hints(b"%PDF-1.4\n", filename="gasim_unicode_multi.pdf")
    assert hint_unicode_multi.title == "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation"
    assert hint_unicode_multi.venue == "ACL"
    assert hint_unicode_multi.year == 2026

    monkeypatch.undo()

    # Real pypdf-parsed multi-line ACL 2026 front page
    pdf_multiline = make_minimal_pdf(
        [
            "Proceedings of the 64th Annual Meeting of the Association for Computational Linguistics",
            "July 2-7, 2026 (c)2026 Association for Computational Linguistics",
            "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation",
            "Alice Zhang, Bob Li, Carol Wang",
            "Tsinghua University",
            "Abstract",
            "We propose GASim for large-scale social simulation.",
        ]
    )
    hint = extract_pdf_hints(pdf_multiline, filename="gasim.pdf")
    assert hint.title == "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation"
    assert hint.venue == "ACL"
    assert hint.year == 2026

    # Real pypdf-parsed glued single-line header + copyright + title
    pdf_glued = make_minimal_pdf(
        [
            "July 2-7, 2026 (c)2026 Association for Computational Linguistics GASim: A Graph-Accelerated Hybrid Framework for Social Simulation",
            "Alice Zhang, Bob Li",
            "Abstract",
        ]
    )
    hint_glued = extract_pdf_hints(pdf_glued, filename="gasim_glued.pdf")
    assert hint_glued.title == "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation"
    assert hint_glued.venue == "ACL"
    assert hint_glued.year == 2026


def test_pdf_extract_handles_wrapped_title_and_ignores_under_review_venue() -> None:
    pdf_wrapped = make_minimal_pdf(
        [
            "Under review as a conference paper at ICLR 2026",
            "Preprint. Work in progress.",
            "1",
            "GASim: A Graph-Accelerated Hybrid",
            "Framework for Social Simulation",
            "Wei Zhang, Ming Li",
            "Peking University",
            "Abstract",
        ],
        metadata_title="Microsoft Word - draft.docx",
    )
    hint = extract_pdf_hints(pdf_wrapped, filename="draft.pdf")
    assert hint.title == "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation"
    # Under-review line must NOT be treated as a published venue
    assert hint.venue is None


def test_pdf_upload_strips_header_and_enriches_via_openalex_title_search(tmp_path: Path) -> None:
    seen_queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.openalex.org/works" in url and "search=" in url:
            seen_queries.append(request.url.params.get("search", ""))
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W9000000001",
                            "display_name": "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation",
                            "publication_year": 2026,
                            "cited_by_count": 42,
                            "doi": "https://doi.org/10.18653/v1/2026.acl-long.101",
                            "authorships": [
                                {"author": {"display_name": "Alice Zhang"}},
                                {"author": {"display_name": "Bob Li"}},
                            ],
                            "primary_location": {
                                "source": {
                                    "display_name": "Proceedings of the 64th Annual Meeting of the Association for Computational Linguistics"
                                }
                            },
                            "abstract_inverted_index": {
                                "Social": [0],
                                "simulation": [1],
                                "with": [2],
                                "graphs.": [3],
                            },
                            "referenced_works": ["https://openalex.org/W9000000002"],
                        }
                    ]
                },
            )
        if "filter=openalex_id" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W9000000002",
                            "display_name": "Generative Agents: Interactive Simulacra of Human Behavior",
                            "publication_year": 2023,
                            "cited_by_count": 3200,
                            "authorships": [{"author": {"display_name": "Joon Sung Park"}}],
                            "primary_location": {"source": {"display_name": "UIST"}},
                        }
                    ]
                },
            )
        if "filter=cites" in url:
            # Upstream erroneously returns a duplicate copy of the seed paper itself (no matching ID)
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W9999999999",
                            "display_name": "GASim — A Graph Accelerated Hybrid Framework for Social Simulation.",
                            "publication_year": 2026,
                            "cited_by_count": 1,
                            "authorships": [{"author": {"display_name": "Alice Zhang"}}],
                            "primary_location": {"source": {"display_name": "arXiv"}},
                        },
                        {
                            "id": "https://openalex.org/W9000000003",
                            "display_name": "Scaling Graph Social Simulation to Million-Agent Societies",
                            "publication_year": 2026,
                            "cited_by_count": 12,
                            "authorships": [{"author": {"display_name": "Carol Wang"}}],
                            "primary_location": {"source": {"display_name": "NeurIPS"}},
                        },
                    ]
                },
            )
        return httpx.Response(404)

    settings = _make_settings(tmp_path)
    academic_client = AcademicClient(transport=httpx.MockTransport(handler))
    app = create_app(settings=settings, academic_client=academic_client)

    pdf_bytes = make_minimal_pdf(
        [
            "July 2-7, 2026 (c)2026 Association for Computational Linguistics",
            "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation",
            "Alice Zhang, Bob Li",
            "Abstract: Graph-accelerated social simulation.",
        ]
    )

    with TestClient(app) as client:
        topic_id = client.post("/api/topics", json={"name": "Social Simulation"}).json()["id"]
        resp = client.post(
            f"/api/topics/{topic_id}/seed",
            files={"file": ("gasim_acl2026.pdf", pdf_bytes, "application/pdf")},
        )
        assert resp.status_code == 200
        body = resp.json()
        seed = body["seed_paper"]

        # Query sent to OpenAlex must be clean (no date/copyright/colon noise)
        assert seen_queries
        assert "July" not in seen_queries[0]
        assert "Linguistics" not in seen_queries[0]
        assert ":" not in seen_queries[0]
        assert "GASim" in seen_queries[0]

        # Authoritative OpenAlex metadata enriched + local PDF preserved
        assert seed["title"] == "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation"
        assert seed["authors"] == ["Alice Zhang", "Bob Li"]
        assert seed["year"] == 2026
        assert "Association for Computational Linguistics" in (seed["venue"] or "")
        assert seed["venue_tier"] == 1.0
        assert seed["doi"] == "10.18653/v1/2026.acl-long.101"
        assert seed["openalex_id"] == "W9000000001"
        assert seed["citation_count"] == 42
        assert seed["has_pdf"] is True

        # Self-duplicate returned by OpenAlex citations must NOT appear in forward papers or tree
        forward_titles = [p["title"] for p in body["forward_papers"]]
        assert len(forward_titles) == 1
        assert forward_titles[0] == "Scaling Graph Social Simulation to Million-Agent Societies"

        tree = client.get(f"/api/topics/{topic_id}/tree").json()
        norm_titles = [normalize_title_key(n["paper"]["title"]) for n in tree["nodes"]]
        assert len(norm_titles) == len(set(norm_titles))
        assert norm_titles.count(normalize_title_key(seed["title"])) == 1


def test_pdf_upload_offline_uses_header_venue_fallback_and_arxiv_title_fallback(tmp_path: Path) -> None:
    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>http://arxiv.org/abs/2602.04321v1</id>
        <published>2026-02-10T10:00:00Z</published>
        <title>GASim: A Graph-Accelerated Hybrid Framework for Social Simulation</title>
        <summary>Graph accelerated hybrid social simulation framework.</summary>
        <author><name>Alice Zhang</name></author>
        <author><name>Bob Li</name></author>
      </entry>
    </feed>"""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.openalex.org/works" in url:
            return httpx.Response(200, json={"results": []})
        if "export.arxiv.org/api/query" in url:
            return httpx.Response(200, text=atom_xml)
        return httpx.Response(404)

    settings = _make_settings(tmp_path)
    academic_client = AcademicClient(transport=httpx.MockTransport(handler))
    app = create_app(settings=settings, academic_client=academic_client)

    pdf_bytes = make_minimal_pdf(
        [
            "July 2-7, 2026 (c)2026 Association for Computational Linguistics",
            "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation",
            "Alice Zhang, Bob Li",
        ]
    )

    with TestClient(app) as client:
        topic_id = client.post("/api/topics", json={"name": "ArXiv Title Match"}).json()["id"]
        resp = client.post(
            f"/api/topics/{topic_id}/seed",
            files={"file": ("gasim.pdf", pdf_bytes, "application/pdf")},
        )
        assert resp.status_code == 200
        seed = resp.json()["seed_paper"]
        assert seed["title"] == "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation"
        assert seed["authors"] == ["Alice Zhang", "Bob Li"]
        assert seed["arxiv_id"] == "2602.04321"
        assert seed["year"] == 2026
        assert seed["has_pdf"] is True

    # Complete offline fallback: preserves clean title and gentle header venue fallback (ACL, tier 1.0)
    def offline_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    offline_settings = _make_settings(tmp_path / "offline")
    offline_app = create_app(
        settings=offline_settings,
        academic_client=AcademicClient(transport=httpx.MockTransport(offline_handler)),
    )
    with TestClient(offline_app) as client:
        topic_id = client.post("/api/topics", json={"name": "Offline Header Venue"}).json()["id"]
        resp = client.post(
            f"/api/topics/{topic_id}/seed",
            files={"file": ("gasim_offline.pdf", pdf_bytes, "application/pdf")},
        )
        assert resp.status_code == 200
        seed = resp.json()["seed_paper"]
        assert seed["title"] == "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation"
        assert seed["venue"] == "ACL"
        assert seed["venue_tier"] == 1.0
        assert seed["year"] == 2026
        assert seed["has_pdf"] is True


def test_upsert_paper_reuses_local_pdf_by_normalized_title_and_protects_short_titles(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "dedup.db")
    db.init()
    local_pdf = tmp_path / "local_gasim.pdf"
    local_pdf.write_bytes(b"%PDF-1.4\n")

    with db.connection() as conn:
        local_row = upsert_paper(
            conn,
            {
                "title": "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation",
                "authors": [],
                "year": None,
                "venue": None,
                "venue_tier": 0.0,
                "pdf_path": str(local_pdf),
                "is_seed": True,
            },
        )

        # Later external metadata arrives with different punctuation/casing and external IDs
        merged_row = upsert_paper(
            conn,
            {
                "title": "gasim - a graph accelerated hybrid framework for social simulation",
                "authors": ["Alice Zhang", "Bob Li"],
                "year": 2026,
                "venue": "ACL",
                "venue_tier": 1.0,
                "doi": "10.18653/v1/2026.acl-long.101",
                "openalex_id": "W9000000001",
                "citation_count": 35,
            },
        )
        assert merged_row["id"] == local_row["id"]
        assert merged_row["pdf_path"] == str(local_pdf)
        assert merged_row["authors"] == ["Alice Zhang", "Bob Li"]
        assert merged_row["venue"] == "ACL"
        assert merged_row["venue_tier"] == 1.0
        assert merged_row["openalex_id"] == "W9000000001"
        assert merged_row["citation_count"] == 35

        # Very short generic titles (< 12 normalized chars) must NOT be merged blindly
        short1 = upsert_paper(conn, {"title": "Survey", "openalex_id": "W1"})
        short2 = upsert_paper(conn, {"title": "Survey", "openalex_id": "W2"})
        assert short1["id"] != short2["id"]


@pytest.mark.asyncio
async def test_recommender_and_tree_never_recommend_duplicate_self_by_normalized_title(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    db = Database(settings.db_path)
    db.init()
    config_store = RecommenderConfigStore(settings.recommender_config_path)
    now = datetime(2026, 7, 10, tzinfo=timezone.utc)

    with db.connection() as conn:
        # Directly insert two legacy duplicate rows with different IDs & no shared external IDs
        ts = utc_now_iso()
        conn.execute(
            """
            INSERT INTO papers (id, title, authors, year, venue, venue_tier, abstract, is_seed, created_at)
            VALUES (?, ?, '[]', 2026, 'ACL', 1.0, 'Graph hybrid social simulation', 1, ?)
            """,
            (
                "pap_local_anchor",
                "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation",
                ts,
            ),
        )
        conn.execute(
            """
            INSERT INTO papers (id, title, authors, year, venue, venue_tier, abstract, openalex_id, citation_count, is_seed, created_at)
            VALUES (?, ?, '["Alice Zhang"]', 2026, 'arXiv', 0.4, 'Graph hybrid social simulation', 'W_DUP_SELF', 50, 0, ?)
            """,
            (
                "pap_dup_self",
                "GASim - A Graph Accelerated Hybrid Framework for Social Simulation",
                ts,
            ),
        )
        conn.execute(
            """
            INSERT INTO papers (id, title, authors, year, venue, venue_tier, abstract, openalex_id, citation_count, is_seed, created_at)
            VALUES (?, ?, '["Joon Sung Park"]', 2023, 'UIST', 0.85, 'Generative agent social simulation', 'W_PREREQ_1', 2500, 0, ?)
            """,
            (
                "pap_prereq_real",
                "Generative Agents: Interactive Simulacra of Human Behavior",
                ts,
            ),
        )
        conn.execute(
            """
            INSERT INTO papers (id, title, authors, year, venue, venue_tier, abstract, openalex_id, citation_count, is_seed, created_at)
            VALUES (?, ?, '["Carol Wang"]', 2026, 'NeurIPS', 1.0, 'Million agent graph simulation', 'W_FWD_1', 18, 0, ?)
            """,
            (
                "pap_fwd_real",
                "Scaling Graph Social Simulation to Million-Agent Societies",
                ts,
            ),
        )
        # Also simulate an already-mastered paper and its duplicate copy in the candidate pool
        conn.execute(
            """
            INSERT INTO papers (id, title, authors, year, venue, venue_tier, abstract, openalex_id, citation_count, is_seed, created_at)
            VALUES (?, ?, '["Dan Lee"]', 2024, 'ACL', 1.0, 'Agent society benchmark', 'W_READ_1', 400, 0, ?)
            """,
            (
                "pap_read_orig",
                "AgentSociety: Large-Scale Social Simulation Benchmark",
                ts,
            ),
        )
        conn.execute(
            """
            INSERT INTO papers (id, title, authors, year, venue, venue_tier, abstract, openalex_id, citation_count, is_seed, created_at)
            VALUES (?, ?, '["Dan Lee"]', 2024, 'arXiv', 0.4, 'Agent society benchmark', 'W_READ_DUP', 100, 0, ?)
            """,
            (
                "pap_read_dup",
                "AgentSociety - Large Scale Social Simulation Benchmark.",
                ts,
            ),
        )

        conn.execute(
            "INSERT INTO topics (id, name, goal, anchor_paper_id, created_at) VALUES (?, ?, ?, ?, ?)",
            ("top_dedup", "GASim Study", "Social simulation", "pap_local_anchor", ts),
        )
        conn.execute(
            "INSERT INTO reading_states (topic_id, paper_id, status, last_page, updated_at) VALUES (?, ?, 'reading', 1, ?)",
            ("top_dedup", "pap_local_anchor", ts),
        )
        conn.execute(
            "INSERT INTO reading_states (topic_id, paper_id, status, last_page, updated_at) VALUES (?, ?, 'mastered', 10, ?)",
            ("top_dedup", "pap_read_orig", ts),
        )

        # Wire citation edges including duplicate self and duplicate of mastered paper
        upsert_citation_edge(
            conn,
            source_paper_id="pap_local_anchor",
            target_paper_id="pap_dup_self",
            relation_type="forward_advance",
        )
        upsert_citation_edge(
            conn,
            source_paper_id="pap_local_anchor",
            target_paper_id="pap_fwd_real",
            relation_type="forward_advance",
        )
        upsert_citation_edge(
            conn,
            source_paper_id="pap_local_anchor",
            target_paper_id="pap_prereq_real",
            relation_type="backward_prereq",
        )
        upsert_citation_edge(
            conn,
            source_paper_id="pap_local_anchor",
            target_paper_id="pap_read_dup",
            relation_type="backward_prereq",
        )

    # Mock arXiv frontier enrichment also returning a duplicate of anchor
    dup_atom = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>http://arxiv.org/abs/2603.09999v1</id>
        <published>2026-03-01T00:00:00Z</published>
        <title>GASim: A Graph Accelerated Hybrid Framework for Social Simulation</title>
        <summary>Self duplicate from arXiv frontier.</summary>
        <author><name>Alice Zhang</name></author>
      </entry>
    </feed>"""

    def handler(request: httpx.Request) -> httpx.Response:
        if "export.arxiv.org/api/query" in str(request.url):
            return httpx.Response(200, text=dup_atom)
        return httpx.Response(200, json={"results": []})

    academic_client = AcademicClient(transport=httpx.MockTransport(handler))

    # 1. Recommendations must never contain pap_dup_self or pap_read_dup
    recs = await get_topic_recommendations(
        db=db,
        settings=settings,
        config_store=config_store,
        topic_id="top_dedup",
        academic_client=academic_client,
        limit=4,
        enrich_frontier=True,
        now=now,
    )
    bwd_ids = [item["paper"]["id"] for item in recs["backward"]]
    fwd_ids = [item["paper"]["id"] for item in recs["forward"]]
    assert bwd_ids == ["pap_prereq_real"]
    assert fwd_ids == ["pap_fwd_real"]
    assert "pap_dup_self" not in fwd_ids
    assert "pap_read_dup" not in bwd_ids

    # 2. Persistent topic tree must never add pap_dup_self or duplicate normalized titles
    seed_topic_tree(
        db=db,
        settings=settings,
        config_store=config_store,
        topic_id="top_dedup",
        seed_paper_id="pap_local_anchor",
        now=now,
    )
    tree = get_topic_tree(
        db=db,
        settings=settings,
        topic_id="top_dedup",
        config_store=config_store,
    )
    node_ids = {n["paper_id"] for n in tree["nodes"]}
    assert "pap_local_anchor" in node_ids
    assert "pap_prereq_real" in node_ids
    assert "pap_fwd_real" in node_ids
    assert "pap_dup_self" not in node_ids
    assert "pap_read_dup" not in node_ids

    # 3. Expanding a child node whose edges point back to pap_dup_self must also block duplicate self
    with db.connection() as conn:
        upsert_citation_edge(
            conn,
            source_paper_id="pap_fwd_real",
            target_paper_id="pap_dup_self",
            relation_type="backward_prereq",
        )
    exp = await expand_tree_node(
        db=db,
        settings=settings,
        config_store=config_store,
        topic_id="top_dedup",
        paper_id="pap_fwd_real",
        direction="backward",
        limit=3,
        academic_client=None,
        fetch_external=False,
        now=now,
    )
    expanded_ids = {n["paper_id"] for n in exp["tree"]["nodes"]}
    assert "pap_dup_self" not in expanded_ids
