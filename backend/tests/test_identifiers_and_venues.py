from __future__ import annotations

import pytest

from app.identifiers import extract_arxiv_id, extract_doi, parse_identifier
from app.venues import resolve_venue_tier


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1706.03762", "1706.03762"),
        ("arXiv:2307.09288v2", "2307.09288"),
        ("https://arxiv.org/abs/2307.09288v1", "2307.09288"),
        ("https://arxiv.org/pdf/2401.12345.pdf", "2401.12345"),
        ("https://doi.org/10.48550/arXiv.2106.09685", "2106.09685"),
        ("cs/0601001v1", "cs/0601001"),
        ("https://arxiv.org/abs/hep-th/9901001", "hep-th/9901001"),
    ],
)
def test_extract_arxiv_id(raw: str, expected: str) -> None:
    assert extract_arxiv_id(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("10.1038/nature14539", "10.1038/nature14539"),
        ("doi:10.1145/3292500.3330701.", "10.1145/3292500.3330701"),
        ("https://doi.org/10.18653/v1/2023.acl-long.1)", "10.18653/v1/2023.acl-long.1"),
        ("https://dx.doi.org/10.1109/CVPR.2016.90,", "10.1109/CVPR.2016.90"),
    ],
)
def test_extract_doi(raw: str, expected: str) -> None:
    assert extract_doi(raw) == expected


def test_parse_identifier_kinds() -> None:
    parsed_arxiv = parse_identifier("https://arxiv.org/abs/1706.03762v7")
    assert parsed_arxiv.kind == "arxiv"
    assert parsed_arxiv.arxiv_id == "1706.03762"

    parsed_doi = parse_identifier("https://doi.org/10.1038/s41586-021-03819-2")
    assert parsed_doi.kind == "doi"
    assert parsed_doi.doi == "10.1038/s41586-021-03819-2"

    parsed_arxiv_doi = parse_identifier("10.48550/arXiv.2307.09288")
    assert parsed_arxiv_doi.kind == "arxiv"
    assert parsed_arxiv_doi.arxiv_id == "2307.09288"
    assert parsed_arxiv_doi.doi == "10.48550/arXiv.2307.09288"

    assert parse_identifier("not a valid id").kind == "unknown"


def test_resolve_venue_tier_matching() -> None:
    assert resolve_venue_tier("NeurIPS 2023") == 1.0
    assert resolve_venue_tier("Advances in Neural Information Processing Systems") == 1.0
    assert resolve_venue_tier("Proceedings of the IEEE/CVF Conference on Computer Vision and Pattern Recognition (CVPR)") == 1.0
    assert resolve_venue_tier("EMNLP 2024") == 0.85
    assert resolve_venue_tier("Findings of the Association for Computational Linguistics: EMNLP 2023") == 0.65
    assert resolve_venue_tier("Nature") == 1.0
    assert resolve_venue_tier("Nature Machine Intelligence") == 0.85
    assert resolve_venue_tier("arXiv preprint") == 0.4

    # Broad single-word journals must not falsely match unrelated proceedings
    assert resolve_venue_tier("Lecture Notes in Computer Science") == 0.2

    # OpenAlex source metrics fallback for unknown venues
    assert resolve_venue_tier("Some Specialized Workshop", {"h_index": 90, "2yr_mean_citedness": 5.5}) == 0.65
    assert resolve_venue_tier(None, None) == 0.2
