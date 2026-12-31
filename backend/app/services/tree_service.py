from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.clients.academic import AcademicClient, ExternalPaper
from app.config import Settings
from app.db import (
    Database,
    new_id,
    serialize_paper_row,
    upsert_citation_edge,
    upsert_paper,
    utc_now_iso,
)
from app.identifiers import is_dedupable_title_key, normalize_title_key
from app.llm import LLMClient, LLMNotConfiguredError, LLMServiceError
from app.recommender_config import RecommenderConfigStore
from app.services.intent_service import resolve_topic_intent
from app.services.pdf_service import digest_cache_path, sanitize_utf8_text
from app.services.recommendation_service import (
    _SURVEY_RE,
    _collect_identity_sets,
    _collect_local_candidates,
    _collect_recall_channels,
    _enrich_forward_frontier,
    _external_to_paper_record,
    _format_paper_out,
    _load_topic_context,
    _paper_matches_identity,
    _rank_candidates,
    _serialize_reading_state,
    enrich_intent_candidates,
    is_survey_paper,
)
from app.venues import load_venue_config

logger = logging.getLogger(__name__)

_ZH_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
_EN_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_TRANSLATE_TITLES_BATCH_SIZE = 20

_ROLE_PRIORITY: dict[str, int] = {
    "question_leaf": 1,
    "candidate": 2,
    "history_anchor": 3,
    "current_anchor": 4,
}

VALID_EXPAND_DIRECTIONS = frozenset({"backward", "forward", "both"})
VALID_NODE_ACTIONS = frozenset({"set_anchor", "hide", "restore"})


def _read_digest_cache_meta(cache_dir: Path, paper_id: str) -> tuple[bool, str | None]:
    path = digest_cache_path(cache_dir, paper_id)
    if not path.is_file():
        return False, None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, None
    if not isinstance(raw, dict):
        return False, None
    one_liner = raw.get("one_liner")
    cleaned = one_liner.strip() if isinstance(one_liner, str) and one_liner.strip() else None
    return True, cleaned


def _resolve_tree_relation_type(
    direction: str,
    paper: dict[str, Any],
    relation_types: set[str] | None = None,
    co_citation_count: int = 0,
) -> str:
    rels = relation_types or set()
    if direction == "question":
        return "question_branch"
    if direction == "forward":
        return "forward_advance"
    if is_survey_paper(paper, rels):
        return "survey"
    if co_citation_count >= 2 or "co_citation" in rels:
        return "co_citation"
    return "backward_prereq"


def _upsert_tree_node(
    conn: sqlite3.Connection,
    *,
    topic_id: str,
    paper_id: str,
    node_role: str = "candidate",
    status: str = "active",
    discovered_from_paper_id: str | None = None,
    direction: str | None = None,
    question_id: str | None = None,
    reason: str | None = None,
    recommendation_tier: str = "primary",
    tier_reason: str | None = None,
    force_role: bool = False,
    force_status: bool = False,
    now_iso: str | None = None,
) -> tuple[bool, str]:
    """Insert or merge a node into topic_tree_nodes.

    Returns (created_new, final_status).
    Never duplicates a node with the same (topic_id, paper_id).
    """
    ts = now_iso or utc_now_iso()
    norm_tier = "secondary" if recommendation_tier == "secondary" else "primary"
    existing = conn.execute(
        "SELECT * FROM topic_tree_nodes WHERE topic_id = ? AND paper_id = ?",
        (topic_id, paper_id),
    ).fetchone()

    if existing is None:
        conn.execute(
            """
            INSERT INTO topic_tree_nodes (
                topic_id, paper_id, node_role, status, discovered_from_paper_id,
                direction, question_id, reason, recommendation_tier, tier_reason,
                root_reached, frontier_reached, expanded_backward, expanded_forward,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, ?, ?)
            """,
            (
                topic_id,
                paper_id,
                node_role,
                status,
                discovered_from_paper_id,
                direction,
                question_id,
                reason,
                "primary" if node_role in ("current_anchor", "history_anchor") else norm_tier,
                None if node_role in ("current_anchor", "history_anchor") else tier_reason,
                ts,
                ts,
            ),
        )
        return True, status

    existing_role = existing["node_role"]
    existing_status = existing["status"]

    if force_role:
        final_role = node_role
    else:
        final_role = (
            node_role
            if _ROLE_PRIORITY.get(node_role, 0) > _ROLE_PRIORITY.get(existing_role, 0)
            else existing_role
        )

    final_status = status if force_status else existing_status
    final_from = existing["discovered_from_paper_id"] or discovered_from_paper_id
    final_direction = existing["direction"] or direction
    final_question_id = existing["question_id"] or question_id
    final_reason = existing["reason"] or reason
    if force_role and reason:
        final_reason = reason

    existing_tier = existing["recommendation_tier"] or "primary"
    existing_tier_reason = existing["tier_reason"]
    if final_role in ("current_anchor", "history_anchor"):
        final_tier = "primary"
        final_tier_reason = None
    elif existing_tier == "primary" and existing_tier_reason:
        final_tier = "primary"
        final_tier_reason = existing_tier_reason
    elif norm_tier == "primary" and tier_reason:
        final_tier = "primary"
        final_tier_reason = tier_reason
    else:
        final_tier = existing_tier if existing_tier_reason else norm_tier
        final_tier_reason = existing_tier_reason or tier_reason

    conn.execute(
        """
        UPDATE topic_tree_nodes
        SET node_role = ?,
            status = ?,
            discovered_from_paper_id = ?,
            direction = ?,
            question_id = ?,
            reason = ?,
            recommendation_tier = ?,
            tier_reason = ?,
            updated_at = ?
        WHERE topic_id = ? AND paper_id = ?
        """,
        (
            final_role,
            final_status,
            final_from,
            final_direction,
            final_question_id,
            final_reason,
            final_tier,
            final_tier_reason,
            ts,
            topic_id,
            paper_id,
        ),
    )
    return False, final_status


