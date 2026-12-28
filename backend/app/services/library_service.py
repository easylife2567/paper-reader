from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db import Database, serialize_paper_row, utc_now_iso
from app.services.pdf_service import summary_cache_path

VALID_LIBRARY_FILTERS = frozenset(
    {"favorites", "all", "reading", "to_read", "mastered", "skimmed", "deferred"}
)

_ZH_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")

_RELATION_LABEL_MAP: dict[str, str] = {
    "backward_prereq": "前置基础",
    "survey": "领域综述",
    "co_citation": "共同引用",
    "forward_advance": "后续演进",
    "question_branch": "疑问拓展",
}

_DEFAULT_RELATION_REASON_MAP: dict[str, str] = {
    "backward_prereq": "该节点直接引用的前置基础工作，适合回溯核心概念。",
    "survey": "与该节点相关的领域综述，适合系统梳理脉络。",
    "co_citation": "与该节点常被共同引用的关联文献。",
    "forward_advance": "引用并延伸该节点思路的后续演进工作。",
    "question_branch": "围绕研究疑问延伸出的关联文献。",
}


def _format_paper_out(paper: dict[str, Any]) -> dict[str, Any]:
    pdf_path = paper.get("pdf_path")
    return {
        **paper,
        "has_pdf": bool(pdf_path and Path(pdf_path).exists()),
        "is_favorite": bool(paper.get("is_favorite", False)),
        "favorited_at": paper.get("favorited_at"),
    }


