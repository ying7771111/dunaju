"""行为 → 偏好分（preference）。

规则（全部由 ScoringConfig 驱动）：

    点赞 +15        收藏 +20        转发 +30
    单集观看 <30s +0.1 / 30–180s +0.5 / 180–600s +1 / ≥600s +1
    看过集数 ≥ 50% +3，看完 +8（默认取高者，不叠加）

同一个用户对同一部剧，所有行为汇总成一个偏好分，
后续推荐引擎只消费这个「用户×短剧」矩阵。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Mapping

from .config import DEFAULT_SCORING, ScoringConfig
from .schema import Drama, Event


@dataclass
class Preference:
    """一个用户对一部短剧的偏好汇总。"""

    user_id: str
    drama_id: str
    like: float = 0.0
    favorite: float = 0.0
    share: float = 0.0
    watch: float = 0.0
    progress_bonus: float = 0.0
    episodes_watched: int = 0
    total_episodes: int = 0

    @property
    def progress(self) -> float:
        if self.total_episodes <= 0:
            return 0.0
        return min(1.0, self.episodes_watched / self.total_episodes)

    @property
    def score(self) -> float:
        return self.like + self.favorite + self.share + self.watch + self.progress_bonus

    @property
    def finished(self) -> bool:
        return self.total_episodes > 0 and self.progress >= 1.0

    def breakdown(self) -> dict[str, float]:
        return {
            "like": round(self.like, 4),
            "favorite": round(self.favorite, 4),
            "share": round(self.share, 4),
            "watch": round(self.watch, 4),
            "progress_bonus": round(self.progress_bonus, 4),
            "total": round(self.score, 4),
        }

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return (
            f"Preference({self.user_id}->{self.drama_id}, "
            f"total={self.score:.2f}, {self.episodes_watched}/{self.total_episodes})"
        )


def watch_tier_score(seconds: float, cfg: ScoringConfig = DEFAULT_SCORING) -> float:
    """单次观看的时长得分，见 ScoringConfig.watch_score。"""
    return cfg.watch_score(seconds)


def progress_bonus(
    episodes_watched: int,
    total_episodes: int,
    cfg: ScoringConfig = DEFAULT_SCORING,
) -> float:
    """按完成度给集数奖励（过半 +3 / 全集 +8）。"""
    if total_episodes <= 0 or episodes_watched <= 0:
        return 0.0
    ratio = min(1.0, episodes_watched / total_episodes)
    if ratio >= cfg.full_progress_threshold:
        if cfg.progress_bonus_mode == "sum":
            return cfg.full_progress_weight + cfg.half_progress_weight
        return cfg.full_progress_weight
    if ratio >= cfg.half_progress_threshold:
        return cfg.half_progress_weight
    return 0.0


def preference_from_events(
    user_id: str,
    drama_id: str,
    events: Iterable[Event],
    total_episodes: int,
    cfg: ScoringConfig = DEFAULT_SCORING,
) -> Preference:
    """把「同一用户 × 同一短剧」的所有行为聚合成一个偏好分。

    * 观看：同一集多次上报只取最长时长，避免重复播放刷分；
    * 点赞/收藏/转发：默认每部剧只计一次；
    * 有效观看：单集看满 `count_episode_min_seconds` 才计入完成度。
    """
    pref = Preference(user_id=user_id, drama_id=drama_id, total_episodes=total_episodes)
    episode_seconds: dict[int, float] = {}
    counts: dict[str, int] = defaultdict(int)

    for ev in events:
        if ev.kind == "watch":
            ep = ev.episode if ev.episode is not None else 0
            episode_seconds[ep] = max(episode_seconds.get(ep, 0.0), float(ev.seconds))
        else:
            counts[ev.kind] += 1

    per_episode = [cfg.watch_score(sec) for sec in episode_seconds.values()]
    if per_episode:
        pref.watch = sum(per_episode) if cfg.watch_mode == "sum" else max(per_episode)

    pref.episodes_watched = sum(
        1
        for ep, sec in episode_seconds.items()
        if ep > 0 and sec >= cfg.count_episode_min_seconds
    )
    if total_episodes > 0:
        pref.episodes_watched = min(pref.episodes_watched, total_episodes)

    pref.progress_bonus = progress_bonus(pref.episodes_watched, total_episodes, cfg)

    def _count(kind: str, weight: float) -> float:
        n = counts.get(kind, 0)
        if n <= 0:
            return 0.0
        if not cfg.count_repeat_signals:
            n = 1
        return weight * n

    pref.like = _count("like", cfg.like_weight)
    pref.favorite = _count("favorite", cfg.favorite_weight)
    pref.share = _count("share", cfg.share_weight)
    return pref


def build_preferences(
    events: Iterable[Event],
    dramas: Mapping[str, Drama],
    cfg: ScoringConfig = DEFAULT_SCORING,
) -> dict[str, dict[str, Preference]]:
    """构建 user -> {drama_id: Preference} 的偏好矩阵。

    未知短剧（不在 dramas 中）不会丢弃行为，只是无法计算完成度。
    """
    grouped: dict[tuple[str, str], list[Event]] = defaultdict(list)
    for ev in events:
        grouped[(ev.user_id, ev.drama_id)].append(ev)

    prefs: dict[str, dict[str, Preference]] = defaultdict(dict)
    for (user_id, drama_id), evs in grouped.items():
        drama = dramas.get(drama_id)
        total = drama.episodes if drama else 0
        pref = preference_from_events(user_id, drama_id, evs, total, cfg)
        if pref.score > 0:
            prefs[user_id][drama_id] = pref
    return {u: dict(items) for u, items in prefs.items()}