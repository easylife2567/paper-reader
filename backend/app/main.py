from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
import mimetypes
from pathlib import Path
from typing import Any, Callable

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
import httpx

from app.clients.academic import AcademicAPIError, AcademicClient
from app.config import Settings, get_settings
from app.db import Database, new_id, serialize_paper_row, utc_now_iso
from app.llm import LLMClient, LLMNotConfiguredError, LLMServiceError, LLMSettingsStore
from app.recommender_config import RecommenderConfigStore
from app.schemas import (
    AnchorSwitchRequest,
    AnchorSwitchResponse,
    AuthLoginRequest,
    AuthProfileUpdateRequest,
    AuthSetupRequest,
    AuthStatusOut,
    BilingualExportMode,
    BilingualExportRequest,
    BilingualExportStatusOut,
    CitationStats,
    FavoriteUpdateRequest,
    HomeOverviewOut,
    LLMSettingsOut,
    LLMSettingsUpdate,
    LibraryFilter,
    LibraryResponseOut,
    PaperAskOut,
    PaperAskRequest,
    PaperDigestCacheOut,
    PaperDigestOut,
    PaperDigestRequest,
    PaperFiguresResponseOut,
    PaperNeighborsOut,
    PaperOut,
    PaperPageTextOut,
    PaperSummaryCacheOut,
    PaperSummaryOut,
    PaperSummaryRequest,
    PaperTranslateOut,
    PaperTranslateRequest,
    QuestionBranchOut,
    ReadingStateOut,
    ReadingStateUpdate,
    RecommendationFeedbackRequest,
    RecommendationFeedbackResponse,
    RecommenderSettingsOut,
    RecommenderSettingsUpdate,
    ResearchQuestionCreate,
    ResearchQuestionUpdate,
    SeedImportResponse,
    TopicCreate,
    TopicDetailOut,
    TopicPaperOut,
    TopicRecommendationsResponse,
    TopicSummary,
    TopicTimelineOut,
    TopicTreeOut,
    TreeExpandRequest,
    TreeExpandResponseOut,
    TreeNodeActionRequest,
    TreeNodeActionResponseOut,
    TreeTranslateTitlesRequest,
    TreeTranslateTitlesResponseOut,
    VenueSettingsResponse,
)
from app.services.ai_service import (
    ask_paper_question,
    generate_paper_summary,
    get_cached_paper_summary,
    translate_paper_content,
)
from app.services.digest_service import (
    generate_paper_digest,
    get_cached_paper_digest,
)
from app.services.figure_extract import (
    get_or_extract_paper_figures,
    resolve_paper_figure_file,
)
from app.services.auth_service import (
    SESSION_COOKIE_NAME,
    SESSION_HEADER_NAME,
    SESSION_TTL_SECONDS,
    AuthError,
    AuthService,
)
from app.services.bilingual_export_service import (
    BilingualExportService,
    TranslateBatchFn,
)
from app.services.library_service import (
    get_library,
    get_paper_neighbors,
    set_paper_favorite,
)
from app.services.pdf_service import (
    PDFDownloadError,
    fetch_arxiv_paper_pdf,
    get_paper_page_text,
    save_uploaded_paper_pdf,
)
from app.services.recommendation_service import (
    create_question_branch,
    get_topic_recommendations,
    get_topic_timeline,
    list_topic_questions,
    record_recommendation_feedback,
    switch_topic_anchor,
    update_question_branch,
)
from app.services.seed_service import import_seed_paper
from app.services.tree_service import (
    apply_tree_node_action,
    expand_tree_node,
    get_home_overview,
    get_topic_tree,
    translate_topic_tree_titles,
)
from app.venues import load_venue_config


def _serialize_paper_out(row_dict: dict[str, Any]) -> dict[str, Any]:
    pdf_path = row_dict.get("pdf_path")
    return {
        **row_dict,
        "has_pdf": bool(pdf_path and Path(pdf_path).exists()),
    }


def _serialize_reading_state(row: Any) -> dict[str, Any]:
    data = dict(row)
    if data.get("useful") is not None:
        data["useful"] = bool(data["useful"])
    return data


