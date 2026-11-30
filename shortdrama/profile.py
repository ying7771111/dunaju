"""用户口味画像：从行为里提炼「喜欢什么题材/标签、追剧深度、最近在看」。

与 v1 的区别：v1 把偏好当成一个标量直接融合；这里把偏好拆成可解释的
题材/标签分布，并用时间衰减突出「最近的口味」。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Mapping

from .config import DEFAULT_REC, RecConfig
from .schema import Drama
from .scoring import Preference

def _normalize(weights: Mapping[str, float]) -> dict[str, float]:
    norm = math.sqrt(sum(w * w for w in weights.values()))
    if norm <= 1e-12:
        return {}
    return {key: value / norm for key, value in weights.items() if value > 0}


def _days_since(ts: str, now: datetime) -> float:
    if not ts:
        return 0.0
    try:
        moment = datetime.fromisoformat(ts)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return max(0.0, (now - moment).total_seconds() / 86400.0)
    except ValueError:
        return 0.0


@dataclass
class TasteProfile:
    """一个用户的口味画像。"""

    user_id: str
    genres: dict[str, float] = field(default_factory=dict)  # L2 归一化
    tags: dict[str, float] = field(default_factory=dict)
    avg_progress: float = 0.0
    last_drama_id: str = ""
    last_active_days: float = 0.0
    items: int = 0

    @property
    def empty(self) -> bool:
        return not self.genres

    def genre_share(self, genre: str) -> float:
        total = sum(self.genres.values())
        return (self.genres.get(genre, 0.0) / total) if total else 0.0

    def top_genres(self, n: int = 3) -> list[tuple[str, float]]:
        total = sum(self.genres.values()) or 1.0
        ranked = sorted(self.genres.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
        return [(genre, weight / total) for genre, weight in ranked]

    def top_tags(self, n: int = 5) -> list[tuple[str, float]]:
        total = sum(self.tags.values()) or 1.0
        ranked = sorted(self.tags.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
        return [(tag, weight / total) for tag, weight in ranked]

    def to_dict(self) -> dict:
        return {
            "top_genres": [
                {"genre": g, "share": round(s, 4)} for g, s in self.top_genres(3)
            ],
            "top_tags": [{"tag": t, "share": round(s, 4)} for t, s in self.top_tags(5)],
            "avg_progress": round(self.avg_progress, 4),
            "last_drama_id": self.last_drama_id,
            "items": self.items,
        }


def build_taste_profiles(
    events: Iterable,
    dramas: Mapping[str, Drama],
    preferences: Mapping[str, Mapping[str, Preference]],
    cfg: RecConfig = DEFAULT_REC,
    now: datetime | None = None,
) -> dict[str, TasteProfile]:
    """按行为时间衰减，聚合每个用户的题材/标签口味。"""
    now = now or datetime.now(timezone.utc)
    half_life = max(1.0, cfg.taste_half_life_days)

    last_ts: dict[tuple[str, str], str] = {}
    for event in events:
        if event.kind != "watch":
            continue
        key = (event.user_id, event.drama_id)
        if event.ts and event.ts > last_ts.get(key, ""):
            last_ts[key] = event.ts

    profiles: dict[str, TasteProfile] = {}
    for user_id, items in preferences.items():
        profile = TasteProfile(user_id=user_id, items=len(items))
        effective = 0
        for drama_id, pref in items.items():
            drama = dramas.get(drama_id)
            if drama is None:
                continue
            timestamp = last_ts.get((user_id, drama_id), "")
            recency = 0.5 ** (_days_since(timestamp, now) / half_life)
            # 看完的比例代表真实口味，互动行为再给一点加成
            weight = (
                pref.progress
                + cfg.profile_signal_coef * (pref.like + pref.favorite + pref.share)
            ) * recency
            if weight <= 0:
                continue
            effective += 1
            for genre in drama.genres:
                profile.genres[genre] = profile.genres.get(genre, 0.0) + weight
            for tag in drama.tags:
                profile.tags[tag] = profile.tags.get(tag, 0.0) + weight
            profile.avg_progress += pref.progress

        if effective:
            profile.avg_progress /= effective
        profile.genres = _normalize(profile.genres)
        profile.tags = _normalize(profile.tags)

        latest = max(
            ((last_ts.get((user_id, did), ""), did) for did in items if did in dramas),
            default=("", ""),
        )
        if latest[1]:
            profile.last_drama_id = latest[1]
            profile.last_active_days = _days_since(latest[0], now)
        profiles[user_id] = profile
    return profiles