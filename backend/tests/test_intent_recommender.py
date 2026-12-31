from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi.testclient import TestClient

from app.clients.academic import AcademicClient
from app.config import BACKEND_DIR, Settings
from app.db import Database, upsert_citation_edge, upsert_paper, utc_now_iso
from app.llm import LLMClient, LLMSettingsStore
from app.main import create_app

FIXED_NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)


GASIM_SEED: dict[str, Any] = {
    "id": "pap_gasim",
    "title": "GASim: A Graph-Accelerated Hybrid Framework for Social Simulation",
    "year": 2026,
    "venue": "ACL",
    "venue_tier": 1.0,
    "openalex_id": "W7166864158",
    "arxiv_id": "2605.07692",
    "citation_count": 6,
    "abstract": (
        "Large-scale social simulators are essential for studying complex social patterns. "
        "We propose GASim, a graph-accelerated hybrid multi-agent framework for large-scale "
        "social simulations combining LLM-based agents with Graph-Optimized Memory (GOM), "
        "Graph Message Passing (GMP) via Graph Attention Network, and Entropy-Driven Grouping."
    ),
}


GASIM_REAL_REFS: list[dict[str, Any]] = [
    {
        "id": "pap_gen_agents",
        "title": "Generative Agents: Interactive Simulacra of Human Behavior",
        "year": 2023,
        "venue": "ACM Symposium on User Interface Software and Technology (UIST)",
        "venue_tier": 0.85,
        "citation_count": 10546,
        "abstract": "Believable proxies of human behavior in an interactive social simulation sandbox populated by LLM agents.",
    },
    {
        "id": "pap_gatv2",
        "title": "How Attentive are Graph Attention Networks?",
        "year": 2022,
        "venue": "ICLR",
        "venue_tier": 1.0,
        "citation_count": 3131,
        "abstract": "Graph Attention Networks (GATs) compute static attention over node neighborhoods; we propose GATv2 with dynamic graph attention.",
    },
    {
        "id": "pap_faiss",
        "title": "The Faiss Library",
        "year": 2025,
        "venue": "IEEE Transactions on Big Data",
        "venue_tier": 0.65,
        "citation_count": 2749,
        "abstract": "Faiss is an open-source vector similarity search and clustering library for dense embeddings on GPUs.",
    },
    {
        "id": "pap_amem",
        "title": "A-Mem: Agentic Memory for LLM Agents",
        "year": 2025,
        "venue": "NeurIPS",
        "venue_tier": 1.0,
        "citation_count": 2170,
        "abstract": "An agentic memory system for dynamically organizing and retrieving long-term memories in LLM agents.",
    },
    {
        "id": "pap_conv_mem",
        "title": "Evaluating Very Long-Term Conversational Memory of LLM Agents",
        "year": 2024,
        "venue": "ACL",
        "venue_tier": 1.0,
        "citation_count": 1817,
        "abstract": "Benchmarking very long-term conversational memory recall across multi-session dialogues.",
    },
    {
        "id": "pap_oasis",
        "title": "OASIS: Open Agent Social Interaction Simulations with One Million Agents",
        "year": 2024,
        "venue": "KAUST Repository",
        "venue_tier": 0.2,
        "citation_count": 324,
        "abstract": "Scalable social simulation platform supporting one million heterogeneous LLM agents on social networks studying opinion dynamics and collective behavior.",
    },
    {
        "id": "pap_opinion_dyn",
        "title": "Simulating Opinion Dynamics with Networks of LLM-based Agents",
        "year": 2024,
        "venue": "Findings of NAACL",
        "venue_tier": 0.65,
        "citation_count": 261,
        "abstract": "We study opinion dynamics and individual attitude shifts in social simulations of networks of LLM-based agents with heterogeneous personas.",
    },
    {
        "id": "pap_social_move",
        "title": "Unveiling the Truth and Facilitating Change: Towards Agent-based Large-scale Social Movement Simulation",
        "year": 2024,
        "venue": "Findings of ACL",
        "venue_tier": 0.65,
        "citation_count": 153,
        "abstract": "Large-scale agent-based social simulation modeling heterogeneous individual behaviors in online social movements.",
    },
    {
        "id": "pap_indiv_att",
        "title": "Individual attitude change and societal dynamics: Computational experiments with psychological theories",
        "year": 2021,
        "venue": "Psychological Review",
        "venue_tier": 1.0,
        "citation_count": 72,
        "abstract": "Computational agent-based social simulation investigating individual heterogeneity, attitude change, and emergent societal dynamics.",
    },
    {
        "id": "pap_gnn_opinion",
        "title": "Unveiling Agents' Confidence in Opinion Dynamics Models via Graph Neural Networks",
        "year": 2024,
        "venue": "IEEE Transactions on Computational Social Systems",
        "venue_tier": 0.85,
        "citation_count": 15,
        "abstract": "Analyzing heterogeneous individual confidence and opinion dynamics in social network simulations using graph neural networks.",
    },
    {
        "id": "pap_hoigen",
        "title": "HOIGen-1M: A Large-scale Dataset for Human-Object Interaction Video Generation",
        "year": 2025,
        "venue": "CVPR",
        "venue_tier": 1.0,
        "citation_count": 53,
        "abstract": "A large-scale multimodal video dataset for synthesizing human-object interaction clips.",
    },
]


