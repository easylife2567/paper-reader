from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.clients.academic import AcademicClient
from app.config import BACKEND_DIR, Settings
from app.db import Database, upsert_citation_edge, upsert_paper, utc_now_iso
from app.llm import LLMClient, LLMSettingsStore
from app.main import create_app
from app.services.pdf_service import digest_cache_path

FIXED_NOW = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=tmp_path / "paperreader.db",
        pdf_dir=tmp_path / "pdfs",
        venue_config_path=BACKEND_DIR / "config" / "venue_tiers.json",
        recommender_config_path=tmp_path / "recommender_config.json",
        cache_dir=tmp_path / "cache",
        llm_settings_path=tmp_path / "llm_settings.json",
        profile_path=tmp_path / "profile.json",
        max_citations_per_side=20,
    )


def _offline_academic_client() -> AcademicClient:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    return AcademicClient(transport=httpx.MockTransport(handler))


def _seed_dag_fixture(app, settings: Settings) -> dict[str, str]:
    """Build a multi-hop local citation graph to test persistent DAG growth offline."""
    db: Database = app.state.db
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    settings.resolved_cache_dir.mkdir(parents=True, exist_ok=True)
    pdf_a = settings.pdf_dir / "pap_a.pdf"
    pdf_a.write_bytes(b"%PDF-1.4\n%%EOF\n")

    with db.connection() as conn:
        # Root ancestor shared by both Seed A and Followup B (for DAG deduplication test)
        upsert_paper(
            conn,
            {
                "id": "pap_shared_root",
                "title": "Neural Machine Translation by Jointly Learning to Align and Translate",
                "authors": ["Dzmitry Bahdanau", "Yoshua Bengio"],
                "year": 2015,
                "venue": "ICLR",
                "venue_tier": 1.0,
                "abstract": "Additive attention mechanism for sequence alignment in neural translation.",
                "citation_count": 45000,
                "created_at": "2025-01-01T00:00:00+00:00",
            },
        )
        upsert_paper(
            conn,
            {
                "id": "pap_a_prereq_2",
                "title": "Effective Approaches to Attention-based Neural Machine Translation",
                "authors": ["Minh-Thang Luong"],
                "year": 2015,
                "venue": "EMNLP",
                "venue_tier": 0.9,
                "abstract": "Global and local attention mechanisms for sequence modeling.",
                "citation_count": 15000,
                "created_at": "2025-01-02T00:00:00+00:00",
            },
        )
        # Seed A (initial anchor)
        upsert_paper(
            conn,
            {
                "id": "pap_a",
                "title": "Attention Is All You Need",
                "authors": ["Ashish Vaswani", "Noam Shazeer"],
                "year": 2017,
                "venue": "NeurIPS",
                "venue_tier": 1.0,
                "abstract": "Transformer replaces recurrence with multi-head self-attention.",
                "citation_count": 120000,
                "pdf_path": str(pdf_a),
                "is_seed": True,
                "created_at": "2025-01-03T00:00:00+00:00",
            },
        )
        # Followup B (will become the second anchor)
        upsert_paper(
            conn,
            {
                "id": "pap_b",
                "title": "BERT: Pre-training of Deep Bidirectional Transformers",
                "authors": ["Jacob Devlin", "Ming-Wei Chang"],
                "year": 2019,
                "venue": "NAACL",
                "venue_tier": 0.9,
                "abstract": "Bidirectional transformer encoder pre-training with masked language modeling.",
                "citation_count": 90000,
                "created_at": "2025-01-04T00:00:00+00:00",
            },
        )
        # Another followup of A (used for refill on hide)
        upsert_paper(
            conn,
            {
                "id": "pap_a_fwd_2",
                "title": "FlashAttention: Fast and Memory-Efficient Exact Attention",
                "authors": ["Tri Dao"],
                "year": 2022,
                "venue": "NeurIPS",
                "venue_tier": 1.0,
                "abstract": "IO-aware exact attention algorithm optimizing HBM memory reads.",
                "citation_count": 8500,
                "created_at": "2025-01-05T00:00:00+00:00",
            },
        )
        # Extra backward prereq of A (used for refill test)
        upsert_paper(
            conn,
            {
                "id": "pap_a_prereq_3",
                "title": "Sequence to Sequence Learning with Neural Networks",
                "authors": ["Ilya Sutskever"],
                "year": 2014,
                "venue": "NeurIPS",
                "venue_tier": 1.0,
                "abstract": "Encoder-decoder LSTM architecture for sequence mapping.",
                "citation_count": 28000,
                "created_at": "2025-01-06T00:00:00+00:00",
            },
        )
        # Extra backward prereq of A (5th backward candidate to test refill when seed took top 4)
        upsert_paper(
            conn,
            {
                "id": "pap_a_prereq_4",
                "title": "Long Short-Term Memory",
                "authors": ["Sepp Hochreiter"],
                "year": 1997,
                "venue": "Neural Computation",
                "venue_tier": 0.8,
                "abstract": "Gated recurrent architecture solving vanishing gradients.",
                "citation_count": 95000,
                "created_at": "2025-01-06T12:00:00+00:00",
            },
        )
        upsert_paper(
            conn,
            {
                "id": "pap_a_prereq_5",
                "title": "Deep Residual Learning for Image Recognition",
                "authors": ["Kaiming He"],
                "year": 2016,
                "venue": "CVPR",
                "venue_tier": 1.0,
                "abstract": "Residual skip connections enabling deep network optimization.",
                "citation_count": 180000,
                "created_at": "2025-01-06T18:00:00+00:00",
            },
        )
        # Unique prereq and unique followup for B
        upsert_paper(
            conn,
            {
                "id": "pap_b_prereq",
                "title": "Deep Contextualized Word Representations",
                "authors": ["Matthew Peters"],
                "year": 2018,
                "venue": "NAACL",
                "venue_tier": 0.9,
                "abstract": "ELMo bidirectional language model representations for NLP.",
                "citation_count": 18000,
                "created_at": "2025-01-07T00:00:00+00:00",
            },
        )
        upsert_paper(
            conn,
            {
                "id": "pap_b_fwd",
                "title": "RoBERTa: A Robustly Optimized BERT Pretraining Approach",
                "authors": ["Yinhan Liu"],
                "year": 2019,
                "venue": "arXiv",
                "venue_tier": 0.35,
                "abstract": "Dynamic masking and longer training improve bidirectional transformer pretraining.",
                "citation_count": 26000,
                "created_at": "2025-01-08T00:00:00+00:00",
            },
        )
        # Recent arXiv frontier paper for B
        upsert_paper(
            conn,
            {
                "id": "pap_b_frontier",
                "title": "ModernBERT: Efficient Long-Context Bidirectional Transformers",
                "authors": ["Benjamin Warner"],
                "year": 2025,
                "venue": "arXiv",
                "venue_tier": 0.35,
                "arxiv_id": "2512.01234",
                "abstract": "Rotary embeddings and FlashAttention modernize bidirectional transformer encoders.",
                "citation_count": 15,
                "created_at": "2025-12-20T00:00:00+00:00",
            },
        )
        # Question-specific paper
        upsert_paper(
            conn,
            {
                "id": "pap_rope",
                "title": "RoFormer: Enhanced Transformer with Rotary Position Embedding",
                "authors": ["Jianlin Su"],
                "year": 2021,
                "venue": "Neurocomputing",
                "venue_tier": 0.5,
                "abstract": "Rotary position embedding encodes relative positional information via rotation matrices.",
                "citation_count": 4200,
                "created_at": "2025-01-09T00:00:00+00:00",
            },
        )

        conn.execute(
            "INSERT INTO topics (id, name, goal, anchor_paper_id, created_at) VALUES (?, ?, ?, ?, ?)",
            ("top_attn", "注意力机制演进", "理解 Transformer 的前世今生", "pap_a", "2025-02-01T00:00:00+00:00"),
        )

        # Edges from A
        for prereq_id in ("pap_shared_root", "pap_a_prereq_2", "pap_a_prereq_3", "pap_a_prereq_4", "pap_a_prereq_5"):
            upsert_citation_edge(
                conn,
                source_paper_id="pap_a",
                target_paper_id=prereq_id,
                relation_type="backward_prereq",
                reason="种子前置参考",
            )
        upsert_citation_edge(
            conn,
            source_paper_id="pap_a",
            target_paper_id="pap_b",
            relation_type="forward_advance",
            reason="基于 Transformer 的双向预训练工作",
        )
        upsert_citation_edge(
            conn,
            source_paper_id="pap_a",
            target_paper_id="pap_a_fwd_2",
            relation_type="forward_advance",
            reason="IO 感知的高效注意力实现",
        )

        # Edges from B (also cites pap_shared_root -> DAG dedup!)
        upsert_citation_edge(
            conn,
            source_paper_id="pap_b",
            target_paper_id="pap_shared_root",
            relation_type="backward_prereq",
            reason="共同引用的对齐注意力前置工作",
        )
        upsert_citation_edge(
            conn,
            source_paper_id="pap_b",
            target_paper_id="pap_b_prereq",
            relation_type="backward_prereq",
            reason="上下文词表示前置工作",
        )
        upsert_citation_edge(
            conn,
            source_paper_id="pap_b",
            target_paper_id="pap_b_fwd",
            relation_type="forward_advance",
            reason="改进 BERT 预训练配方的后续工作",
        )
        upsert_citation_edge(
            conn,
            source_paper_id="pap_b",
            target_paper_id="pap_b_frontier",
            relation_type="forward_advance",
            reason="近 18 个月前沿双向编码器工作",
        )

        conn.execute(
            """
            INSERT INTO reading_states (topic_id, paper_id, status, last_page, updated_at)
            VALUES ('top_attn', 'pap_a', 'reading', 4, '2025-02-10T10:00:00+00:00')
            """
        )

    return {"topic_id": "top_attn", "seed_id": "pap_a", "second_anchor_id": "pap_b"}


