"""短剧推荐系统 · 对外 API。"""

from __future__ import annotations

from .config import DEFAULT_REC, DEFAULT_SCORING, RecConfig, ScoringConfig
from .data import generate_dataset, load_dataset, save_dataset
from .evaluate import evaluate, split_by_time
from .model import Recommendation, Recommender
from .profile import TasteProfile, build_taste_profiles
from .schema import Dataset, Drama, Event
from .scoring import (
    Preference,
    build_preferences,
    preference_from_events,
    progress_bonus,
    watch_tier_score,
)
__version__ = "1.0.0"

__all__ = [
    "Dataset",
    "Drama",
    "Event",
    "Preference",
    "Recommendation",
    "Recommender",
    "TasteProfile",
    "RecConfig",
    "ScoringConfig",
    "DEFAULT_REC",
    "DEFAULT_SCORING",
    "build_preferences",
    "build_taste_profiles",
    "evaluate",
    "generate_dataset",
    "load_dataset",
    "preference_from_events",
    "progress_bonus",
    "save_dataset",
    "split_by_time",
    "watch_tier_score",
]