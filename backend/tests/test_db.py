from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import Database, utc_now_iso

EXPECTED_TABLES = {
    "topics",
    "papers",
    "citation_edges",
    "reading_states",
    "research_questions",
    "recommendation_logs",
    "topic_tree_nodes",
    "topic_tree_edges",
}


def test_init_creates_six_core_tables(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    db.init()

    with db.connection() as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        table_names = {row["name"] for row in rows}

    assert EXPECTED_TABLES.issubset(table_names)
    assert len(table_names) == len(EXPECTED_TABLES)


def test_foreign_keys_and_constraints(tmp_path: Path) -> None:
    db = Database(tmp_path / "constraints.db")
    db.init()
    now = utc_now_iso()

    with db.connection() as conn:
        conn.execute(
            "INSERT INTO papers (id, title, created_at) VALUES (?, ?, ?)",
            ("pap_1", "Paper One", now),
        )
        conn.execute(
            "INSERT INTO papers (id, title, created_at) VALUES (?, ?, ?)",
            ("pap_2", "Paper Two", now),
        )
        conn.execute(
            "INSERT INTO topics (id, name, anchor_paper_id, created_at) VALUES (?, ?, ?, ?)",
            ("top_1", "Test Topic", "pap_1", now),
        )

    # Reject self-loop citation edge
    with pytest.raises(sqlite3.IntegrityError):
        with db.connection() as conn:
            conn.execute(
                """
                INSERT INTO citation_edges (source_paper_id, target_paper_id, relation_type)
                VALUES ('pap_1', 'pap_1', 'backward_prereq')
                """
            )

    # Reject invalid relation_type
    with pytest.raises(sqlite3.IntegrityError):
        with db.connection() as conn:
            conn.execute(
                """
                INSERT INTO citation_edges (source_paper_id, target_paper_id, relation_type)
                VALUES ('pap_1', 'pap_2', 'invalid_rel')
                """
            )

    # Reject invalid reading status
    with pytest.raises(sqlite3.IntegrityError):
        with db.connection() as conn:
            conn.execute(
                """
                INSERT INTO reading_states (topic_id, paper_id, status, updated_at)
                VALUES ('top_1', 'pap_1', 'unknown_status', ?)
                """,
                (now,),
            )

    # Reject foreign key violation on reading_states
    with pytest.raises(sqlite3.IntegrityError):
        with db.connection() as conn:
            conn.execute(
                """
                INSERT INTO reading_states (topic_id, paper_id, status, updated_at)
                VALUES ('top_missing', 'pap_1', 'reading', ?)
                """,
                (now,),
            )

    # Cascade delete when topic is removed
    with db.connection() as conn:
        conn.execute(
            """
            INSERT INTO reading_states (topic_id, paper_id, status, updated_at)
            VALUES ('top_1', 'pap_1', 'reading', ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO research_questions (id, topic_id, anchor_paper_id, text, created_at)
            VALUES ('q_1', 'top_1', 'pap_1', 'Why attention?', ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO recommendation_logs (
                id, topic_id, anchor_paper_id, question_id, candidate_paper_id, direction, created_at
            ) VALUES ('log_1', 'top_1', 'pap_1', 'q_1', 'pap_2', 'backward', ?)
            """,
            (now,),
        )
        conn.execute("DELETE FROM topics WHERE id = 'top_1'")

        assert conn.execute("SELECT COUNT(*) FROM reading_states").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM research_questions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM recommendation_logs").fetchone()[0] == 0