def test_seed_import_initializes_persistent_tree_nodes_and_edges(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.openalex.org/works/https://doi.org/10.48550/arXiv.1706.03762" in url:
            return httpx.Response(
                200,
                json={
                    "id": "https://openalex.org/W2626778328",
                    "display_name": "Attention Is All You Need",
                    "publication_year": 2017,
                    "cited_by_count": 120000,
                    "doi": "https://doi.org/10.48550/arXiv.1706.03762",
                    "ids": {"arxiv": "https://arxiv.org/abs/1706.03762"},
                    "authorships": [{"author": {"display_name": "Ashish Vaswani"}}],
                    "primary_location": {"source": {"display_name": "NeurIPS"}},
                    "referenced_works": ["https://openalex.org/W1000000001"],
                },
            )
        if "filter=openalex_id" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W1000000001",
                            "display_name": "Neural Machine Translation by Jointly Learning to Align and Translate",
                            "publication_year": 2015,
                            "cited_by_count": 45000,
                            "authorships": [{"author": {"display_name": "Dzmitry Bahdanau"}}],
                            "primary_location": {"source": {"display_name": "ICLR"}},
                        }
                    ]
                },
            )
        if "filter=cites" in url:
            # Empty forward citations -> frontier_reached must become True on seed!
            return httpx.Response(200, json={"results": []})
        return httpx.Response(404)

    settings = _make_settings(tmp_path)
    app = create_app(
        settings=settings,
        academic_client=AcademicClient(transport=httpx.MockTransport(handler)),
        now_provider=lambda: FIXED_NOW,
    )

    with TestClient(app) as client:
        topic_id = client.post("/api/topics", json={"name": "Seed Tree Init"}).json()["id"]
        seed_resp = client.post(
            f"/api/topics/{topic_id}/seed",
            json={"identifier": "1706.03762", "goal": "梳理自注意力脉络"},
        )
        assert seed_resp.status_code == 200
        seed_id = seed_resp.json()["seed_paper"]["id"]

        tree_resp = client.get(f"/api/topics/{topic_id}/tree")
        assert tree_resp.status_code == 200
        tree = tree_resp.json()
        assert tree["current_anchor_id"] == seed_id
        assert tree["hidden_count"] == 0

        nodes_by_id = {n["paper_id"]: n for n in tree["nodes"]}
        assert seed_id in nodes_by_id
        assert nodes_by_id[seed_id]["node_role"] == "current_anchor"
        assert nodes_by_id[seed_id]["expanded_backward"] is True
        assert nodes_by_id[seed_id]["expanded_forward"] is True
        assert nodes_by_id[seed_id]["root_reached"] is False
        assert nodes_by_id[seed_id]["frontier_reached"] is True

        # Backward candidate persisted with edge
        candidates = [n for n in tree["nodes"] if n["node_role"] == "candidate"]
        assert len(candidates) == 1
        assert candidates[0]["direction"] == "backward"
        assert candidates[0]["discovered_from_paper_id"] == seed_id
        assert candidates[0]["reason"]
        assert len(tree["edges"]) == 1
        assert tree["edges"][0]["source_paper_id"] == seed_id
        assert tree["edges"][0]["target_paper_id"] == candidates[0]["paper_id"]


