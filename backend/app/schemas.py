from __future__ import annotations

from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, Field

ReadingStatus = Literal["to_read", "reading", "skimmed", "mastered", "deferred"]


class TopicCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    goal: str | None = Field(default=None, max_length=500)


class TopicSummary(BaseModel):
    id: str
    name: str
    goal: str | None = None
    anchor_paper_id: str | None = None
    created_at: str


class ReadingStateOut(BaseModel):
    topic_id: str
    paper_id: str
    status: ReadingStatus
    mastery: float | None = None
    useful: bool | None = None
    last_page: int = 1
    notes: str | None = None
    updated_at: str


class ReadingStateUpdate(BaseModel):
    status: ReadingStatus | None = None
    mastery: float | None = Field(default=None, ge=0.0, le=1.0)
    useful: bool | None = None
    last_page: int | None = Field(default=None, ge=1)
    notes: str | None = None


class PaperOut(BaseModel):
    id: str
    title: str
    title_zh: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    venue_tier: float = 0.0
    abstract: str | None = None
    arxiv_id: str | None = None
    doi: str | None = None
    openalex_id: str | None = None
    pdf_path: str | None = None
    has_pdf: bool = False
    citation_count: int = 0
    role_tag: str | None = None
    is_seed: bool = False
    is_favorite: bool = False
    favorited_at: str | None = None
    created_at: str


class FavoriteUpdateRequest(BaseModel):
    is_favorite: bool


LibraryFilter = Literal[
    "favorites",
    "all",
    "reading",
    "to_read",
    "mastered",
    "skimmed",
    "deferred",
]


class LibraryPaperItemOut(PaperOut):
    reading_state: ReadingStateOut | None = None
    has_summary: bool = False
    topic_ids: list[str] = Field(default_factory=list)


class LibraryCountsOut(BaseModel):
    favorites: int = 0
    all: int = 0
    reading: int = 0
    to_read: int = 0
    mastered: int = 0
    skimmed: int = 0
    deferred: int = 0


class LibraryResponseOut(BaseModel):
    filter: LibraryFilter
    topic_id: str | None = None
    q: str | None = None
    counts: LibraryCountsOut
    items: list[LibraryPaperItemOut] = Field(default_factory=list)


class PaperNeighborNodeOut(BaseModel):
    paper: PaperOut
    direction: Literal["backward", "forward"]
    relation_type: str
    relation_label: str
    reason: str
    reading_state: ReadingStateOut | None = None
    reading_status: ReadingStatus | None = None
    is_favorite: bool = False


class PaperNeighborsOut(BaseModel):
    paper_id: str
    paper: PaperOut
    topic_id: str | None = None
    backward: list[PaperNeighborNodeOut] = Field(default_factory=list)
    forward: list[PaperNeighborNodeOut] = Field(default_factory=list)
    total_backward: int = 0
    total_forward: int = 0


class TopicPaperOut(PaperOut):
    relation_type: str | None = None
    reason: str | None = None
    reading_state: ReadingStateOut | None = None


class CitationStats(BaseModel):
    backward_count: int = 0
    forward_count: int = 0
    total_papers: int = 0


class TopicDetailOut(BaseModel):
    topic: TopicSummary
    anchor_paper: PaperOut | None = None
    citation_stats: CitationStats
    papers: list[TopicPaperOut] = Field(default_factory=list)


class SeedImportRequest(BaseModel):
    identifier: str | None = None
    goal: str | None = None


class SeedImportResponse(BaseModel):
    topic: TopicSummary
    seed_paper: PaperOut
    citation_stats: CitationStats
    backward_papers: list[PaperOut] = Field(default_factory=list)
    forward_papers: list[PaperOut] = Field(default_factory=list)
    used_cache: bool = False
    warnings: list[str] = Field(default_factory=list)


class VenueSettingsResponse(BaseModel):
    version: str
    default_tier: float
    tiers: dict[str, float]
    venues: list[dict[str, Any]]


RecommendationDirection = Literal["backward", "forward", "question_branch"]
RecommendationTier = Literal["primary", "secondary"]
QuestionDirection = Literal["backward", "forward", "both"]
QuestionStatus = Literal["open", "answered", "dismissed"]
FeedbackAction = Literal[
    "click",
    "to_read",
    "accept",
    "skip",
    "dismiss",
    "too_hard",
    "already_read",
]