def _offline_academic_handler(_request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("offline test environment")


def _make_llm_client(tmp_path: Path, handler=None, *, api_key: str = "") -> LLMClient:
    settings_path = tmp_path / "llm_settings.json"
    store = LLMSettingsStore(settings_path)
    if api_key:
        store.update(base_url="https://mock.llm.local/v1", model="mock-chat", api_key=api_key)
    transport = httpx.MockTransport(handler) if handler is not None else None
    return LLMClient(store, transport=transport)


def _make_app_client(
    tmp_path: Path,
    *,
    academic_handler=None,
    llm_handler=None,
    llm_api_key: str = "",
) -> tuple[TestClient, Database, list[str]]:
    seen_urls: list[str] = []
    eff_academic = academic_handler or _offline_academic_handler

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return eff_academic(request)

    settings = Settings(
        db_path=tmp_path / "paperreader.db",
        pdf_dir=tmp_path / "pdfs",
        venue_config_path=BACKEND_DIR / "config" / "venue_tiers.json",
        recommender_config_path=tmp_path / "recommender_config.json",
        llm_settings_path=tmp_path / "llm_settings.json",
        max_citations_per_side=25,
    )
    academic_client = AcademicClient(transport=httpx.MockTransport(wrapped))
    llm_client = _make_llm_client(tmp_path, llm_handler, api_key=llm_api_key)
    app = create_app(
        settings=settings,
        academic_client=academic_client,
        llm_client=llm_client,
        now_provider=lambda: FIXED_NOW,
    )
    return TestClient(app), app.state.db, seen_urls


def _seed_gasim_fixture(db: Database, *, goal: str) -> str:
    db.init()
    now_iso = utc_now_iso()
    topic_id = "top_gasim"
    with db.connection() as conn:
        upsert_paper(conn, {**GASIM_SEED, "is_seed": True})
        for p in GASIM_REAL_REFS:
            upsert_paper(conn, {**p, "role_tag": "prerequisite"})
            upsert_citation_edge(
                conn,
                source_paper_id=GASIM_SEED["id"],
                target_paper_id=p["id"],
                relation_type="backward_prereq",
                reason="种子论文参考文献",
            )
        conn.execute(
            "INSERT INTO topics (id, name, goal, anchor_paper_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (topic_id, "GASim 社会模拟研究", goal, GASIM_SEED["id"], now_iso),
        )
        conn.execute(
            "INSERT INTO reading_states (topic_id, paper_id, status, last_page, updated_at) VALUES (?, ?, 'reading', 1, ?)",
            (topic_id, GASIM_SEED["id"], now_iso),
        )
    return topic_id


def test_gasim_golden_case_with_llm_intent_caching_and_primary_secondary_tiers(tmp_path: Path) -> None:
    """Golden test: GASim + Chinese goal '关注社会模拟的个体异质性问题' with mocked LLM expansion."""
    llm_calls: list[dict[str, Any]] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        llm_calls.append(payload)
        content = json.dumps(
            {
                "queries": [
                    "social simulation individual heterogeneity LLM agents",
                    "agent-based social simulation opinion dynamics heterogeneous personas",
                ],
                "core_phrases": [
                    "social simulation",
                    "individual heterogeneity",
                    "opinion dynamics",
                    "agent-based social simulation",
                    "human behavior",
                    "attitude change",
                    "societal dynamics",
                    "social interaction",
                    "social movement",
                ],
                "core_tokens": [
                    "social",
                    "simulation",
                    "heterogeneity",
                    "heterogeneous",
                    "individual",
                    "opinion",
                    "dynamics",
                    "persona",
                    "attitude",
                    "behavior",
                    "societal",
                ],
                "exclude_components": [
                    "graph attention",
                    "graph attention networks",
                    "graph neural network",
                    "faiss",
                    "agentic memory",
                    "conversational memory",
                ],
            }
        )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]},
        )

    client, db, _ = _make_app_client(tmp_path, llm_handler=llm_handler, llm_api_key="sk-test-key")
    topic_id = _seed_gasim_fixture(db, goal="关注社会模拟的个体异质性问题")

    with client:
        r1 = client.get(f"/api/topics/{topic_id}/recommendations?limit=4&enrich_frontier=false")
        assert r1.status_code == 200
        bwd_top4 = r1.json()["backward"]
        assert len(bwd_top4) == 4

        # Primary Precision@4 == 100%, zero generic components in Top 4
        top4_ids = [item["paper"]["id"] for item in bwd_top4]
        assert all(item["recommendation_tier"] == "primary" for item in bwd_top4)
        for comp_id in ("pap_gatv2", "pap_faiss", "pap_amem", "pap_conv_mem", "pap_hoigen"):
            assert comp_id not in top4_ids

        # Verify transparent 5-dim linear formula still holds identically
        for item in bwd_top4:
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
            assert bd["intent_relevance"] >= 0.35
            assert bd["recommendation_tier"] == "primary"

        # Request full list (limit=10) -> LLM cache hit (still only 1 LLM call!),
        # domain paper using GNN is protected as primary, while GATv2/Faiss/A-Mem are demoted to secondary
        r2 = client.get(f"/api/topics/{topic_id}/recommendations?limit=10&enrich_frontier=false")
        assert r2.status_code == 200
        assert len(llm_calls) == 1
        assert llm_calls[0].get("thinking") == {"type": "disabled"}

        bwd_all = r2.json()["backward"]
        by_id = {it["paper"]["id"]: it for it in bwd_all}
        tiers_order = [it["recommendation_tier"] for it in bwd_all]
        # All primary items strictly precede all secondary items
        if "secondary" in tiers_order:
            first_sec = tiers_order.index("secondary")
            assert all(t == "primary" for t in tiers_order[:first_sec])
            assert all(t == "secondary" for t in tiers_order[first_sec:])

        # Domain paper applying GNN to opinion dynamics must NOT be misclassified as a generic component
        assert by_id["pap_gnn_opinion"]["recommendation_tier"] == "primary"

        # Pure generic components must be demoted to secondary with tier_reason='前置组件'
        # (and Faiss is pushed all the way out of Top 10 / to the very bottom)
        for comp_id in ("pap_gatv2", "pap_amem", "pap_conv_mem"):
            assert comp_id in by_id
            assert by_id[comp_id]["recommendation_tier"] == "secondary"
            assert by_id[comp_id]["tier_reason"] == "前置组件"
            assert by_id[comp_id]["score_breakdown"]["component_penalty"] > 0
        if "pap_faiss" in by_id:
            assert by_id["pap_faiss"]["recommendation_tier"] == "secondary"
            assert by_id["pap_faiss"]["tier_reason"] == "前置组件"