def test_anchor_switch_preserves_history_branches_and_deduplicates_dag(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(
        settings=settings,
        academic_client=_offline_academic_client(),
        now_provider=lambda: FIXED_NOW,
    )

    with TestClient(app) as client:
        ids = _seed_dag_fixture(app, settings)
        topic_id = ids["topic_id"]
        seed_id = ids["seed_id"]
        second_anchor_id = ids["second_anchor_id"]

        # Initial lazy tree snapshot around pap_a
        initial_tree = client.get(f"/api/topics/{topic_id}/tree").json()
        initial_node_ids = {n["paper_id"] for n in initial_tree["nodes"]}
        initial_edges = {
            (e["source_paper_id"], e["target_paper_id"], e["relation_type"])
            for e in initial_tree["edges"]
        }
        assert seed_id in initial_node_ids
        assert second_anchor_id in initial_node_ids
        assert "pap_shared_root" in initial_node_ids
        assert "pap_a_fwd_2" in initial_node_ids

        # Switch anchor to pap_b via legacy /anchor endpoint
        switch_resp = client.post(
            f"/api/topics/{topic_id}/anchor",
            json={"paper_id": second_anchor_id, "fetch_citations": False},
        )
        assert switch_resp.status_code == 200

        after_tree = client.get(f"/api/topics/{topic_id}/tree").json()
        assert after_tree["current_anchor_id"] == second_anchor_id

        nodes_by_id = {n["paper_id"]: n for n in after_tree["nodes"]}
        # Old anchor demoted to history_anchor, new anchor is current_anchor
        assert nodes_by_id[seed_id]["node_role"] == "history_anchor"
        assert nodes_by_id[second_anchor_id]["node_role"] == "current_anchor"

        # ALL nodes and edges from the previous anchor branch are preserved!
        assert initial_node_ids.issubset(set(nodes_by_id.keys()))
        after_edges = {
            (e["source_paper_id"], e["target_paper_id"], e["relation_type"])
            for e in after_tree["edges"]
        }
        assert initial_edges.issubset(after_edges)

        # New branch nodes grown around pap_b
        assert "pap_b_prereq" in nodes_by_id
        assert "pap_b_fwd" in nodes_by_id
        assert "pap_b_frontier" in nodes_by_id

        # DAG deduplication: pap_shared_root appears ONLY ONCE in nodes,
        # while edges from BOTH pap_a and pap_b point to pap_shared_root
        shared_nodes = [n for n in after_tree["nodes"] if n["paper_id"] == "pap_shared_root"]
        assert len(shared_nodes) == 1
        shared_in_sources = {
            e["source_paper_id"]
            for e in after_tree["edges"]
            if e["target_paper_id"] == "pap_shared_root"
        }
        assert {seed_id, second_anchor_id}.issubset(shared_in_sources)
        assert after_tree["stats"]["history_anchor_count"] == 1


def test_expand_tree_node_and_boundary_flags(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(
        settings=settings,
        academic_client=_offline_academic_client(),
        now_provider=lambda: FIXED_NOW,
    )

    with TestClient(app) as client:
        ids = _seed_dag_fixture(app, settings)
        topic_id = ids["topic_id"]

        # Initialize tree around pap_a
        client.get(f"/api/topics/{topic_id}/tree")

        # Expand pap_b forward: should discover pap_b_fwd and pap_b_frontier
        exp1 = client.post(
            f"/api/topics/{topic_id}/tree/expand",
            json={"paper_id": "pap_b", "direction": "forward", "limit": 3},
        )
        assert exp1.status_code == 200
        d1 = exp1.json()
        assert set(d1["added_node_ids"]) == {"pap_b_fwd", "pap_b_frontier"}
        assert d1["frontier_reached"] is False

        # Expand pap_b forward AGAIN: no remaining fresh candidates -> frontier_reached = True
        exp2 = client.post(
            f"/api/topics/{topic_id}/tree/expand",
            json={"paper_id": "pap_b", "direction": "forward", "limit": 3},
        )
        assert exp2.status_code == 200
        d2 = exp2.json()
        assert d2["added_node_ids"] == []
        assert d2["frontier_reached"] is True

        # Expand pap_b_fwd backward where no earlier citations exist -> root_reached = True
        exp3 = client.post(
            f"/api/topics/{topic_id}/tree/expand",
            json={"paper_id": "pap_b_fwd", "direction": "backward", "limit": 3},
        )
        assert exp3.status_code == 200
        d3 = exp3.json()
        assert d3["added_node_ids"] == []
        assert d3["root_reached"] is True

        # Verify persisted flags in GET /tree
        tree = client.get(f"/api/topics/{topic_id}/tree").json()
        nodes = {n["paper_id"]: n for n in tree["nodes"]}
        assert nodes["pap_b"]["frontier_reached"] is True
        assert nodes["pap_b"]["expanded_forward"] is True
        assert nodes["pap_b_fwd"]["root_reached"] is True
        assert nodes["pap_b_fwd"]["expanded_backward"] is True


def test_tree_node_actions_hide_refill_restore_and_set_anchor(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(
        settings=settings,
        academic_client=_offline_academic_client(),
        now_provider=lambda: FIXED_NOW,
    )

    with TestClient(app) as client:
        ids = _seed_dag_fixture(app, settings)
        topic_id = ids["topic_id"]

        # Seeded tree around pap_a selects top 4 of 5 backward prereqs (leaving 1 for refill)
        tree0 = client.get(f"/api/topics/{topic_id}/tree").json()
        bwd_candidates = [
            n for n in tree0["nodes"]
            if n["node_role"] == "candidate" and n["direction"] == "backward"
        ]
        assert len(bwd_candidates) == 4
        target_hide_id = bwd_candidates[0]["paper_id"]

        # Hiding current anchor is rejected with 400
        bad_hide = client.post(
            f"/api/topics/{topic_id}/tree/node-action",
            json={"paper_id": "pap_a", "action": "hide"},
        )
        assert bad_hide.status_code == 400

        # Hide one backward candidate with refill=True -> automatically refills the 5th backward paper
        hide_resp = client.post(
            f"/api/topics/{topic_id}/tree/node-action",
            json={"paper_id": target_hide_id, "action": "hide", "refill": True},
        )
        assert hide_resp.status_code == 200
        hide_data = hide_resp.json()
        assert len(hide_data["refilled_paper_ids"]) == 1
        assert hide_data["refilled_paper_ids"][0] != target_hide_id
        assert hide_data["tree"]["hidden_count"] == 1
        active_ids_after_hide = {n["paper_id"] for n in hide_data["tree"]["nodes"]}
        assert target_hide_id not in active_ids_after_hide
        assert hide_data["refilled_paper_ids"][0] in active_ids_after_hide

        # Include hidden shows the hidden node
        with_hidden = client.get(f"/api/topics/{topic_id}/tree?include_hidden=true").json()
        hidden_nodes = [n for n in with_hidden["nodes"] if n["paper_id"] == target_hide_id]
        assert len(hidden_nodes) == 1
        assert hidden_nodes[0]["status"] == "hidden"

        # Restore brings it back to active
        restore_resp = client.post(
            f"/api/topics/{topic_id}/tree/node-action",
            json={"paper_id": target_hide_id, "action": "restore"},
        )
        assert restore_resp.status_code == 200
        restore_tree = restore_resp.json()["tree"]
        assert restore_tree["hidden_count"] == 0
        assert target_hide_id in {n["paper_id"] for n in restore_tree["nodes"]}

        # set_anchor via node-action switches anchor and preserves history_anchor
        anchor_resp = client.post(
            f"/api/topics/{topic_id}/tree/node-action",
            json={"paper_id": "pap_b", "action": "set_anchor"},
        )
        assert anchor_resp.status_code == 200
        anchor_tree = anchor_resp.json()["tree"]
        assert anchor_tree["current_anchor_id"] == "pap_b"
        roles = {n["paper_id"]: n["node_role"] for n in anchor_tree["nodes"]}
        assert roles["pap_a"] == "history_anchor"
        assert roles["pap_b"] == "current_anchor"


def test_question_branch_syncs_into_persistent_tree(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(
        settings=settings,
        academic_client=_offline_academic_client(),
        now_provider=lambda: FIXED_NOW,
    )

    with TestClient(app) as client:
        ids = _seed_dag_fixture(app, settings)
        topic_id = ids["topic_id"]

        client.get(f"/api/topics/{topic_id}/tree")
        q_resp = client.post(
            f"/api/topics/{topic_id}/questions",
            json={
                "text": "How does rotary position embedding work in transformers?",
                "direction": "forward",
                "limit": 3,
            },
        )
        assert q_resp.status_code == 201
        q_data = q_resp.json()
        q_id = q_data["question"]["id"]
        rec_ids = [item["paper"]["id"] for item in q_data["recommendations"]]
        assert "pap_rope" in rec_ids

        tree = client.get(f"/api/topics/{topic_id}/tree").json()
        nodes = {n["paper_id"]: n for n in tree["nodes"]}
        assert "pap_rope" in nodes
        assert nodes["pap_rope"]["node_role"] == "question_leaf"
        assert nodes["pap_rope"]["direction"] == "question"
        assert nodes["pap_rope"]["question_id"] == q_id

        q_edges = [
            e
            for e in tree["edges"]
            if e["relation_type"] == "question_branch" and e["target_paper_id"] == "pap_rope"
        ]
        assert len(q_edges) == 1
        assert q_edges[0]["question_id"] == q_id
        assert tree["stats"]["question_count"] == 1


def test_home_overview_aggregation_and_empty_state(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(
        settings=settings,
        academic_client=_offline_academic_client(),
        now_provider=lambda: FIXED_NOW,
    )

    with TestClient(app) as client:
        # Empty state before any topic/paper exists
        empty_resp = client.get("/api/home")
        assert empty_resp.status_code == 200
        empty = empty_resp.json()
        assert empty["continue_reading"] is None
        assert empty["recent_papers"] == []
        assert empty["next_suggestions"] == []
        assert empty["topics"] == []
        assert empty["library_counts"] == {"favorites": 0, "all": 0}

        # Populate graph, digest cache, reading states, favorite, and open question
        ids = _seed_dag_fixture(app, settings)
        topic_id = ids["topic_id"]

        # Write cached digest with one_liner for pap_a
        digest_file = digest_cache_path(settings.resolved_cache_dir, "pap_a")
        digest_file.write_text(
            json.dumps(
                {
                    "paper_id": "pap_a",
                    "source": "full_text",
                    "one_liner": "用纯多头自注意力替代循环结构，实现并行序列建模。",
                    "generated_at": utc_now_iso(),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # Favorite pap_b and mark pap_shared_root mastered, pap_b skimmed (so recent_papers gets entries)
        client.put("/api/papers/pap_b/favorite", json={"is_favorite": True})
        client.put(
            f"/api/topics/{topic_id}/papers/pap_shared_root/state",
            json={"status": "mastered", "last_page": 8},
        )
        client.put(
            f"/api/topics/{topic_id}/papers/pap_b/state",
            json={"status": "skimmed", "last_page": 3},
        )
        # Touch pap_a last so it's the most recently active reading paper
        client.put(
            f"/api/topics/{topic_id}/papers/pap_a/state",
            json={"status": "reading", "last_page": 5},
        )
        client.post(
            f"/api/topics/{topic_id}/questions",
            json={"text": "Why rotary position embedding?", "direction": "forward"},
        )

        home_resp = client.get("/api/home")
        assert home_resp.status_code == 200
        home = home_resp.json()

        # Continue reading hero card
        hero = home["continue_reading"]
        assert hero is not None
        assert hero["paper"]["id"] == "pap_a"
        assert hero["topic_id"] == topic_id
        assert hero["reading_status"] == "reading"
        assert hero["has_digest"] is True
        assert hero["one_liner"] == "用纯多头自注意力替代循环结构，实现并行序列建模。"

        # Recent papers (up to 2, excluding hero)
        assert 1 <= len(home["recent_papers"]) <= 2
        assert all(item["paper"]["id"] != "pap_a" for item in home["recent_papers"])

        # Next suggestions (up to 3, prioritizing unread candidates)
        assert 1 <= len(home["next_suggestions"]) <= 3
        for sug in home["next_suggestions"]:
            assert sug["topic_id"] == topic_id
            assert sug["reason"]
            assert sug["reading_status"] not in ("mastered", "skimmed", "deferred")

        # Topics list with tree statistics
        assert len(home["topics"]) == 1
        t_item = home["topics"][0]
        assert t_item["id"] == topic_id
        assert t_item["tree_node_count"] >= 5
        assert t_item["mastered_count"] == 1
        assert t_item["open_question_count"] == 1
        assert t_item["candidate_count"] >= 3

        # Library counts
        assert home["library_counts"]["favorites"] == 1
        assert home["library_counts"]["all"] >= 10


def test_passcode_guard_protects_home_and_tree_endpoints(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(
        settings=settings,
        academic_client=_offline_academic_client(),
        now_provider=lambda: FIXED_NOW,
    )

    with TestClient(app) as client:
        ids = _seed_dag_fixture(app, settings)
        topic_id = ids["topic_id"]

        # Setup passcode & logout
        setup_resp = client.post(
            "/api/auth/setup",
            json={"display_name": "研究者", "passcode": "secret1234"},
        )
        assert setup_resp.status_code == 200
        client.post("/api/auth/logout")

        # All 4 new endpoints must reject unauthenticated requests with 401
        assert client.get("/api/home").status_code == 401
        assert client.get(f"/api/topics/{topic_id}/tree").status_code == 401
        assert (
            client.post(
                f"/api/topics/{topic_id}/tree/expand",
                json={"paper_id": "pap_a", "direction": "both"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                f"/api/topics/{topic_id}/tree/node-action",
                json={"paper_id": "pap_b", "action": "hide"},
            ).status_code
            == 401
        )

        # Login restores full access
        login_resp = client.post("/api/auth/login", json={"passcode": "secret1234"})
        assert login_resp.status_code == 200
        assert client.get("/api/home").status_code == 200
        assert client.get(f"/api/topics/{topic_id}/tree").status_code == 200


def test_expand_tree_node_with_mocked_external_search(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.openalex.org/works/W9000000001" in url:
            return httpx.Response(
                200,
                json={
                    "id": "https://openalex.org/W9000000001",
                    "display_name": "RoBERTa: A Robustly Optimized BERT Pretraining Approach",
                    "publication_year": 2019,
                    "cited_by_count": 26000,
                    "referenced_works": ["https://openalex.org/W9000000002"],
                },
            )
        if "filter=openalex_id" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W9000000002",
                            "display_name": "XLNet: Generalized Autoregressive Pretraining",
                            "publication_year": 2019,
                            "cited_by_count": 11000,
                            "authorships": [{"author": {"display_name": "Zhilin Yang"}}],
                            "primary_location": {"source": {"display_name": "NeurIPS"}},
                        }
                    ]
                },
            )
        if "filter=cites" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W9000000003",
                            "display_name": "DeBERTa: Decoding-enhanced BERT with Disentangled Attention",
                            "publication_year": 2021,
                            "cited_by_count": 7200,
                            "authorships": [{"author": {"display_name": "Pengcheng He"}}],
                            "primary_location": {"source": {"display_name": "ICLR"}},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    settings = _make_settings(tmp_path)
    app = create_app(
        settings=settings,
        academic_client=AcademicClient(transport=httpx.MockTransport(handler)),
        now_provider=lambda: FIXED_NOW,
    )

    with TestClient(app) as client:
        ids = _seed_dag_fixture(app, settings)
        topic_id = ids["topic_id"]
        with app.state.db.connection() as conn:
            conn.execute(
                "UPDATE papers SET openalex_id = ? WHERE id = ?",
                ("W9000000001", "pap_b_fwd"),
            )

        client.get(f"/api/topics/{topic_id}/tree")
        exp = client.post(
            f"/api/topics/{topic_id}/tree/expand",
            json={"paper_id": "pap_b_fwd", "direction": "both", "limit": 2},
        )
        assert exp.status_code == 200
        payload = exp.json()
        assert len(payload["added_node_ids"]) == 2
        titles = {n["paper"]["title"] for n in payload["tree"]["nodes"]}
        assert "XLNet: Generalized Autoregressive Pretraining" in titles
        assert "DeBERTa: Decoding-enhanced BERT with Disentangled Attention" in titles


def test_tree_node_action_accepts_backfill_alias(tmp_path: Path) -> None:
    """node-action hide accepts both `refill` and `backfill` aliases."""
    settings = _make_settings(tmp_path)
    app = create_app(
        settings=settings,
        academic_client=_offline_academic_client(),
        now_provider=lambda: FIXED_NOW,
    )

    with TestClient(app) as client:
        ids = _seed_dag_fixture(app, settings)
        topic_id = ids["topic_id"]

        initial_tree = client.get(f"/api/topics/{topic_id}/tree").json()
        backward_cands = [
            n["paper_id"]
            for n in initial_tree["nodes"]
            if n["node_role"] == "candidate" and n["direction"] == "backward"
        ]
        assert len(backward_cands) >= 1
        target_hide_id = backward_cands[0]

        resp = client.post(
            f"/api/topics/{topic_id}/tree/node-action",
            json={"paper_id": target_hide_id, "action": "hide", "backfill": True},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["action"] == "hide"
        assert len(body["refilled_paper_ids"]) == 1
        assert body["refilled_paper_ids"][0] != target_hide_id
        assert body["tree"]["hidden_count"] == 1


def test_papers_title_zh_idempotent_migration(tmp_path: Path) -> None:
    """Legacy SQLite DBs without papers.title_zh migrate cleanly and idempotently."""
    db_path = tmp_path / "legacy_title_zh.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE papers (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            authors TEXT NOT NULL DEFAULT '[]',
            year INTEGER,
            venue TEXT,
            venue_tier REAL NOT NULL DEFAULT 0.0,
            abstract TEXT,
            arxiv_id TEXT,
            doi TEXT,
            openalex_id TEXT,
            pdf_path TEXT,
            citation_count INTEGER NOT NULL DEFAULT 0,
            role_tag TEXT,
            is_seed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        INSERT INTO papers (id, title, created_at)
        VALUES ('pap_old', 'Attention Is All You Need', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_path)
    db.init()
    db.init()  # Second init must stay idempotent

    with db.connection() as c:
        cols = {r["name"] for r in c.execute("PRAGMA table_info(papers)").fetchall()}
        assert "title_zh" in cols
        row = c.execute("SELECT title, title_zh FROM papers WHERE id = 'pap_old'").fetchone()
        assert row is not None
        assert row["title"] == "Attention Is All You Need"
        assert row["title_zh"] is None


def test_translate_tree_titles_graceful_without_api_key(tmp_path: Path) -> None:
    """POST /tree/translate-titles returns HTTP 200 gracefully when LLM API key is missing."""
    settings = _make_settings(tmp_path)
    llm_store = LLMSettingsStore(settings.resolved_llm_settings_path)
    app = create_app(
        settings=settings,
        academic_client=_offline_academic_client(),
        llm_settings_store=llm_store,
        llm_client=LLMClient(llm_store),
        now_provider=lambda: FIXED_NOW,
    )

    with TestClient(app) as client:
        ids = _seed_dag_fixture(app, settings)
        topic_id = ids["topic_id"]
        client.get(f"/api/topics/{topic_id}/tree")

        resp = client.post(f"/api/topics/{topic_id}/tree/translate-titles", json={})
        assert resp.status_code == 200
        data = resp.json()
        assert data["translated_count"] == 0
        assert data["translations"] == {}
        assert data["skipped_reason"] is not None


def test_translate_tree_titles_batch_cache_and_tree_exposure(tmp_path: Path) -> None:
    """Batch-translates missing English tree titles, caches into papers.title_zh (0 LLM on 2nd call),
    sanitizes bad surrogates/empty values, preserves authoritative English title, and exposes title_zh in GET /tree.
    """
    settings = _make_settings(tmp_path)
    llm_store = LLMSettingsStore(settings.resolved_llm_settings_path)
    llm_store.update(
        base_url="https://mock.llm.local/v1",
        model="mock-chat",
        api_key="sk-tree-title-test",
    )

    llm_calls: list[dict[str, Any]] = []
    target_second_id_box: list[str] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        llm_calls.append(payload)
        user_msg = payload["messages"][-1]["content"]
        requested_map: dict[str, str] = json.loads(user_msg)
        second_id = target_second_id_box[0] if target_second_id_box else ""
        translated: dict[str, str] = {}
        for pid, eng_title in requested_map.items():
            if pid == "pap_a":
                translated[pid] = "注意力机制即全部"
            elif pid == second_id:
                # Include a broken surrogate char to verify sanitize_utf8_text cleaning
                translated[pid] = "BERT\ud800：双向编码器预训练表征"
            else:
                translated[pid] = f"译文：{eng_title[:16]}"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": json.dumps(translated, ensure_ascii=True)},
                        "finish_reason": "stop",
                    }
                ]
            },
        )

    app = create_app(
        settings=settings,
        academic_client=_offline_academic_client(),
        llm_settings_store=llm_store,
        llm_client=LLMClient(llm_store, transport=httpx.MockTransport(llm_handler)),
        now_provider=lambda: FIXED_NOW,
    )

    with TestClient(app) as client:
        ids = _seed_dag_fixture(app, settings)
        topic_id = ids["topic_id"]
        tree_before = client.get(f"/api/topics/{topic_id}/tree").json()
        assert all(n["title_zh"] is None and n["paper"]["title_zh"] is None for n in tree_before["nodes"])
        second_en_id = next(n["paper_id"] for n in tree_before["nodes"] if n["paper_id"] != "pap_a")
        target_second_id_box.append(second_en_id)

        # Add one pure Chinese paper in the tree to verify it is NOT sent to LLM
        with app.state.db.connection() as conn:
            upsert_paper(
                conn,
                {
                    "id": "pap_zh_native",
                    "title": "社会模拟中的个体异质性研究综述",
                    "year": 2025,
                    "venue": "计算机学报",
                    "venue_tier": 0.65,
                },
            )
            now_iso = utc_now_iso()
            conn.execute(
                """
                INSERT INTO topic_tree_nodes (
                    topic_id, paper_id, node_role, status, direction, created_at, updated_at
                ) VALUES (?, 'pap_zh_native', 'candidate', 'active', 'forward', ?, ?)
                """,
                (topic_id, now_iso, now_iso),
            )

        # First call: translates requested English active nodes in a single batch
        r1 = client.post(
            f"/api/topics/{topic_id}/tree/translate-titles",
            json={"paper_ids": ["pap_a", second_en_id, "pap_zh_native"]},
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert len(llm_calls) == 1
        assert llm_calls[0].get("thinking") == {"type": "disabled"}
        sent_ids = set(json.loads(llm_calls[0]["messages"][-1]["content"]).keys())
        assert sent_ids == {"pap_a", second_en_id}
        assert "pap_zh_native" not in sent_ids
        assert d1["translated_count"] == 2
        assert d1["translations"]["pap_a"] == "注意力机制即全部"
        assert "\ud800" not in d1["translations"][second_en_id]
        assert "BERT" in d1["translations"][second_en_id]

        # Second call for same paper_ids: 100% cache hit -> 0 extra LLM calls
        r2 = client.post(
            f"/api/topics/{topic_id}/tree/translate-titles",
            json={"paper_ids": ["pap_a", second_en_id, "pap_zh_native"]},
        )
        assert r2.status_code == 200
        d2 = r2.json()
        assert len(llm_calls) == 1
        assert d2["translated_count"] == 0
        assert d2["translations"]["pap_a"] == "注意力机制即全部"

        # GET /api/topics/{id}/tree exposes persisted title_zh while keeping authoritative English title intact
        tree_after = client.get(f"/api/topics/{topic_id}/tree").json()
        by_id = {n["paper_id"]: n for n in tree_after["nodes"]}
        assert by_id["pap_a"]["title_zh"] == "注意力机制即全部"
        assert by_id["pap_a"]["paper"]["title_zh"] == "注意力机制即全部"
        assert by_id["pap_a"]["paper"]["title"] == "Attention Is All You Need"
        assert by_id[second_en_id]["title_zh"] == d1["translations"][second_en_id]