class RecommenderWeightsOut(BaseModel):
    topic_relevance: float = Field(..., ge=0.0)
    role_match: float = Field(..., ge=0.0)
    citation_strength: float = Field(..., ge=0.0)
    venue_weight: float = Field(..., ge=0.0)
    time_fit: float = Field(..., ge=0.0)


class RecommenderWeightsUpdate(BaseModel):
    topic_relevance: float | None = Field(default=None, ge=0.0)
    role_match: float | None = Field(default=None, ge=0.0)
    citation_strength: float | None = Field(default=None, ge=0.0)
    venue_weight: float | None = Field(default=None, ge=0.0)
    time_fit: float | None = Field(default=None, ge=0.0)


class RecommenderSettingsOut(BaseModel):
    weights: RecommenderWeightsOut
    frontier_window_months: int
    enable_arxiv_frontier_slot: bool
    default_limit: int
    question_branch_limit: int


class RecommenderSettingsUpdate(BaseModel):
    weights: RecommenderWeightsUpdate | None = None
    topic_relevance: float | None = Field(default=None, ge=0.0)
    role_match: float | None = Field(default=None, ge=0.0)
    citation_strength: float | None = Field(default=None, ge=0.0)
    venue_weight: float | None = Field(default=None, ge=0.0)
    time_fit: float | None = Field(default=None, ge=0.0)

    def resolved_weight_updates(self) -> dict[str, float]:
        merged: dict[str, float] = {}
        if self.weights is not None:
            for key, val in self.weights.model_dump(exclude_none=True).items():
                merged[key] = val
        for key in (
            "topic_relevance",
            "role_match",
            "citation_strength",
            "venue_weight",
            "time_fit",
        ):
            val = getattr(self, key)
            if val is not None:
                merged[key] = val
        return merged


class ResearchQuestionOut(BaseModel):
    id: str
    topic_id: str
    anchor_paper_id: str
    text: str
    quote_snippet: str | None = None
    direction: QuestionDirection | None = None
    status: QuestionStatus
    created_at: str


class ResearchQuestionCreate(BaseModel):
    text: str = Field(..., min_length=1, max_length=500)
    anchor_paper_id: str | None = None
    quote_snippet: str | None = Field(default=None, max_length=1000)
    direction: QuestionDirection = "both"
    limit: int = Field(default=3, ge=1, le=6)


class ResearchQuestionUpdate(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=500)
    quote_snippet: str | None = Field(default=None, max_length=1000)
    direction: QuestionDirection | None = None
    status: QuestionStatus | None = None


class RecommendationItemOut(BaseModel):
    paper: PaperOut
    direction: RecommendationDirection
    score: float
    score_breakdown: dict[str, Any] = Field(default_factory=dict)
    reason: str
    recommendation_tier: RecommendationTier = "primary"
    tier_reason: str | None = None
    log_id: str | None = None
    question_id: str | None = None
    is_arxiv_frontier: bool = False
    frontier_protected: bool = False
    co_citation_count: int = 0


class RecommendationLogOut(BaseModel):
    id: str
    topic_id: str
    anchor_paper_id: str
    question_id: str | None = None
    candidate_paper_id: str
    direction: str
    score_breakdown: dict[str, Any] = Field(default_factory=dict)
    reason: str | None = None
    action: str | None = None
    created_at: str