def test_gasim_zero_llm_fallback_still_ranks_social_simulation_above_gat(tmp_path: Path) -> None:
    """Without any LLM API key configured, built-in bilingual fallback still achieves 4/4 main-track precision."""
    client, db, _ = _make_app_client(tmp_path, llm_api_key="")
    topic_id = _seed_gasim_fixture(db, goal="关注社会模拟的个体异质性问题")

    with client:
        resp = client.get(f"/api/topics/{topic_id}/recommendations?limit=10&enrich_frontier=false")
        assert resp.status_code == 200
        bwd = resp.json()["backward"]

        top4 = bwd[:4]
        assert len(top4) == 4
        assert all(it["recommendation_tier"] == "primary" for it in top4)
        top4_ids = {it["paper"]["id"] for it in top4}
        assert "pap_gatv2" not in top4_ids
        assert "pap_faiss" not in top4_ids
        assert "pap_amem" not in top4_ids
        main_track_ids = {
            "pap_oasis",
            "pap_opinion_dyn",
            "pap_social_move",
            "pap_indiv_att",
            "pap_gen_agents",
            "pap_gnn_opinion",
        }
        assert len(top4_ids & main_track_ids) == 4

        by_id = {it["paper"]["id"]: it for it in bwd}
        assert by_id["pap_gatv2"]["recommendation_tier"] == "secondary"
        assert by_id["pap_gatv2"]["tier_reason"] == "前置组件"

        # Verify fallback profile persisted to topics.intent_profile
        with db.connection() as conn:
            row = conn.execute("SELECT intent_profile FROM topics WHERE id = ?", (topic_id,)).fetchone()
            assert row is not None and row["intent_profile"]
            prof = json.loads(row["intent_profile"])
            assert prof["source"] == "fallback"
            assert "social simulation" in prof["core_phrases"]


