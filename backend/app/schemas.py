from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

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
    created_at: str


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
