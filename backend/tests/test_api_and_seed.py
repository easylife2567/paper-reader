from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.clients.academic import AcademicClient
from app.config import BACKEND_DIR, Settings
from app.main import create_app


def make_minimal_pdf(lines: list[str], *, metadata_title: str | None = None) -> bytes:
    """Build a valid single-page PDF containing extractable ASCII text."""
    escaped = [
        line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        for line in lines
    ]
    ops = ["BT", "/F1 12 Tf", "72 740 Td", "16 TL"]
    for idx, text in enumerate(escaped):
        if idx == 0:
            ops.append(f"({text}) Tj")
        else:
            ops.append(f"T* ({text}) Tj")
    ops.append("ET")
    stream_bytes = "\n".join(ops).encode("ascii")

    objects: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n"
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\n"
            b"endobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
    ]
    info_ref = b""
    if metadata_title:
        safe_title = metadata_title.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        objects.append(f"6 0 obj\n<< /Title ({safe_title}) >>\nendobj\n".encode("ascii"))
        info_ref = b" /Info 6 0 R"

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))

    out.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R"
        ).encode("ascii")
        + info_ref
        + f" >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _sample_openalex_seed() -> dict[str, Any]:
    return {
        "id": "https://openalex.org/W2626778328",
        "display_name": "Attention Is All You Need",
        "publication_year": 2017,
        "cited_by_count": 120000,
        "doi": "https://doi.org/10.48550/arXiv.1706.03762",
        "ids": {"arxiv": "https://arxiv.org/abs/1706.03762"},
        "authorships": [
            {"author": {"display_name": "Ashish Vaswani"}},
            {"author": {"display_name": "Noam Shazeer"}},
        ],
        "primary_location": {
            "source": {"display_name": "Advances in Neural Information Processing Systems"}
        },
        "abstract_inverted_index": {"The": [0], "dominant": [1], "sequence": [2], "model.": [3]},
        "referenced_works": [
            "https://openalex.org/W1000000001",
            "https://openalex.org/W1000000002",
        ],
    }


def _sample_backward_results() -> dict[str, Any]:
    return {
        "results": [
            {
                "id": "https://openalex.org/W1000000001",
                "display_name": "Neural Machine Translation by Jointly Learning to Align and Translate",
                "publication_year": 2015,
                "cited_by_count": 45000,
                "doi": "https://doi.org/10.48550/arXiv.1409.0473",
                "authorships": [{"author": {"display_name": "Dzmitry Bahdanau"}}],
                "primary_location": {"source": {"display_name": "ICLR"}},
            },
            {
                "id": "https://openalex.org/W1000000002",
                "display_name": "A Survey of Sequence to Sequence Modeling",
                "publication_year": 2016,
                "cited_by_count": 1200,
                "authorships": [{"author": {"display_name": "Jane Doe"}}],
                "primary_location": {"source": {"display_name": "ACL"}},
            },
        ]
    }


def _sample_forward_results() -> dict[str, Any]:
    return {
        "results": [
            {
                "id": "https://openalex.org/W2000000001",
                "display_name": "BERT: Pre-training of Deep Bidirectional Transformers",
                "publication_year": 2019,
                "cited_by_count": 90000,
                "doi": "https://doi.org/10.18653/v1/N19-1423",
                "authorships": [{"author": {"display_name": "Jacob Devlin"}}],
                "primary_location": {"source": {"display_name": "NAACL"}},
            }
        ]
    }


def _build_test_client(tmp_path: Path, handler) -> tuple[TestClient, list[str]]:
    seen_urls: list[str] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return handler(request)

    settings = Settings(
        db_path=tmp_path / "paperreader.db",
        pdf_dir=tmp_path / "pdfs",
        venue_config_path=BACKEND_DIR / "config" / "venue_tiers.json",
        max_citations_per_side=20,
    )
    academic_client = AcademicClient(transport=httpx.MockTransport(wrapped))
    app = create_app(settings=settings, academic_client=academic_client)
    return TestClient(app), seen_urls


