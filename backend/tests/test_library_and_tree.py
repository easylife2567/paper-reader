from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import BACKEND_DIR, Settings
from app.db import Database, upsert_citation_edge, upsert_paper, utc_now_iso
from app.main import create_app
from app.services.pdf_service import summary_cache_path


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


def _seed_sample_graph(app, settings: Settings) -> dict[str, str]:
    db: Database = app.state.db
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    settings.resolved_cache_dir.mkdir(parents=True, exist_ok=True)
    pdf_file = settings.pdf_dir / "pap_anchor.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%%EOF\n")

    with db.connection() as conn:
        anchor = upsert_paper(
            conn,
            {
                "id": "pap_anchor",
                "title": "Attention Is All You Need",
                "authors": ["Ashish Vaswani", "Noam Shazeer"],
                "year": 2017,
                "venue": "NeurIPS",
                "venue_tier": 1.0,
                "citation_count": 120000,
                "pdf_path": str(pdf_file),
                "is_seed": True,
                "created_at": "2025-01-01T00:00:00+00:00",
            },
        )
        prereq = upsert_paper(
            conn,
            {
                "id": "pap_prereq",
                "title": "Neural Machine Translation by Jointly Learning to Align and Translate",
                "authors": ["Dzmitry Bahdanau", "Yoshua Bengio"],
                "year": 2015,
                "venue": "ICLR",
                "venue_tier": 1.0,
                "citation_count": 35000,
                "created_at": "2025-01-02T00:00:00+00:00",
            },
        )
        survey = upsert_paper(
            conn,
            {
                "id": "pap_survey",
                "title": "A Survey of Transformers",
                "authors": ["Tianyang Lin"],
                "year": 2022,
                "venue": "AI Open",
                "venue_tier": 0.6,
                "citation_count": 2100,
                "created_at": "2025-01-03T00:00:00+00:00",
            },
        )
        followup = upsert_paper(
            conn,
            {
                "id": "pap_followup",
                "title": "BERT: Pre-training of Deep Bidirectional Transformers",
                "authors": ["Jacob Devlin", "Ming-Wei Chang"],
                "year": 2019,
                "venue": "NAACL",
                "venue_tier": 0.9,
                "citation_count": 90000,
                "created_at": "2025-01-04T00:00:00+00:00",
            },
        )
        other = upsert_paper(
            conn,
            {
                "id": "pap_other",
                "title": "Denoising Diffusion Probabilistic Models",
                "authors": ["Jonathan Ho"],
                "year": 2020,
                "venue": "NeurIPS",
                "venue_tier": 1.0,
                "citation_count": 18000,
                "created_at": "2025-01-05T00:00:00+00:00",
            },
        )

        conn.execute(
            "INSERT INTO topics (id, name, goal, anchor_paper_id, created_at) VALUES (?, ?, ?, ?, ?)",
            ("top_nlp", "Transformer 架构", "梳理注意力机制脉络", anchor["id"], utc_now_iso()),
        )
        conn.execute(
            "INSERT INTO topics (id, name, goal, anchor_paper_id, created_at) VALUES (?, ?, ?, ?, ?)",
            ("top_diff", "扩散模型", "理解生成式模型", other["id"], utc_now_iso()),
        )

        upsert_citation_edge(
            conn,
            source_paper_id=anchor["id"],
            target_paper_id=prereq["id"],
            relation_type="backward_prereq",
            reason="引入加性注意力机制的关键前置工作",
        )
        upsert_citation_edge(
            conn,
            source_paper_id=anchor["id"],
            target_paper_id=survey["id"],
            relation_type="survey",
            reason="English raw reason should fallback to Chinese",
        )
        upsert_citation_edge(
            conn,
            source_paper_id=anchor["id"],
            target_paper_id=followup["id"],
            relation_type="forward_advance",
            reason="基于编码器结构的双向预训练代表工作",
        )

        conn.execute(
            """
            INSERT INTO reading_states (topic_id, paper_id, status, last_page, updated_at)
            VALUES
                ('top_nlp', 'pap_anchor', 'reading', 3, '2025-02-01T10:00:00+00:00'),
                ('top_nlp', 'pap_prereq', 'mastered', 10, '2025-02-02T10:00:00+00:00'),
                ('top_nlp', 'pap_survey', 'skimmed', 4, '2025-02-03T10:00:00+00:00'),
                ('top_nlp', 'pap_followup', 'to_read', 1, '2025-02-04T10:00:00+00:00'),
                ('top_diff', 'pap_other', 'deferred', 2, '2025-02-05T10:00:00+00:00')
            """
        )

    # Write a cached summary for pap_anchor to test has_summary flag
    summary_file = summary_cache_path(settings.resolved_cache_dir, "pap_anchor")
    summary_file.write_text(
        json.dumps({"paper_id": "pap_anchor", "problem": "p", "method": "m"}),
        encoding="utf-8",
    )

    return {
        "anchor": anchor["id"],
        "prereq": prereq["id"],
        "survey": survey["id"],
        "followup": followup["id"],
        "other": other["id"],
    }


