from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import get_settings

# Single-word broad journal names that must not match inside unrelated conference names
# (e.g., "Lecture Notes in Computer Science" should not match "Science").
EXACT_ONLY_ALIASES = frozenset({"nature", "science", "cell"})

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_ORDINAL_RE = re.compile(r"\b\d+(?:st|nd|rd|th)\b")


def _normalize_venue_text(text: str) -> str:
    lowered = text.lower().strip()
    cleaned = _NON_ALNUM_RE.sub(" ", lowered)
    return " ".join(cleaned.split())


def _strip_noise_tokens(normalized: str) -> str:
    stripped = _YEAR_RE.sub(" ", normalized)
    stripped = _ORDINAL_RE.sub(" ", stripped)
    return " ".join(stripped.split())


@lru_cache(maxsize=4)
def _load_venue_config_cached(path_str: str) -> dict[str, Any]:
    path = Path(path_str)
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_venue_config(config_path: Path | None = None) -> dict[str, Any]:
    path = config_path or get_settings().venue_config_path
    return _load_venue_config_cached(str(path.resolve()))


def _fallback_from_metrics(source_metrics: dict[str, Any] | None, default_tier: float) -> float:
    if not source_metrics:
        return default_tier

    citedness = source_metrics.get("2yr_mean_citedness")
    h_index = source_metrics.get("h_index")

    score = default_tier
    if isinstance(citedness, (int, float)) and citedness > 0:
        if citedness >= 10:
            score = max(score, 0.8)
        elif citedness >= 5:
            score = max(score, 0.65)
        elif citedness >= 2:
            score = max(score, 0.5)
        else:
            score = max(score, 0.35)

    if isinstance(h_index, (int, float)) and h_index > 0:
        if h_index >= 150:
            score = max(score, 0.8)
        elif h_index >= 80:
            score = max(score, 0.65)
        elif h_index >= 30:
            score = max(score, 0.5)
        else:
            score = max(score, 0.3)

    return round(min(score, 0.85), 2)


def resolve_venue_tier(
    venue: str | None,
    source_metrics: dict[str, Any] | None = None,
    *,
    config: dict[str, Any] | None = None,
) -> float:
    cfg = config or load_venue_config()
    default_tier = float(cfg.get("default_tier", 0.2))

    if not venue or not venue.strip():
        return _fallback_from_metrics(source_metrics, default_tier)

    normalized = _normalize_venue_text(venue)
    stripped = _strip_noise_tokens(normalized)

    alias_entries: list[tuple[str, float]] = []
    for item in cfg.get("venues", []):
        score = float(item["score"])
        canonical_norm = _normalize_venue_text(item["canonical"])
        alias_entries.append((canonical_norm, score))
        for alias in item.get("aliases", []):
            alias_entries.append((_normalize_venue_text(alias), score))

    # 1. Exact match on full normalized or year/ordinal-stripped venue string
    for alias_norm, score in alias_entries:
        if normalized == alias_norm or stripped == alias_norm:
            return score

    # 2. Longest-first word-boundary match for specific aliases (excluding broad single-word journal names)
    sorted_aliases = sorted(
        ((a, s) for a, s in alias_entries if a and a not in EXACT_ONLY_ALIASES),
        key=lambda pair: len(pair[0]),
        reverse=True,
    )
    for alias_norm, score in sorted_aliases:
        pattern = rf"(?<![a-z0-9]){re.escape(alias_norm)}(?![a-z0-9])"
        if re.search(pattern, stripped) or re.search(pattern, normalized):
            return score

    # 3. Fallback to OpenAlex source metrics when venue is not in local table
    return _fallback_from_metrics(source_metrics, default_tier)