def _serialize_reading_state(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    if data.get("useful") is not None:
        data["useful"] = bool(data["useful"])
    return data


def _resolve_chinese_reason(relation_type: str, raw_reason: str | None) -> str:
    cleaned = (raw_reason or "").strip()
    if cleaned and _ZH_CHAR_RE.search(cleaned):
        return cleaned
    return _DEFAULT_RELATION_REASON_MAP.get(relation_type, "与该节点直接关联的引文文献。")


def set_paper_favorite(
    *,
    db: Database,
    paper_id: str,
    is_favorite: bool,
) -> dict[str, Any]:
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if row is None:
            raise LookupError("Paper not found")

        existing = serialize_paper_row(row)
        if is_favorite:
            favorited_at = existing.get("favorited_at") or utc_now_iso()
            conn.execute(
                "UPDATE papers SET is_favorite = 1, favorited_at = ? WHERE id = ?",
                (favorited_at, paper_id),
            )
        else:
            conn.execute(
                "UPDATE papers SET is_favorite = 0, favorited_at = NULL WHERE id = ?",
                (paper_id,),
            )

        updated = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()

    assert updated is not None
    return _format_paper_out(serialize_paper_row(updated))


def _collect_paper_topic_ids(conn: sqlite3.Connection) -> dict[str, set[str]]:
    topic_map: dict[str, set[str]] = {}

    def _link(pid: str | None, tid: str | None) -> None:
        if pid and tid:
            topic_map.setdefault(pid, set()).add(tid)

    # 1. Topic anchors + their direct citation edges
    topic_rows = conn.execute(
        "SELECT id, anchor_paper_id FROM topics WHERE anchor_paper_id IS NOT NULL"
    ).fetchall()
    anchor_to_topics: dict[str, set[str]] = {}
    for row in topic_rows:
        tid = row["id"]
        aid = row["anchor_paper_id"]
        _link(aid, tid)
        anchor_to_topics.setdefault(aid, set()).add(tid)

    if anchor_to_topics:
        edge_rows = conn.execute(
            "SELECT source_paper_id, target_paper_id FROM citation_edges"
        ).fetchall()
        for row in edge_rows:
            src = row["source_paper_id"]
            tgt = row["target_paper_id"]
            if src in anchor_to_topics:
                for tid in anchor_to_topics[src]:
                    _link(tgt, tid)
            if tgt in anchor_to_topics:
                for tid in anchor_to_topics[tgt]:
                    _link(src, tid)

    # 2. Reading states
    for row in conn.execute("SELECT topic_id, paper_id FROM reading_states").fetchall():
        _link(row["paper_id"], row["topic_id"])

    # 3. Recommendation logs
    for row in conn.execute(
        "SELECT DISTINCT topic_id, anchor_paper_id, candidate_paper_id FROM recommendation_logs"
    ).fetchall():
        _link(row["anchor_paper_id"], row["topic_id"])
        _link(row["candidate_paper_id"], row["topic_id"])

    # 4. Persistent growing tree nodes
    for row in conn.execute(
        "SELECT topic_id, paper_id FROM topic_tree_nodes WHERE status = 'active'"
    ).fetchall():
        _link(row["paper_id"], row["topic_id"])

    return topic_map


def _load_latest_reading_states(
    conn: sqlite3.Connection,
    *,
    topic_id: str | None = None,
) -> dict[str, dict[str, Any]]:
    if topic_id:
        rows = conn.execute(
            "SELECT * FROM reading_states WHERE topic_id = ? ORDER BY updated_at DESC",
            (topic_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM reading_states ORDER BY updated_at DESC"
        ).fetchall()

    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        pid = row["paper_id"]
        if pid not in latest:
            latest[pid] = _serialize_reading_state(row)
    return latest


def _matches_query(paper: dict[str, Any], needle: str) -> bool:
    if not needle:
        return True
    if needle in (paper.get("title") or "").lower():
        return True
    if needle in (paper.get("venue") or "").lower():
        return True
    year = paper.get("year")
    if year is not None and needle in str(year):
        return True
    for author in paper.get("authors") or []:
        if needle in str(author).lower():
            return True
    if needle in (paper.get("arxiv_id") or "").lower():
        return True
    if needle in (paper.get("doi") or "").lower():
        return True
    return False


def get_library(
    *,
    db: Database,
    settings: Settings,
    filter_key: str = "favorites",
    topic_id: str | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    if filter_key not in VALID_LIBRARY_FILTERS:
        raise ValueError(f"Unsupported library filter: {filter_key}")

    cleaned_topic_id = topic_id.strip() if topic_id and topic_id.strip() else None
    cleaned_q = q.strip() if q and q.strip() else None
    needle = cleaned_q.lower() if cleaned_q else ""

    with db.connection() as conn:
        if cleaned_topic_id is not None:
            topic_row = conn.execute(
                "SELECT id FROM topics WHERE id = ?",
                (cleaned_topic_id,),
            ).fetchone()
            if topic_row is None:
                raise LookupError("Topic not found")

        paper_rows = conn.execute("SELECT * FROM papers").fetchall()
        paper_topics = _collect_paper_topic_ids(conn)
        reading_map = _load_latest_reading_states(conn, topic_id=cleaned_topic_id)

    cache_dir = settings.resolved_cache_dir
    counts = {
        "favorites": 0,
        "all": 0,
        "reading": 0,
        "to_read": 0,
        "mastered": 0,
        "skimmed": 0,
        "deferred": 0,
    }

    scoped_items: list[dict[str, Any]] = []
    for row in paper_rows:
        paper = _format_paper_out(serialize_paper_row(row))
        pid = paper["id"]
        linked_topics = sorted(paper_topics.get(pid, set()))

        if cleaned_topic_id is not None and cleaned_topic_id not in linked_topics:
            continue

        reading_state = reading_map.get(pid)
        counts["all"] += 1
        if paper["is_favorite"]:
            counts["favorites"] += 1
        if reading_state:
            st = reading_state.get("status")
            if st in counts:
                counts[st] += 1

        scoped_items.append(
            {
                **paper,
                "reading_state": reading_state,
                "has_summary": summary_cache_path(cache_dir, pid).is_file(),
                "topic_ids": linked_topics,
            }
        )

    filtered: list[dict[str, Any]] = []
    for item in scoped_items:
        if filter_key == "favorites":
            if not item["is_favorite"]:
                continue
        elif filter_key != "all":
            rs = item.get("reading_state")
            if not rs or rs.get("status") != filter_key:
                continue

        if needle and not _matches_query(item, needle):
            continue

        filtered.append(item)

    def _sort_key(item: dict[str, Any]) -> tuple[str, str, str]:
        fav_ts = item.get("favorited_at") or ""
        upd_ts = (item.get("reading_state") or {}).get("updated_at") or ""
        created_ts = item.get("created_at") or ""
        if filter_key == "favorites":
            return (fav_ts, upd_ts, created_ts)
        latest_activity = max(fav_ts, upd_ts, created_ts)
        return (latest_activity, fav_ts, created_ts)

    filtered.sort(key=_sort_key, reverse=True)

    return {
        "filter": filter_key,
        "topic_id": cleaned_topic_id,
        "q": cleaned_q,
        "counts": counts,
        "items": filtered,
    }


def get_paper_neighbors(
    *,
    db: Database,
    paper_id: str,
    limit: int = 4,
    topic_id: str | None = None,
) -> dict[str, Any]:
    cleaned_topic_id = topic_id.strip() if topic_id and topic_id.strip() else None

    with db.connection() as conn:
        root_row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if root_row is None:
            raise LookupError("Paper not found")
        root_paper = _format_paper_out(serialize_paper_row(root_row))

        reading_map = _load_latest_reading_states(conn, topic_id=cleaned_topic_id)

        # Outgoing edges from this paper
        out_rows = conn.execute(
            """
            SELECT e.relation_type, e.reason, p.*
            FROM citation_edges e
            JOIN papers p ON p.id = e.target_paper_id
            WHERE e.source_paper_id = ?
            """,
            (paper_id,),
        ).fetchall()

        # Incoming edges pointing to this paper (for reverse traversal when user expands deeper nodes)
        in_rows = conn.execute(
            """
            SELECT e.relation_type, e.reason, p.*
            FROM citation_edges e
            JOIN papers p ON p.id = e.source_paper_id
            WHERE e.target_paper_id = ?
            """,
            (paper_id,),
        ).fetchall()

    backward_candidates: dict[str, tuple[int, dict[str, Any], str, str | None]] = {}
    forward_candidates: dict[str, tuple[int, dict[str, Any], str, str | None]] = {}

    def _put_candidate(
        bucket: dict[str, tuple[int, dict[str, Any], str, str | None]],
        *,
        priority: int,
        paper_dict: dict[str, Any],
        relation_type: str,
        reason: str | None,
    ) -> None:
        pid = paper_dict["id"]
        if pid == paper_id:
            return
        existing = bucket.get(pid)
        if existing is None or priority > existing[0]:
            bucket[pid] = (priority, paper_dict, relation_type, reason)

    for row in out_rows:
        rel = row["relation_type"]
        paper_dict = _format_paper_out(serialize_paper_row(row))
        if rel in ("backward_prereq", "survey", "co_citation"):
            _put_candidate(
                backward_candidates,
                priority=2,
                paper_dict=paper_dict,
                relation_type=rel,
                reason=row["reason"],
            )
        elif rel == "forward_advance":
            _put_candidate(
                forward_candidates,
                priority=2,
                paper_dict=paper_dict,
                relation_type=rel,
                reason=row["reason"],
            )

    for row in in_rows:
        rel = row["relation_type"]
        paper_dict = _format_paper_out(serialize_paper_row(row))
        if rel == "forward_advance":
            # source -> forward_advance -> paper_id  => source is a prerequisite of paper_id
            _put_candidate(
                backward_candidates,
                priority=1,
                paper_dict=paper_dict,
                relation_type="backward_prereq",
                reason=None,
            )
        elif rel in ("backward_prereq", "survey"):
            # source -> backward_prereq/survey -> paper_id => source cites paper_id as prereq => source is a followup
            _put_candidate(
                forward_candidates,
                priority=1,
                paper_dict=paper_dict,
                relation_type="forward_advance",
                reason=None,
            )

    # Resolve any overlap between backward and forward deterministically
    overlap_ids = set(backward_candidates.keys()) & set(forward_candidates.keys())
    root_year = root_paper.get("year")
    for pid in overlap_ids:
        b_prio, b_paper, _, _ = backward_candidates[pid]
        f_prio, _, _, _ = forward_candidates[pid]
        if b_prio > f_prio:
            forward_candidates.pop(pid, None)
        elif f_prio > b_prio:
            backward_candidates.pop(pid, None)
        else:
            cand_year = b_paper.get("year")
            if root_year is not None and cand_year is not None and cand_year > root_year:
                backward_candidates.pop(pid, None)
            else:
                forward_candidates.pop(pid, None)

    def _rank_and_serialize(
        bucket: dict[str, tuple[int, dict[str, Any], str, str | None]],
        direction: str,
    ) -> list[dict[str, Any]]:
        ordered = sorted(
            bucket.values(),
            key=lambda item: (
                item[0],
                float(item[1].get("venue_tier") or 0.0),
                int(item[1].get("citation_count") or 0),
                int(item[1].get("year") or 0),
            ),
            reverse=True,
        )
        nodes: list[dict[str, Any]] = []
        for _, paper_dict, rel_type, raw_reason in ordered[:limit]:
            pid = paper_dict["id"]
            rs = reading_map.get(pid)
            nodes.append(
                {
                    "paper": paper_dict,
                    "direction": direction,
                    "relation_type": rel_type,
                    "relation_label": _RELATION_LABEL_MAP.get(rel_type, "相关文献"),
                    "reason": _resolve_chinese_reason(rel_type, raw_reason),
                    "reading_state": rs,
                    "reading_status": rs["status"] if rs else None,
                    "is_favorite": bool(paper_dict.get("is_favorite", False)),
                }
            )
        return nodes

    return {
        "paper_id": paper_id,
        "paper": root_paper,
        "topic_id": cleaned_topic_id,
        "backward": _rank_and_serialize(backward_candidates, "backward"),
        "forward": _rank_and_serialize(forward_candidates, "forward"),
        "total_backward": len(backward_candidates),
        "total_forward": len(forward_candidates),
    }