def test_cold_start_empty_references_recovers_via_intent_channel_and_filters_noise(tmp_path: Path) -> None:
    """Reproduces prod incident where newly published GASim has empty referenced_works:
    Channel B retrieves main-track social simulation papers, filters out Bilex Rx/table tennis/COVID,
    and avoids falsely marking root_reached=True.
    """
    def openalex_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "10.48550/arXiv.2605.07692" in url or "works/W7166864158" in url:
            return httpx.Response(
                200,
                json={
                    "id": "https://openalex.org/W7166864158",
                    "display_name": GASIM_SEED["title"],
                    "publication_year": 2026,
                    "cited_by_count": 6,
                    "referenced_works": [],  # Empty citation graph on newly published paper!
                    "primary_location": {"source": {"display_name": "ACL"}},
                    "ids": {"arxiv": "https://arxiv.org/abs/2605.07692"},
                },
            )
        if "filter=cites:W7166864158" in url:
            return httpx.Response(200, json={"results": []})
        if "api.openalex.org/works" in url and "search=" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W_OASIS",
                            "display_name": "OASIS: Open Agent Social Interaction Simulations with One Million Agents",
                            "publication_year": 2024,
                            "cited_by_count": 324,
                            "primary_location": {"source": {"display_name": "arXiv"}},
                        },
                        {
                            "id": "https://openalex.org/W_SOCIOVERSE",
                            "display_name": "SocioVerse: A World Model for Social Simulation Powered by LLM Agents",
                            "publication_year": 2025,
                            "cited_by_count": 126,
                            "primary_location": {"source": {"display_name": "arXiv"}},
                        },
                        {
                            "id": "https://openalex.org/W_OPINION",
                            "display_name": "Simulating Opinion Dynamics with Networks of LLM-based Agents",
                            "publication_year": 2024,
                            "cited_by_count": 261,
                            "primary_location": {"source": {"display_name": "Findings of NAACL"}},
                        },
                        {
                            # Prod noise #1: Machine Translation (0 intent relevance)
                            "id": "https://openalex.org/W_BILEX",
                            "display_name": "Bilex Rx: Lexical Data Augmentation for Massively Multilingual Machine Translation",
                            "publication_year": 2023,
                            "cited_by_count": 26,
                            "primary_location": {"source": {"display_name": "arXiv"}},
                        },
                        {
                            # Prod noise #2: Table tennis tracking
                            "id": "https://openalex.org/W_PINGPONG",
                            "display_name": "Fast moving table tennis ball tracking algorithm based on graph neural network",
                            "publication_year": 2024,
                            "cited_by_count": 16,
                            "primary_location": {"source": {"display_name": "Scientific Reports"}},
                        },
                        {
                            # Prod noise #3: SARS-CoV-2
                            "id": "https://openalex.org/W_COVID",
                            "display_name": "Comprehensive mapping of the signaling events evoked by SARS-CoV-2 variants delta and omicron in human astrocytes",
                            "publication_year": 2025,
                            "cited_by_count": 4,
                            "primary_location": {"source": {"display_name": "Scientific Reports"}},
                        },
                    ]
                },
            )
        return httpx.Response(404)

    client, db, _ = _make_app_client(tmp_path, academic_handler=openalex_handler)
    with client:
        topic_id = client.post(
            "/api/topics",
            json={"name": "GASim 冷启动", "goal": "社会模拟中的个体异质性与推理资源优化"},
        ).json()["id"]

        imp = client.post(
            f"/api/topics/{topic_id}/seed",
            json={"identifier": "2605.07692"},
        )
        assert imp.status_code == 200

        tree = client.get(f"/api/topics/{topic_id}/tree").json()
        node_titles = {n["paper"]["title"] for n in tree["nodes"]}
        anchor_node = next(n for n in tree["nodes"] if n["node_role"] == "current_anchor")

        # Main-track papers recovered via Channel B, root_reached is NOT falsely True
        assert anchor_node["root_reached"] is False
        bwd_nodes = [n for n in tree["nodes"] if n["direction"] == "backward"]
        assert len(bwd_nodes) >= 3
        assert all(n["recommendation_tier"] == "primary" for n in bwd_nodes)

        # Noise papers must NEVER enter citation_edges or topic_tree_nodes
        for bad_title in (
            "Bilex Rx: Lexical Data Augmentation for Massively Multilingual Machine Translation",
            "Fast moving table tennis ball tracking algorithm based on graph neural network",
            "Comprehensive mapping of the signaling events evoked by SARS-CoV-2 variants delta and omicron in human astrocytes",
        ):
            assert bad_title not in node_titles

        with db.connection() as conn:
            edge_titles = {
                r["title"]
                for r in conn.execute(
                    "SELECT p.title FROM citation_edges e JOIN papers p ON p.id = e.target_paper_id"
                ).fetchall()
            }
            assert "Bilex Rx: Lexical Data Augmentation for Massively Multilingual Machine Translation" not in edge_titles


