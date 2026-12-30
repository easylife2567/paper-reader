from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

from app.identifiers import (
    extract_arxiv_id,
    extract_doi,
    is_dedupable_title_key,
    normalize_title_key,
)

OPENALEX_BASE = "https://api.openalex.org"
ARXIV_API_URL = "https://export.arxiv.org/api/query"
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}


class AcademicAPIError(RuntimeError):
    """Raised when an upstream academic API call fails."""


@dataclass
class ExternalPaper:
    title: str
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    source_metrics: dict[str, Any] | None = None
    abstract: str | None = None
    arxiv_id: str | None = None
    doi: str | None = None
    openalex_id: str | None = None
    citation_count: int = 0
    referenced_works: list[str] = field(default_factory=list)


def normalize_openalex_id(raw_id: str | None) -> str | None:
    if not raw_id:
        return None
    cleaned = raw_id.strip()
    if cleaned.startswith("https://openalex.org/"):
        cleaned = cleaned.removeprefix("https://openalex.org/")
    elif cleaned.startswith("http://openalex.org/"):
        cleaned = cleaned.removeprefix("http://openalex.org/")
    return cleaned or None


def reconstruct_abstract(inverted_index: dict[str, list[int]] | None) -> str | None:
    if not inverted_index or not isinstance(inverted_index, dict):
        return None
    positioned: list[tuple[int, str]] = []
    for word, positions in inverted_index.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int):
                positioned.append((pos, word))
    if not positioned:
        return None
    positioned.sort(key=lambda item: item[0])
    return " ".join(word for _, word in positioned).strip() or None