def test_seed_import_by_arxiv_and_cache_reuse(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.openalex.org/works/https://doi.org/10.48550/arXiv.1706.03762" in url:
            return httpx.Response(200, json=_sample_openalex_seed())
        if "filter=openalex_id" in url:
            return httpx.Response(200, json=_sample_backward_results())
        if "filter=cites%3AW2626778328" in url or "filter=cites:W2626778328" in url:
            return httpx.Response(200, json=_sample_forward_results())
        return httpx.Response(404)

    client, seen_urls = _build_test_client(tmp_path, handler)

    with client:
        assert client.get("/api/health").json()["status"] == "ok"
        venues_resp = client.get("/api/settings/venues")
        assert venues_resp.status_code == 200
        assert len(venues_resp.json()["venues"]) >= 20

        topic_resp = client.post("/api/topics", json={"name": "Transformers"})
        assert topic_resp.status_code == 201
        topic_id = topic_resp.json()["id"]

        seed_resp = client.post(
            f"/api/topics/{topic_id}/seed",
            json={
                "identifier": "https://arxiv.org/abs/1706.03762v7",
                "goal": "Understand self-attention origins and descendants",
            },
        )
        assert seed_resp.status_code == 200
        data = seed_resp.json()
        assert data["seed_paper"]["title"] == "Attention Is All You Need"
        assert data["seed_paper"]["is_seed"] is True
        assert data["seed_paper"]["venue_tier"] == 1.0
        assert data["seed_paper"]["abstract"] == "The dominant sequence model."
        assert data["topic"]["anchor_paper_id"] == data["seed_paper"]["id"]
        assert data["topic"]["goal"] == "Understand self-attention origins and descendants"
        assert data["citation_stats"]["backward_count"] == 2
        assert data["citation_stats"]["forward_count"] == 1
        assert data["used_cache"] is False

        # Topic detail includes anchor paper, citation stats, and paper list
        detail_resp = client.get(f"/api/topics/{topic_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["anchor_paper"]["id"] == data["seed_paper"]["id"]
        assert detail["citation_stats"]["backward_count"] == 2
        assert detail["citation_stats"]["forward_count"] == 1
        assert detail["citation_stats"]["total_papers"] == 4
        rel_types = {p["relation_type"] for p in detail["papers"]}
        assert {"seed", "backward_prereq", "survey", "forward_advance"} == rel_types

        # Updating reading state works and persists
        seed_paper_id = data["seed_paper"]["id"]
        state_resp = client.put(
            f"/api/topics/{topic_id}/papers/{seed_paper_id}/state",
            json={"status": "mastered", "mastery": 0.9, "useful": True, "last_page": 11, "notes": "Clear."},
        )
        assert state_resp.status_code == 200
        state_data = state_resp.json()
        assert state_data["status"] == "mastered"
        assert state_data["last_page"] == 11
        assert state_data["useful"] is True

        # Re-importing the same seed into a second topic reuses local SQLite citation cache
        calls_before = len(seen_urls)
        topic2_id = client.post("/api/topics", json={"name": "Transformers Round 2"}).json()["id"]
        seed2_resp = client.post(
            f"/api/topics/{topic2_id}/seed",
            json={"identifier": "1706.03762"},
        )
        assert seed2_resp.status_code == 200
        assert seed2_resp.json()["used_cache"] is True
        assert seed2_resp.json()["citation_stats"]["backward_count"] == 2
        # Only metadata lookup ran; no extra citation fetch calls
        new_calls = seen_urls[calls_before:]
        assert not any("cites" in u or "openalex_id" in u for u in new_calls)


def test_pdf_upload_extraction_and_offline_fallback(tmp_path: Path) -> None:
    def failing_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline test environment")

    client, _ = _build_test_client(tmp_path, failing_handler)
    pdf_bytes = make_minimal_pdf(
        [
            "Scalable Local Reading Graphs for Research Papers",
            "Alice Smith, Bob Jones",
            "arXiv:2405.01234v1",
            "DOI: 10.1234/local.2024.01",
            "Abstract: This paper studies local citation graphs.",
        ]
    )

    with client:
        topic_id = client.post("/api/topics", json={"name": "Offline PDF"}).json()["id"]
        resp = client.post(
            f"/api/topics/{topic_id}/seed",
            files={"file": ("scalable_graph.pdf", pdf_bytes, "application/pdf")},
            data={"goal": "Verify PDF fallback when API is offline"},
        )
        assert resp.status_code == 200
        body = resp.json()
        seed = body["seed_paper"]
        assert seed["title"].startswith("Scalable Local Reading Graphs")
        assert seed["arxiv_id"] == "2405.01234"
        assert seed["doi"] == "10.1234/local.2024.01"
        assert seed["has_pdf"] is True
        assert len(body["warnings"]) == 1

        # Paper metadata endpoint & PDF download endpoint
        paper_resp = client.get(f"/api/papers/{seed['id']}")
        assert paper_resp.status_code == 200
        assert paper_resp.json()["has_pdf"] is True

        pdf_resp = client.get(f"/api/papers/{seed['id']}/pdf")
        assert pdf_resp.status_code == 200
        assert pdf_resp.headers["content-type"] == "application/pdf"
        assert pdf_resp.content.startswith(b"%PDF-1.4")


def test_arxiv_atom_fallback_when_openalex_missing(tmp_path: Path) -> None:
    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>http://arxiv.org/abs/2501.00001v1</id>
        <published>2025-01-03T12:00:00Z</published>
        <title>Brand New Preprint Not Yet In OpenAlex</title>
        <summary>Fresh methods for citation navigation.</summary>
        <author><name>Lin Wei</name></author>
      </entry>
    </feed>"""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "export.arxiv.org/api/query" in url:
            return httpx.Response(200, text=atom_xml)
        if "api.openalex.org/works" in url:
            if "filter=" in url or "search=" in url:
                return httpx.Response(200, json={"results": []})
            return httpx.Response(404)
        return httpx.Response(404)

    client, _ = _build_test_client(tmp_path, handler)
    with client:
        topic_id = client.post("/api/topics", json={"name": "Fresh Preprint"}).json()["id"]
        resp = client.post(
            f"/api/topics/{topic_id}/seed",
            json={"identifier": "2501.00001"},
        )
        assert resp.status_code == 200
        seed = resp.json()["seed_paper"]
        assert seed["title"] == "Brand New Preprint Not Yet In OpenAlex"
        assert seed["year"] == 2025
        assert seed["authors"] == ["Lin Wei"]
        assert seed["venue"] == "arXiv"
        assert seed["venue_tier"] == 0.4


def test_pdf_upload_enriches_from_openalex_and_error_cases(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.openalex.org/works/https://doi.org/10.48550/arXiv.1706.03762" in url:
            return httpx.Response(200, json=_sample_openalex_seed())
        if "filter=openalex_id" in url:
            return httpx.Response(200, json=_sample_backward_results())
        if "filter=cites" in url:
            return httpx.Response(200, json=_sample_forward_results())
        return httpx.Response(404)

    client, _ = _build_test_client(tmp_path, handler)
    pdf_bytes = make_minimal_pdf(
        [
            "Attention Is All You Need",
            "arXiv:1706.03762v5",
        ]
    )

    with client:
        topic_id = client.post("/api/topics", json={"name": "PDF Enriched"}).json()["id"]

        # Reject invalid empty identifier without file
        bad_resp = client.post(f"/api/topics/{topic_id}/seed", json={"identifier": "not-an-id"})
        assert bad_resp.status_code == 400

        # Upload PDF whose first page has arXiv ID -> enriched via OpenAlex + citations cached
        ok_resp = client.post(
            f"/api/topics/{topic_id}/seed",
            files={"file": ("attention.pdf", pdf_bytes, "application/pdf")},
        )
        assert ok_resp.status_code == 200
        body = ok_resp.json()
        assert body["seed_paper"]["title"] == "Attention Is All You Need"
        assert body["seed_paper"]["has_pdf"] is True
        assert body["citation_stats"]["backward_count"] == 2
        assert body["citation_stats"]["forward_count"] == 1

        # Missing resources return 404
        assert client.get("/api/topics/top_missing").status_code == 404
        assert client.get("/api/papers/pap_missing").status_code == 404
        assert client.get("/api/papers/pap_missing/pdf").status_code == 404
        assert len(client.get("/api/topics").json()) == 1
