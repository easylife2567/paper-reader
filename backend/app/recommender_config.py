from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

WEIGHT_FIELDS = (
    "topic_relevance",
    "role_match",
    "citation_strength",
    "venue_weight",
    "time_fit",
)


@dataclass
class RecommenderWeights:
    topic_relevance: float = 0.48
    role_match: float = 0.16
    citation_strength: float = 0.14
    venue_weight: float = 0.10
    time_fit: float = 0.12

    def __post_init__(self) -> None:
        for name in WEIGHT_FIELDS:
            val = float(getattr(self, name))
            if not math.isfinite(val) or val < 0.0:
                raise ValueError(f"Weight '{name}' must be a finite non-negative number")
            setattr(self, name, round(val, 4))

    def to_dict(self) -> dict[str, float]:
        return {name: float(getattr(self, name)) for name in WEIGHT_FIELDS}


@dataclass
class RecommenderConfig:
    weights: RecommenderWeights = field(default_factory=RecommenderWeights)
    frontier_window_months: int = 18
    enable_arxiv_frontier_slot: bool = True
    default_limit: int = 4
    question_branch_limit: int = 3
    reading_state_penalty: float = 0.15
    duplicate_cluster_penalty: float = 0.15

    def to_dict(self) -> dict[str, Any]:
        return {
            "weights": self.weights.to_dict(),
            "frontier_window_months": self.frontier_window_months,
            "enable_arxiv_frontier_slot": self.enable_arxiv_frontier_slot,
            "default_limit": self.default_limit,
            "question_branch_limit": self.question_branch_limit,
        }


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        val = float(raw.strip())
    except ValueError:
        return default
    if not math.isfinite(val) or val < 0.0:
        return default
    return val


def default_recommender_config() -> RecommenderConfig:
    defaults = RecommenderWeights()
    weights = RecommenderWeights(
        topic_relevance=_env_float("PAPERREADER_W_TOPIC_RELEVANCE", defaults.topic_relevance),
        role_match=_env_float("PAPERREADER_W_ROLE_MATCH", defaults.role_match),
        citation_strength=_env_float("PAPERREADER_W_CITATION_STRENGTH", defaults.citation_strength),
        venue_weight=_env_float("PAPERREADER_W_VENUE_WEIGHT", defaults.venue_weight),
        time_fit=_env_float("PAPERREADER_W_TIME_FIT", defaults.time_fit),
    )
    raw_window = os.getenv("PAPERREADER_FRONTIER_MONTHS")
    window_months = 18
    if raw_window and raw_window.strip().isdigit():
        parsed = int(raw_window.strip())
        if 1 <= parsed <= 60:
            window_months = parsed
    return RecommenderConfig(weights=weights, frontier_window_months=window_months)


class RecommenderConfigStore:
    """In-memory recommender config with optional local JSON persistence."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path
        self._config = self._load()

    def _load(self) -> RecommenderConfig:
        base = default_recommender_config()
        if not self.config_path or not self.config_path.is_file():
            return base
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return base
        if not isinstance(raw, dict):
            return base
        raw_weights = raw.get("weights") if isinstance(raw.get("weights"), dict) else raw
        merged = base.weights.to_dict()
        for name in WEIGHT_FIELDS:
            if name in raw_weights and raw_weights[name] is not None:
                try:
                    val = float(raw_weights[name])
                except (TypeError, ValueError):
                    continue
                if math.isfinite(val) and val >= 0.0:
                    merged[name] = val
        try:
            base.weights = RecommenderWeights(**merged)
        except ValueError:
            pass
        return base

    def get(self) -> RecommenderConfig:
        return RecommenderConfig(
            weights=RecommenderWeights(**self._config.weights.to_dict()),
            frontier_window_months=self._config.frontier_window_months,
            enable_arxiv_frontier_slot=self._config.enable_arxiv_frontier_slot,
            default_limit=self._config.default_limit,
            question_branch_limit=self._config.question_branch_limit,
            reading_state_penalty=self._config.reading_state_penalty,
            duplicate_cluster_penalty=self._config.duplicate_cluster_penalty,
        )

    def update_weights(self, updates: dict[str, float]) -> RecommenderConfig:
        current = self._config.weights.to_dict()
        for key, value in updates.items():
            if key not in WEIGHT_FIELDS:
                raise ValueError(f"Unsupported weight field: {key}")
            if value is None:
                continue
            current[key] = float(value)
        new_weights = RecommenderWeights(**current)
        self._config.weights = new_weights

        if self.config_path is not None:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"weights": new_weights.to_dict()}
            self.config_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return self.get()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.get())