class QuestionBranchOut(BaseModel):
    question: ResearchQuestionOut
    recommendations: list[RecommendationItemOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class TopicRecommendationsResponse(BaseModel):
    topic_id: str
    anchor_paper_id: str | None = None
    anchor_paper: PaperOut | None = None
    backward: list[RecommendationItemOut] = Field(default_factory=list)
    forward: list[RecommendationItemOut] = Field(default_factory=list)
    question_branches: list[QuestionBranchOut] = Field(default_factory=list)
    logs: list[RecommendationLogOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class RecommendationFeedbackRequest(BaseModel):
    candidate_paper_id: str
    direction: RecommendationDirection
    action: FeedbackAction
    question_id: str | None = None
    log_id: str | None = None
    limit: int = Field(default=4, ge=1, le=10)
    question_limit: int = Field(default=3, ge=1, le=6)


class RecommendationFeedbackResponse(BaseModel):
    feedback_log: RecommendationLogOut
    reading_state: ReadingStateOut | None = None
    is_negative: bool
    recommendations: TopicRecommendationsResponse | None = None


class AnchorSwitchRequest(BaseModel):
    paper_id: str
    fetch_citations: bool = True
    limit: int = Field(default=4, ge=1, le=10)
    question_limit: int = Field(default=3, ge=1, le=6)


class AnchorSwitchResponse(BaseModel):
    topic: TopicSummary
    anchor_paper: PaperOut
    fetched_citations: bool = False
    citation_stats: CitationStats
    recommendations: TopicRecommendationsResponse
    warnings: list[str] = Field(default_factory=list)


class TimelineNodeOut(BaseModel):
    paper: PaperOut
    title_zh: str | None = None
    reading_state: ReadingStateOut | None = None
    relation_type: str
    score: float | None = None
    reason: str | None = None
    recommendation_tier: RecommendationTier = "primary"
    tier_reason: str | None = None
    co_citation_count: int = 0
    is_arxiv_frontier: bool = False
    frontier_protected: bool = False


class TimelineQuestionBranchOut(BaseModel):
    question: ResearchQuestionOut
    nodes: list[TimelineNodeOut] = Field(default_factory=list)


class TopicTimelineOut(BaseModel):
    topic: TopicSummary
    anchor: TimelineNodeOut | None = None
    backward: list[TimelineNodeOut] = Field(default_factory=list)
    forward: list[TimelineNodeOut] = Field(default_factory=list)
    question_branches: list[TimelineQuestionBranchOut] = Field(default_factory=list)
    status_counts: dict[str, int] = Field(default_factory=dict)
    citation_stats: CitationStats


class LLMSettingsOut(BaseModel):
    base_url: str
    model: str
    has_api_key: bool
    api_key_hint: str | None = None


class LLMSettingsUpdate(BaseModel):
    base_url: str | None = Field(default=None, max_length=500)
    model: str | None = Field(default=None, max_length=200)
    api_key: str | None = Field(default=None, max_length=500)
    clear_api_key: bool = False


class PaperPageTextOut(BaseModel):
    paper_id: str
    page: int
    page_count: int
    text: str


class PaperSummaryRequest(BaseModel):
    refresh: bool = False


class PaperSummaryOut(BaseModel):
    paper_id: str
    problem: str
    method: str
    contributions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)
    cached: bool = False
    updated_at: str


class PaperSummaryCacheOut(BaseModel):
    cached: bool = False
    summary: PaperSummaryOut | None = None


DigestSource = Literal["full_text", "abstract_only"]
DigestFigureSection = Literal["problem", "method", "results"]


class PaperFigureOut(BaseModel):
    id: str
    label: str
    page: int
    bbox: list[float] = Field(default_factory=list)
    page_width: float = 0.0
    page_height: float = 0.0
    caption: str = ""
    filename: str = ""
    width: int = 0
    height: int = 0
    url: str = ""


class PaperFiguresResponseOut(BaseModel):
    paper_id: str
    figures: list[PaperFigureOut] = Field(default_factory=list)


class DigestTextBlockOut(BaseModel):
    text: str = ""
    pages: list[int] = Field(default_factory=list)


class DigestInnovationOut(BaseModel):
    title: str = ""
    detail: str = ""
    vs_prior: str = ""
    pages: list[int] = Field(default_factory=list)


class DigestMethodStepOut(BaseModel):
    title: str = ""
    detail: str = ""
    pages: list[int] = Field(default_factory=list)


class DigestExperimentDesignOut(BaseModel):
    datasets: str = ""
    baselines: str = ""
    metrics: str = ""
    setup: str = ""
    ablation_note: str = ""
    pages: list[int] = Field(default_factory=list)


class DigestKeyResultOut(BaseModel):
    finding: str = ""
    evidence: str = ""
    pages: list[int] = Field(default_factory=list)


class DigestLimitationOut(BaseModel):
    point: str = ""
    pages: list[int] = Field(default_factory=list)


class DigestTakeawaysOut(BaseModel):
    text: str = ""
    next_focus: str = ""


class DigestFigureOut(BaseModel):
    id: str = ""
    label: str = ""
    page: int = 1
    section: DigestFigureSection = "method"
    explanation: str = ""
    focus: str = ""
    url: str = ""
    bbox: list[float] = Field(default_factory=list)
    page_width: float = 0.0
    page_height: float = 0.0
    caption: str = ""


class DigestPrerequisiteOut(BaseModel):
    concept: str = ""
    why: str = ""
    pages: list[int] = Field(default_factory=list)


class DigestFollowUpQuestionOut(BaseModel):
    question: str = ""
    direction: QuestionDirection = "both"


class PaperDigestRequest(BaseModel):
    refresh: bool = False


class PaperDigestOut(BaseModel):
    paper_id: str
    source: DigestSource
    one_liner: str = ""
    problem: DigestTextBlockOut = Field(default_factory=DigestTextBlockOut)
    innovations: list[DigestInnovationOut] = Field(default_factory=list)
    intuition: DigestTextBlockOut = Field(default_factory=DigestTextBlockOut)
    method_steps: list[DigestMethodStepOut] = Field(default_factory=list)
    experiment_design: DigestExperimentDesignOut | None = None
    key_results: list[DigestKeyResultOut] = Field(default_factory=list)
    limitations: list[DigestLimitationOut] = Field(default_factory=list)
    takeaways: DigestTakeawaysOut | None = None
    figures: list[DigestFigureOut] = Field(default_factory=list)
    prerequisites: list[DigestPrerequisiteOut] = Field(default_factory=list)
    follow_up_questions: list[DigestFollowUpQuestionOut] = Field(default_factory=list)
    generated_at: str
    cached: bool = False


class PaperDigestCacheOut(BaseModel):
    cached: bool = False
    digest: PaperDigestOut | None = None


class PaperTranslateRequest(BaseModel):
    text: str | None = Field(default=None, max_length=12000)
    page: int | None = Field(default=None, ge=1)


class PaperTranslateOut(BaseModel):
    paper_id: str
    source_text: str
    translation: str
    page: int | None = None


BilingualExportMode = Literal["side_by_side", "translated_only"]
BilingualExportState = Literal["idle", "queued", "running", "completed", "failed"]


class BilingualExportRequest(BaseModel):
    mode: BilingualExportMode = "side_by_side"
    refresh: bool = False
    max_pages: int | None = Field(default=None, ge=1, le=500)


class BilingualExportStatusOut(BaseModel):
    job_id: str | None = None
    status: BilingualExportState
    progress: int = Field(default=0, ge=0, le=100)
    current_page: int = Field(default=0, ge=0)
    total_pages: int = Field(default=0, ge=0)
    mode: BilingualExportMode = "side_by_side"
    cached: bool = False
    error: str | None = None
    warning: str | None = None
    download_url: str | None = None
    updated_at: str | None = None


class PaperAskCitationOut(BaseModel):
    page: int
    snippet: str


class PaperAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    quote_snippet: str | None = Field(default=None, max_length=4000)
    top_k: int = Field(default=4, ge=1, le=6)


class PaperAskOut(BaseModel):
    paper_id: str
    question: str
    answer: str
    citations: list[PaperAskCitationOut] = Field(default_factory=list)


class AuthStatusOut(BaseModel):
    initialized: bool
    authenticated: bool
    passcode_enabled: bool
    display_name: str | None = None
    email: str | None = None


class AuthSetupRequest(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=100)
    email: str | None = Field(default=None, max_length=200)
    passcode: str | None = Field(default=None, max_length=128)


class AuthLoginRequest(BaseModel):
    passcode: str | None = Field(default=None, max_length=128)
    display_name: str | None = Field(default=None, max_length=100)
    email: str | None = Field(default=None, max_length=200)


class AuthProfileUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=100)
    email: str | None = Field(default=None, max_length=200)
    passcode: str | None = Field(default=None, max_length=128)
    disable_passcode: bool = False
    current_passcode: str | None = Field(default=None, max_length=128)


