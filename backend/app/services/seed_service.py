from __future__ import annotations

from datetime import datetime, timezone
import re
from pathlib import Path
from typing import Any

from app.clients.academic import AcademicAPIError, AcademicClient, ExternalPaper
from app.config import Settings
from app.db import (
    Database,
    new_id,
    serialize_paper_row,
    upsert_citation_edge,
    upsert_paper,
    utc_now_iso,
)
from app.identifiers import is_dedupable_title_key, normalize_title_key, parse_identifier
from app.llm import LLMClient
from app.pdf_extract import extract_pdf_hints
from app.recommender_config import RecommenderConfigStore
from app.services.intent_service import resolve_topic_intent
from app.venues import load_venue_config, resolve_venue_tier

_SURVEY_RE = re.compile(r"\b(?:survey|review|tutorial|overview)\b", re.IGNORECASE)


def _is_survey_title(title: str | None) -> bool:
    return bool(title and _SURVEY_RE.search(title))


def _format_paper_out(paper: dict[str, Any]) -> dict[str, Any]:
    return {
        **paper,
        "has_pdf": bool(paper.get("pdf_path") and Path(paper["pdf_path"]).exists()),
    }


def _external_to_record(
    ext: ExternalPaper,
    *,
    is_seed: bool = False,
    role_tag: str | None = None,
    pdf_path: str | None = None,
    venue_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    tier = resolve_venue_tier(ext.venue, ext.source_metrics, config=venue_config)
    return {
        "title": ext.title,
        "authors": ext.authors,
        "year": ext.year,
        "venue": ext.venue,
        "venue_tier": tier,
        "abstract": ext.abstract,
        "arxiv_id": ext.arxiv_id,
        "doi": ext.doi,
        "openalex_id": ext.openalex_id,
        "pdf_path": pdf_path,
        "citation_count": ext.citation_count,
        "role_tag": role_tag,
        "is_seed": is_seed,
    }


async def import_seed_paper(
    *,
    db: Database,
    settings: Settings,
    academic_client: AcademicClient,
    topic_id: str,
    identifier: str | None = None,
    goal: str | None = None,
    pdf_bytes: bytes | None = None,
    pdf_filename: str | None = None,
    config_store: RecommenderConfigStore | None = None,
    llm_client: LLMClient | None = None,
) -> dict[str, Any]:
    warnings: list[str] = []

    with db.connection() as conn:
        topic_row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        if topic_row is None:
            raise LookupError(f"Topic not found: {topic_id}")

    parsed_id = parse_identifier(identifier)
    pdf_hint = extract_pdf_hints(pdf_bytes, filename=pdf_filename) if pdf_bytes else None

    if not pdf_bytes and parsed_id.kind == "unknown":
        raise ValueError("请提供有效的 PDF 文件、arXiv ID/链接或 DOI")

    arxiv_id = parsed_id.arxiv_id or (pdf_hint.arxiv_id if pdf_hint else None)
    doi = parsed_id.doi or (pdf_hint.doi if pdf_hint else None)
    hint_title = pdf_hint.title if pdf_hint else None

    external_seed: ExternalPaper | None = None
    external_offline = False
    try:
        external_seed = await academic_client.resolve_paper(
            arxiv_id=arxiv_id,
            doi=doi,
            title=hint_title,
        )
    except AcademicAPIError as exc:
        if pdf_bytes:
            external_offline = True
            warnings.append(f"在线元数据补全暂不可用，已使用本地 PDF 信息导入：{exc}")
        else:
            raise

    venue_config = load_venue_config(settings.venue_config_path)

    if external_seed is None:
        if not pdf_bytes:
            raise LookupError("未能从 OpenAlex 或 arXiv 找到该论文，请检查输入的 arXiv ID / DOI")
        fallback_title = hint_title or (Path(pdf_filename).stem if pdf_filename else "未命名种子论文")
        fallback_venue = (pdf_hint.venue if pdf_hint else None) or ("arXiv" if arxiv_id else None)
        fallback_year = pdf_hint.year if pdf_hint else None
        seed_record: dict[str, Any] = {
            "title": fallback_title,
            "authors": [],
            "year": fallback_year,
            "venue": fallback_venue,
            "venue_tier": resolve_venue_tier(fallback_venue, config=venue_config),
            "abstract": None,
            "arxiv_id": arxiv_id,
            "doi": doi,
            "openalex_id": None,
            "citation_count": 0,
            "role_tag": "seed",
            "is_seed": True,
        }
    else:
        seed_record = _external_to_record(
            external_seed,
            is_seed=True,
            role_tag="seed",
            venue_config=venue_config,
        )
        if not seed_record.get("venue") and pdf_hint and pdf_hint.venue:
            seed_record["venue"] = pdf_hint.venue
            seed_record["venue_tier"] = resolve_venue_tier(
                pdf_hint.venue,
                external_seed.source_metrics,
                config=venue_config,
            )
        if seed_record.get("year") is None and pdf_hint and pdf_hint.year:
            seed_record["year"] = pdf_hint.year
        if not seed_record.get("arxiv_id") and arxiv_id:
            seed_record["arxiv_id"] = arxiv_id
        if not seed_record.get("doi") and doi:
            seed_record["doi"] = doi

    # Save paper record first to get stable paper_id, then persist PDF if uploaded
    with db.connection() as conn:
        seed_paper = upsert_paper(conn, seed_record)
        paper_id = seed_paper["id"]

        if pdf_bytes:
            settings.pdf_dir.mkdir(parents=True, exist_ok=True)
            pdf_target = settings.pdf_dir / f"{paper_id}.pdf"
            pdf_target.write_bytes(pdf_bytes)
            conn.execute(
                "UPDATE papers SET pdf_path = ? WHERE id = ?",
                (str(pdf_target), paper_id),
            )
            seed_paper["pdf_path"] = str(pdf_target)

        # Update topic anchor and optional goal
        cleaned_goal = goal.strip() if goal and goal.strip() else None
        if cleaned_goal is not None:
            conn.execute(
                "UPDATE topics SET anchor_paper_id = ?, goal = ? WHERE id = ?",
                (paper_id, cleaned_goal, topic_id),
            )
        else:
            conn.execute(
                "UPDATE topics SET anchor_paper_id = ? WHERE id = ?",
                (paper_id, topic_id),
            )

        # Ensure initial reading state for seed paper
        conn.execute(
            """
            INSERT INTO reading_states (topic_id, paper_id, status, last_page, updated_at)
            VALUES (?, ?, 'reading', 1, ?)
            ON CONFLICT(topic_id, paper_id) DO NOTHING
            """,
            (topic_id, paper_id, utc_now_iso()),
        )

        # Check whether local SQLite already has cached citation edges for this seed
        cached_edge_count = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM citation_edges
            WHERE source_paper_id = ?
              AND relation_type IN ('backward_prereq', 'survey', 'forward_advance')
            """,
            (paper_id,),
        ).fetchone()["cnt"]
        effective_goal_row = conn.execute(
            "SELECT goal FROM topics WHERE id = ?",
            (topic_id,),
        ).fetchone()
        effective_goal = effective_goal_row["goal"] if effective_goal_row is not None else cleaned_goal

    used_cache = cached_edge_count > 0
    if not used_cache and external_seed and external_seed.openalex_id:
        limit = settings.max_citations_per_side
        ref_limit = max(limit, 50)
        backward_ext: list[ExternalPaper] = []
        forward_ext: list[ExternalPaper] = []

        if external_seed.referenced_works:
            try:
                backward_ext = await academic_client.fetch_references(
                    external_seed.referenced_works,
                    limit=ref_limit,
                )
            except AcademicAPIError as exc:
                warnings.append(f"往回参考文献拉取失败：{exc}")

        try:
            forward_ext = await academic_client.fetch_citations(
                external_seed.openalex_id,
                limit=limit,
            )
        except AcademicAPIError as exc:
            warnings.append(f"往后被引文献拉取失败：{exc}")

        seed_title_key = normalize_title_key(seed_paper.get("title"))
        with db.connection() as conn:
            for ref in backward_ext:
                ref_key = normalize_title_key(ref.title)
                if is_dedupable_title_key(seed_title_key) and ref_key == seed_title_key:
                    continue
                is_survey = _is_survey_title(ref.title)
                rel = "survey" if is_survey else "backward_prereq"
                ref_row = upsert_paper(
                    conn,
                    _external_to_record(
                        ref,
                        role_tag="survey" if is_survey else "prerequisite",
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
                    reason="种子论文参考文献（综述）" if is_survey else "种子论文参考文献",
                )

            for cit in forward_ext:
                cit_key = normalize_title_key(cit.title)
                if is_dedupable_title_key(seed_title_key) and cit_key == seed_title_key:
                    continue
                cit_row = upsert_paper(
                    conn,
                    _external_to_record(cit, role_tag="followup", venue_config=venue_config),
                )
                if cit_row["id"] == paper_id:
                    continue
                upsert_citation_edge(
                    conn,
                    source_paper_id=paper_id,
                    target_paper_id=cit_row["id"],
                    relation_type="forward_advance",
                    reason="引用了种子论文的后续工作",
                )

    # Resolve structured IntentProfile (cached per topic) and run Channel B main-track retrieval
    # when importing a fresh seed or when citation graph is empty (cold start on newly published papers).
    intent_profile = await resolve_topic_intent(
        db=db,
        topic_id=topic_id,
        goal=effective_goal,
        anchor_paper=seed_paper,
        llm_client=llm_client,
    )
    if intent_profile and not used_cache and not external_offline:
        from app.services.recommendation_service import enrich_intent_candidates

        await enrich_intent_candidates(
            db=db,
            academic_client=academic_client,
            venue_config=venue_config,
            anchor_paper=seed_paper,
            intent_profile=intent_profile,
            direction="both",
            now=datetime.now(timezone.utc),
            limit=4,
            warnings=warnings,
        )

    # Read back final state consistently from SQLite
    with db.connection() as conn:
        topic_row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        seed_row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        backward_rows = conn.execute(
            """
            SELECT p.*
            FROM citation_edges e
            JOIN papers p ON p.id = e.target_paper_id
            WHERE e.source_paper_id = ?
              AND e.relation_type IN ('backward_prereq', 'survey')
            ORDER BY p.citation_count DESC, COALESCE(p.year, 0) DESC
            """,
            (paper_id,),
        ).fetchall()
        forward_rows = conn.execute(
            """
            SELECT p.*
            FROM citation_edges e
            JOIN papers p ON p.id = e.target_paper_id
            WHERE e.source_paper_id = ?
              AND e.relation_type = 'forward_advance'
            ORDER BY p.citation_count DESC, COALESCE(p.year, 0) DESC
            """,
            (paper_id,),
        ).fetchall()

    assert topic_row is not None and seed_row is not None
    backward_papers = [_format_paper_out(serialize_paper_row(r)) for r in backward_rows]
    forward_papers = [_format_paper_out(serialize_paper_row(r)) for r in forward_rows]

    # Sync seed and curated local frontier into persistent growing DAG tree
    from app.services.tree_service import seed_topic_tree

    seed_topic_tree(
        db=db,
        settings=settings,
        config_store=config_store or RecommenderConfigStore(settings.recommender_config_path),
        topic_id=topic_id,
        seed_paper_id=paper_id,
        intent_profile=intent_profile,
    )

    return {
        "topic": dict(topic_row),
        "seed_paper": _format_paper_out(serialize_paper_row(seed_row)),
        "citation_stats": {
            "backward_count": len(backward_papers),
            "forward_count": len(forward_papers),
            "total_papers": 1 + len(backward_papers) + len(forward_papers),
        },
        "backward_papers": backward_papers,
        "forward_papers": forward_papers,
        "used_cache": used_cache,
        "warnings": warnings,
    }
