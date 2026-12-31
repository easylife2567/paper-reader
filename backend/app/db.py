from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.identifiers import is_dedupable_title_key, normalize_title_key

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS papers (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    title_zh TEXT,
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
    is_seed INTEGER NOT NULL DEFAULT 0 CHECK (is_seed IN (0, 1)),
    is_favorite INTEGER NOT NULL DEFAULT 0 CHECK (is_favorite IN (0, 1)),
    favorited_at TEXT,
    created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_papers_arxiv_id
    ON papers(arxiv_id) WHERE arxiv_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_papers_doi
    ON papers(doi) WHERE doi IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_papers_openalex_id
    ON papers(openalex_id) WHERE openalex_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS topics (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    goal TEXT,
    intent_profile TEXT,
    anchor_paper_id TEXT REFERENCES papers(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS citation_edges (
    source_paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    target_paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL CHECK (
        relation_type IN (
            'backward_prereq',
            'forward_advance',
            'survey',
            'question_branch',
            'co_citation'
        )
    ),
    reason TEXT,
    PRIMARY KEY (source_paper_id, target_paper_id, relation_type),
    CHECK (source_paper_id != target_paper_id)
);

CREATE INDEX IF NOT EXISTS idx_citation_edges_source
    ON citation_edges(source_paper_id, relation_type);
CREATE INDEX IF NOT EXISTS idx_citation_edges_target
    ON citation_edges(target_paper_id, relation_type);

CREATE TABLE IF NOT EXISTS reading_states (
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'to_read' CHECK (
        status IN ('to_read', 'reading', 'skimmed', 'mastered', 'deferred')
    ),
    mastery REAL,
    useful INTEGER CHECK (useful IS NULL OR useful IN (0, 1)),
    last_page INTEGER NOT NULL DEFAULT 1 CHECK (last_page >= 1),
    notes TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (topic_id, paper_id)
);

CREATE TABLE IF NOT EXISTS research_questions (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    anchor_paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    quote_snippet TEXT,
    direction TEXT CHECK (direction IS NULL OR direction IN ('backward', 'forward', 'both')),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered', 'dismissed')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recommendation_logs (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    anchor_paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    question_id TEXT REFERENCES research_questions(id) ON DELETE SET NULL,
    candidate_paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    direction TEXT NOT NULL,
    score_breakdown TEXT NOT NULL DEFAULT '{}',
    reason TEXT,
    action TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reading_states_topic_status
    ON reading_states(topic_id, status);
CREATE INDEX IF NOT EXISTS idx_research_questions_topic_anchor
    ON research_questions(topic_id, anchor_paper_id, status);
CREATE INDEX IF NOT EXISTS idx_recommendation_logs_topic_anchor
    ON recommendation_logs(topic_id, anchor_paper_id, created_at);
CREATE INDEX IF NOT EXISTS idx_recommendation_logs_topic_candidate_action
    ON recommendation_logs(topic_id, candidate_paper_id, action);

CREATE TABLE IF NOT EXISTS topic_tree_nodes (
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    node_role TEXT NOT NULL DEFAULT 'candidate' CHECK (
        node_role IN ('current_anchor', 'history_anchor', 'candidate', 'question_leaf')
    ),
    status TEXT NOT NULL DEFAULT 'active' CHECK (
        status IN ('active', 'hidden')
    ),
    discovered_from_paper_id TEXT REFERENCES papers(id) ON DELETE SET NULL,
    direction TEXT CHECK (
        direction IS NULL OR direction IN ('seed', 'backward', 'forward', 'question')
    ),
    question_id TEXT REFERENCES research_questions(id) ON DELETE SET NULL,
    reason TEXT,
    recommendation_tier TEXT NOT NULL DEFAULT 'primary' CHECK (
        recommendation_tier IN ('primary', 'secondary')
    ),
    tier_reason TEXT,
    root_reached INTEGER NOT NULL DEFAULT 0 CHECK (root_reached IN (0, 1)),
    frontier_reached INTEGER NOT NULL DEFAULT 0 CHECK (frontier_reached IN (0, 1)),
    expanded_backward INTEGER NOT NULL DEFAULT 0 CHECK (expanded_backward IN (0, 1)),
    expanded_forward INTEGER NOT NULL DEFAULT 0 CHECK (expanded_forward IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (topic_id, paper_id)
);

CREATE INDEX IF NOT EXISTS idx_topic_tree_nodes_topic_status
    ON topic_tree_nodes(topic_id, status, node_role);

CREATE TABLE IF NOT EXISTS topic_tree_edges (
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    source_paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    target_paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL CHECK (
        relation_type IN (
            'backward_prereq',
            'forward_advance',
            'survey',
            'question_branch',
            'co_citation'
        )
    ),
    reason TEXT,
    question_id TEXT REFERENCES research_questions(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    UNIQUE (topic_id, source_paper_id, target_paper_id, relation_type),
    CHECK (source_paper_id != target_paper_id)
);

CREATE INDEX IF NOT EXISTS idx_topic_tree_edges_topic_source
    ON topic_tree_edges(topic_id, source_paper_id);
CREATE INDEX IF NOT EXISTS idx_topic_tree_edges_topic_target
    ON topic_tree_edges(topic_id, target_paper_id);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _ensure_papers_favorite_columns(conn: sqlite3.Connection) -> None:
    cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(papers)").fetchall()
    }
    if "title_zh" not in cols:
        conn.execute("ALTER TABLE papers ADD COLUMN title_zh TEXT")
    if "is_favorite" not in cols:
        conn.execute(
            "ALTER TABLE papers ADD COLUMN is_favorite INTEGER NOT NULL DEFAULT 0"
        )
    if "favorited_at" not in cols:
        conn.execute("ALTER TABLE papers ADD COLUMN favorited_at TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_papers_favorite ON papers(is_favorite, favorited_at)"
    )


def _ensure_topic_intent_and_tree_tier_columns(conn: sqlite3.Connection) -> None:
    topic_cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(topics)").fetchall()
    }
    if "intent_profile" not in topic_cols:
        conn.execute("ALTER TABLE topics ADD COLUMN intent_profile TEXT")

    node_cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(topic_tree_nodes)").fetchall()
    }
    if "recommendation_tier" not in node_cols:
        conn.execute(
            "ALTER TABLE topic_tree_nodes ADD COLUMN recommendation_tier TEXT NOT NULL DEFAULT 'primary'"
        )
    if "tier_reason" not in node_cols:
        conn.execute("ALTER TABLE topic_tree_nodes ADD COLUMN tier_reason TEXT")


def init_db(db_path: Path) -> Database:
    db = Database(db_path)
    db.init()
    return db


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.executescript(SCHEMA_SQL)
            _ensure_papers_favorite_columns(conn)
            _ensure_topic_intent_and_tree_tier_columns(conn)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def serialize_paper_row(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    raw_authors = data.get("authors")
    if isinstance(raw_authors, str):
        try:
            data["authors"] = json.loads(raw_authors)
        except json.JSONDecodeError:
            data["authors"] = []
    data["title_zh"] = data.get("title_zh")
    data["is_seed"] = bool(data.get("is_seed", 0))
    data["is_favorite"] = bool(data.get("is_favorite", 0))
    data["favorited_at"] = data.get("favorited_at")
    return data


def find_existing_paper(
    conn: sqlite3.Connection,
    *,
    openalex_id: str | None = None,
    doi: str | None = None,
    arxiv_id: str | None = None,
    title: str | None = None,
) -> sqlite3.Row | None:
    if openalex_id:
        row = conn.execute("SELECT * FROM papers WHERE openalex_id = ?", (openalex_id,)).fetchone()
        if row:
            return row
    if doi:
        row = conn.execute("SELECT * FROM papers WHERE lower(doi) = lower(?)", (doi,)).fetchone()
        if row:
            return row
    if arxiv_id:
        row = conn.execute("SELECT * FROM papers WHERE lower(arxiv_id) = lower(?)", (arxiv_id,)).fetchone()
        if row:
            return row
    title_key = normalize_title_key(title)
    if is_dedupable_title_key(title_key):
        rows = conn.execute(
            "SELECT * FROM papers ORDER BY (pdf_path IS NOT NULL) DESC, created_at ASC"
        ).fetchall()
        for row in rows:
            if normalize_title_key(row["title"]) == title_key:
                return row
    return None


def _safe_unique_field(
    conn: sqlite3.Connection,
    *,
    column: str,
    candidate: str | None,
    existing_value: str | None,
    existing_id: str,
) -> str | None:
    if not candidate:
        return existing_value
    if existing_value and existing_value.lower() == candidate.lower():
        return existing_value
    if column == "openalex_id":
        clash = conn.execute(
            "SELECT id FROM papers WHERE openalex_id = ? AND id != ?",
            (candidate, existing_id),
        ).fetchone()
    elif column == "doi":
        clash = conn.execute(
            "SELECT id FROM papers WHERE lower(doi) = lower(?) AND id != ?",
            (candidate, existing_id),
        ).fetchone()
    else:
        clash = conn.execute(
            "SELECT id FROM papers WHERE lower(arxiv_id) = lower(?) AND id != ?",
            (candidate, existing_id),
        ).fetchone()
    if clash is not None:
        return existing_value
    return candidate


def upsert_paper(conn: sqlite3.Connection, paper_data: dict[str, Any]) -> dict[str, Any]:
    existing = find_existing_paper(
        conn,
        openalex_id=paper_data.get("openalex_id"),
        doi=paper_data.get("doi"),
        arxiv_id=paper_data.get("arxiv_id"),
        title=paper_data.get("title"),
    )
    authors_json = json.dumps(paper_data.get("authors") or [], ensure_ascii=False)

    if existing:
        existing_dict = serialize_paper_row(existing)
        existing_id = existing_dict["id"]
        merged_authors = paper_data.get("authors") or existing_dict["authors"]
        is_seed = 1 if (existing_dict["is_seed"] or paper_data.get("is_seed")) else 0
        citation_count = max(
            int(existing_dict.get("citation_count") or 0),
            int(paper_data.get("citation_count") or 0),
        )
        new_tier = float(paper_data["venue_tier"]) if paper_data.get("venue_tier") is not None else 0.0
        old_tier = float(existing_dict.get("venue_tier") or 0.0)
        if paper_data.get("venue") and (not existing_dict.get("venue") or new_tier >= old_tier):
            merged_venue = paper_data["venue"]
            venue_tier = new_tier if new_tier > 0 else old_tier
        else:
            merged_venue = existing_dict.get("venue") or paper_data.get("venue")
            venue_tier = max(old_tier, new_tier)

        merged_arxiv = _safe_unique_field(
            conn,
            column="arxiv_id",
            candidate=paper_data.get("arxiv_id"),
            existing_value=existing_dict.get("arxiv_id"),
            existing_id=existing_id,
        )
        merged_doi = _safe_unique_field(
            conn,
            column="doi",
            candidate=paper_data.get("doi"),
            existing_value=existing_dict.get("doi"),
            existing_id=existing_id,
        )
        merged_openalex = _safe_unique_field(
            conn,
            column="openalex_id",
            candidate=paper_data.get("openalex_id"),
            existing_value=existing_dict.get("openalex_id"),
            existing_id=existing_id,
        )
        conn.execute(
            """
            UPDATE papers
            SET title = ?,
                authors = ?,
                year = ?,
                venue = ?,
                venue_tier = ?,
                abstract = ?,
                arxiv_id = ?,
                doi = ?,
                openalex_id = ?,
                pdf_path = ?,
                citation_count = ?,
                role_tag = ?,
                is_seed = ?
            WHERE id = ?
            """,
            (
                paper_data.get("title") or existing_dict["title"],
                json.dumps(merged_authors, ensure_ascii=False),
                paper_data.get("year") if paper_data.get("year") is not None else existing_dict["year"],
                merged_venue,
                venue_tier,
                paper_data.get("abstract") or existing_dict["abstract"],
                merged_arxiv,
                merged_doi,
                merged_openalex,
                paper_data.get("pdf_path") or existing_dict["pdf_path"],
                citation_count,
                paper_data.get("role_tag") or existing_dict["role_tag"],
                is_seed,
                existing_id,
            ),
        )
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (existing_id,)).fetchone()
        assert row is not None
        return serialize_paper_row(row)

    paper_id = paper_data.get("id") or new_id("pap")
    created_at = paper_data.get("created_at") or utc_now_iso()
    conn.execute(
        """
        INSERT INTO papers (
            id, title, authors, year, venue, venue_tier, abstract,
            arxiv_id, doi, openalex_id, pdf_path, citation_count,
            role_tag, is_seed, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            paper_id,
            paper_data["title"],
            authors_json,
            paper_data.get("year"),
            paper_data.get("venue"),
            float(paper_data.get("venue_tier") or 0.0),
            paper_data.get("abstract"),
            paper_data.get("arxiv_id"),
            paper_data.get("doi"),
            paper_data.get("openalex_id"),
            paper_data.get("pdf_path"),
            int(paper_data.get("citation_count") or 0),
            paper_data.get("role_tag"),
            1 if paper_data.get("is_seed") else 0,
            created_at,
        ),
    )
    row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    assert row is not None
    return serialize_paper_row(row)


def upsert_citation_edge(
    conn: sqlite3.Connection,
    *,
    source_paper_id: str,
    target_paper_id: str,
    relation_type: str,
    reason: str | None = None,
) -> None:
    if source_paper_id == target_paper_id:
        return
    conn.execute(
        """
        INSERT INTO citation_edges (source_paper_id, target_paper_id, relation_type, reason)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(source_paper_id, target_paper_id, relation_type)
        DO UPDATE SET reason = COALESCE(excluded.reason, citation_edges.reason)
        """,
        (source_paper_id, target_paper_id, relation_type, reason),
    )