def test_chinese_gat_question_produces_clean_query_and_blocks_unrelated_noise(tmp_path: Path) -> None:
    """Reproduces prod Chinese GAT question incident: query must not concatenate garbled 'gat gmp gasim',
    unrelated papers are hard-filtered, and valid GAT concept paper is labeled secondary '概念补课'.
    """
    captured_queries: list[str] = []

    def openalex_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.openalex.org/works" in url and "search=" in url:
            qs = parse_qs(urlparse(url).query)
            captured_queries.extend(qs.get("search", []))
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W_GAT_ORIG",
                            "display_name": "Graph Attention Networks",
                            "publication_year": 2018,
                            "cited_by_count": 38000,
                            "primary_location": {"source": {"display_name": "ICLR"}},
                        },
                        {
                            "id": "https://openalex.org/W_BILEX_NOISE",
                            "display_name": "Bilex Rx: Lexical Data Augmentation for Massively Multilingual Machine Translation",
                            "publication_year": 2023,
                            "cited_by_count": 26,
                            "primary_location": {"source": {"display_name": "arXiv"}},
                        },
                        {
                            "id": "https://openalex.org/W_COVID_NOISE",
                            "display_name": "Comprehensive mapping of the signaling events evoked by SARS-CoV-2 variants",
                            "publication_year": 2025,
                            "cited_by_count": 4,
                            "primary_location": {"source": {"display_name": "Scientific Reports"}},
                        },
                    ]
                },
            )
        return httpx.Response(404)

    client, db, _ = _make_app_client(tmp_path, academic_handler=openalex_handler)
    topic_id = _seed_gasim_fixture(db, goal="关注社会模拟的个体异质性问题")

    with client:
        resp = client.post(
            f"/api/topics/{topic_id}/questions",
            json={
                "text": "前置概念「图注意力网络（GAT）」：GMP 的核心更新模块，需要了解多头注意力与边权如何参与消息传递。",
                "quote_snippet": "图注意力网络（GAT）",
                "direction": "backward",
                "limit": 3,
            },
        )
        assert resp.status_code == 201
        assert captured_queries, "Expected OpenAlex search for Chinese question"
        q_sent = captured_queries[0].lower()
        assert "graph" in q_sent and "attention" in q_sent
        assert "gasim" not in q_sent and "gmp" not in q_sent

        recs = resp.json()["recommendations"]
        rec_titles = [it["paper"]["title"] for it in recs]
        assert "Graph Attention Networks" in rec_titles
        assert "Bilex Rx: Lexical Data Augmentation for Massively Multilingual Machine Translation" not in rec_titles
        assert "Comprehensive mapping of the signaling events evoked by SARS-CoV-2 variants" not in rec_titles

        gat_rec = next(it for it in recs if it["paper"]["title"] == "Graph Attention Networks")
        assert gat_rec["recommendation_tier"] == "secondary"
        assert gat_rec["tier_reason"] == "概念补课"