TreeNodeRole = Literal["current_anchor", "history_anchor", "candidate", "question_leaf"]
TreeNodeStatus = Literal["active", "hidden"]
TreeNodeDirection = Literal["seed", "backward", "forward", "question"]
TreeExpandDirection = Literal["backward", "forward", "both"]
TreeNodeAction = Literal["set_anchor", "hide", "restore"]


class TopicTreeNodeOut(BaseModel):
    topic_id: str
    paper_id: str
    paper: PaperOut
    title_zh: str | None = None
    node_role: TreeNodeRole
    status: TreeNodeStatus
    discovered_from_paper_id: str | None = None
    direction: TreeNodeDirection | None = None
    question_id: str | None = None
    reason: str | None = None
    recommendation_tier: RecommendationTier = "primary"
    tier_reason: str | None = None
    root_reached: bool = False
    frontier_reached: bool = False
    expanded_backward: bool = False
    expanded_forward: bool = False
    reading_state: ReadingStateOut | None = None
    reading_status: ReadingStatus | None = None
    is_favorite: bool = False
    has_pdf: bool = False
    has_digest: bool = False
    created_at: str
    updated_at: str


class TopicTreeEdgeOut(BaseModel):
    topic_id: str
    source_paper_id: str
    target_paper_id: str
    relation_type: str
    reason: str | None = None
    question_id: str | None = None
    created_at: str