def _normalize_title_tokens(title: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+", normalize_title_key(title))
    return {tok for tok in tokens if len(tok) > 1}


def _sanitize_title_query(title: str) -> str:
    cleaned = " ".join(title.split()).strip()
    # Replace colons/quotes/brackets/slashes so OpenAlex & arXiv query parsers don't misread field operators
    sanitized = re.sub(r"[:;\"'()\[\]{}|/\\]+", " ", cleaned)
    return " ".join(sanitized.split()).strip()


def _title_match_score(a: str, b: str) -> float:
    ka = normalize_title_key(a)
    kb = normalize_title_key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    compact_a = ka.replace(" ", "")
    compact_b = kb.replace(" ", "")
    if is_dedupable_title_key(compact_a) and compact_a == compact_b:
        return 0.99

    ta = _normalize_title_tokens(a)
    tb = _normalize_title_tokens(b)
    if not ta or not tb:
        return 0.0
    overlap = len(ta & tb)
    jaccard = overlap / len(ta | tb)
    if jaccard >= 0.72:
        return jaccard
    min_len = min(len(ta), len(tb))
    if min_len >= 5 and (overlap / min_len) >= 0.9 and jaccard >= 0.68:
        return jaccard
    return 0.0


def _titles_match(a: str, b: str) -> bool:
    return _title_match_score(a, b) > 0.0


def parse_openalex_work(work: dict[str, Any]) -> ExternalPaper | None:
    title = (work.get("display_name") or work.get("title") or "").strip()
    if not title:
        return None

    authors: list[str] = []
    for authorship in work.get("authorships") or []:
        author_obj = authorship.get("author") or {}
        name = (author_obj.get("display_name") or "").strip()
        if name:
            authors.append(name)

    primary_loc = work.get("primary_location") or {}
    primary_source = primary_loc.get("source") or {}
    venue = (primary_source.get("display_name") or "").strip() or None
    source_metrics = primary_source.get("summary_stats")

    if not venue:
        for loc in work.get("locations") or []:
            src = (loc or {}).get("source") or {}
            name = (src.get("display_name") or "").strip()
            if name:
                venue = name
                if not source_metrics:
                    source_metrics = src.get("summary_stats")
                break

    ids = work.get("ids") or {}
    doi = extract_doi(work.get("doi") or ids.get("doi"))

    arxiv_id = extract_arxiv_id(ids.get("arxiv"))
    if not arxiv_id and doi:
        arxiv_id = extract_arxiv_id(doi)
    if not arxiv_id:
        for loc in work.get("locations") or []:
            url = (loc or {}).get("landing_page_url") or (loc or {}).get("pdf_url") or ""
            arxiv_id = extract_arxiv_id(url)
            if arxiv_id:
                break

    referenced_works = [
        short_id
        for raw_ref in (work.get("referenced_works") or [])
        if (short_id := normalize_openalex_id(raw_ref)) is not None
    ]

    return ExternalPaper(
        title=title,
        authors=authors,
        year=work.get("publication_year"),
        venue=venue,
        source_metrics=source_metrics if isinstance(source_metrics, dict) else None,
        abstract=reconstruct_abstract(work.get("abstract_inverted_index")),
        arxiv_id=arxiv_id,
        doi=doi,
        openalex_id=normalize_openalex_id(work.get("id")),
        citation_count=int(work.get("cited_by_count") or 0),
        referenced_works=referenced_works,
    )


def parse_arxiv_atom_entries(xml_text: str) -> list[ExternalPaper]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise AcademicAPIError(f"Failed to parse arXiv XML response: {exc}") from exc

    papers: list[ExternalPaper] = []
    for entry in root.findall("atom:entry", ATOM_NS):
        raw_title = (entry.findtext("atom:title", default="", namespaces=ATOM_NS) or "").strip()
        title = " ".join(raw_title.split())
        if not title or title.lower() == "error":
            continue

        authors = [
            " ".join((author.findtext("atom:name", default="", namespaces=ATOM_NS) or "").split())
            for author in entry.findall("atom:author", ATOM_NS)
        ]
        authors = [a for a in authors if a]

        raw_summary = (entry.findtext("atom:summary", default="", namespaces=ATOM_NS) or "").strip()
        abstract = " ".join(raw_summary.split()) or None

        published = (entry.findtext("atom:published", default="", namespaces=ATOM_NS) or "").strip()
        year: int | None = None
        if len(published) >= 4 and published[:4].isdigit():
            year = int(published[:4])

        entry_id = entry.findtext("atom:id", default="", namespaces=ATOM_NS) or ""
        arxiv_id = extract_arxiv_id(entry_id)

        doi: str | None = None
        for child in entry:
            if child.tag.endswith("doi") and child.text:
                doi = extract_doi(child.text)
                if doi:
                    break

        papers.append(
            ExternalPaper(
                title=title,
                authors=authors,
                year=year,
                venue="arXiv",
                abstract=abstract,
                arxiv_id=arxiv_id,
                doi=doi,
                citation_count=0,
            )
        )
    return papers


def parse_arxiv_atom(xml_text: str) -> ExternalPaper | None:
    entries = parse_arxiv_atom_entries(xml_text)
    return entries[0] if entries else None


class AcademicClient:
    def __init__(
        self,
        *,
        timeout: float = 15.0,
        mailto: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.timeout = timeout
        self.mailto = mailto
        self.transport = transport

    def _build_client(self) -> httpx.AsyncClient:
        headers = {"User-Agent": "PaperReader/0.1 (local-academic-reader)"}
        return httpx.AsyncClient(
            timeout=self.timeout,
            headers=headers,
            transport=self.transport,
            follow_redirects=True,
        )

    def _openalex_params(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if self.mailto:
            params["mailto"] = self.mailto
        if extra:
            params.update(extra)
        return params

    async def _get_json(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        try:
            async with self._build_client() as client:
                resp = await client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise AcademicAPIError(f"Network error calling {url}: {exc}") from exc

        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise AcademicAPIError(f"Upstream HTTP {resp.status_code} for {url}")
        try:
            return resp.json()
        except ValueError as exc:
            raise AcademicAPIError(f"Invalid JSON response from {url}") from exc

    async def fetch_openalex_by_id(self, openalex_id: str) -> ExternalPaper | None:
        short_id = normalize_openalex_id(openalex_id)
        if not short_id:
            return None
        data = await self._get_json(
            f"{OPENALEX_BASE}/works/{short_id}",
            params=self._openalex_params(),
        )
        return parse_openalex_work(data) if data else None

    async def fetch_openalex_by_doi(self, doi: str) -> ExternalPaper | None:
        encoded = quote(f"https://doi.org/{doi}", safe=":/")
        data = await self._get_json(
            f"{OPENALEX_BASE}/works/{encoded}",
            params=self._openalex_params(),
        )
        return parse_openalex_work(data) if data else None

    async def fetch_openalex_by_arxiv(self, arxiv_id: str) -> ExternalPaper | None:
        # OpenAlex indexes arXiv papers under DataCite DOI 10.48550/arXiv.<id>
        paper = await self.fetch_openalex_by_doi(f"10.48550/arXiv.{arxiv_id}")
        if paper:
            if not paper.arxiv_id:
                paper.arxiv_id = arxiv_id
            return paper

        data = await self._get_json(
            f"{OPENALEX_BASE}/works",
            params=self._openalex_params(
                {"filter": f"locations.landing_page_url:https://arxiv.org/abs/{arxiv_id}", "per-page": 1}
            ),
        )
        results = (data or {}).get("results") or []
        if results:
            parsed = parse_openalex_work(results[0])
            if parsed and not parsed.arxiv_id:
                parsed.arxiv_id = arxiv_id
            return parsed
        return None

    async def fetch_arxiv_metadata(self, arxiv_id: str) -> ExternalPaper | None:
        try:
            async with self._build_client() as client:
                resp = await client.get(ARXIV_API_URL, params={"id_list": arxiv_id})
        except httpx.HTTPError as exc:
            raise AcademicAPIError(f"Network error calling arXiv API: {exc}") from exc

        if resp.status_code >= 400:
            raise AcademicAPIError(f"arXiv API returned HTTP {resp.status_code}")

        parsed = parse_arxiv_atom(resp.text)
        if parsed and not parsed.arxiv_id:
            parsed.arxiv_id = arxiv_id
        return parsed

    async def search_openalex_by_title(self, title: str) -> ExternalPaper | None:
        cleaned = " ".join(title.split()).strip()
        query = _sanitize_title_query(cleaned)
        if len(query) < 6:
            return None
        data = await self._get_json(
            f"{OPENALEX_BASE}/works",
            params=self._openalex_params({"search": query, "per-page": 5}),
        )
        best_paper: ExternalPaper | None = None
        best_score = 0.0
        for item in (data or {}).get("results") or []:
            parsed = parse_openalex_work(item)
            if not parsed:
                continue
            score = _title_match_score(cleaned, parsed.title)
            if score > best_score:
                best_score = score
                best_paper = parsed
        return best_paper

    async def search_arxiv_by_title(self, title: str) -> ExternalPaper | None:
        cleaned = " ".join(title.split()).strip()
        query = _sanitize_title_query(cleaned)
        if len(query) < 6:
            return None

        for search_expr in (f'ti:"{query}"', f"all:{query}"):
            try:
                async with self._build_client() as client:
                    resp = await client.get(
                        ARXIV_API_URL,
                        params={
                            "search_query": search_expr,
                            "start": 0,
                            "max_results": 5,
                            "sortBy": "relevance",
                            "sortOrder": "descending",
                        },
                    )
            except httpx.HTTPError as exc:
                raise AcademicAPIError(f"Network error calling arXiv search API: {exc}") from exc

            if resp.status_code >= 400:
                raise AcademicAPIError(f"arXiv search API returned HTTP {resp.status_code}")

            best_paper: ExternalPaper | None = None
            best_score = 0.0
            for entry in parse_arxiv_atom_entries(resp.text):
                score = _title_match_score(cleaned, entry.title)
                if score > best_score:
                    best_score = score
                    best_paper = entry
            if best_paper is not None:
                return best_paper
        return None

    async def resolve_paper(
        self,
        *,
        arxiv_id: str | None = None,
        doi: str | None = None,
        title: str | None = None,
    ) -> ExternalPaper | None:
        oa_paper: ExternalPaper | None = None
        arxiv_paper: ExternalPaper | None = None

        if doi:
            oa_paper = await self.fetch_openalex_by_doi(doi)
            if not arxiv_id and oa_paper and oa_paper.arxiv_id:
                arxiv_id = oa_paper.arxiv_id

        if not oa_paper and arxiv_id:
            oa_paper = await self.fetch_openalex_by_arxiv(arxiv_id)

        if arxiv_id and (oa_paper is None or not oa_paper.abstract or not oa_paper.authors):
            try:
                arxiv_paper = await self.fetch_arxiv_metadata(arxiv_id)
            except AcademicAPIError:
                if oa_paper is None:
                    raise

        if oa_paper is None and arxiv_paper is not None:
            # Try linking arXiv paper back to OpenAlex via DOI or title so we can fetch citations
            if arxiv_paper.doi:
                try:
                    oa_paper = await self.fetch_openalex_by_doi(arxiv_paper.doi)
                except AcademicAPIError:
                    oa_paper = None
            if oa_paper is None:
                try:
                    oa_paper = await self.search_openalex_by_title(arxiv_paper.title)
                except AcademicAPIError:
                    oa_paper = None

        if oa_paper is None and title and not arxiv_paper:
            first_error: AcademicAPIError | None = None
            try:
                oa_paper = await self.search_openalex_by_title(title)
            except AcademicAPIError as exc:
                first_error = exc

            if oa_paper is None:
                try:
                    arxiv_paper = await self.search_arxiv_by_title(title)
                except AcademicAPIError:
                    if first_error is not None:
                        raise first_error
                    raise
                if arxiv_paper is not None:
                    if arxiv_paper.doi:
                        try:
                            oa_paper = await self.fetch_openalex_by_doi(arxiv_paper.doi)
                        except AcademicAPIError:
                            oa_paper = None
                    if oa_paper is None and arxiv_paper.arxiv_id:
                        try:
                            oa_paper = await self.fetch_openalex_by_arxiv(arxiv_paper.arxiv_id)
                        except AcademicAPIError:
                            oa_paper = None
                elif first_error is not None:
                    raise first_error

        if oa_paper and arxiv_paper:
            return ExternalPaper(
                title=oa_paper.title or arxiv_paper.title,
                authors=oa_paper.authors or arxiv_paper.authors,
                year=oa_paper.year or arxiv_paper.year,
                venue=oa_paper.venue or arxiv_paper.venue,
                source_metrics=oa_paper.source_metrics,
                abstract=oa_paper.abstract or arxiv_paper.abstract,
                arxiv_id=oa_paper.arxiv_id or arxiv_paper.arxiv_id or arxiv_id,
                doi=oa_paper.doi or arxiv_paper.doi or doi,
                openalex_id=oa_paper.openalex_id,
                citation_count=oa_paper.citation_count,
                referenced_works=oa_paper.referenced_works,
            )

        return oa_paper or arxiv_paper

    async def fetch_references(
        self,
        referenced_work_ids: list[str],
        *,
        limit: int = 25,
    ) -> list[ExternalPaper]:
        short_ids = [
            short
            for raw in referenced_work_ids
            if (short := normalize_openalex_id(raw)) is not None
        ]
        if not short_ids or limit <= 0:
            return []

        # OpenAlex pipe filter comfortably supports up to 50 IDs per request
        batch_ids = short_ids[: max(limit * 2, 50)][:50]
        data = await self._get_json(
            f"{OPENALEX_BASE}/works",
            params=self._openalex_params(
                {
                    "filter": f"openalex_id:{'|'.join(batch_ids)}",
                    "per-page": min(limit, 50),
                    "sort": "cited_by_count:desc",
                }
            ),
        )
        results: list[ExternalPaper] = []
        for item in (data or {}).get("results") or []:
            parsed = parse_openalex_work(item)
            if parsed:
                results.append(parsed)
            if len(results) >= limit:
                break
        return results

    async def fetch_citations(
        self,
        openalex_id: str,
        *,
        limit: int = 25,
    ) -> list[ExternalPaper]:
        short_id = normalize_openalex_id(openalex_id)
        if not short_id or limit <= 0:
            return []

        data = await self._get_json(
            f"{OPENALEX_BASE}/works",
            params=self._openalex_params(
                {
                    "filter": f"cites:{short_id}",
                    "per-page": min(limit, 50),
                    "sort": "cited_by_count:desc",
                }
            ),
        )
        results: list[ExternalPaper] = []
        for item in (data or {}).get("results") or []:
            parsed = parse_openalex_work(item)
            if parsed:
                results.append(parsed)
            if len(results) >= limit:
                break
        return results

    async def search_openalex_works(
        self,
        query: str,
        *,
        limit: int = 8,
        from_year: int | None = None,
        to_year: int | None = None,
        sort: str | None = None,
    ) -> list[ExternalPaper]:
        cleaned = " ".join(query.split()).strip()
        if not cleaned or limit <= 0:
            return []

        extra: dict[str, Any] = {
            "search": cleaned,
            "per-page": min(limit, 25),
        }
        filters: list[str] = []
        if from_year is not None:
            filters.append(f"from_publication_date:{from_year}-01-01")
        if to_year is not None:
            filters.append(f"to_publication_date:{to_year}-12-31")
        if filters:
            extra["filter"] = ",".join(filters)
        if sort:
            extra["sort"] = sort

        data = await self._get_json(
            f"{OPENALEX_BASE}/works",
            params=self._openalex_params(extra),
        )
        results: list[ExternalPaper] = []
        for item in (data or {}).get("results") or []:
            parsed = parse_openalex_work(item)
            if parsed:
                results.append(parsed)
            if len(results) >= limit:
                break
        return results

    async def search_arxiv(
        self,
        query: str,
        *,
        limit: int = 5,
        sort_by: str = "submittedDate",
        sort_order: str = "descending",
    ) -> list[ExternalPaper]:
        cleaned = " ".join(query.split()).strip()
        if not cleaned or limit <= 0:
            return []

        try:
            async with self._build_client() as client:
                resp = await client.get(
                    ARXIV_API_URL,
                    params={
                        "search_query": f"all:{cleaned}",
                        "start": 0,
                        "max_results": min(limit, 20),
                        "sortBy": sort_by,
                        "sortOrder": sort_order,
                    },
                )
        except httpx.HTTPError as exc:
            raise AcademicAPIError(f"Network error calling arXiv search API: {exc}") from exc

        if resp.status_code >= 400:
            raise AcademicAPIError(f"arXiv search API returned HTTP {resp.status_code}")

        return parse_arxiv_atom_entries(resp.text)[:limit]