def test_home_next_suggestions_prioritizes_primary_over_high_citation_secondary(tmp_path: Path) -> None:
    """GET /api/home must place unread primary candidates ahead of high-citation S-tier secondary components."""
    client, db, _ = _make_app_client(tmp_path)
    topic_id = _seed_gasim_fixture(db, goal="关注社会模拟的个体异质性问题")
    now_iso = utc_now_iso()

    with db.connection() as conn:
        # Manually build a tree containing both high-citation S-tier secondary nodes and lower-citation primary nodes
        conn.execute(
            """
            INSERT INTO topic_tree_nodes (
                topic_id, paper_id, node_role, status, direction, reason,
                recommendation_tier, tier_reason, expanded_backward, expanded_forward,
                created_at, updated_at
            ) VALUES
                (?, 'pap_gasim', 'current_anchor', 'active', 'seed', '当前锚点', 'primary', NULL, 1, 1, ?, ?),
                (?, 'pap_gatv2', 'candidate', 'active', 'backward', '底层组件', 'secondary', '前置组件', 0, 0, ?, ?),
                (?, 'pap_amem', 'candidate', 'active', 'backward', '底层组件', 'secondary', '前置组件', 0, 0, ?, ?),
                (?, 'pap_oasis', 'candidate', 'active', 'backward', '社会模拟主线', 'primary', '主线相关', 0, 0, ?, ?),
                (?, 'pap_indiv_att', 'candidate', 'active', 'backward', '个体异质性主线', 'primary', '主线相关', 0, 0, ?, ?)
            """,
            (
                topic_id, now_iso, now_iso,
                topic_id, now_iso, now_iso,
                topic_id, now_iso, now_iso,
                topic_id, now_iso, now_iso,
                topic_id, now_iso, now_iso,
            ),
        )

    with client:
        home = client.get("/api/home").json()
        suggs = home["next_suggestions"]
        assert len(suggs) == 3
        # Top 2 must be the 2 primary nodes despite lower citation counts/venue tier than GATv2 & A-Mem
        assert suggs[0]["recommendation_tier"] == "primary"
        assert suggs[1]["recommendation_tier"] == "primary"
        assert {suggs[0]["paper"]["id"], suggs[1]["paper"]["id"]} == {"pap_oasis", "pap_indiv_att"}
        assert suggs[2]["recommendation_tier"] == "secondary"
        assert suggs[2]["tier_reason"] == "前置组件"