def _upsert_tree_edge(
    conn: sqlite3.Connection,
    *,
    topic_id: str,
    source_paper_id: str,
    target_paper_id: str,
    relation_type: str,
    reason: str | None = None,
    question_id: str | None = None,
    now_iso: str | None = None,
) -> bool:
    """Insert a directed edge in topic_tree_edges. Returns True if newly inserted."""
    if source_paper_id == target_paper_id:
        return False
    ts = now_iso or utc_now_iso()
    existing = conn.execute(
        """
        SELECT 1 FROM topic_tree_edges
        WHERE topic_id = ? AND source_paper_id = ? AND target_paper_id = ? AND relation_type = ?
        """,
        (topic_id, source_paper_id, target_paper_id, relation_type),
    ).fetchone()
    if existing is not None:
        conn.execute(
            """
            UPDATE topic_tree_edges
            SET reason = COALESCE(?, reason),
                question_id = COALESCE(?, question_id)
            WHERE topic_id = ? AND source_paper_id = ? AND target_paper_id = ? AND relation_type = ?
            """,
            (reason, question_id, topic_id, source_paper_id, target_paper_id, relation_type),
        )
        return False

    conn.execute(
        """
        INSERT INTO topic_tree_edges (
            topic_id, source_paper_id, target_paper_id, relation_type,
            reason, question_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (topic_id, source_paper_id, target_paper_id, relation_type, reason, question_id, ts),
    )
    return True


def _load_tree_node_sets(conn: sqlite3.Connection, topic_id: str) -> tuple[set[str], set[str]]:
    rows = conn.execute(
        "SELECT paper_id, status FROM topic_tree_nodes WHERE topic_id = ?",
        (topic_id,),
    ).fetchall()
    active_ids: set[str] = set()
    hidden_ids: set[str] = set()
    for row in rows:
        if row["status"] == "hidden":
            hidden_ids.add(row["paper_id"])
        else:
            active_ids.add(row["paper_id"])
    return active_ids, hidden_ids


def _load_paper_identities_by_ids(
    conn: sqlite3.Connection,
    paper_ids: set[str],
) -> tuple[set[str], set[str], set[str], set[str]]:
    if not paper_ids:
        return set(), set(), set(), set()
    placeholders = ",".join("?" for _ in paper_ids)
    rows = conn.execute(
        f"SELECT id, title, openalex_id, doi, arxiv_id FROM papers WHERE id IN ({placeholders})",
        tuple(paper_ids),
    ).fetchall()
    return _collect_identity_sets(dict(r) for r in rows)


def _build_node_expansion_context(
    conn: sqlite3.Connection,
    base_ctx: dict[str, Any],
    *,
    source_paper_id: str,
    hidden_ids: set[str],
) -> dict[str, Any]:
    """Context tailored for expanding a specific node without hiding already-active tree papers
    during candidate recall (so shared ancestors can still get DAG edges merged)."""
    excluded = set(base_ctx["negative_ids"]) | set(hidden_ids) | {source_paper_id}
    ex_tkeys, ex_oas, ex_dois, ex_arxivs = _load_paper_identities_by_ids(conn, excluded)
    return {
        **base_ctx,
        "excluded_ids": excluded,
        "excluded_title_keys": ex_tkeys,
        "excluded_openalex_ids": ex_oas,
        "excluded_dois": ex_dois,
        "excluded_arxiv_ids": ex_arxivs,
    }


def _merge_existing_active_edges_for_direction(
    conn: sqlite3.Connection,
    *,
    topic_id: str,
    source_paper_id: str,
    direction: str,
    candidates: dict[str, dict[str, Any]],
    rel_map: dict[str, set[str]],
    active_ids: set[str],
    co_citers: dict[str, set[str]],
    now_iso: str,
) -> int:
    """When source_paper_id cites/is-cited-by papers already active in the topic tree,
    merge the DAG edge without duplicating the node."""
    added_edges = 0
    for pid, paper in candidates.items():
        if pid == source_paper_id or pid not in active_ids:
            continue
        rels = rel_map.get(pid, set())
        if direction == "backward":
            if not (rels & {"backward_prereq", "survey", "co_citation"}):
                continue
        elif direction == "forward":
            if "forward_advance" not in rels:
                continue
        else:
            continue

        rel_type = _resolve_tree_relation_type(
            direction,
            paper,
            rels,
            co_citation_count=len(co_citers.get(pid, set())),
        )
        edge_reason = (
            "共同关联的前置工作"
            if direction == "backward"
            else "引用该节点的后续工作"
        )
        if _upsert_tree_edge(
            conn,
            topic_id=topic_id,
            source_paper_id=source_paper_id,
            target_paper_id=pid,
            relation_type=rel_type,
            reason=edge_reason,
            now_iso=now_iso,
        ):
            added_edges += 1
    return added_edges


async def _ensure_external_citations_for_node(
    *,
    db: Database,
    settings: Settings,
    academic_client: AcademicClient,
    venue_config: dict[str, Any],
    paper: dict[str, Any],
    topic_goal: str | None,
    direction: str,
    limit: int,
    now: datetime,
    warnings: list[str],
    intent_profile: dict[str, Any] | None = None,
) -> bool:
    """Fetch external references/citations/intent/frontier for a node when local candidates are sparse."""
    paper_id = paper["id"]
    ext_node: ExternalPaper | None = None
    try:
        if paper.get("openalex_id"):
            ext_node = await academic_client.fetch_openalex_by_id(paper["openalex_id"])
        if ext_node is None and (
            paper.get("arxiv_id") or paper.get("doi") or paper.get("title")
        ):
            ext_node = await academic_client.resolve_paper(
                arxiv_id=paper.get("arxiv_id"),
                doi=paper.get("doi"),
                title=paper.get("title"),
            )
    except Exception as exc:
        warnings.append(f"外部元数据补全暂不可用：{exc}")

    fetched_any = False
    edge_limit = max(limit * 3, min(settings.max_citations_per_side, 12))
    ref_limit = max(edge_limit, 50)
    backward_ext: list[ExternalPaper] = []
    forward_ext: list[ExternalPaper] = []

    if ext_node and ext_node.openalex_id:
        if direction in ("backward", "both") and ext_node.referenced_works:
            try:
                backward_ext = await academic_client.fetch_references(
                    ext_node.referenced_works,
                    limit=ref_limit,
                )
            except Exception as exc:
                warnings.append(f"参考文献补全失败：{exc}")
        if direction in ("forward", "both"):
            try:
                forward_ext = await academic_client.fetch_citations(
                    ext_node.openalex_id,
                    limit=edge_limit,
                )
            except Exception as exc:
                warnings.append(f"被引文献补全失败：{exc}")

        if backward_ext or forward_ext or not paper.get("openalex_id"):
            node_tkeys, node_oas, node_dois, node_arxivs = _collect_identity_sets([paper])
            with db.connection() as conn:
                if not paper.get("openalex_id") and ext_node.openalex_id:
                    try:
                        conn.execute(
                            "UPDATE papers SET openalex_id = ? WHERE id = ?",
                            (ext_node.openalex_id, paper_id),
                        )
                    except sqlite3.IntegrityError:
                        pass

                for ref in backward_ext:
                    if _paper_matches_identity(
                        {
                            "title": ref.title,
                            "openalex_id": ref.openalex_id,
                            "doi": ref.doi,
                            "arxiv_id": ref.arxiv_id,
                        },
                        node_tkeys,
                        node_oas,
                        node_dois,
                        node_arxivs,
                    ):
                        continue
                    is_surv = bool(_SURVEY_RE.search(ref.title))
                    rel = "survey" if is_surv else "backward_prereq"
                    ref_row = upsert_paper(
                        conn,
                        _external_to_paper_record(
                            ref,
                            role_tag="survey" if is_surv else "prerequisite",
                            venue_config=venue_config,
                        ),
                    )
                    if ref_row["id"] == paper_id:
                        continue
                    upsert_citation_edge(
                        conn,
                        source_paper_id=paper_id,
                        target_paper_id=ref_row["id"],
                        relation_type=rel,
                        reason="参考文献（综述）" if is_surv else "参考文献",
                    )

                for cit in forward_ext:
                    if _paper_matches_identity(
                        {
                            "title": cit.title,
                            "openalex_id": cit.openalex_id,
                            "doi": cit.doi,
                            "arxiv_id": cit.arxiv_id,
                        },
                        node_tkeys,
                        node_oas,
                        node_dois,
                        node_arxivs,
                    ):
                        continue
                    cit_row = upsert_paper(
                        conn,
                        _external_to_paper_record(
                            cit,
                            role_tag="followup",
                            venue_config=venue_config,
                        ),
                    )
                    if cit_row["id"] == paper_id:
                        continue
                    upsert_citation_edge(
                        conn,
                        source_paper_id=paper_id,
                        target_paper_id=cit_row["id"],
                        relation_type="forward_advance",
                        reason="引用该节点的后续工作",
                    )
            fetched_any = bool(backward_ext or forward_ext)

    if intent_profile:
        added_intent = await enrich_intent_candidates(
            db=db,
            academic_client=academic_client,
            venue_config=venue_config,
            anchor_paper=paper,
            intent_profile=intent_profile,
            direction=direction,
            now=now,
            limit=limit,
            warnings=warnings,
        )
        if added_intent > 0:
            fetched_any = True

    if direction in ("forward", "both") and len(forward_ext) < limit:
        await _enrich_forward_frontier(
            db=db,
            academic_client=academic_client,
            venue_config=venue_config,
            anchor_paper=paper,
            topic_goal=topic_goal,
            now=now,
            limit=limit,
            warnings=warnings,
            intent_profile=intent_profile,
        )

    return fetched_any


def _grow_direction_locally(
    conn: sqlite3.Connection,
    *,
    topic_id: str,
    source_paper: dict[str, Any],
    direction: str,
    limit: int,
    base_ctx: dict[str, Any],
    config_store: RecommenderConfigStore,
    venue_config: dict[str, Any],
    now: datetime,
    avoid_paper_ids: set[str] | None = None,
    now_iso: str | None = None,
    intent_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Grow one direction ('backward' or 'forward') from source_paper using local citation_edges."""
    ts = now_iso or utc_now_iso()
    source_id = source_paper["id"]
    source_year = source_paper.get("year")
    active_ids, hidden_ids = _load_tree_node_sets(conn, topic_id)
    node_ctx = _build_node_expansion_context(
        conn,
        base_ctx,
        source_paper_id=source_id,
        hidden_ids=hidden_ids,
    )

    cands, rels = _collect_local_candidates(
        conn,
        anchor_id=source_id,
        anchor_year=source_year,
        direction=direction,
        ctx=node_ctx,
    )

    # First merge DAG edges to papers that are already active in the tree
    merged_edges = _merge_existing_active_edges_for_direction(
        conn,
        topic_id=topic_id,
        source_paper_id=source_id,
        direction=direction,
        candidates=cands,
        rel_map=rels,
        active_ids=active_ids,
        co_citers=base_ctx["co_citers"],
        now_iso=ts,
    )

    # Filter out papers already in the tree (active or hidden) + negative feedback + avoid set,
    # including normalized-title and external-ID dedup so duplicates of self/tree/read papers never enter.
    blocked = (
        active_ids
        | hidden_ids
        | base_ctx["negative_ids"]
        | {source_id}
        | (avoid_paper_ids or set())
    )
    blk_tkeys, blk_oas, blk_dois, blk_arxivs = _load_paper_identities_by_ids(conn, blocked)
    other_excluded_ids = set(base_ctx["excluded_ids"]) - blocked
    ex_tkeys, ex_oas, ex_dois, ex_arxivs = _load_paper_identities_by_ids(conn, other_excluded_ids)
    fresh_cands = {
        pid: p
        for pid, p in cands.items()
        if pid not in blocked
        and not _paper_matches_identity(p, blk_tkeys, blk_oas, blk_dois, blk_arxivs)
        and not (
            pid not in other_excluded_ids
            and _paper_matches_identity(p, ex_tkeys, ex_oas, ex_dois, ex_arxivs)
        )
    }
    fresh_rels = {pid: rels.get(pid, set()) for pid in fresh_cands}
    recall_channels = _collect_recall_channels(
        conn, anchor_id=source_id, candidate_ids=fresh_cands.keys()
    )

    config = config_store.get()
    ranked = _rank_candidates(
        fresh_cands,
        fresh_rels,
        direction=direction,
        anchor_paper=source_paper,
        topic_goal=base_ctx["topic"].get("goal"),
        ctx=node_ctx,
        config=config,
        venue_config=venue_config,
        now=now,
        limit=limit,
        intent_profile=intent_profile,
        recall_channels=recall_channels,
    )

    added_node_ids: list[str] = []
    added_edges = merged_edges
    for item in ranked:
        cand_paper = item["paper"]
        cand_id = cand_paper["id"]
        created, final_status = _upsert_tree_node(
            conn,
            topic_id=topic_id,
            paper_id=cand_id,
            node_role="candidate",
            status="active",
            discovered_from_paper_id=source_id,
            direction=direction,
            reason=item["reason"],
            recommendation_tier=item.get("recommendation_tier") or "primary",
            tier_reason=item.get("tier_reason"),
            now_iso=ts,
        )
        if final_status == "hidden":
            continue
        if created:
            added_node_ids.append(cand_id)

        rel_type = _resolve_tree_relation_type(
            direction,
            cand_paper,
            fresh_rels.get(cand_id, set()),
            co_citation_count=int(item.get("co_citation_count") or 0),
        )
        if _upsert_tree_edge(
            conn,
            topic_id=topic_id,
            source_paper_id=source_id,
            target_paper_id=cand_id,
            relation_type=rel_type,
            reason=item["reason"],
            now_iso=ts,
        ):
            added_edges += 1

    reached_boundary = 1 if len(ranked) == 0 else 0
    if direction == "backward":
        conn.execute(
            """
            UPDATE topic_tree_nodes
            SET expanded_backward = 1,
                root_reached = ?,
                updated_at = ?
            WHERE topic_id = ? AND paper_id = ?
            """,
            (reached_boundary, ts, topic_id, source_id),
        )
    else:
        conn.execute(
            """
            UPDATE topic_tree_nodes
            SET expanded_forward = 1,
                frontier_reached = ?,
                updated_at = ?
            WHERE topic_id = ? AND paper_id = ?
            """,
            (reached_boundary, ts, topic_id, source_id),
        )

    return {
        "added_node_ids": added_node_ids,
        "added_edges_count": added_edges,
        "reached_boundary": bool(reached_boundary),
        "selected_ids": [item["paper"]["id"] for item in ranked],
    }


def seed_topic_tree(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
    seed_paper_id: str,
    backward_limit: int = 4,
    forward_limit: int = 4,
    now: datetime | None = None,
    intent_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Initialize (or re-anchor with seed) the persistent DAG tree for a topic using local citations."""
    current_now = now or datetime.now(timezone.utc)
    venue_config = load_venue_config(settings.venue_config_path)
    ts = utc_now_iso()

    with db.connection() as conn:
        ctx = _load_topic_context(conn, topic_id)
        seed_row = conn.execute("SELECT * FROM papers WHERE id = ?", (seed_paper_id,)).fetchone()
        if seed_row is None:
            raise LookupError(f"Paper not found: {seed_paper_id}")
        seed_paper = serialize_paper_row(seed_row)

        # Demote any existing current_anchor to history_anchor so prior branches are preserved
        conn.execute(
            """
            UPDATE topic_tree_nodes
            SET node_role = 'history_anchor', updated_at = ?
            WHERE topic_id = ? AND node_role = 'current_anchor' AND paper_id != ?
            """,
            (ts, topic_id, seed_paper_id),
        )

        _upsert_tree_node(
            conn,
            topic_id=topic_id,
            paper_id=seed_paper_id,
            node_role="current_anchor",
            status="active",
            direction="seed",
            reason="当前锚点论文",
            force_role=True,
            force_status=True,
            now_iso=ts,
        )

        bwd_res = _grow_direction_locally(
            conn,
            topic_id=topic_id,
            source_paper=seed_paper,
            direction="backward",
            limit=backward_limit,
            base_ctx=ctx,
            config_store=config_store,
            venue_config=venue_config,
            now=current_now,
            now_iso=ts,
            intent_profile=intent_profile,
        )
        fwd_res = _grow_direction_locally(
            conn,
            topic_id=topic_id,
            source_paper=seed_paper,
            direction="forward",
            limit=forward_limit,
            base_ctx=ctx,
            config_store=config_store,
            venue_config=venue_config,
            now=current_now,
            avoid_paper_ids=set(bwd_res["selected_ids"]),
            now_iso=ts,
            intent_profile=intent_profile,
        )

    return {
        "topic_id": topic_id,
        "seed_paper_id": seed_paper_id,
        "backward_added": bwd_res["added_node_ids"],
        "forward_added": fwd_res["added_node_ids"],
        "root_reached": bwd_res["reached_boundary"],
        "frontier_reached": fwd_res["reached_boundary"],
    }


def sync_anchor_switch_to_tree(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
    previous_anchor_id: str | None,
    new_anchor_id: str,
    backward_items: list[dict[str, Any]] | None = None,
    forward_items: list[dict[str, Any]] | None = None,
    backward_limit: int = 4,
    forward_limit: int = 4,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Persist an anchor switch into the DAG tree while demoting the previous anchor to history_anchor
    and keeping all of its existing nodes and edges intact."""
    current_now = now or datetime.now(timezone.utc)
    venue_config = load_venue_config(settings.venue_config_path)
    ts = utc_now_iso()

    with db.connection() as conn:
        ctx = _load_topic_context(conn, topic_id)
        new_row = conn.execute("SELECT * FROM papers WHERE id = ?", (new_anchor_id,)).fetchone()
        if new_row is None:
            raise LookupError(f"Paper not found: {new_anchor_id}")
        new_anchor = serialize_paper_row(new_row)

        # Ensure previous anchor exists in tree (and preserve all its branches as history_anchor)
        if previous_anchor_id and previous_anchor_id != new_anchor_id:
            prev_exists = conn.execute(
                "SELECT 1 FROM topic_tree_nodes WHERE topic_id = ? AND paper_id = ?",
                (topic_id, previous_anchor_id),
            ).fetchone()
            if prev_exists is None:
                prev_paper_row = conn.execute(
                    "SELECT * FROM papers WHERE id = ?",
                    (previous_anchor_id,),
                ).fetchone()
                if prev_paper_row is not None:
                    _upsert_tree_node(
                        conn,
                        topic_id=topic_id,
                        paper_id=previous_anchor_id,
                        node_role="history_anchor",
                        status="active",
                        direction="seed",
                        reason="历史锚点论文",
                        force_role=True,
                        force_status=True,
                        now_iso=ts,
                    )
                    # Snapshot its local edges so pre-tree topics don't lose history on first switch
                    prev_paper = serialize_paper_row(prev_paper_row)
                    _grow_direction_locally(
                        conn,
                        topic_id=topic_id,
                        source_paper=prev_paper,
                        direction="backward",
                        limit=backward_limit,
                        base_ctx=ctx,
                        config_store=config_store,
                        venue_config=venue_config,
                        now=current_now,
                        now_iso=ts,
                    )
                    _grow_direction_locally(
                        conn,
                        topic_id=topic_id,
                        source_paper=prev_paper,
                        direction="forward",
                        limit=forward_limit,
                        base_ctx=ctx,
                        config_store=config_store,
                        venue_config=venue_config,
                        now=current_now,
                        now_iso=ts,
                    )

        # Demote all other current_anchor rows to history_anchor
        conn.execute(
            """
            UPDATE topic_tree_nodes
            SET node_role = 'history_anchor', updated_at = ?
            WHERE topic_id = ? AND node_role = 'current_anchor' AND paper_id != ?
            """,
            (ts, topic_id, new_anchor_id),
        )

        # Promote new anchor
        _upsert_tree_node(
            conn,
            topic_id=topic_id,
            paper_id=new_anchor_id,
            node_role="current_anchor",
            status="active",
            direction="seed",
            reason="当前锚点论文",
            force_role=True,
            force_status=True,
            now_iso=ts,
        )

        active_ids, hidden_ids = _load_tree_node_sets(conn, topic_id)
        added_node_ids: list[str] = []

        if backward_items is not None or forward_items is not None:
            # Merge any direct citation edges to existing active tree nodes first (DAG deduplication)
            node_ctx = _build_node_expansion_context(
                conn,
                ctx,
                source_paper_id=new_anchor_id,
                hidden_ids=hidden_ids,
            )
            tree_tkeys, tree_oas, tree_dois, tree_arxivs = _load_paper_identities_by_ids(
                conn,
                active_ids | hidden_ids | {new_anchor_id},
            )
            for dir_key, items in (
                ("backward", backward_items or []),
                ("forward", forward_items or []),
            ):
                cands, rels = _collect_local_candidates(
                    conn,
                    anchor_id=new_anchor_id,
                    anchor_year=new_anchor.get("year"),
                    direction=dir_key,
                    ctx=node_ctx,
                )
                _merge_existing_active_edges_for_direction(
                    conn,
                    topic_id=topic_id,
                    source_paper_id=new_anchor_id,
                    direction=dir_key,
                    candidates=cands,
                    rel_map=rels,
                    active_ids=active_ids,
                    co_citers=ctx["co_citers"],
                    now_iso=ts,
                )

                new_added_for_dir = 0
                for item in items:
                    cand_paper = item["paper"]
                    cand_id = cand_paper["id"]
                    if cand_id == new_anchor_id or cand_id in hidden_ids:
                        continue
                    if cand_id not in active_ids and _paper_matches_identity(
                        cand_paper,
                        tree_tkeys,
                        tree_oas,
                        tree_dois,
                        tree_arxivs,
                    ):
                        continue
                    created, final_status = _upsert_tree_node(
                        conn,
                        topic_id=topic_id,
                        paper_id=cand_id,
                        node_role="candidate",
                        status="active",
                        discovered_from_paper_id=new_anchor_id,
                        direction=dir_key,
                        reason=item.get("reason"),
                        recommendation_tier=item.get("recommendation_tier") or "primary",
                        tier_reason=item.get("tier_reason"),
                        now_iso=ts,
                    )
                    if final_status == "hidden":
                        continue
                    if created:
                        added_node_ids.append(cand_id)
                        active_ids.add(cand_id)
                        new_added_for_dir += 1
                        ctk = normalize_title_key(cand_paper.get("title"))
                        if is_dedupable_title_key(ctk):
                            tree_tkeys.add(ctk)
                        if cand_paper.get("openalex_id"):
                            tree_oas.add(str(cand_paper["openalex_id"]).strip())
                        if cand_paper.get("doi"):
                            tree_dois.add(str(cand_paper["doi"]).strip().lower())
                        if cand_paper.get("arxiv_id"):
                            tree_arxivs.add(str(cand_paper["arxiv_id"]).strip().lower())

                    rel_type = _resolve_tree_relation_type(
                        dir_key,
                        cand_paper,
                        rels.get(cand_id, set()),
                        co_citation_count=int(item.get("co_citation_count") or 0),
                    )
                    _upsert_tree_edge(
                        conn,
                        topic_id=topic_id,
                        source_paper_id=new_anchor_id,
                        target_paper_id=cand_id,
                        relation_type=rel_type,
                        reason=item.get("reason"),
                        now_iso=ts,
                    )

                reached = 1 if (new_added_for_dir == 0 and len(items) == 0) else 0
                if dir_key == "backward":
                    conn.execute(
                        """
                        UPDATE topic_tree_nodes
                        SET expanded_backward = 1, root_reached = ?, updated_at = ?
                        WHERE topic_id = ? AND paper_id = ?
                        """,
                        (reached, ts, topic_id, new_anchor_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE topic_tree_nodes
                        SET expanded_forward = 1, frontier_reached = ?, updated_at = ?
                        WHERE topic_id = ? AND paper_id = ?
                        """,
                        (reached, ts, topic_id, new_anchor_id),
                    )
        else:
            bwd_res = _grow_direction_locally(
                conn,
                topic_id=topic_id,
                source_paper=new_anchor,
                direction="backward",
                limit=backward_limit,
                base_ctx=ctx,
                config_store=config_store,
                venue_config=venue_config,
                now=current_now,
                now_iso=ts,
            )
            fwd_res = _grow_direction_locally(
                conn,
                topic_id=topic_id,
                source_paper=new_anchor,
                direction="forward",
                limit=forward_limit,
                base_ctx=ctx,
                config_store=config_store,
                venue_config=venue_config,
                now=current_now,
                avoid_paper_ids=set(bwd_res["selected_ids"]),
                now_iso=ts,
            )
            added_node_ids.extend(bwd_res["added_node_ids"])
            added_node_ids.extend(fwd_res["added_node_ids"])

    return {
        "topic_id": topic_id,
        "previous_anchor_id": previous_anchor_id,
        "current_anchor_id": new_anchor_id,
        "added_node_ids": added_node_ids,
    }


async def switch_anchor_preserving_tree(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
    paper_id: str,
    academic_client: AcademicClient | None = None,
    llm_client: LLMClient | None = None,
    fetch_citations: bool = True,
    backward_limit: int = 4,
    forward_limit: int = 4,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Switch topic anchor while demoting the previous anchor to history_anchor and preserving
    all existing branches, then grow curated candidates around the new anchor."""
    current_now = now or datetime.now(timezone.utc)
    venue_config = load_venue_config(settings.venue_config_path)
    warnings: list[str] = []

    with db.connection() as conn:
        topic_row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        if topic_row is None:
            raise LookupError(f"Topic not found: {topic_id}")
        paper_row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if paper_row is None:
            raise LookupError(f"Paper not found: {paper_id}")

        previous_anchor_id = topic_row["anchor_paper_id"]
        topic_goal = topic_row["goal"]
        new_anchor = serialize_paper_row(paper_row)

        conn.execute(
            "UPDATE topics SET anchor_paper_id = ? WHERE id = ?",
            (paper_id, topic_id),
        )
        now_iso = utc_now_iso()
        existing_st = conn.execute(
            "SELECT status FROM reading_states WHERE topic_id = ? AND paper_id = ?",
            (topic_id, paper_id),
        ).fetchone()
        if existing_st is None:
            conn.execute(
                """
                INSERT INTO reading_states (topic_id, paper_id, status, last_page, updated_at)
                VALUES (?, ?, 'reading', 1, ?)
                """,
                (topic_id, paper_id, now_iso),
            )
        elif existing_st["status"] == "to_read":
            conn.execute(
                "UPDATE reading_states SET status = 'reading', updated_at = ? WHERE topic_id = ? AND paper_id = ?",
                (now_iso, topic_id, paper_id),
            )

        cached_edges = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM citation_edges
            WHERE source_paper_id = ?
              AND relation_type IN ('backward_prereq', 'survey', 'forward_advance')
            """,
            (paper_id,),
        ).fetchone()["cnt"]

    intent_profile = await resolve_topic_intent(
        db=db,
        topic_id=topic_id,
        goal=topic_goal,
        anchor_paper=new_anchor,
        llm_client=llm_client,
    )

    if fetch_citations and cached_edges == 0 and academic_client is not None:
        await _ensure_external_citations_for_node(
            db=db,
            settings=settings,
            academic_client=academic_client,
            venue_config=venue_config,
            paper=new_anchor,
            topic_goal=topic_goal,
            direction="both",
            limit=max(backward_limit, forward_limit),
            now=current_now,
            warnings=warnings,
            intent_profile=intent_profile,
        )

    sync_res = sync_anchor_switch_to_tree(
        db=db,
        settings=settings,
        config_store=config_store,
        topic_id=topic_id,
        previous_anchor_id=previous_anchor_id,
        new_anchor_id=paper_id,
        backward_limit=backward_limit,
        forward_limit=forward_limit,
        now=current_now,
    )

    tree = get_topic_tree(
        db=db,
        settings=settings,
        topic_id=topic_id,
        config_store=config_store,
    )
    return {
        "tree": tree,
        "added_node_ids": sync_res["added_node_ids"],
        "warnings": warnings,
    }


async def expand_tree_node(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
    paper_id: str,
    direction: str = "both",
    limit: int = 3,
    academic_client: AcademicClient | None = None,
    llm_client: LLMClient | None = None,
    fetch_external: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Grow curated backward/forward candidates around an arbitrary node in the persistent tree."""
    if direction not in VALID_EXPAND_DIRECTIONS:
        raise ValueError(f"Unsupported expand direction: {direction}")
    if limit < 1 or limit > 10:
        raise ValueError("limit must be between 1 and 10")

    current_now = now or datetime.now(timezone.utc)
    venue_config = load_venue_config(settings.venue_config_path)
    warnings: list[str] = []

    with db.connection() as conn:
        ctx = _load_topic_context(conn, topic_id)
        paper_row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if paper_row is None:
            raise LookupError(f"Paper not found: {paper_id}")
        source_paper = serialize_paper_row(paper_row)
        topic_goal = ctx["topic"].get("goal")

        # Ensure source node exists in tree
        is_current_anchor = ctx["topic"].get("anchor_paper_id") == paper_id
        _upsert_tree_node(
            conn,
            topic_id=topic_id,
            paper_id=paper_id,
            node_role="current_anchor" if is_current_anchor else "candidate",
            status="active",
            direction="seed" if is_current_anchor else None,
            reason="当前锚点论文" if is_current_anchor else None,
        )

        # Check whether local fresh candidates are already sufficient before calling external API
        active_ids, hidden_ids = _load_tree_node_sets(conn, topic_id)
        blocked = active_ids | hidden_ids | ctx["negative_ids"] | {paper_id}
        blk_tkeys, blk_oas, blk_dois, blk_arxivs = _load_paper_identities_by_ids(conn, blocked)
        node_ctx = _build_node_expansion_context(
            conn,
            ctx,
            source_paper_id=paper_id,
            hidden_ids=hidden_ids,
        )
        need_external = False
        if fetch_external and academic_client is not None:
            dirs_to_check = ("backward", "forward") if direction == "both" else (direction,)
            for d in dirs_to_check:
                local_cands, _ = _collect_local_candidates(
                    conn,
                    anchor_id=paper_id,
                    anchor_year=source_paper.get("year"),
                    direction=d,
                    ctx=node_ctx,
                )
                fresh_count = sum(
                    1
                    for pid, p in local_cands.items()
                    if pid not in blocked
                    and not _paper_matches_identity(p, blk_tkeys, blk_oas, blk_dois, blk_arxivs)
                )
                if fresh_count < limit:
                    need_external = True
                    break

    intent_profile = await resolve_topic_intent(
        db=db,
        topic_id=topic_id,
        goal=topic_goal,
        anchor_paper=source_paper,
        llm_client=llm_client,
    )

    if need_external and academic_client is not None:
        await _ensure_external_citations_for_node(
            db=db,
            settings=settings,
            academic_client=academic_client,
            venue_config=venue_config,
            paper=source_paper,
            topic_goal=topic_goal,
            direction=direction,
            limit=limit,
            now=current_now,
            warnings=warnings,
            intent_profile=intent_profile,
        )

    added_node_ids: list[str] = []
    added_edges_count = 0
    root_reached = False
    frontier_reached = False
    ts = utc_now_iso()

    with db.connection() as conn:
        ctx = _load_topic_context(conn, topic_id)
        paper_row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        assert paper_row is not None
        source_paper = serialize_paper_row(paper_row)

        bwd_selected: set[str] = set()
        if direction in ("backward", "both"):
            bwd_res = _grow_direction_locally(
                conn,
                topic_id=topic_id,
                source_paper=source_paper,
                direction="backward",
                limit=limit,
                base_ctx=ctx,
                config_store=config_store,
                venue_config=venue_config,
                now=current_now,
                now_iso=ts,
                intent_profile=intent_profile,
            )
            added_node_ids.extend(bwd_res["added_node_ids"])
            added_edges_count += bwd_res["added_edges_count"]
            root_reached = bwd_res["reached_boundary"]
            bwd_selected = set(bwd_res["selected_ids"])

        if direction in ("forward", "both"):
            fwd_res = _grow_direction_locally(
                conn,
                topic_id=topic_id,
                source_paper=source_paper,
                direction="forward",
                limit=limit,
                base_ctx=ctx,
                config_store=config_store,
                venue_config=venue_config,
                now=current_now,
                avoid_paper_ids=bwd_selected,
                now_iso=ts,
                intent_profile=intent_profile,
            )
            added_node_ids.extend(fwd_res["added_node_ids"])
            added_edges_count += fwd_res["added_edges_count"]
            frontier_reached = fwd_res["reached_boundary"]

        # Read back persisted boundary flags for the node
        node_row = conn.execute(
            "SELECT root_reached, frontier_reached FROM topic_tree_nodes WHERE topic_id = ? AND paper_id = ?",
            (topic_id, paper_id),
        ).fetchone()
        if node_row is not None:
            root_reached = bool(node_row["root_reached"])
            frontier_reached = bool(node_row["frontier_reached"])

    tree = get_topic_tree(
        db=db,
        settings=settings,
        topic_id=topic_id,
        config_store=config_store,
    )
    return {
        "topic_id": topic_id,
        "paper_id": paper_id,
        "direction": direction,
        "added_node_ids": added_node_ids,
        "added_edges_count": added_edges_count,
        "root_reached": root_reached,
        "frontier_reached": frontier_reached,
        "warnings": warnings,
        "tree": tree,
    }


async def apply_tree_node_action(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
    paper_id: str,
    action: str,
    refill: bool = True,
    academic_client: AcademicClient | None = None,
    llm_client: LLMClient | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Perform an action on a persistent tree node: set_anchor | hide | restore."""
    if action not in VALID_NODE_ACTIONS:
        raise ValueError(f"Unsupported node action: {action}")

    current_now = now or datetime.now(timezone.utc)
    warnings: list[str] = []
    refilled_paper_ids: list[str] = []

    if action == "set_anchor":
        res = await switch_anchor_preserving_tree(
            db=db,
            settings=settings,
            config_store=config_store,
            topic_id=topic_id,
            paper_id=paper_id,
            academic_client=academic_client,
            llm_client=llm_client,
            fetch_citations=True,
            now=current_now,
        )
        return {
            "topic_id": topic_id,
            "paper_id": paper_id,
            "action": action,
            "refilled_paper_ids": res["added_node_ids"],
            "warnings": res["warnings"],
            "tree": res["tree"],
        }

    venue_config = load_venue_config(settings.venue_config_path)
    ts = utc_now_iso()

    with db.connection() as conn:
        topic_row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        if topic_row is None:
            raise LookupError(f"Topic not found: {topic_id}")
        node_row = conn.execute(
            "SELECT * FROM topic_tree_nodes WHERE topic_id = ? AND paper_id = ?",
            (topic_id, paper_id),
        ).fetchone()
        if node_row is None:
            raise LookupError(f"Tree node not found: {paper_id}")

        anchor_id = topic_row["anchor_paper_id"] or paper_id

        if action == "hide":
            if node_row["node_role"] == "current_anchor" or paper_id == topic_row["anchor_paper_id"]:
                raise ValueError("当前锚点论文不能隐藏，请先切换锚点")

            conn.execute(
                "UPDATE topic_tree_nodes SET status = 'hidden', updated_at = ? WHERE topic_id = ? AND paper_id = ?",
                (ts, topic_id, paper_id),
            )
            direction_for_log = (
                "question_branch"
                if node_row["direction"] == "question"
                else (node_row["direction"] if node_row["direction"] in ("backward", "forward") else "backward")
            )
            conn.execute(
                """
                INSERT INTO recommendation_logs (
                    id, topic_id, anchor_paper_id, question_id, candidate_paper_id,
                    direction, score_breakdown, reason, action, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, '{}', ?, 'skip', ?)
                """,
                (
                    new_id("rlog"),
                    topic_id,
                    anchor_id,
                    node_row["question_id"],
                    paper_id,
                    direction_for_log,
                    node_row["reason"] or "在文献树中隐藏该节点",
                    ts,
                ),
            )

            parent_id = node_row["discovered_from_paper_id"]
            node_dir = node_row["direction"]
            if refill and parent_id and node_dir in ("backward", "forward"):
                parent_row = conn.execute(
                    "SELECT * FROM papers WHERE id = ?",
                    (parent_id,),
                ).fetchone()
                if parent_row is not None:
                    ctx = _load_topic_context(conn, topic_id)
                    refill_res = _grow_direction_locally(
                        conn,
                        topic_id=topic_id,
                        source_paper=serialize_paper_row(parent_row),
                        direction=node_dir,
                        limit=1,
                        base_ctx=ctx,
                        config_store=config_store,
                        venue_config=venue_config,
                        now=current_now,
                        now_iso=ts,
                    )
                    refilled_paper_ids = refill_res["added_node_ids"]

        elif action == "restore":
            conn.execute(
                "UPDATE topic_tree_nodes SET status = 'active', updated_at = ? WHERE topic_id = ? AND paper_id = ?",
                (ts, topic_id, paper_id),
            )
            direction_for_log = (
                "question_branch"
                if node_row["direction"] == "question"
                else (node_row["direction"] if node_row["direction"] in ("backward", "forward") else "backward")
            )
            conn.execute(
                """
                INSERT INTO recommendation_logs (
                    id, topic_id, anchor_paper_id, question_id, candidate_paper_id,
                    direction, score_breakdown, reason, action, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, '{}', ?, 'accept', ?)
                """,
                (
                    new_id("rlog"),
                    topic_id,
                    anchor_id,
                    node_row["question_id"],
                    paper_id,
                    direction_for_log,
                    node_row["reason"] or "在文献树中恢复该节点",
                    ts,
                ),
            )

    tree = get_topic_tree(
        db=db,
        settings=settings,
        topic_id=topic_id,
        config_store=config_store,
    )
    return {
        "topic_id": topic_id,
        "paper_id": paper_id,
        "action": action,
        "refilled_paper_ids": refilled_paper_ids,
        "warnings": warnings,
        "tree": tree,
    }


def sync_question_branch_to_tree(
    *,
    db: Database,
    topic_id: str,
    anchor_paper_id: str,
    question_id: str,
    question_text: str | None,
    recommendations: list[dict[str, Any]],
) -> list[str]:
    """Persist question-branch recommended papers as question_leaf nodes & question_branch edges."""
    ts = utc_now_iso()
    added_ids: list[str] = []

    with db.connection() as conn:
        topic_row = conn.execute("SELECT anchor_paper_id FROM topics WHERE id = ?", (topic_id,)).fetchone()
        if topic_row is None:
            return []

        is_cur = topic_row["anchor_paper_id"] == anchor_paper_id
        _upsert_tree_node(
            conn,
            topic_id=topic_id,
            paper_id=anchor_paper_id,
            node_role="current_anchor" if is_cur else "history_anchor",
            status="active",
            direction="seed",
            reason="当前锚点论文" if is_cur else "历史锚点论文",
            now_iso=ts,
        )

        active_ids, hidden_ids = _load_tree_node_sets(conn, topic_id)
        tree_tkeys, tree_oas, tree_dois, tree_arxivs = _load_paper_identities_by_ids(
            conn,
            active_ids | hidden_ids | {anchor_paper_id},
        )
        for item in recommendations:
            paper = item.get("paper") or {}
            cand_id = paper.get("id")
            if not cand_id or cand_id == anchor_paper_id or cand_id in hidden_ids:
                continue
            if cand_id not in active_ids and _paper_matches_identity(
                paper,
                tree_tkeys,
                tree_oas,
                tree_dois,
                tree_arxivs,
            ):
                continue
            reason = item.get("reason") or (
                f"针对疑问「{question_text[:28]}」的定向拓展" if question_text else "疑问分支推荐"
            )
            created, final_status = _upsert_tree_node(
                conn,
                topic_id=topic_id,
                paper_id=cand_id,
                node_role="question_leaf",
                status="active",
                discovered_from_paper_id=anchor_paper_id,
                direction="question",
                question_id=question_id,
                reason=reason,
                recommendation_tier=item.get("recommendation_tier") or "primary",
                tier_reason=item.get("tier_reason"),
                now_iso=ts,
            )
            if final_status == "hidden":
                continue
            if created:
                added_ids.append(cand_id)
                active_ids.add(cand_id)
                ctk = normalize_title_key(paper.get("title"))
                if is_dedupable_title_key(ctk):
                    tree_tkeys.add(ctk)
                if paper.get("openalex_id"):
                    tree_oas.add(str(paper["openalex_id"]).strip())
                if paper.get("doi"):
                    tree_dois.add(str(paper["doi"]).strip().lower())
                if paper.get("arxiv_id"):
                    tree_arxivs.add(str(paper["arxiv_id"]).strip().lower())
            _upsert_tree_edge(
                conn,
                topic_id=topic_id,
                source_paper_id=anchor_paper_id,
                target_paper_id=cand_id,
                relation_type="question_branch",
                reason=reason,
                question_id=question_id,
                now_iso=ts,
            )

    return added_ids


def _ensure_topic_tree_initialized(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore,
    topic_id: str,
) -> None:
    """Lazy-initialize persistent tree for legacy topics whose current anchor has not been expanded yet."""
    with db.connection() as conn:
        topic_row = conn.execute(
            "SELECT anchor_paper_id FROM topics WHERE id = ?",
            (topic_id,),
        ).fetchone()
        if topic_row is None or not topic_row["anchor_paper_id"]:
            return
        anchor_id = topic_row["anchor_paper_id"]
        anchor_node = conn.execute(
            """
            SELECT expanded_backward, expanded_forward
            FROM topic_tree_nodes
            WHERE topic_id = ? AND paper_id = ?
            """,
            (topic_id, anchor_id),
        ).fetchone()

    needs_seed = (
        anchor_node is None
        or (int(anchor_node["expanded_backward"]) == 0 and int(anchor_node["expanded_forward"]) == 0)
    )
    if needs_seed and anchor_id:
        seed_topic_tree(
            db=db,
            settings=settings,
            config_store=config_store,
            topic_id=topic_id,
            seed_paper_id=anchor_id,
        )


def get_topic_tree(
    *,
    db: Database,
    settings: Settings,
    topic_id: str,
    include_hidden: bool = False,
    config_store: RecommenderConfigStore | None = None,
) -> dict[str, Any]:
    """Return the complete persistent DAG for a topic."""
    store = config_store or RecommenderConfigStore(settings.recommender_config_path)

    with db.connection() as conn:
        topic_row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        if topic_row is None:
            raise LookupError(f"Topic not found: {topic_id}")

    _ensure_topic_tree_initialized(
        db=db,
        settings=settings,
        config_store=store,
        topic_id=topic_id,
    )

    cache_dir = settings.resolved_cache_dir
    with db.connection() as conn:
        topic_row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        assert topic_row is not None
        topic = dict(topic_row)

        node_rows = conn.execute(
            """
            SELECT n.*,
                   p.title, p.title_zh, p.authors, p.year, p.venue, p.venue_tier, p.abstract,
                   p.arxiv_id, p.doi, p.openalex_id, p.pdf_path, p.citation_count,
                   p.role_tag, p.is_seed, p.is_favorite, p.favorited_at,
                   p.created_at AS paper_created_at
            FROM topic_tree_nodes n
            JOIN papers p ON p.id = n.paper_id
            WHERE n.topic_id = ?
            ORDER BY
                CASE n.node_role
                    WHEN 'current_anchor' THEN 0
                    WHEN 'history_anchor' THEN 1
                    WHEN 'candidate' THEN 2
                    ELSE 3
                END ASC,
                n.created_at ASC
            """,
            (topic_id,),
        ).fetchall()

        reading_rows = conn.execute(
            "SELECT * FROM reading_states WHERE topic_id = ?",
            (topic_id,),
        ).fetchall()
        reading_map = {r["paper_id"]: _serialize_reading_state(r) for r in reading_rows}

        edge_rows = conn.execute(
            """
            SELECT * FROM topic_tree_edges
            WHERE topic_id = ?
            ORDER BY created_at ASC
            """,
            (topic_id,),
        ).fetchall()

        question_rows = conn.execute(
            """
            SELECT * FROM research_questions
            WHERE topic_id = ? AND status != 'dismissed'
            ORDER BY created_at DESC
            """,
            (topic_id,),
        ).fetchall()

    hidden_count = 0
    history_anchor_count = 0
    mastered_count = 0
    candidate_count = 0
    active_nodes_count = 0

    visible_nodes: list[dict[str, Any]] = []
    visible_ids: set[str] = set()

    for row in node_rows:
        status = row["status"]
        if status == "hidden":
            hidden_count += 1
            if not include_hidden:
                continue
        else:
            active_nodes_count += 1
            if row["node_role"] == "history_anchor":
                history_anchor_count += 1
            elif row["node_role"] in ("candidate", "question_leaf"):
                candidate_count += 1

        pid = row["paper_id"]
        paper_dict = _format_paper_out(
            serialize_paper_row(
                {
                    "id": pid,
                    "title": row["title"],
                    "title_zh": row["title_zh"],
                    "authors": row["authors"],
                    "year": row["year"],
                    "venue": row["venue"],
                    "venue_tier": row["venue_tier"],
                    "abstract": row["abstract"],
                    "arxiv_id": row["arxiv_id"],
                    "doi": row["doi"],
                    "openalex_id": row["openalex_id"],
                    "pdf_path": row["pdf_path"],
                    "citation_count": row["citation_count"],
                    "role_tag": row["role_tag"],
                    "is_seed": row["is_seed"],
                    "is_favorite": row["is_favorite"],
                    "favorited_at": row["favorited_at"],
                    "created_at": row["paper_created_at"],
                }  # type: ignore[arg-type]
            )
        )
        rs = reading_map.get(pid)
        reading_status = rs["status"] if rs else None
        if status == "active" and reading_status == "mastered":
            mastered_count += 1

        has_digest, _ = _read_digest_cache_meta(cache_dir, pid)
        visible_ids.add(pid)
        visible_nodes.append(
            {
                "topic_id": row["topic_id"],
                "paper_id": pid,
                "paper": paper_dict,
                "title_zh": paper_dict.get("title_zh"),
                "node_role": row["node_role"],
                "status": status,
                "discovered_from_paper_id": row["discovered_from_paper_id"],
                "direction": row["direction"],
                "question_id": row["question_id"],
                "reason": row["reason"],
                "recommendation_tier": row["recommendation_tier"] or "primary",
                "tier_reason": row["tier_reason"],
                "root_reached": bool(row["root_reached"]),
                "frontier_reached": bool(row["frontier_reached"]),
                "expanded_backward": bool(row["expanded_backward"]),
                "expanded_forward": bool(row["expanded_forward"]),
                "reading_state": rs,
                "reading_status": reading_status,
                "is_favorite": bool(paper_dict["is_favorite"]),
                "has_pdf": bool(paper_dict["has_pdf"]),
                "has_digest": has_digest,
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )

    visible_edges = [
        {
            "topic_id": e["topic_id"],
            "source_paper_id": e["source_paper_id"],
            "target_paper_id": e["target_paper_id"],
            "relation_type": e["relation_type"],
            "reason": e["reason"],
            "question_id": e["question_id"],
            "created_at": e["created_at"],
        }
        for e in edge_rows
        if e["source_paper_id"] in visible_ids and e["target_paper_id"] in visible_ids
    ]

    questions = [dict(q) for q in question_rows]
    open_question_count = sum(1 for q in questions if q.get("status") == "open")

    return {
        "topic": topic,
        "current_anchor_id": topic.get("anchor_paper_id"),
        "nodes": visible_nodes,
        "edges": visible_edges,
        "questions": questions,
        "hidden_count": hidden_count,
        "stats": {
            "history_anchor_count": history_anchor_count,
            "total_nodes": active_nodes_count,
            "mastered_count": mastered_count,
            "candidate_count": candidate_count,
            "question_count": open_question_count,
        },
    }


def get_home_overview(
    *,
    db: Database,
    settings: Settings,
    config_store: RecommenderConfigStore | None = None,
) -> dict[str, Any]:
    """Aggregate minimal data required by the quiet Study HomeView."""
    store = config_store or RecommenderConfigStore(settings.recommender_config_path)
    cache_dir = settings.resolved_cache_dir

    with db.connection() as conn:
        topic_rows = conn.execute(
            "SELECT * FROM topics ORDER BY created_at DESC"
        ).fetchall()

    # Lazy-init trees for anchored topics that predate persistent tree tables
    for row in topic_rows:
        if row["anchor_paper_id"]:
            _ensure_topic_tree_initialized(
                db=db,
                settings=settings,
                config_store=store,
                topic_id=row["id"],
            )

    with db.connection() as conn:
        topic_rows = conn.execute(
            "SELECT * FROM topics ORDER BY created_at DESC"
        ).fetchall()
        topics_by_id = {row["id"]: dict(row) for row in topic_rows}

        # Library counts
        all_papers_count = int(conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0])
        fav_papers_count = int(
            conn.execute("SELECT COUNT(*) FROM papers WHERE is_favorite = 1").fetchone()[0]
        )

        # All reading states joined with papers & topics, ordered by most recently updated
        rs_rows = conn.execute(
            """
            SELECT rs.*, t.name AS topic_name
            FROM reading_states rs
            JOIN topics t ON t.id = rs.topic_id
            ORDER BY rs.updated_at DESC
            """
        ).fetchall()

        paper_rows = conn.execute("SELECT * FROM papers").fetchall()
        papers_by_id = {
            row["id"]: _format_paper_out(serialize_paper_row(row)) for row in paper_rows
        }

        # Tree nodes & open questions per topic
        tree_node_rows = conn.execute(
            """
            SELECT * FROM topic_tree_nodes
            WHERE status = 'active'
            ORDER BY updated_at DESC, created_at DESC
            """
        ).fetchall()

        open_q_rows = conn.execute(
            """
            SELECT topic_id, COUNT(*) AS cnt
            FROM research_questions
            WHERE status = 'open'
            GROUP BY topic_id
            """
        ).fetchall()
        open_q_map = {row["topic_id"]: int(row["cnt"]) for row in open_q_rows}

    # Build reading state lookup by (topic_id, paper_id) and latest activity timestamp per topic
    rs_by_pair: dict[tuple[str, str], dict[str, Any]] = {}
    topic_last_active: dict[str, str] = {}
    for row in rs_rows:
        tid = row["topic_id"]
        pid = row["paper_id"]
        rs_dict = _serialize_reading_state(row)
        rs_by_pair[(tid, pid)] = rs_dict
        if tid not in topic_last_active:
            topic_last_active[tid] = rs_dict["updated_at"]

    def _build_home_paper_card(
        *,
        paper: dict[str, Any],
        topic_id: str,
        reading_status: str | None,
        last_page: int = 1,
        updated_at: str | None = None,
    ) -> dict[str, Any]:
        has_digest, one_liner = _read_digest_cache_meta(cache_dir, paper["id"])
        topic_obj = topics_by_id.get(topic_id)
        return {
            "paper": paper,
            "topic_id": topic_id,
            "topic_name": topic_obj["name"] if topic_obj else "",
            "reading_status": reading_status,
            "last_page": last_page,
            "updated_at": updated_at or paper.get("created_at"),
            "has_digest": has_digest,
            "one_liner": one_liner,
        }

    # 1. Pick continue_reading: most recent active 'reading' paper -> else most recent non-deferred -> else latest topic anchor
    continue_reading: dict[str, Any] | None = None
    primary_row = None
    for row in rs_rows:
        if row["status"] == "reading" and row["paper_id"] in papers_by_id:
            primary_row = row
            break
    if primary_row is None:
        for row in rs_rows:
            if row["status"] != "deferred" and row["paper_id"] in papers_by_id:
                primary_row = row
                break
    if primary_row is None:
        for row in rs_rows:
            if row["paper_id"] in papers_by_id:
                primary_row = row
                break

    if primary_row is not None:
        continue_reading = _build_home_paper_card(
            paper=papers_by_id[primary_row["paper_id"]],
            topic_id=primary_row["topic_id"],
            reading_status=primary_row["status"],
            last_page=int(primary_row["last_page"] or 1),
            updated_at=primary_row["updated_at"],
        )
    else:
        for t in topics_by_id.values():
            aid = t.get("anchor_paper_id")
            if aid and aid in papers_by_id:
                continue_reading = _build_home_paper_card(
                    paper=papers_by_id[aid],
                    topic_id=t["id"],
                    reading_status="reading",
                    last_page=1,
                    updated_at=t.get("created_at"),
                )
                break

    # 2. Pick up to 2 recent_papers excluding continue_reading
    recent_papers: list[dict[str, Any]] = []
    seen_recent_ids: set[str] = set()
    if continue_reading is not None:
        seen_recent_ids.add(continue_reading["paper"]["id"])

    for row in rs_rows:
        pid = row["paper_id"]
        if pid in seen_recent_ids or pid not in papers_by_id:
            continue
        seen_recent_ids.add(pid)
        recent_papers.append(
            _build_home_paper_card(
                paper=papers_by_id[pid],
                topic_id=row["topic_id"],
                reading_status=row["status"],
                last_page=int(row["last_page"] or 1),
                updated_at=row["updated_at"],
            )
        )
        if len(recent_papers) >= 2:
            break

    # 3. Topic summaries with persistent tree metrics
    nodes_by_topic: dict[str, list[sqlite3.Row]] = {}
    for nrow in tree_node_rows:
        nodes_by_topic.setdefault(nrow["topic_id"], []).append(nrow)

    topic_items: list[dict[str, Any]] = []
    for tid, t in topics_by_id.items():
        if not t.get("anchor_paper_id"):
            continue
        t_nodes = nodes_by_topic.get(tid, [])
        t_node_ids = {n["paper_id"] for n in t_nodes}
        mastered_cnt = 0
        to_read_ids: set[str] = set()
        candidate_cnt = 0

        for n in t_nodes:
            pid = n["paper_id"]
            rs = rs_by_pair.get((tid, pid))
            st = rs["status"] if rs else None
            if n["node_role"] in ("candidate", "question_leaf"):
                candidate_cnt += 1
            if st == "mastered":
                mastered_cnt += 1
            elif st == "to_read" or (st is None and n["node_role"] in ("candidate", "question_leaf")):
                to_read_ids.add(pid)

        # Also count any topic reading_states explicitly marked mastered/to_read outside tree nodes
        for (rs_tid, rs_pid), rs in rs_by_pair.items():
            if rs_tid != tid or rs_pid in t_node_ids:
                continue
            if rs["status"] == "mastered":
                mastered_cnt += 1
            elif rs["status"] == "to_read":
                to_read_ids.add(rs_pid)

        topic_items.append(
            {
                "id": tid,
                "name": t["name"],
                "goal": t.get("goal"),
                "anchor_paper_id": t.get("anchor_paper_id"),
                "created_at": t["created_at"],
                "tree_node_count": len(t_nodes),
                "mastered_count": mastered_cnt,
                "to_read_count": len(to_read_ids),
                "open_question_count": open_q_map.get(tid, 0),
                "candidate_count": candidate_cnt,
                "_sort_ts": topic_last_active.get(tid) or t["created_at"],
            }
        )

    topic_items.sort(key=lambda item: item["_sort_ts"], reverse=True)
    ordered_topic_ids = [item["id"] for item in topic_items]
    for item in topic_items:
        item.pop("_sort_ts", None)

    # 4. Pick up to 3 next_suggestions prioritizing unread candidates from the active topic
    active_topic_priority: list[str] = []
    if continue_reading is not None:
        active_topic_priority.append(continue_reading["topic_id"])
    for tid in ordered_topic_ids:
        if tid not in active_topic_priority:
            active_topic_priority.append(tid)

    next_suggestions: list[dict[str, Any]] = []
    seen_sugg_ids: set[str] = set()
    if continue_reading is not None:
        seen_sugg_ids.add(continue_reading["paper"]["id"])

    for tid in active_topic_priority:
        if len(next_suggestions) >= 3:
            break
        t_nodes = nodes_by_topic.get(tid, [])
        t_obj = topics_by_id.get(tid)
        t_name = t_obj["name"] if t_obj else ""

        # Strictly prioritize unread 'primary' main-track candidates before any 'secondary' component
        scored_nodes: list[tuple[int, int, float, int, sqlite3.Row, dict[str, Any], str | None]] = []
        for n in t_nodes:
            pid = n["paper_id"]
            if pid in seen_sugg_ids or pid not in papers_by_id:
                continue
            if n["node_role"] not in ("candidate", "question_leaf"):
                continue
            rs = rs_by_pair.get((tid, pid))
            st = rs["status"] if rs else None
            if st in ("mastered", "skimmed", "deferred"):
                continue
            paper = papers_by_id[pid]
            node_tier = (n["recommendation_tier"] or "primary")
            tier_priority = 2 if node_tier == "primary" else 1
            role_priority = 2 if n["node_role"] == "candidate" else 1
            scored_nodes.append(
                (
                    tier_priority,
                    role_priority,
                    float(paper.get("venue_tier") or 0.0),
                    int(paper.get("citation_count") or 0),
                    n,
                    paper,
                    st,
                )
            )

        scored_nodes.sort(key=lambda item: (item[0], item[1], item[2], item[3]), reverse=True)
        for _, _, _, _, n, paper, st in scored_nodes:
            pid = paper["id"]
            seen_sugg_ids.add(pid)
            has_digest, _ = _read_digest_cache_meta(cache_dir, pid)
            next_suggestions.append(
                {
                    "paper": paper,
                    "topic_id": tid,
                    "topic_name": t_name,
                    "direction": n["direction"] or "forward",
                    "node_role": n["node_role"],
                    "reason": n["reason"] or "与当前脉络紧密相关的延伸文献。",
                    "recommendation_tier": n["recommendation_tier"] or "primary",
                    "tier_reason": n["tier_reason"],
                    "year": paper.get("year"),
                    "venue": paper.get("venue"),
                    "is_favorite": bool(paper.get("is_favorite", False)),
                    "reading_status": st,
                    "has_digest": has_digest,
                }
            )
            if len(next_suggestions) >= 3:
                break

    return {
        "continue_reading": continue_reading,
        "recent_papers": recent_papers,
        "next_suggestions": next_suggestions,
        "topics": topic_items,
        "library_counts": {
            "favorites": fav_papers_count,
            "all": all_papers_count,
        },
    }


def _needs_zh_translation(title: str | None) -> bool:
    cleaned = " ".join((title or "").strip().split())
    if not cleaned:
        return False
    en_words = len(_EN_WORD_RE.findall(cleaned))
    if en_words == 0:
        return False
    zh_chars = len(_ZH_CHAR_RE.findall(cleaned))
    if zh_chars >= 4 and zh_chars >= en_words * 2:
        return False
    return True


def _clean_translated_title(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = sanitize_utf8_text(raw).replace("\r", " ").replace("\n", " ")
    cleaned = " ".join(cleaned.split()).strip()
    if len(cleaned) >= 2 and (
        (cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"', "`"))
        or (cleaned.startswith("《") and cleaned.endswith("》"))
        or (cleaned.startswith("“") and cleaned.endswith("”"))
    ):
        cleaned = cleaned[1:-1].strip()
    return cleaned or None


def _parse_title_translations_payload(
    raw_text: str,
    valid_ids: set[str],
) -> dict[str, str]:
    text = raw_text.strip()
    if not text:
        return {}
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text).strip()

    parsed: Any = None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        obj_start = text.find("{")
        obj_end = text.rfind("}")
        arr_start = text.find("[")
        arr_end = text.rfind("]")
        candidates: list[str] = []
        if obj_start != -1 and obj_end > obj_start:
            candidates.append(text[obj_start : obj_end + 1])
        if arr_start != -1 and arr_end > arr_start:
            candidates.append(text[arr_start : arr_end + 1])
        for cand in candidates:
            try:
                parsed = json.loads(cand)
                break
            except json.JSONDecodeError:
                continue

    if parsed is None:
        return {}

    raw_map: dict[str, Any] = {}
    if isinstance(parsed, dict):
        inner = parsed.get("translations")
        if isinstance(inner, dict):
            raw_map = inner
        elif isinstance(inner, list):
            for entry in inner:
                if isinstance(entry, dict):
                    pid = entry.get("paper_id") or entry.get("id")
                    tzh = entry.get("title_zh") or entry.get("translation") or entry.get("zh")
                    if isinstance(pid, str):
                        raw_map[pid] = tzh
        else:
            raw_map = parsed
    elif isinstance(parsed, list):
        for entry in parsed:
            if isinstance(entry, dict):
                pid = entry.get("paper_id") or entry.get("id")
                tzh = entry.get("title_zh") or entry.get("translation") or entry.get("zh")
                if isinstance(pid, str):
                    raw_map[pid] = tzh

    out: dict[str, str] = {}
    for pid, val in raw_map.items():
        if pid not in valid_ids:
            continue
        cleaned = _clean_translated_title(val)
        if cleaned:
            out[pid] = cleaned
    return out


async def translate_topic_tree_titles(
    *,
    db: Database,
    topic_id: str,
    llm_client: LLMClient | None,
    paper_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Batch-translate missing English paper titles in a topic tree into concise Chinese
    and persist them to papers.title_zh without blocking initial tree rendering."""
    with db.connection() as conn:
        topic_row = conn.execute(
            "SELECT id FROM topics WHERE id = ?",
            (topic_id,),
        ).fetchone()
        if topic_row is None:
            raise LookupError(f"Topic not found: {topic_id}")

        params: list[Any] = [topic_id]
        sql = """
            SELECT p.id, p.title, p.title_zh
            FROM topic_tree_nodes n
            JOIN papers p ON p.id = n.paper_id
            WHERE n.topic_id = ? AND n.status = 'active'
        """
        if paper_ids:
            dedup_ids = list(dict.fromkeys(pid.strip() for pid in paper_ids if pid and pid.strip()))
            if not dedup_ids:
                return {"translations": {}, "translated_count": 0, "skipped_reason": None}
            placeholders = ",".join("?" for _ in dedup_ids)
            sql += f" AND n.paper_id IN ({placeholders})"
            params.extend(dedup_ids)
        sql += " ORDER BY n.created_at ASC"
        rows = conn.execute(sql, tuple(params)).fetchall()

    translations: dict[str, str] = {}
    pending: list[tuple[str, str]] = []

    for row in rows:
        pid = row["id"]
        existing_zh = (row["title_zh"] or "").strip()
        if existing_zh:
            translations[pid] = existing_zh
            continue
        raw_title = (row["title"] or "").strip()
        if _needs_zh_translation(raw_title):
            pending.append((pid, raw_title))

    if not pending:
        return {
            "translations": translations,
            "translated_count": 0,
            "skipped_reason": None,
        }

    has_key = False
    if llm_client is not None:
        try:
            has_key = bool(llm_client.settings_store.get().api_key.strip())
        except Exception:
            has_key = False

    if llm_client is None or not has_key:
        return {
            "translations": translations,
            "translated_count": 0,
            "skipped_reason": "未配置 API Key，暂无法批量翻译标题",
        }

    system_prompt = (
        "你是学术论文标题翻译助手。请将输入的英文学术论文标题批量翻译为简洁、准确、自然的中文学术标题。\n"
        "要求：\n"
        "1. 保留论文专有模型名与常用缩写（如 GASim、OASIS、LLM、GAT、GNN、BART、ABM、Faiss、RAG 等），"
        "例如 'GASim: A Graph-Accelerated Hybrid Framework for Social Simulation' 可译为 "
        "'GASim：面向社会模拟的图加速混合框架'。\n"
        "2. 只输出严格 JSON 对象，键为输入中的 paper_id，值为对应的中文标题字符串；不要输出任何额外说明或 Markdown。"
    )

    translated_count = 0
    skipped_reason: str | None = None

    for start in range(0, len(pending), _TRANSLATE_TITLES_BATCH_SIZE):
        batch = pending[start : start + _TRANSLATE_TITLES_BATCH_SIZE]
        batch_payload = {pid: sanitize_utf8_text(title) for pid, title in batch}
        valid_ids = {pid for pid, _ in batch}

        try:
            reply = await llm_client.chat_completion(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": json.dumps(batch_payload, ensure_ascii=False),
                    },
                ],
                temperature=0.1,
                max_tokens=2048,
                disable_thinking=True,
            )
            parsed = _parse_title_translations_payload(reply, valid_ids)
        except LLMNotConfiguredError as exc:
            skipped_reason = str(exc)
            break
        except (LLMServiceError, Exception) as exc:
            logger.warning("Batch title translation failed for topic %s: %s", topic_id, exc)
            skipped_reason = f"标题翻译暂不可用：{exc}"
            break

        if parsed:
            with db.connection() as conn:
                for pid, title_zh in parsed.items():
                    conn.execute(
                        "UPDATE papers SET title_zh = ? WHERE id = ?",
                        (title_zh, pid),
                    )
                    translations[pid] = title_zh
                    translated_count += 1

    return {
        "translations": translations,
        "translated_count": translated_count,
        "skipped_reason": skipped_reason,
    }