def test_idempotent_favorite_column_migration_on_legacy_db(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    # Simulate an existing M1-P1-1 database lacking is_favorite and favorited_at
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
        INSERT INTO papers (id, title, authors, year, venue, created_at)
        VALUES ('pap_legacy', 'Legacy Paper', '["Alice"]', 2021, 'ICML', '2025-01-01T00:00:00+00:00');
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_path)
    db.init()
    # Second init must be completely idempotent
    db.init()

    with db.connection() as check_conn:
        cols = {
            row["name"]
            for row in check_conn.execute("PRAGMA table_info(papers)").fetchall()
        }
        assert "is_favorite" in cols
        assert "favorited_at" in cols

        tables = {
            row["name"]
            for row in check_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert {
            "topics",
            "papers",
            "citation_edges",
            "reading_states",
            "research_questions",
            "recommendation_logs",
            "topic_tree_nodes",
            "topic_tree_edges",
        } == tables

        row = check_conn.execute(
            "SELECT id, title, is_favorite, favorited_at FROM papers WHERE id = 'pap_legacy'"
        ).fetchone()
        assert row is not None
        assert row["title"] == "Legacy Paper"
        assert row["is_favorite"] == 0
        assert row["favorited_at"] is None


def test_favorite_endpoint_and_propagation_across_existing_apis(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        ids = _seed_sample_graph(app, settings)

        # Default is_favorite is False
        paper_resp = client.get(f"/api/papers/{ids['prereq']}")
        assert paper_resp.status_code == 200
        assert paper_resp.json()["is_favorite"] is False
        assert paper_resp.json()["favorited_at"] is None

        # Favorite the paper
        fav_resp = client.put(
            f"/api/papers/{ids['prereq']}/favorite",
            json={"is_favorite": True},
        )
        assert fav_resp.status_code == 200
        fav_data = fav_resp.json()
        assert fav_data["is_favorite"] is True
        assert fav_data["favorited_at"] is not None
        first_fav_ts = fav_data["favorited_at"]

        # Repeated favorite=true preserves timestamp idempotently
        fav_again = client.put(
            f"/api/papers/{ids['prereq']}/favorite",
            json={"is_favorite": True},
        )
        assert fav_again.status_code == 200
        assert fav_again.json()["favorited_at"] == first_fav_ts

        # Also favorite followup (to_read -> appears in recommendations.forward)
        fav_followup = client.put(
            f"/api/papers/{ids['followup']}/favorite",
            json={"is_favorite": True},
        )
        assert fav_followup.status_code == 200
        assert fav_followup.json()["is_favorite"] is True

        # Propagated to recommendations, timeline, and topic detail
        rec_resp = client.get("/api/topics/top_nlp/recommendations?enrich_frontier=false")
        assert rec_resp.status_code == 200
        rec_forward = rec_resp.json()["forward"]
        followup_rec = next(it for it in rec_forward if it["paper"]["id"] == ids["followup"])
        assert followup_rec["paper"]["is_favorite"] is True

        tl_resp = client.get("/api/topics/top_nlp/timeline")
        assert tl_resp.status_code == 200
        tl_data = tl_resp.json()
        assert tl_data["anchor"]["paper"]["is_favorite"] is False
        followup_tl = next(it for it in tl_data["forward"] if it["paper"]["id"] == ids["followup"])
        assert followup_tl["paper"]["is_favorite"] is True

        detail_resp = client.get("/api/topics/top_nlp")
        assert detail_resp.status_code == 200
        prereq_detail = next(
            it for it in detail_resp.json()["papers"] if it["id"] == ids["prereq"]
        )
        assert prereq_detail["is_favorite"] is True

        # Unfavorite clears flag and timestamp
        unfav_resp = client.put(
            f"/api/papers/{ids['prereq']}/favorite",
            json={"is_favorite": False},
        )
        assert unfav_resp.status_code == 200
        assert unfav_resp.json()["is_favorite"] is False
        assert unfav_resp.json()["favorited_at"] is None

        # Non-existent paper returns 404
        assert (
            client.put("/api/papers/pap_missing/favorite", json={"is_favorite": True}).status_code
            == 404
        )


def test_library_filters_search_topic_counts_and_ordering(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        ids = _seed_sample_graph(app, settings)

        # Favorite two papers with controlled timestamps for deterministic ordering
        with app.state.db.connection() as conn:
            conn.execute(
                "UPDATE papers SET is_favorite = 1, favorited_at = ? WHERE id = ?",
                ("2025-03-01T08:00:00+00:00", ids["anchor"]),
            )
            conn.execute(
                "UPDATE papers SET is_favorite = 1, favorited_at = ? WHERE id = ?",
                ("2025-03-05T08:00:00+00:00", ids["followup"]),
            )

        # Default filter=favorites
        fav_lib = client.get("/api/library")
        assert fav_lib.status_code == 200
        data = fav_lib.json()
        assert data["filter"] == "favorites"
        assert [it["id"] for it in data["items"]] == [ids["followup"], ids["anchor"]]
        assert data["counts"] == {
            "favorites": 2,
            "all": 5,
            "reading": 1,
            "to_read": 1,
            "mastered": 1,
            "skimmed": 1,
            "deferred": 1,
        }

        anchor_item = next(it for it in data["items"] if it["id"] == ids["anchor"])
        assert anchor_item["has_pdf"] is True
        assert anchor_item["has_summary"] is True
        assert anchor_item["reading_state"]["status"] == "reading"
        assert "top_nlp" in anchor_item["topic_ids"]

        # Status filters
        for status_filter, expected_id in [
            ("reading", ids["anchor"]),
            ("mastered", ids["prereq"]),
            ("skimmed", ids["survey"]),
            ("to_read", ids["followup"]),
            ("deferred", ids["other"]),
        ]:
            resp = client.get(f"/api/library?filter={status_filter}")
            assert resp.status_code == 200
            assert [it["id"] for it in resp.json()["items"]] == [expected_id]

        # Search by title / author / year / venue (case-insensitive)
        assert [it["id"] for it in client.get("/api/library?filter=all&q=bert").json()["items"]] == [
            ids["followup"]
        ]
        assert [it["id"] for it in client.get("/api/library?filter=all&q=bengio").json()["items"]] == [
            ids["prereq"]
        ]
        assert [it["id"] for it in client.get("/api/library?filter=all&q=2020").json()["items"]] == [
            ids["other"]
        ]
        neurips_ids = {
            it["id"] for it in client.get("/api/library?filter=all&q=neurips").json()["items"]
        }
        assert neurips_ids == {ids["anchor"], ids["other"]}

        # Topic scope filter updates counts and items
        topic_lib = client.get("/api/library?filter=all&topic_id=top_nlp")
        assert topic_lib.status_code == 200
        topic_data = topic_lib.json()
        assert topic_data["counts"]["all"] == 4
        assert topic_data["counts"]["deferred"] == 0
        assert ids["other"] not in {it["id"] for it in topic_data["items"]}

        # Unknown topic returns 404
        assert client.get("/api/library?topic_id=top_missing").status_code == 404


def test_neighbors_endpoint_chinese_reasons_limits_and_reverse_edges(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        ids = _seed_sample_graph(app, settings)

        # Favorite prereq and add extra backward/forward edges to test limit
        client.put(f"/api/papers/{ids['prereq']}/favorite", json={"is_favorite": True})

        with app.state.db.connection() as conn:
            for idx in range(5):
                extra = upsert_paper(
                    conn,
                    {
                        "id": f"pap_extra_b_{idx}",
                        "title": f"Extra Prerequisite {idx}",
                        "authors": ["Author A"],
                        "year": 2010 + idx,
                        "venue": "ICML",
                        "venue_tier": 0.9,
                        "citation_count": 1000 + idx * 100,
                    },
                )
                upsert_citation_edge(
                    conn,
                    source_paper_id=ids["anchor"],
                    target_paper_id=extra["id"],
                    relation_type="backward_prereq",
                    reason=None,
                )

        # Default limit=4 caps backward at 4 while reporting total_backward=7
        resp = client.get(f"/api/papers/{ids['anchor']}/neighbors?topic_id=top_nlp")
        assert resp.status_code == 200
        data = resp.json()
        assert data["paper_id"] == ids["anchor"]
        assert len(data["backward"]) == 4
        assert data["total_backward"] == 7
        assert len(data["forward"]) == 1
        assert data["total_forward"] == 1

        prereq_node = next(n for n in data["backward"] if n["paper"]["id"] == ids["prereq"])
        assert prereq_node["is_favorite"] is True
        assert prereq_node["reading_status"] == "mastered"
        assert prereq_node["relation_label"] == "前置基础"
        assert prereq_node["reason"] == "引入加性注意力机制的关键前置工作"

        # Test larger limit to inspect survey fallback Chinese reason
        resp_all = client.get(f"/api/papers/{ids['anchor']}/neighbors?limit=10&topic_id=top_nlp")
        assert resp_all.status_code == 200
        survey_node = next(
            n for n in resp_all.json()["backward"] if n["paper"]["id"] == ids["survey"]
        )
        assert survey_node["relation_label"] == "领域综述"
        assert "综述" in survey_node["reason"]
        assert "English raw reason" not in survey_node["reason"]

        # Reverse traversal: expanding prereq shows anchor in its forward neighbors
        rev_resp = client.get(f"/api/papers/{ids['prereq']}/neighbors?topic_id=top_nlp")
        assert rev_resp.status_code == 200
        rev_data = rev_resp.json()
        assert [n["paper"]["id"] for n in rev_data["forward"]] == [ids["anchor"]]
        assert rev_data["forward"][0]["relation_label"] == "后续演进"
        assert rev_data["forward"][0]["reading_status"] == "reading"

        # Non-existent paper returns 404
        assert client.get("/api/papers/pap_missing/neighbors").status_code == 404


def test_passcode_guard_protects_new_library_and_tree_endpoints(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        ids = _seed_sample_graph(app, settings)

        # Enable passcode and logout
        setup = client.post(
            "/api/auth/setup",
            json={"display_name": "研究员", "passcode": "secret123"},
        )
        assert setup.status_code == 200
        assert client.post("/api/auth/logout").status_code == 200

        # All new endpoints must return 401 when unauthenticated
        assert client.get("/api/library").status_code == 401
        assert (
            client.put(f"/api/papers/{ids['anchor']}/favorite", json={"is_favorite": True}).status_code
            == 401
        )
        assert client.get(f"/api/papers/{ids['anchor']}/neighbors").status_code == 401

        # Re-login restores 200 access
        login = client.post("/api/auth/login", json={"passcode": "secret123"})
        assert login.status_code == 200
        assert client.get("/api/library").status_code == 200
        assert (
            client.put(f"/api/papers/{ids['anchor']}/favorite", json={"is_favorite": True}).status_code
            == 200
        )
        assert client.get(f"/api/papers/{ids['anchor']}/neighbors").status_code == 200