def create_app(
    *,
    settings: Settings | None = None,
    academic_client: AcademicClient | None = None,
    recommender_config_store: RecommenderConfigStore | None = None,
    llm_settings_store: LLMSettingsStore | None = None,
    llm_client: LLMClient | None = None,
    auth_service: AuthService | None = None,
    pdf_download_transport: httpx.AsyncBaseTransport | None = None,
    bilingual_translate_fn: TranslateBatchFn | None = None,
    now_provider: Callable[[], datetime] | None = None,
) -> FastAPI:
    app_settings = settings or get_settings()
    database = Database(app_settings.db_path)
    client = academic_client or AcademicClient(
        timeout=app_settings.http_timeout_seconds,
        mailto=app_settings.openalex_mailto,
    )
    rec_store = recommender_config_store or RecommenderConfigStore(
        app_settings.recommender_config_path
    )
    llm_store = llm_settings_store or LLMSettingsStore(
        app_settings.resolved_llm_settings_path
    )
    llm = llm_client or LLMClient(
        llm_store,
        timeout=max(app_settings.http_timeout_seconds, 45.0),
    )
    auth = auth_service or AuthService(app_settings.resolved_profile_path)
    export_service = BilingualExportService(
        db=database,
        settings=app_settings,
        llm_client=llm,
        translate_fn=bilingual_translate_fn,
    )
    clock = now_provider or (lambda: datetime.now(timezone.utc))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        database.init()
        app_settings.pdf_dir.mkdir(parents=True, exist_ok=True)
        app_settings.resolved_cache_dir.mkdir(parents=True, exist_ok=True)
        app_settings.resolved_exports_dir.mkdir(parents=True, exist_ok=True)
        try:
            yield
        finally:
            await export_service.shutdown()

    app = FastAPI(title="PaperReader API", version="0.3.0", lifespan=lifespan)
    app.state.settings = app_settings
    app.state.db = database
    app.state.academic_client = client
    app.state.recommender_config = rec_store
    app.state.llm_settings_store = llm_store
    app.state.llm_client = llm
    app.state.auth_service = auth
    app.state.bilingual_export_service = export_service
    app.state.pdf_download_transport = pdf_download_transport
    app.state.now_provider = clock

    @app.middleware("http")
    async def local_passcode_guard(request: Request, call_next: Callable[..., Any]):
        path = request.url.path
        if (
            request.method != "OPTIONS"
            and path.startswith("/api/")
            and path != "/api/health"
            and not path.startswith("/api/auth/")
        ):
            svc: AuthService = app.state.auth_service
            if svc.is_passcode_required() and not svc.is_request_authenticated(request):
                return JSONResponse(status_code=401, content={"detail": "请先登录"})
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[SESSION_HEADER_NAME],
    )

    def get_db() -> Database:
        return app.state.db

    def get_app_settings() -> Settings:
        return app.state.settings

    def get_client() -> AcademicClient:
        return app.state.academic_client

    def get_rec_store() -> RecommenderConfigStore:
        return app.state.recommender_config

    def get_llm_store() -> LLMSettingsStore:
        return app.state.llm_settings_store

    def get_llm_client() -> LLMClient:
        return app.state.llm_client

    def get_auth_service() -> AuthService:
        return app.state.auth_service

    def get_bilingual_export_service() -> BilingualExportService:
        return app.state.bilingual_export_service

    def get_pdf_transport() -> httpx.AsyncBaseTransport | None:
        return app.state.pdf_download_transport

    def get_now() -> datetime:
        return app.state.now_provider()

    def _attach_session_cookie(response: Response, token: str) -> None:
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            path="/",
            max_age=SESSION_TTL_SECONDS,
        )
        response.headers[SESSION_HEADER_NAME] = token

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "paperreader"}

    @app.get("/api/auth/status", response_model=AuthStatusOut)
    def get_auth_status(
        request: Request,
        svc: AuthService = Depends(get_auth_service),
    ) -> dict[str, Any]:
        return svc.get_status(request)

    @app.post("/api/auth/setup", response_model=AuthStatusOut)
    def post_auth_setup(
        payload: AuthSetupRequest,
        response: Response,
        svc: AuthService = Depends(get_auth_service),
    ) -> dict[str, Any]:
        try:
            status_out, token = svc.setup(
                display_name=payload.display_name,
                email=payload.email,
                passcode=payload.passcode,
            )
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        _attach_session_cookie(response, token)
        return status_out

    @app.post("/api/auth/login", response_model=AuthStatusOut)
    def post_auth_login(
        response: Response,
        payload: AuthLoginRequest | None = None,
        svc: AuthService = Depends(get_auth_service),
    ) -> dict[str, Any]:
        req = payload or AuthLoginRequest()
        try:
            status_out, token = svc.login(
                passcode=req.passcode,
                display_name=req.display_name,
                email=req.email,
                email_provided="email" in req.model_fields_set,
            )
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        _attach_session_cookie(response, token)
        return status_out

    @app.post("/api/auth/logout", response_model=AuthStatusOut)
    def post_auth_logout(
        request: Request,
        response: Response,
        svc: AuthService = Depends(get_auth_service),
    ) -> dict[str, Any]:
        status_out = svc.logout(request)
        response.delete_cookie(key=SESSION_COOKIE_NAME, path="/", samesite="lax")
        return status_out

    @app.put("/api/auth/profile", response_model=AuthStatusOut)
    def put_auth_profile(
        payload: AuthProfileUpdateRequest,
        request: Request,
        svc: AuthService = Depends(get_auth_service),
    ) -> dict[str, Any]:
        try:
            return svc.update_profile(
                request=request,
                display_name=payload.display_name,
                email=payload.email,
                email_provided="email" in payload.model_fields_set,
                passcode=payload.passcode,
                passcode_provided="passcode" in payload.model_fields_set,
                disable_passcode=payload.disable_passcode,
                current_passcode=payload.current_passcode,
            )
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @app.get("/api/settings/venues", response_model=VenueSettingsResponse)
    def get_venue_settings(cfg: Settings = Depends(get_app_settings)) -> dict[str, Any]:
        return load_venue_config(cfg.venue_config_path)

    @app.get("/api/settings/recommender", response_model=RecommenderSettingsOut)
    def get_recommender_settings(
        store: RecommenderConfigStore = Depends(get_rec_store),
    ) -> dict[str, Any]:
        return store.get().to_dict()

    @app.put("/api/settings/recommender", response_model=RecommenderSettingsOut)
    def update_recommender_settings(
        payload: RecommenderSettingsUpdate,
        store: RecommenderConfigStore = Depends(get_rec_store),
    ) -> dict[str, Any]:
        updates = payload.resolved_weight_updates()
        if not updates:
            raise HTTPException(status_code=400, detail="At least one weight field must be provided")
        try:
            updated = store.update_weights(updates)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return updated.to_dict()

    @app.get("/api/settings/llm", response_model=LLMSettingsOut)
    def get_llm_settings(
        store: LLMSettingsStore = Depends(get_llm_store),
    ) -> dict[str, Any]:
        return store.get().to_public_dict()

    @app.put("/api/settings/llm", response_model=LLMSettingsOut)
    def update_llm_settings(
        payload: LLMSettingsUpdate,
        store: LLMSettingsStore = Depends(get_llm_store),
    ) -> dict[str, Any]:
        updated = store.update(
            base_url=payload.base_url,
            model=payload.model,
            api_key=payload.api_key,
            clear_api_key=payload.clear_api_key,
        )
        return updated.to_public_dict()

    @app.get("/api/topics", response_model=list[TopicSummary])
    def list_topics(db: Database = Depends(get_db)) -> list[dict[str, Any]]:
        with db.connection() as conn:
            rows = conn.execute("SELECT * FROM topics ORDER BY created_at DESC").fetchall()
        return [dict(row) for row in rows]

    @app.post("/api/topics", response_model=TopicSummary, status_code=201)
    def create_topic(payload: TopicCreate, db: Database = Depends(get_db)) -> dict[str, Any]:
        topic_id = new_id("top")
        created_at = utc_now_iso()
        goal = payload.goal.strip() if payload.goal and payload.goal.strip() else None
        with db.connection() as conn:
            conn.execute(
                "INSERT INTO topics (id, name, goal, anchor_paper_id, created_at) VALUES (?, ?, ?, NULL, ?)",
                (topic_id, payload.name.strip(), goal, created_at),
            )
            row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        assert row is not None
        return dict(row)

    @app.get("/api/topics/{topic_id}", response_model=TopicDetailOut)
    def get_topic_detail(topic_id: str, db: Database = Depends(get_db)) -> dict[str, Any]:
        with db.connection() as conn:
            topic_row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
            if topic_row is None:
                raise HTTPException(status_code=404, detail="Topic not found")

            topic = dict(topic_row)
            anchor_id = topic.get("anchor_paper_id")
            anchor_paper: dict[str, Any] | None = None
            papers: list[dict[str, Any]] = []
            backward_count = 0
            forward_count = 0

            reading_rows = conn.execute(
                "SELECT * FROM reading_states WHERE topic_id = ?",
                (topic_id,),
            ).fetchall()
            reading_map = {row["paper_id"]: _serialize_reading_state(row) for row in reading_rows}

            if anchor_id:
                anchor_row = conn.execute("SELECT * FROM papers WHERE id = ?", (anchor_id,)).fetchone()
                if anchor_row:
                    anchor_paper = _serialize_paper_out(serialize_paper_row(anchor_row))
                    papers.append(
                        {
                            **anchor_paper,
                            "relation_type": "seed",
                            "reason": "当前锚点论文",
                            "reading_state": reading_map.get(anchor_id),
                        }
                    )

                edge_rows = conn.execute(
                    """
                    SELECT e.relation_type, e.reason, p.*
                    FROM citation_edges e
                    JOIN papers p ON p.id = e.target_paper_id
                    WHERE e.source_paper_id = ?
                    ORDER BY p.citation_count DESC, COALESCE(p.year, 0) DESC
                    """,
                    (anchor_id,),
                ).fetchall()

                seen_ids = {anchor_id}
                for row in edge_rows:
                    rel = row["relation_type"]
                    if rel in ("backward_prereq", "survey"):
                        backward_count += 1
                    elif rel == "forward_advance":
                        forward_count += 1

                    paper_dict = _serialize_paper_out(serialize_paper_row(row))
                    if paper_dict["id"] not in seen_ids:
                        seen_ids.add(paper_dict["id"])
                        papers.append(
                            {
                                **paper_dict,
                                "relation_type": rel,
                                "reason": row["reason"],
                                "reading_state": reading_map.get(paper_dict["id"]),
                            }
                        )

        return {
            "topic": topic,
            "anchor_paper": anchor_paper,
            "citation_stats": CitationStats(
                backward_count=backward_count,
                forward_count=forward_count,
                total_papers=len(papers),
            ).model_dump(),
            "papers": papers,
        }

    @app.post("/api/topics/{topic_id}/seed", response_model=SeedImportResponse)
    async def import_topic_seed(
        topic_id: str,
        request: Request,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        store: RecommenderConfigStore = Depends(get_rec_store),
        academic: AcademicClient = Depends(get_client),
        llm: LLMClient = Depends(get_llm_client),
    ) -> dict[str, Any]:
        content_type = (request.headers.get("content-type") or "").lower()
        identifier: str | None = None
        goal: str | None = None
        pdf_bytes: bytes | None = None
        pdf_filename: str | None = None

        if content_type.startswith("application/json"):
            try:
                body = await request.json()
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc
            if not isinstance(body, dict):
                raise HTTPException(status_code=400, detail="JSON payload must be an object")
            identifier = body.get("identifier")
            goal = body.get("goal")
        elif content_type.startswith("multipart/form-data") or content_type.startswith(
            "application/x-www-form-urlencoded"
        ):
            form = await request.form()
            raw_identifier = form.get("identifier")
            raw_goal = form.get("goal")
            identifier = str(raw_identifier) if raw_identifier is not None else None
            goal = str(raw_goal) if raw_goal is not None else None
            upload = form.get("file")
            if upload is not None and hasattr(upload, "read"):
                pdf_bytes = await upload.read()
                pdf_filename = getattr(upload, "filename", None)
                if not pdf_bytes:
                    pdf_bytes = None
        else:
            raise HTTPException(
                status_code=415,
                detail="Unsupported content type; expected application/json or multipart/form-data",
            )

        try:
            return await import_seed_paper(
                db=db,
                settings=cfg,
                academic_client=academic,
                topic_id=topic_id,
                identifier=identifier,
                goal=goal,
                pdf_bytes=pdf_bytes,
                pdf_filename=pdf_filename,
                config_store=store,
                llm_client=llm,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except AcademicAPIError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/papers/{paper_id}", response_model=PaperOut)
    def get_paper(paper_id: str, db: Database = Depends(get_db)) -> dict[str, Any]:
        with db.connection() as conn:
            row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Paper not found")
        return _serialize_paper_out(serialize_paper_row(row))

    @app.put("/api/papers/{paper_id}/favorite", response_model=PaperOut)
    def put_paper_favorite(
        paper_id: str,
        payload: FavoriteUpdateRequest,
        db: Database = Depends(get_db),
    ) -> dict[str, Any]:
        try:
            return set_paper_favorite(
                db=db,
                paper_id=paper_id,
                is_favorite=payload.is_favorite,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/papers/{paper_id}/neighbors", response_model=PaperNeighborsOut)
    def fetch_paper_neighbors(
        paper_id: str,
        limit: int = Query(default=4, ge=1, le=10),
        topic_id: str | None = Query(default=None),
        db: Database = Depends(get_db),
    ) -> dict[str, Any]:
        try:
            return get_paper_neighbors(
                db=db,
                paper_id=paper_id,
                limit=limit,
                topic_id=topic_id,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/library", response_model=LibraryResponseOut)
    def fetch_library(
        filter: LibraryFilter = Query(default="favorites"),
        topic_id: str | None = Query(default=None),
        q: str | None = Query(default=None),
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
    ) -> dict[str, Any]:
        try:
            return get_library(
                db=db,
                settings=cfg,
                filter_key=filter,
                topic_id=topic_id,
                q=q,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/papers/{paper_id}/pdf")
    def get_paper_pdf(paper_id: str, db: Database = Depends(get_db)) -> FileResponse:
        with db.connection() as conn:
            row = conn.execute("SELECT title, pdf_path FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Paper not found")
        pdf_path = row["pdf_path"]
        if not pdf_path or not Path(pdf_path).is_file():
            raise HTTPException(status_code=404, detail="PDF file not available for this paper")
        return FileResponse(
            path=pdf_path,
            media_type="application/pdf",
            filename=f"{paper_id}.pdf",
        )

    @app.post("/api/papers/{paper_id}/pdf", response_model=PaperOut)
    async def upload_paper_pdf(
        paper_id: str,
        file: UploadFile = File(...),
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
    ) -> dict[str, Any]:
        pdf_bytes = await file.read()
        try:
            return save_uploaded_paper_pdf(
                db=db,
                settings=cfg,
                paper_id=paper_id,
                pdf_bytes=pdf_bytes,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/papers/{paper_id}/fetch-pdf", response_model=PaperOut)
    async def fetch_paper_pdf_from_arxiv(
        paper_id: str,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        transport: httpx.AsyncBaseTransport | None = Depends(get_pdf_transport),
    ) -> dict[str, Any]:
        try:
            return await fetch_arxiv_paper_pdf(
                db=db,
                settings=cfg,
                paper_id=paper_id,
                transport=transport,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PDFDownloadError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/papers/{paper_id}/page-text", response_model=PaperPageTextOut)
    def fetch_paper_page_text(
        paper_id: str,
        page: int = Query(default=1, ge=1),
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
    ) -> dict[str, Any]:
        try:
            return get_paper_page_text(
                db=db,
                settings=cfg,
                paper_id=paper_id,
                page=page,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/papers/{paper_id}/summary", response_model=PaperSummaryCacheOut)
    def get_paper_summary(
        paper_id: str,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
    ) -> dict[str, Any]:
        try:
            return get_cached_paper_summary(
                db=db,
                settings=cfg,
                paper_id=paper_id,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/papers/{paper_id}/summary", response_model=PaperSummaryOut)
    async def post_paper_summary(
        paper_id: str,
        payload: PaperSummaryRequest | None = None,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        llm: LLMClient = Depends(get_llm_client),
    ) -> dict[str, Any]:
        req = payload or PaperSummaryRequest()
        try:
            return await generate_paper_summary(
                db=db,
                settings=cfg,
                llm_client=llm,
                paper_id=paper_id,
                refresh=req.refresh,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except LLMNotConfiguredError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LLMServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/papers/{paper_id}/figures", response_model=PaperFiguresResponseOut)
    def get_paper_figures(
        paper_id: str,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
    ) -> dict[str, Any]:
        try:
            return get_or_extract_paper_figures(
                db=db,
                settings=cfg,
                paper_id=paper_id,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/papers/{paper_id}/figures/{figure_id}")
    def get_paper_figure_image(
        paper_id: str,
        figure_id: str,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
    ) -> FileResponse:
        try:
            figure_file = resolve_paper_figure_file(
                db=db,
                settings=cfg,
                paper_id=paper_id,
                figure_id=figure_id,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return FileResponse(
            path=str(figure_file),
            media_type="image/png",
            filename=f"{figure_id}.png",
        )

    @app.get("/api/papers/{paper_id}/digest", response_model=PaperDigestCacheOut)
    def get_paper_digest(
        paper_id: str,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
    ) -> dict[str, Any]:
        try:
            return get_cached_paper_digest(
                db=db,
                settings=cfg,
                paper_id=paper_id,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/papers/{paper_id}/digest", response_model=PaperDigestOut)
    async def post_paper_digest(
        paper_id: str,
        payload: PaperDigestRequest | None = None,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        llm: LLMClient = Depends(get_llm_client),
    ) -> dict[str, Any]:
        req = payload or PaperDigestRequest()
        try:
            return await generate_paper_digest(
                db=db,
                settings=cfg,
                llm_client=llm,
                paper_id=paper_id,
                refresh=req.refresh,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except LLMNotConfiguredError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LLMServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/papers/{paper_id}/translate", response_model=PaperTranslateOut)
    async def post_paper_translate(
        paper_id: str,
        payload: PaperTranslateRequest,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        llm: LLMClient = Depends(get_llm_client),
    ) -> dict[str, Any]:
        try:
            return await translate_paper_content(
                db=db,
                settings=cfg,
                llm_client=llm,
                paper_id=paper_id,
                text=payload.text,
                page=payload.page,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LLMNotConfiguredError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LLMServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post(
        "/api/papers/{paper_id}/export-bilingual",
        response_model=BilingualExportStatusOut,
    )
    async def post_paper_export_bilingual(
        paper_id: str,
        payload: BilingualExportRequest | None = None,
        svc: BilingualExportService = Depends(get_bilingual_export_service),
    ) -> dict[str, Any]:
        req = payload or BilingualExportRequest()
        try:
            return await svc.start_export(
                paper_id=paper_id,
                mode=req.mode,
                refresh=req.refresh,
                max_pages=req.max_pages,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LLMNotConfiguredError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get(
        "/api/papers/{paper_id}/export-bilingual/status",
        response_model=BilingualExportStatusOut,
    )
    def get_paper_export_bilingual_status(
        paper_id: str,
        mode: BilingualExportMode = Query(default="side_by_side"),
        svc: BilingualExportService = Depends(get_bilingual_export_service),
    ) -> dict[str, Any]:
        try:
            return svc.get_status(paper_id=paper_id, mode=mode)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/papers/{paper_id}/export-bilingual/download")
    def download_paper_export_bilingual(
        paper_id: str,
        mode: BilingualExportMode = Query(default="side_by_side"),
        svc: BilingualExportService = Depends(get_bilingual_export_service),
    ) -> FileResponse:
        try:
            pdf_file, filename = svc.get_download_info(paper_id=paper_id, mode=mode)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return FileResponse(
            path=str(pdf_file),
            media_type="application/pdf",
            filename=filename,
        )

    @app.post("/api/papers/{paper_id}/ask", response_model=PaperAskOut)
    async def post_paper_ask(
        paper_id: str,
        payload: PaperAskRequest,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        llm: LLMClient = Depends(get_llm_client),
    ) -> dict[str, Any]:
        try:
            return await ask_paper_question(
                db=db,
                settings=cfg,
                llm_client=llm,
                paper_id=paper_id,
                question=payload.question,
                quote_snippet=payload.quote_snippet,
                top_k=payload.top_k,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LLMNotConfiguredError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LLMServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.put("/api/topics/{topic_id}/papers/{paper_id}/state", response_model=ReadingStateOut)
    def update_reading_state(
        topic_id: str,
        paper_id: str,
        payload: ReadingStateUpdate,
        db: Database = Depends(get_db),
    ) -> dict[str, Any]:
        with db.connection() as conn:
            topic = conn.execute("SELECT id FROM topics WHERE id = ?", (topic_id,)).fetchone()
            if topic is None:
                raise HTTPException(status_code=404, detail="Topic not found")
            paper = conn.execute("SELECT id FROM papers WHERE id = ?", (paper_id,)).fetchone()
            if paper is None:
                raise HTTPException(status_code=404, detail="Paper not found")

            existing = conn.execute(
                "SELECT * FROM reading_states WHERE topic_id = ? AND paper_id = ?",
                (topic_id, paper_id),
            ).fetchone()
            existing_dict = dict(existing) if existing else {}

            status = payload.status if payload.status is not None else existing_dict.get("status", "to_read")
            mastery = payload.mastery if payload.mastery is not None else existing_dict.get("mastery")
            if payload.useful is not None:
                useful_db: int | None = 1 if payload.useful else 0
            else:
                useful_db = existing_dict.get("useful")
            last_page = (
                payload.last_page
                if payload.last_page is not None
                else int(existing_dict.get("last_page") or 1)
            )
            notes = payload.notes if payload.notes is not None else existing_dict.get("notes")
            updated_at = utc_now_iso()

            conn.execute(
                """
                INSERT INTO reading_states (
                    topic_id, paper_id, status, mastery, useful, last_page, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(topic_id, paper_id) DO UPDATE SET
                    status = excluded.status,
                    mastery = excluded.mastery,
                    useful = excluded.useful,
                    last_page = excluded.last_page,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
                """,
                (topic_id, paper_id, status, mastery, useful_db, last_page, notes, updated_at),
            )
            row = conn.execute(
                "SELECT * FROM reading_states WHERE topic_id = ? AND paper_id = ?",
                (topic_id, paper_id),
            ).fetchone()
        assert row is not None
        return _serialize_reading_state(row)

    @app.get("/api/topics/{topic_id}/recommendations", response_model=TopicRecommendationsResponse)
    async def fetch_topic_recommendations(
        topic_id: str,
        limit: int = Query(default=4, ge=1, le=10),
        question_limit: int = Query(default=3, ge=1, le=6),
        include_logs: bool = Query(default=True),
        enrich_frontier: bool = Query(default=True),
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        store: RecommenderConfigStore = Depends(get_rec_store),
        academic: AcademicClient = Depends(get_client),
        llm: LLMClient = Depends(get_llm_client),
        now: datetime = Depends(get_now),
    ) -> dict[str, Any]:
        try:
            return await get_topic_recommendations(
                db=db,
                settings=cfg,
                config_store=store,
                topic_id=topic_id,
                academic_client=academic,
                llm_client=llm,
                limit=limit,
                question_limit=question_limit,
                include_logs=include_logs,
                write_logs=True,
                enrich_frontier=enrich_frontier,
                now=now,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post(
        "/api/topics/{topic_id}/recommendations/feedback",
        response_model=RecommendationFeedbackResponse,
    )
    async def post_recommendation_feedback(
        topic_id: str,
        payload: RecommendationFeedbackRequest,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        store: RecommenderConfigStore = Depends(get_rec_store),
        academic: AcademicClient = Depends(get_client),
        llm: LLMClient = Depends(get_llm_client),
        now: datetime = Depends(get_now),
    ) -> dict[str, Any]:
        try:
            return await record_recommendation_feedback(
                db=db,
                settings=cfg,
                config_store=store,
                topic_id=topic_id,
                candidate_paper_id=payload.candidate_paper_id,
                direction=payload.direction,
                action=payload.action,
                academic_client=academic,
                llm_client=llm,
                question_id=payload.question_id,
                log_id=payload.log_id,
                limit=payload.limit,
                question_limit=payload.question_limit,
                now=now,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/topics/{topic_id}/questions", response_model=list[QuestionBranchOut])
    def get_topic_questions(
        topic_id: str,
        anchor_paper_id: str | None = Query(default=None),
        status: str | None = Query(default=None),
        include_recommendations: bool = Query(default=True),
        limit: int = Query(default=3, ge=1, le=6),
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        store: RecommenderConfigStore = Depends(get_rec_store),
        now: datetime = Depends(get_now),
    ) -> list[dict[str, Any]]:
        try:
            return list_topic_questions(
                db=db,
                settings=cfg,
                config_store=store,
                topic_id=topic_id,
                anchor_paper_id=anchor_paper_id,
                status=status,
                include_recommendations=include_recommendations,
                limit=limit,
                now=now,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post(
        "/api/topics/{topic_id}/questions",
        response_model=QuestionBranchOut,
        status_code=201,
    )
    async def post_topic_question(
        topic_id: str,
        payload: ResearchQuestionCreate,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        store: RecommenderConfigStore = Depends(get_rec_store),
        academic: AcademicClient = Depends(get_client),
        llm: LLMClient = Depends(get_llm_client),
        now: datetime = Depends(get_now),
    ) -> dict[str, Any]:
        try:
            return await create_question_branch(
                db=db,
                settings=cfg,
                config_store=store,
                topic_id=topic_id,
                text=payload.text,
                academic_client=academic,
                llm_client=llm,
                anchor_paper_id=payload.anchor_paper_id,
                quote_snippet=payload.quote_snippet,
                direction=payload.direction,
                limit=payload.limit,
                now=now,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch(
        "/api/topics/{topic_id}/questions/{question_id}",
        response_model=QuestionBranchOut,
    )
    def patch_topic_question(
        topic_id: str,
        question_id: str,
        payload: ResearchQuestionUpdate,
        limit: int = Query(default=3, ge=1, le=6),
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        store: RecommenderConfigStore = Depends(get_rec_store),
        now: datetime = Depends(get_now),
    ) -> dict[str, Any]:
        try:
            return update_question_branch(
                db=db,
                settings=cfg,
                config_store=store,
                topic_id=topic_id,
                question_id=question_id,
                text=payload.text,
                quote_snippet=payload.quote_snippet,
                direction=payload.direction,
                status=payload.status,
                limit=limit,
                now=now,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/topics/{topic_id}/anchor", response_model=AnchorSwitchResponse)
    async def post_switch_anchor(
        topic_id: str,
        payload: AnchorSwitchRequest,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        store: RecommenderConfigStore = Depends(get_rec_store),
        academic: AcademicClient = Depends(get_client),
        llm: LLMClient = Depends(get_llm_client),
        now: datetime = Depends(get_now),
    ) -> dict[str, Any]:
        try:
            return await switch_topic_anchor(
                db=db,
                settings=cfg,
                config_store=store,
                topic_id=topic_id,
                paper_id=payload.paper_id,
                academic_client=academic,
                llm_client=llm,
                fetch_citations=payload.fetch_citations,
                limit=payload.limit,
                question_limit=payload.question_limit,
                now=now,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/topics/{topic_id}/timeline", response_model=TopicTimelineOut)
    def fetch_topic_timeline(
        topic_id: str,
        limit: int = Query(default=5, ge=1, le=10),
        question_limit: int = Query(default=3, ge=1, le=6),
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        store: RecommenderConfigStore = Depends(get_rec_store),
        now: datetime = Depends(get_now),
    ) -> dict[str, Any]:
        try:
            return get_topic_timeline(
                db=db,
                settings=cfg,
                config_store=store,
                topic_id=topic_id,
                limit=limit,
                question_limit=question_limit,
                now=now,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/home", response_model=HomeOverviewOut)
    def fetch_home_overview(
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        store: RecommenderConfigStore = Depends(get_rec_store),
    ) -> dict[str, Any]:
        return get_home_overview(
            db=db,
            settings=cfg,
            config_store=store,
        )

    @app.get("/api/topics/{topic_id}/tree", response_model=TopicTreeOut)
    def fetch_topic_tree(
        topic_id: str,
        include_hidden: bool = Query(default=False),
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        store: RecommenderConfigStore = Depends(get_rec_store),
    ) -> dict[str, Any]:
        try:
            return get_topic_tree(
                db=db,
                settings=cfg,
                topic_id=topic_id,
                include_hidden=include_hidden,
                config_store=store,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/topics/{topic_id}/tree/expand", response_model=TreeExpandResponseOut)
    async def post_expand_topic_tree(
        topic_id: str,
        payload: TreeExpandRequest,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        store: RecommenderConfigStore = Depends(get_rec_store),
        academic: AcademicClient = Depends(get_client),
        llm: LLMClient = Depends(get_llm_client),
        now: datetime = Depends(get_now),
    ) -> dict[str, Any]:
        try:
            return await expand_tree_node(
                db=db,
                settings=cfg,
                config_store=store,
                topic_id=topic_id,
                paper_id=payload.paper_id,
                direction=payload.direction,
                limit=payload.limit,
                academic_client=academic,
                llm_client=llm,
                now=now,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/topics/{topic_id}/tree/node-action", response_model=TreeNodeActionResponseOut)
    async def post_topic_tree_node_action(
        topic_id: str,
        payload: TreeNodeActionRequest,
        db: Database = Depends(get_db),
        cfg: Settings = Depends(get_app_settings),
        store: RecommenderConfigStore = Depends(get_rec_store),
        academic: AcademicClient = Depends(get_client),
        llm: LLMClient = Depends(get_llm_client),
        now: datetime = Depends(get_now),
    ) -> dict[str, Any]:
        try:
            return await apply_tree_node_action(
                db=db,
                settings=cfg,
                config_store=store,
                topic_id=topic_id,
                paper_id=payload.paper_id,
                action=payload.action,
                refill=payload.refill,
                academic_client=academic,
                llm_client=llm,
                now=now,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(
        "/api/topics/{topic_id}/tree/translate-titles",
        response_model=TreeTranslateTitlesResponseOut,
    )
    async def post_translate_topic_tree_titles(
        topic_id: str,
        payload: TreeTranslateTitlesRequest | None = None,
        db: Database = Depends(get_db),
        llm: LLMClient = Depends(get_llm_client),
    ) -> dict[str, Any]:
        req = payload or TreeTranslateTitlesRequest()
        try:
            return await translate_topic_tree_titles(
                db=db,
                topic_id=topic_id,
                llm_client=llm,
                paper_ids=req.paper_ids,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    if app_settings.static_dir is not None and app_settings.static_dir.is_dir():
        static_root = app_settings.static_dir.resolve()
        index_file = static_root / "index.html"
        mimetypes.add_type("application/javascript", ".mjs")
        mimetypes.add_type("application/wasm", ".wasm")

        def _serve_spa_path(full_path: str) -> FileResponse:
            cleaned = full_path.lstrip("/")
            if cleaned == "api" or cleaned.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not Found")

            if cleaned:
                candidate = (static_root / cleaned).resolve()
                if not candidate.is_relative_to(static_root):
                    raise HTTPException(status_code=404, detail="Not Found")
                if candidate.is_file():
                    return FileResponse(candidate)

            if index_file.is_file():
                return FileResponse(index_file, media_type="text/html")
            raise HTTPException(status_code=404, detail="Frontend bundle not found")

        @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
        def serve_spa_root() -> FileResponse:
            return _serve_spa_path("")

        @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
        def serve_spa_fallback(full_path: str) -> FileResponse:
            return _serve_spa_path(full_path)

    return app


app = create_app()