class TopicTreeStatsOut(BaseModel):
    history_anchor_count: int = 0
    total_nodes: int = 0
    mastered_count: int = 0
    candidate_count: int = 0
    question_count: int = 0


class TopicTreeOut(BaseModel):
    topic: TopicSummary
    current_anchor_id: str | None = None
    nodes: list[TopicTreeNodeOut] = Field(default_factory=list)
    edges: list[TopicTreeEdgeOut] = Field(default_factory=list)
    questions: list[ResearchQuestionOut] = Field(default_factory=list)
    hidden_count: int = 0
    stats: TopicTreeStatsOut


class TreeExpandRequest(BaseModel):
    paper_id: str
    direction: TreeExpandDirection = "both"
    limit: int = Field(default=3, ge=1, le=10)


class TreeExpandResponseOut(BaseModel):
    topic_id: str
    paper_id: str
    direction: TreeExpandDirection
    added_node_ids: list[str] = Field(default_factory=list)
    added_edges_count: int = 0
    root_reached: bool = False
    frontier_reached: bool = False
    warnings: list[str] = Field(default_factory=list)
    tree: TopicTreeOut


class TreeNodeActionRequest(BaseModel):
    paper_id: str
    action: TreeNodeAction
    refill: bool = Field(
        default=True,
        validation_alias=AliasChoices("refill", "backfill"),
    )


class TreeNodeActionResponseOut(BaseModel):
    topic_id: str
    paper_id: str
    action: TreeNodeAction
    refilled_paper_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    tree: TopicTreeOut


class TreeTranslateTitlesRequest(BaseModel):
    paper_ids: list[str] | None = None


class TreeTranslateTitlesResponseOut(BaseModel):
    translations: dict[str, str] = Field(default_factory=dict)
    translated_count: int = 0
    skipped_reason: str | None = None


class HomeContinuePaperOut(BaseModel):
    paper: PaperOut
    topic_id: str
    topic_name: str
    reading_status: ReadingStatus | None = None
    last_page: int = 1
    updated_at: str | None = None
    has_digest: bool = False
    one_liner: str | None = None


class HomeSuggestionItemOut(BaseModel):
    paper: PaperOut
    topic_id: str
    topic_name: str
    direction: str
    node_role: TreeNodeRole
    reason: str
    recommendation_tier: RecommendationTier = "primary"
    tier_reason: str | None = None
    year: int | None = None
    venue: str | None = None
    is_favorite: bool = False
    reading_status: ReadingStatus | None = None
    has_digest: bool = False


class HomeTopicItemOut(BaseModel):
    id: str
    name: str
    goal: str | None = None
    anchor_paper_id: str | None = None
    created_at: str
    tree_node_count: int = 0
    mastered_count: int = 0
    to_read_count: int = 0
    open_question_count: int = 0
    candidate_count: int = 0


class HomeLibraryCountsOut(BaseModel):
    favorites: int = 0
    all: int = 0


class HomeOverviewOut(BaseModel):
    continue_reading: HomeContinuePaperOut | None = None
    recent_papers: list[HomeContinuePaperOut] = Field(default_factory=list)
    next_suggestions: list[HomeSuggestionItemOut] = Field(default_factory=list)
    topics: list[HomeTopicItemOut] = Field(default_factory=list)
    library_counts: HomeLibraryCountsOut
