from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.clients.academic import AcademicClient
from app.config import BACKEND_DIR, Settings
from app.db import Database, upsert_citation_edge, upsert_paper, utc_now_iso
from app.main import create_app

FIXED_NOW = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)


def _offline_failing_handler(_request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("offline test environment")


def _make_app_client(
    tmp_path: Path,
    *,
    handler=None,
    now: datetime = FIXED_NOW,
) -> tuple[TestClient, Database, list[str]]:
    seen_urls: list[str] = []
    effective_handler = handler or _offline_failing_handler

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return effective_handler(request)

    settings = Settings(
        db_path=tmp_path / "paperreader.db",
        pdf_dir=tmp_path / "pdfs",
        venue_config_path=BACKEND_DIR / "config" / "venue_tiers.json",
        recommender_config_path=tmp_path / "recommender_config.json",
        max_citations_per_side=20,
    )
    academic_client = AcademicClient(transport=httpx.MockTransport(wrapped))
    app = create_app(
        settings=settings,
        academic_client=academic_client,
        now_provider=lambda: now,
    )
    return TestClient(app), app.state.db, seen_urls


def _seed_topic_and_papers(
    db: Database,
    *,
    topic_id: str = "top_demo",
    topic_name: str = "Efficient Attention",
    goal: str | None = "Understand sparse attention memory bottleneck and flash decoding",
    anchor: dict[str, Any],
    papers: list[dict[str, Any]],
    edges: list[tuple[str, str, str, str | None]],
    reading_states: list[tuple[str, str]] | None = None,
) -> None:
    db.init()
    now_iso = utc_now_iso()
    with db.connection() as conn:
        upsert_paper(conn, {**anchor, "is_seed": True})
        for p in papers:
            upsert_paper(conn, p)
        conn.execute(
            "INSERT INTO topics (id, name, goal, anchor_paper_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (topic_id, topic_name, goal, anchor["id"], now_iso),
        )
        for src, dst, rel, reason in edges:
            upsert_citation_edge(
                conn,
                source_paper_id=src,
                target_paper_id=dst,
                relation_type=rel,
                reason=reason,
            )
        conn.execute(
            "INSERT INTO reading_states (topic_id, paper_id, status, last_page, updated_at) VALUES (?, ?, 'reading', 1, ?)",
            (topic_id, anchor["id"], now_iso),
        )
        for pid, status in (reading_states or []):
            conn.execute(
                """
                INSERT INTO reading_states (topic_id, paper_id, status, last_page, updated_at)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(topic_id, paper_id) DO UPDATE SET status = excluded.status
                """,
                (topic_id, pid, status, now_iso),
            )


def test_recommender_settings_get_update_and_validation(tmp_path: Path) -> None:
    client, _, _ = _make_app_client(tmp_path)
    with client:
        resp = client.get("/api/settings/recommender")
        assert resp.status_code == 200
        data = resp.json()
        assert data["frontier_window_months"] == 18
        assert data["enable_arxiv_frontier_slot"] is True
        assert data["weights"]["topic_relevance"] == 0.48

        # Update weights with nested payload
        upd = client.put(
            "/api/settings/recommender",
            json={"weights": {"venue_weight": 0.5, "time_fit": 0.25}},
        )
        assert upd.status_code == 200
        assert upd.json()["weights"]["venue_weight"] == 0.5
        assert upd.json()["weights"]["time_fit"] == 0.25
        # Persisted to local JSON file
        assert (tmp_path / "recommender_config.json").is_file()

        # Update with flat weight field
        upd2 = client.put("/api/settings/recommender", json={"topic_relevance": 0.45})
        assert upd2.status_code == 200
        assert upd2.json()["weights"]["topic_relevance"] == 0.45

        # Reject negative weights
        bad = client.put("/api/settings/recommender", json={"weights": {"venue_weight": -0.1}})
        assert bad.status_code == 422

        # Reject empty update
        empty = client.put("/api/settings/recommender", json={})
        assert empty.status_code == 400


def test_bidirectional_recommendations_formula_and_time_bounds(tmp_path: Path) -> None:
    client, db, _ = _make_app_client(tmp_path)
    anchor = {
        "id": "pap_anchor",
        "title": "Sparse Transformer for Long Sequence Attention",
        "year": 2020,
        "venue": "NeurIPS",
        "venue_tier": 1.0,
        "abstract": "Factorized sparse attention reduces quadratic memory complexity for long sequences.",
        "citation_count": 3200,
    }
    papers = [
        {
            "id": "pap_bwd_classic",
            "title": "Attention Is All You Need",
            "year": 2017,
            "venue": "NeurIPS",
            "venue_tier": 1.0,
            "abstract": "Self-attention mechanism for sequence transduction.",
            "citation_count": 90000,
        },
        {
            "id": "pap_bwd_survey",
            "title": "A Survey of Efficient Sparse Attention Mechanisms",
            "year": 2020,
            "venue": "ACL",
            "venue_tier": 1.0,
            "abstract": "Comprehensive survey of sparse attention and memory bottlenecks.",
            "citation_count": 800,
            "role_tag": "survey",
        },
        {
            # Implausibly late paper attached as backward edge -> must be filtered out
            "id": "pap_bwd_future_noise",
            "title": "Future 2025 Attention Variant",
            "year": 2025,
            "venue": "ICML",
            "venue_tier": 1.0,
            "abstract": "Sparse attention from 2025.",
            "citation_count": 500,
        },
        {
            "id": "pap_fwd_flash",
            "title": "FlashAttention: Fast and Memory-Efficient Exact Attention",
            "year": 2022,
            "venue": "NeurIPS",
            "venue_tier": 1.0,
            "abstract": "IO-aware exact attention eliminates memory bottleneck on GPUs.",
            "citation_count": 5000,
        },
        {
            # Too old for forward -> must be filtered out
            "id": "pap_fwd_too_old",
            "title": "Early Recurrent Sequence Alignment",
            "year": 2014,
            "venue": "ICLR",
            "venue_tier": 1.0,
            "abstract": "Old sequence alignment paper.",
            "citation_count": 20000,
        },
    ]
    edges = [
        ("pap_anchor", "pap_bwd_classic", "backward_prereq", "ref"),
        ("pap_anchor", "pap_bwd_survey", "survey", "survey ref"),
        ("pap_anchor", "pap_bwd_future_noise", "backward_prereq", "noisy future ref"),
        ("pap_anchor", "pap_fwd_flash", "forward_advance", "direct citation"),
        ("pap_anchor", "pap_fwd_too_old", "forward_advance", "noisy old citation"),
    ]
    _seed_topic_and_papers(db, anchor=anchor, papers=papers, edges=edges)

    with client:
        resp = client.get("/api/topics/top_demo/recommendations?limit=4&include_logs=true&enrich_frontier=false")
        assert resp.status_code == 200
        body = resp.json()

        bwd_ids = [item["paper"]["id"] for item in body["backward"]]
        fwd_ids = [item["paper"]["id"] for item in body["forward"]]

        assert "pap_bwd_future_noise" not in bwd_ids
        assert set(bwd_ids) == {"pap_bwd_classic", "pap_bwd_survey"}
        assert "pap_fwd_too_old" not in fwd_ids
        assert fwd_ids == ["pap_fwd_flash"]

        # Verify transparent linear score formula matches score_breakdown
        for item in [*body["backward"], *body["forward"]]:
            bd = item["score_breakdown"]
            w = bd["weights"]
            expected = round(
                w["topic_relevance"] * bd["topic_relevance"]
                + w["role_match"] * bd["role_match"]
                + w["citation_strength"] * bd["citation_strength"]
                + w["venue_weight"] * bd["venue_weight"]
                + w["time_fit"] * bd["time_fit"]
                - bd["penalties"],
                4,
            )
            assert item["score"] == expected
            assert item["log_id"] is not None
            assert len(item["reason"]) > 4
            assert "score=" not in item["reason"] and "w1" not in item["reason"]

        assert len(body["logs"]) == len(body["backward"]) + len(body["forward"])
        assert all(log["action"] == "shown" for log in body["logs"])


def test_cocitation_boosts_prerequisite_and_appears_in_reason(tmp_path: Path) -> None:
    client, db, _ = _make_app_client(tmp_path)
    anchor = {
        "id": "pap_anchor",
        "title": "Modern Retrieval Augmented Generation",
        "year": 2024,
        "venue": "ACL",
        "venue_tier": 1.0,
        "abstract": "Dense passage retrieval with neural language models.",
        "citation_count": 400,
    }
    papers = [
        {
            "id": "pap_read_peer",
            "title": "Cross-Encoder Reranking for Passage Retrieval",
            "year": 2023,
            "venue": "EMNLP",
            "venue_tier": 0.85,
            "abstract": "Passage retrieval reranking.",
            "citation_count": 300,
        },
        {
            "id": "pap_cocited",
            "title": "Dense Passage Retrieval for Open-Domain QA",
            "year": 2020,
            "venue": "EMNLP",
            "venue_tier": 0.85,
            "abstract": "Dense vector retrieval for open-domain question answering.",
            "citation_count": 1200,
        },
        {
            "id": "pap_single_ref",
            "title": "Sparse Lexical Retrieval Baselines",
            "year": 2020,
            "venue": "EMNLP",
            "venue_tier": 0.85,
            "abstract": "Dense vector retrieval comparison with lexical baselines.",
            "citation_count": 1500,
        },
    ]
    edges = [
        ("pap_anchor", "pap_cocited", "backward_prereq", "ref"),
        ("pap_anchor", "pap_single_ref", "backward_prereq", "ref"),
        # Second mastered paper in the topic also cites pap_cocited -> co-citation count = 2
        ("pap_read_peer", "pap_cocited", "backward_prereq", "ref from mastered paper"),
    ]
    _seed_topic_and_papers(
        db,
        goal="Understand dense passage retrieval",
        anchor=anchor,
        papers=papers,
        edges=edges,
        reading_states=[("pap_read_peer", "mastered")],
    )

    with client:
        resp = client.get("/api/topics/top_demo/recommendations?limit=4&enrich_frontier=false")
        assert resp.status_code == 200
        backward = resp.json()["backward"]
        assert len(backward) == 2
        # pap_cocited is ranked above pap_single_ref despite slightly fewer global citations
        assert backward[0]["paper"]["id"] == "pap_cocited"
        assert backward[0]["co_citation_count"] == 2
        assert backward[0]["score_breakdown"]["co_citation_count"] == 2
        assert "共同引用" in backward[0]["reason"]
        assert "2 篇" in backward[0]["reason"]


def test_venue_tier_distinguishes_top_venue_from_unknown_venue(tmp_path: Path) -> None:
    client, db, _ = _make_app_client(tmp_path)
    anchor = {
        "id": "pap_anchor",
        "title": "Diffusion Models for Molecular Generation",
        "year": 2022,
        "venue": "ICML",
        "venue_tier": 1.0,
        "abstract": "Equivariant diffusion models for 3D molecular generation.",
        "citation_count": 900,
    }
    papers = [
        {
            "id": "pap_top_venue",
            "title": "Equivariant Diffusion Guidance for Molecular Generation",
            "year": 2024,
            "venue": "NeurIPS",
            "venue_tier": 1.0,
            "abstract": "Guided equivariant diffusion for 3D molecular generation.",
            "citation_count": 250,
        },
        {
            "id": "pap_no_venue",
            "title": "Equivariant Diffusion Sampling for Molecular Generation",
            "year": 2024,
            "venue": None,
            "venue_tier": 0.2,
            "abstract": "Guided equivariant diffusion for 3D molecular generation.",
            "citation_count": 250,
        },
    ]
    edges = [
        ("pap_anchor", "pap_top_venue", "forward_advance", "direct citation"),
        ("pap_anchor", "pap_no_venue", "forward_advance", "direct citation"),
    ]
    _seed_topic_and_papers(
        db,
        goal="Equivariant diffusion molecular generation",
        anchor=anchor,
        papers=papers,
        edges=edges,
    )

    with client:
        resp = client.get("/api/topics/top_demo/recommendations?limit=4&enrich_frontier=false")
        assert resp.status_code == 200
        forward = resp.json()["forward"]
        assert [item["paper"]["id"] for item in forward] == ["pap_top_venue", "pap_no_venue"]
        assert forward[0]["score_breakdown"]["venue_weight"] == 1.0
        assert forward[1]["score_breakdown"]["venue_weight"] == 0.2
        assert forward[0]["score"] > forward[1]["score"]
        assert "NeurIPS" in forward[0]["reason"]


def test_recent_arxiv_frontier_protection_slot_local_and_search_enrichment(tmp_path: Path) -> None:
    # Part A: Local candidate pool has 3 high-citation S-tier papers + 1 recent 0-citation arXiv preprint
    client, db, _ = _make_app_client(tmp_path, now=FIXED_NOW)
    anchor = {
        "id": "pap_anchor",
        "title": "KV Cache Compression for Long Context Transformers",
        "year": 2021,
        "venue": "NeurIPS",
        "venue_tier": 1.0,
        "abstract": "Compressing key-value caches in long-context transformer inference.",
        "citation_count": 1500,
    }
    papers = [
        {
            "id": "pap_s1",
            "title": "H2O: Heavy-Hitter Oracle for KV Cache Compression",
            "year": 2023,
            "venue": "NeurIPS",
            "venue_tier": 1.0,
            "abstract": "KV cache compression for long context transformer inference.",
            "citation_count": 8000,
        },
        {
            "id": "pap_s2",
            "title": "StreamingLLM: Efficient Long Context Transformer Inference",
            "year": 2024,
            "venue": "ICLR",
            "venue_tier": 1.0,
            "abstract": "Long context transformer inference with attention sinks and KV cache.",
            "citation_count": 6500,
        },
        {
            "id": "pap_s3",
            "title": "PagedAttention: Virtual Memory for KV Cache Management",
            "year": 2023,
            "venue": "SOSP",
            "venue_tier": 1.0,
            "abstract": "Virtual memory management for transformer KV cache compression.",
            "citation_count": 7200,
        },
        {
            # Recent arXiv preprint (5 months before 2026-06), 0 citations, lower lexical overlap
            "id": "pap_arxiv_new",
            "title": "Dynamic Block Eviction in Decoding",
            "year": 2026,
            "venue": "arXiv",
            "venue_tier": 0.4,
            "arxiv_id": "2601.04567",
            "abstract": "Lightweight decoding memory budget control for LLMs.",
            "citation_count": 0,
        },
        {
            # Old arXiv preprint (> 18 months before 2026-06) -> must NOT qualify as frontier
            "id": "pap_arxiv_old",
            "title": "Old Cache Pruning Preprint",
            "year": 2023,
            "venue": "arXiv",
            "venue_tier": 0.4,
            "arxiv_id": "2302.01111",
            "abstract": "Earlier cache pruning exploration.",
            "citation_count": 0,
        },
    ]
    edges = [
        ("pap_anchor", "pap_s1", "forward_advance", "cite"),
        ("pap_anchor", "pap_s2", "forward_advance", "cite"),
        ("pap_anchor", "pap_s3", "forward_advance", "cite"),
        ("pap_anchor", "pap_arxiv_new", "forward_advance", "cite"),
        ("pap_anchor", "pap_arxiv_old", "forward_advance", "cite"),
    ]
    _seed_topic_and_papers(
        db,
        goal="KV cache compression for long context transformers",
        anchor=anchor,
        papers=papers,
        edges=edges,
    )

    with client:
        # Limit=3: the 3 S-tier papers would naturally take all 3 slots, so slot 3 protects pap_arxiv_new
        resp = client.get("/api/topics/top_demo/recommendations?limit=3&enrich_frontier=false")
        assert resp.status_code == 200
        forward = resp.json()["forward"]
        assert len(forward) == 3
        fwd_ids = [item["paper"]["id"] for item in forward]
        assert "pap_arxiv_new" in fwd_ids
        assert "pap_arxiv_old" not in fwd_ids
        arxiv_item = next(item for item in forward if item["paper"]["id"] == "pap_arxiv_new")
        assert arxiv_item["is_arxiv_frontier"] is True
        assert arxiv_item["frontier_protected"] is True
        assert "近 18 个月 arXiv 前沿" in arxiv_item["reason"]

    # Part B: When no local frontier preprint exists, mock arXiv search enriches forward pool
    arxiv_atom = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>http://arxiv.org/abs/2603.09999v1</id>
        <published>2026-03-10T00:00:00Z</published>
        <title>Adaptive KV Cache Merging for Long Context Models</title>
        <summary>Recent adaptive KV cache compression method for long context transformers.</summary>
        <author><name>Mei Lin</name></author>
      </entry>
    </feed>"""

    def arxiv_handler(request: httpx.Request) -> httpx.Response:
        if "export.arxiv.org/api/query" in str(request.url):
            return httpx.Response(200, text=arxiv_atom)
        return httpx.Response(404)

    sub_dir = tmp_path / "enriched"
    client2, db2, seen_urls = _make_app_client(sub_dir, handler=arxiv_handler, now=FIXED_NOW)
    _seed_topic_and_papers(
        db2,
        anchor=anchor,
        papers=papers[:3],  # Only S-tier papers locally
        edges=edges[:3],
    )
    with client2:
        resp2 = client2.get("/api/topics/top_demo/recommendations?limit=3&enrich_frontier=true")
        assert resp2.status_code == 200
        forward2 = resp2.json()["forward"]
        assert any("export.arxiv.org" in u for u in seen_urls)
        assert any(item["paper"]["arxiv_id"] == "2603.09999" for item in forward2)
        assert any(item["is_arxiv_frontier"] for item in forward2)


def test_question_branches_directions_and_mock_search_enrichment(tmp_path: Path) -> None:
    openalex_mock = {
        "results": [
            {
                "id": "https://openalex.org/W9900001",
                "display_name": "RoPE Scaling Beyond Context Length Limits",
                "publication_year": 2025,
                "cited_by_count": 320,
                "doi": "https://doi.org/10.48550/arXiv.2502.08888",
                "ids": {"arxiv": "https://arxiv.org/abs/2502.08888"},
                "authorships": [{"author": {"display_name": "Kai Zhang"}}],
                "primary_location": {"source": {"display_name": "ICLR"}},
                "abstract_inverted_index": {
                    "Rotary": [0],
                    "position": [1],
                    "embedding": [2],
                    "extrapolation": [3],
                    "scaling": [4],
                },
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.openalex.org/works" in url and "search=" in url:
            return httpx.Response(200, json=openalex_mock)
        return httpx.Response(404)

    client, db, seen_urls = _make_app_client(tmp_path, handler=handler, now=FIXED_NOW)
    anchor = {
        "id": "pap_anchor",
        "title": "RoFormer: Enhanced Transformer with Rotary Position Embedding",
        "year": 2021,
        "venue": "arXiv",
        "venue_tier": 0.4,
        "abstract": "Rotary position embedding encodes relative positional information via rotation matrices.",
        "citation_count": 4000,
    }
    papers = [
        {
            "id": "pap_rel_pos_origin",
            "title": "Self-Attention with Relative Position Representations",
            "year": 2018,
            "venue": "NAACL",
            "venue_tier": 0.85,
            "abstract": "Introduces relative position representations in transformer self-attention.",
            "citation_count": 3500,
        },
        {
            "id": "pap_sinusoidal_origin",
            "title": "Sinusoidal Positional Encoding Foundations",
            "year": 2017,
            "venue": "NeurIPS",
            "venue_tier": 1.0,
            "abstract": "Absolute sinusoidal positional encoding for sequence modeling.",
            "citation_count": 12000,
        },
        {
            "id": "pap_yarn_fwd",
            "title": "YaRN: Efficient Context Window Extension of RoPE Models",
            "year": 2024,
            "venue": "ICLR",
            "venue_tier": 1.0,
            "abstract": "Rotary position embedding context window extension and extrapolation.",
            "citation_count": 900,
        },
    ]
    edges = [
        ("pap_anchor", "pap_rel_pos_origin", "backward_prereq", "ref"),
        ("pap_anchor", "pap_sinusoidal_origin", "backward_prereq", "ref"),
        ("pap_anchor", "pap_yarn_fwd", "forward_advance", "cite"),
    ]
    _seed_topic_and_papers(db, anchor=anchor, papers=papers, edges=edges)

    with client:
        # 1. Backward question: should surface relative position origin, not 2024 forward paper
        q_bwd = client.post(
            "/api/topics/top_demo/questions",
            json={
                "text": "为什么需要 relative position 表示？",
                "quote_snippet": "relative positional information in self-attention",
                "direction": "backward",
                "limit": 2,
            },
        )
        assert q_bwd.status_code == 201
        bwd_branch = q_bwd.json()
        bwd_rec_ids = [r["paper"]["id"] for r in bwd_branch["recommendations"]]
        assert bwd_rec_ids[0] == "pap_rel_pos_origin"
        assert "pap_yarn_fwd" not in bwd_rec_ids
        assert "疑问「为什么需要 relative position" in bwd_branch["recommendations"][0]["reason"]

        # 2. Forward question with insufficient local matches -> triggers mock OpenAlex search enrichment
        q_fwd = client.post(
            "/api/topics/top_demo/questions",
            json={
                "text": "RoPE extrapolation 长度外推如何改进？",
                "quote_snippet": "rotary position embedding extrapolation scaling",
                "direction": "forward",
                "limit": 3,
            },
        )
        assert q_fwd.status_code == 201
        fwd_branch = q_fwd.json()
        fwd_titles = [r["paper"]["title"] for r in fwd_branch["recommendations"]]
        assert any("api.openalex.org/works" in u and "search=" in u for u in seen_urls)
        assert "RoPE Scaling Beyond Context Length Limits" in fwd_titles
        assert "YaRN: Efficient Context Window Extension of RoPE Models" in fwd_titles

        # 3. Both-direction question includes both origin and forward works
        q_both = client.post(
            "/api/topics/top_demo/questions",
            json={
                "text": "Rotary position embedding 原理与扩展",
                "direction": "both",
                "limit": 3,
            },
        )
        assert q_both.status_code == 201
        assert len(q_both.json()["recommendations"]) >= 2

        # 4. List questions and check recommendations endpoint includes open branches
        listed = client.get("/api/topics/top_demo/questions")
        assert listed.status_code == 200
        assert len(listed.json()) == 3

        recs = client.get("/api/topics/top_demo/recommendations?limit=3&enrich_frontier=false")
        assert recs.status_code == 200
        assert len(recs.json()["question_branches"]) == 3

        # 5. Patch question status to 'answered' -> removed from open recommendation branches
        q_id = bwd_branch["question"]["id"]
        patched = client.patch(
            f"/api/topics/top_demo/questions/{q_id}",
            json={"status": "answered"},
        )
        assert patched.status_code == 200
        assert patched.json()["question"]["status"] == "answered"

        recs_after = client.get("/api/topics/top_demo/recommendations?limit=3&enrich_frontier=false")
        open_q_ids = [b["question"]["id"] for b in recs_after.json()["question_branches"]]
        assert q_id not in open_q_ids
        assert len(open_q_ids) == 2


def test_negative_feedback_reranks_backfills_and_persists_logs(tmp_path: Path) -> None:
    client, db, _ = _make_app_client(tmp_path, now=FIXED_NOW)
    anchor = {
        "id": "pap_anchor",
        "title": "Graph Neural Networks for Citation Analysis",
        "year": 2022,
        "venue": "KDD",
        "venue_tier": 0.85,
        "abstract": "Graph neural networks for academic citation analysis.",
        "citation_count": 500,
    }
    papers = [
        {
            "id": f"pap_bwd_{i}",
            "title": f"Graph Citation Method Variant {i}",
            "year": 2020 - (i % 3),
            "venue": "NeurIPS" if i <= 2 else "ICML",
            "venue_tier": 1.0,
            "abstract": "Graph neural network for citation analysis and representation.",
            "citation_count": 6000 - i * 800,
        }
        for i in range(1, 7)
    ]
    edges = [("pap_anchor", f"pap_bwd_{i}", "backward_prereq", "ref") for i in range(1, 7)]
    _seed_topic_and_papers(db, anchor=anchor, papers=papers, edges=edges)

    with client:
        first = client.get("/api/topics/top_demo/recommendations?limit=2&include_logs=true&enrich_frontier=false")
        assert first.status_code == 200
        bwd = first.json()["backward"]
        assert len(bwd) == 2
        first_id = bwd[0]["paper"]["id"]
        first_log_id = bwd[0]["log_id"]

        # Positive action 'to_read' updates reading_states without excluding the paper
        pos = client.post(
            "/api/topics/top_demo/recommendations/feedback",
            json={
                "candidate_paper_id": first_id,
                "direction": "backward",
                "action": "to_read",
                "log_id": first_log_id,
                "limit": 2,
            },
        )
        assert pos.status_code == 200
        assert pos.json()["is_negative"] is False
        assert pos.json()["reading_state"]["status"] == "to_read"
        assert pos.json()["recommendations"] is None

        # Negative actions: skip, dismiss, too_hard, already_read each remove immediately and backfill
        removed_ids: set[str] = set()
        expected_states = {
            "skip": "to_read",  # retains earlier reading_state
            "dismiss": None,
            "too_hard": "deferred",
            "already_read": "skimmed",
        }
        current_bwd = bwd
        for action in ("skip", "dismiss", "too_hard", "already_read"):
            target = current_bwd[0]
            target_id = target["paper"]["id"]
            fb = client.post(
                "/api/topics/top_demo/recommendations/feedback",
                json={
                    "candidate_paper_id": target_id,
                    "direction": "backward",
                    "action": action,
                    "log_id": target["log_id"],
                    "limit": 2,
                },
            )
            assert fb.status_code == 200
            fb_body = fb.json()
            assert fb_body["is_negative"] is True
            assert fb_body["feedback_log"]["action"] == action
            if expected_states[action] is not None:
                assert fb_body["reading_state"]["status"] == expected_states[action]
            removed_ids.add(target_id)

            refreshed = fb_body["recommendations"]
            assert refreshed is not None
            next_ids = [item["paper"]["id"] for item in refreshed["backward"]]
            assert len(next_ids) == 2
            assert removed_ids.isdisjoint(set(next_ids))
            current_bwd = refreshed["backward"]

        # Subsequent GET never resurfaces any negatively-fedback paper
        final_get = client.get("/api/topics/top_demo/recommendations?limit=4&enrich_frontier=false")
        final_ids = {item["paper"]["id"] for item in final_get.json()["backward"]}
        assert removed_ids.isdisjoint(final_ids)
        assert len(final_ids) == 2  # 6 total - 4 removed = 2 remaining

        # Verify recommendation_logs table persisted both 'shown' and all feedback actions
        with db.connection() as conn:
            actions = [
                row["action"]
                for row in conn.execute(
                    "SELECT action FROM recommendation_logs WHERE topic_id = 'top_demo'"
                ).fetchall()
            ]
        for expected_action in ("shown", "to_read", "skip", "dismiss", "too_hard", "already_read"):
            assert expected_action in actions


def test_anchor_switch_continuity_fallback_and_timeline(tmp_path: Path) -> None:
    def openalex_switch_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.openalex.org/works/W_NEW_ANCHOR" in url:
            return httpx.Response(
                200,
                json={
                    "id": "https://openalex.org/W_NEW_ANCHOR",
                    "display_name": "FlashAttention-2: Faster Attention with Better Parallelism",
                    "publication_year": 2023,
                    "cited_by_count": 3000,
                    "referenced_works": ["https://openalex.org/W_OLD_REF"],
                },
            )
        if "filter=openalex_id" in url and "W_OLD_REF" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W_OLD_REF",
                            "display_name": "Online Normalizer Calculation for Softmax",
                            "publication_year": 2018,
                            "cited_by_count": 900,
                            "primary_location": {"source": {"display_name": "arXiv"}},
                        }
                    ]
                },
            )
        if "filter=cites" in url and "W_NEW_ANCHOR" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W_FLASH3",
                            "display_name": "FlashAttention-3: Fast and Accurate Attention with Asynchrony",
                            "publication_year": 2024,
                            "cited_by_count": 700,
                            "primary_location": {"source": {"display_name": "NeurIPS"}},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    client, db, _ = _make_app_client(tmp_path, handler=openalex_switch_handler, now=FIXED_NOW)
    anchor = {
        "id": "pap_flash1",
        "title": "FlashAttention: Fast and Memory-Efficient Exact Attention",
        "year": 2022,
        "venue": "NeurIPS",
        "venue_tier": 1.0,
        "abstract": "IO-aware exact attention on GPUs.",
        "citation_count": 5000,
    }
    papers = [
        {
            "id": "pap_flash2",
            "title": "FlashAttention-2: Faster Attention with Better Parallelism",
            "year": 2023,
            "venue": "ICLR",
            "venue_tier": 1.0,
            "openalex_id": "W_NEW_ANCHOR",
            "abstract": "Better work partitioning and parallelism for FlashAttention.",
            "citation_count": 3000,
        },
        {
            "id": "pap_offline_target",
            "title": "Memory Hierarchy Aware Kernel Fusion",
            "year": 2021,
            "venue": "OSDI",
            "venue_tier": 1.0,
            "abstract": "Kernel fusion on GPU SRAM hierarchy.",
            "citation_count": 400,
        },
    ]
    edges = [
        ("pap_flash1", "pap_flash2", "forward_advance", "direct citation"),
        ("pap_flash1", "pap_offline_target", "backward_prereq", "ref"),
    ]
    _seed_topic_and_papers(db, anchor=anchor, papers=papers, edges=edges)

    with client:
        # Mark original anchor mastered before switching
        client.put(
            "/api/topics/top_demo/papers/pap_flash1/state",
            json={"status": "mastered", "last_page": 12},
        )

        # 1. Switch anchor to pap_flash2 -> fetches 1-hop references & citations via mock OpenAlex
        sw = client.post(
            "/api/topics/top_demo/anchor",
            json={"paper_id": "pap_flash2", "fetch_citations": True, "limit": 4},
        )
        assert sw.status_code == 200
        sw_body = sw.json()
        assert sw_body["topic"]["anchor_paper_id"] == "pap_flash2"
        assert sw_body["anchor_paper"]["id"] == "pap_flash2"
        assert sw_body["fetched_citations"] is True
        assert sw_body["citation_stats"]["backward_count"] == 1
        assert sw_body["citation_stats"]["forward_count"] == 1

        bwd_titles = [item["paper"]["title"] for item in sw_body["recommendations"]["backward"]]
        fwd_titles = [item["paper"]["title"] for item in sw_body["recommendations"]["forward"]]
        assert "Online Normalizer Calculation for Softmax" in bwd_titles
        assert "FlashAttention-3: Fast and Accurate Attention with Asynchrony" in fwd_titles

        # Add a question on the new anchor so /timeline includes question_branches
        q_resp = client.post(
            "/api/topics/top_demo/questions",
            json={"text": "Softmax online normalizer 怎么算的？", "direction": "backward"},
        )
        assert q_resp.status_code == 201

        # 2. Check /timeline returns structured graph + status_counts without adding extra logs
        with db.connection() as conn:
            logs_before = conn.execute("SELECT COUNT(*) FROM recommendation_logs").fetchone()[0]

        tl = client.get("/api/topics/top_demo/timeline")
        assert tl.status_code == 200
        tl_body = tl.json()
        assert tl_body["anchor"]["paper"]["id"] == "pap_flash2"
        assert tl_body["anchor"]["relation_type"] == "anchor"
        assert len(tl_body["backward"]) >= 1
        assert len(tl_body["forward"]) >= 1
        assert len(tl_body["question_branches"]) == 1
        assert tl_body["status_counts"]["mastered"] == 1
        assert tl_body["status_counts"]["reading"] == 1
        assert tl_body["status_counts"]["total"] == 2
        assert tl_body["citation_stats"]["total_papers"] >= 3

        with db.connection() as conn:
            logs_after = conn.execute("SELECT COUNT(*) FROM recommendation_logs").fetchone()[0]
        assert logs_after == logs_before

    # 3. Switching anchor when upstream fails must NOT block and still leverages reverse edges
    offline_dir = tmp_path / "offline_switch"
    offline_client, offline_db, _ = _make_app_client(offline_dir, handler=_offline_failing_handler)
    _seed_topic_and_papers(offline_db, anchor=anchor, papers=papers, edges=edges)
    with offline_client:
        sw_off = offline_client.post(
            "/api/topics/top_demo/anchor",
            json={"paper_id": "pap_offline_target", "fetch_citations": True},
        )
        assert sw_off.status_code == 200
        off_body = sw_off.json()
        assert off_body["topic"]["anchor_paper_id"] == "pap_offline_target"
        assert off_body["fetched_citations"] is False
        assert len(off_body["warnings"]) >= 1
        # Reverse backward_prereq edge (pap_flash1 -> pap_offline_target) makes pap_flash1 a forward candidate!
        fwd_ids = [item["paper"]["id"] for item in off_body["recommendations"]["forward"]]
        assert "pap_flash1" in fwd_ids


def test_weight_update_changes_ranking_and_indirect_cocitation_recall(tmp_path: Path) -> None:
    client, db, _ = _make_app_client(tmp_path, now=FIXED_NOW)
    anchor = {
        "id": "pap_anchor",
        "title": "Agentic Planning for Scientific Discovery",
        "year": 2024,
        "venue": "NeurIPS",
        "venue_tier": 1.0,
        "abstract": "Autonomous planning agents for scientific research.",
        "citation_count": 200,
    }
    papers = [
        {
            "id": "pap_read_a",
            "title": "Tool-Augmented Reasoning Agents",
            "year": 2023,
            "venue": "ICLR",
            "venue_tier": 1.0,
            "abstract": "Reasoning agents with external tools.",
            "citation_count": 600,
        },
        {
            "id": "pap_read_b",
            "title": "Tree Search for Language Agents",
            "year": 2023,
            "venue": "NeurIPS",
            "venue_tier": 1.0,
            "abstract": "Tree search planning in language agents.",
            "citation_count": 500,
        },
        {
            # Not directly cited by anchor, but co-cited by BOTH mastered papers (read_a and read_b)!
            "id": "pap_indirect_cocited",
            "title": "ReAct: Synergizing Reasoning and Acting in Language Models",
            "year": 2022,
            "venue": "ICLR",
            "venue_tier": 1.0,
            "abstract": "Interleaving reasoning traces and task-specific actions.",
            "citation_count": 5000,
        },
        {
            # Directly cited by anchor, high topic overlap, no venue
            "id": "pap_high_topic_no_venue",
            "title": "Agentic Planning for Scientific Discovery Workshop Notes",
            "year": 2023,
            "venue": None,
            "venue_tier": 0.2,
            "abstract": "Autonomous planning agents for scientific research workflows.",
            "citation_count": 10,
        },
        {
            # Directly cited by anchor, lower topic overlap, S-tier venue
            "id": "pap_low_topic_s_venue",
            "title": "General Decision Making Benchmarks",
            "year": 2023,
            "venue": "Nature",
            "venue_tier": 1.0,
            "abstract": "Benchmarking decision making across domains.",
            "citation_count": 10,
        },
    ]
    edges = [
        ("pap_anchor", "pap_high_topic_no_venue", "backward_prereq", "ref"),
        ("pap_anchor", "pap_low_topic_s_venue", "backward_prereq", "ref"),
        ("pap_read_a", "pap_indirect_cocited", "backward_prereq", "ref from read A"),
        ("pap_read_b", "pap_indirect_cocited", "backward_prereq", "ref from read B"),
    ]
    _seed_topic_and_papers(
        db,
        goal="Autonomous planning agents for scientific discovery",
        anchor=anchor,
        papers=papers,
        edges=edges,
        reading_states=[("pap_read_a", "mastered"), ("pap_read_b", "skimmed")],
    )

    with client:
        # 1. Indirect co-cited paper is recalled automatically even without direct edge from anchor
        r1 = client.get("/api/topics/top_demo/recommendations?limit=4&enrich_frontier=false")
        assert r1.status_code == 200
        bwd1 = r1.json()["backward"]
        assert "pap_indirect_cocited" in [item["paper"]["id"] for item in bwd1]
        cocite_item = next(it for it in bwd1 if it["paper"]["id"] == "pap_indirect_cocited")
        assert cocite_item["co_citation_count"] == 2
        assert "被你已读的 2 篇论文共同引用" in cocite_item["reason"]

        # 2. Emphasize venue_weight heavily via PUT /api/settings/recommender -> Nature paper overtakes no-venue paper
        upd = client.put(
            "/api/settings/recommender",
            json={
                "weights": {
                    "topic_relevance": 0.05,
                    "role_match": 0.05,
                    "citation_strength": 0.05,
                    "venue_weight": 0.80,
                    "time_fit": 0.05,
                }
            },
        )
        assert upd.status_code == 200

        r2 = client.get("/api/topics/top_demo/recommendations?limit=4&enrich_frontier=false")
        bwd_ids_venue_heavy = [item["paper"]["id"] for item in r2.json()["backward"]]
        assert bwd_ids_venue_heavy.index("pap_low_topic_s_venue") < bwd_ids_venue_heavy.index(
            "pap_high_topic_no_venue"
        )