def test_legacy_db_idempotent_migration_preserves_rows_and_defaults_primary(tmp_path: Path) -> None:
    """Old SQLite databases without intent_profile/recommendation_tier/tier_reason migrate cleanly & idempotently."""
    db_path = tmp_path / "legacy.db"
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
        CREATE TABLE topics (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            goal TEXT,
            anchor_paper_id TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE topic_tree_nodes (
            topic_id TEXT NOT NULL,
            paper_id TEXT NOT NULL,
            node_role TEXT NOT NULL DEFAULT 'candidate',
            status TEXT NOT NULL DEFAULT 'active',
            discovered_from_paper_id TEXT,
            direction TEXT,
            question_id TEXT,
            reason TEXT,
            root_reached INTEGER NOT NULL DEFAULT 0,
            frontier_reached INTEGER NOT NULL DEFAULT 0,
            expanded_backward INTEGER NOT NULL DEFAULT 0,
            expanded_forward INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (topic_id, paper_id)
        );
        INSERT INTO papers (id, title, created_at) VALUES ('p1', 'Legacy Paper', '2026-01-01T00:00:00Z');
        INSERT INTO topics (id, name, goal, anchor_paper_id, created_at)
            VALUES ('t1', 'Legacy Topic', 'Old goal', 'p1', '2026-01-01T00:00:00Z');
        INSERT INTO topic_tree_nodes (topic_id, paper_id, node_role, status, created_at, updated_at)
            VALUES ('t1', 'p1', 'current_anchor', 'active', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_path)
    db.init()
    db.init()  # Second init must be 100% idempotent

    with db.connection() as c:
        topic_cols = {r["name"] for r in c.execute("PRAGMA table_info(topics)").fetchall()}
        node_cols = {r["name"] for r in c.execute("PRAGMA table_info(topic_tree_nodes)").fetchall()}
        assert "intent_profile" in topic_cols
        assert "recommendation_tier" in node_cols
        assert "tier_reason" in node_cols

        node_row = c.execute(
            "SELECT recommendation_tier, tier_reason FROM topic_tree_nodes WHERE topic_id = 't1' AND paper_id = 'p1'"
        ).fetchone()
        assert node_row is not None
        assert node_row["recommendation_tier"] == "primary"
        assert node_row["tier_reason"] is None


def test_explicit_gat_goal_keeps_gat_as_primary(tmp_path: Path) -> None:
    """Anti-false-positive guard: when user's goal explicitly studies GAT, GATv2 must remain primary."""
    client, db, _ = _make_app_client(tmp_path, llm_api_key="")
    topic_id = _seed_gasim_fixture(db, goal="深入理解图注意力网络 GAT 的多头注意力机制")

    with client:
        resp = client.get(f"/api/topics/{topic_id}/recommendations?limit=4&enrich_frontier=false")
        assert resp.status_code == 200
        bwd = resp.json()["backward"]
        by_id = {it["paper"]["id"]: it for it in bwd}
        assert "pap_gatv2" in by_id
        assert by_id["pap_gatv2"]["recommendation_tier"] == "primary"
