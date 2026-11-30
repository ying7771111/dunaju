"""核心数据结构：短剧、行为事件、数据集。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

EVENT_KINDS = ("watch", "like", "favorite", "share")

# 行为别名 → 规范名，方便接 CSV / 埋点时兼容不同叫法
KIND_ALIASES = {
    "watch": "watch",
    "play": "watch",
    "view": "watch",
    "like": "like",
    "thumb_up": "like",
    "favorite": "favorite",
    "favourite": "favorite",
    "collect": "favorite",
    "share": "share",
    "repost": "share",
    "forward": "share",
}


@dataclass(frozen=True, slots=True)
class Drama:
    """一部短剧。"""

    id: str
    title: str
    genres: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    episodes: int = 0
    episode_seconds: float = 0.0
    release_days_ago: int = 0
    plays: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "genres": list(self.genres),
            "tags": list(self.tags),
            "episodes": self.episodes,
            "episode_seconds": self.episode_seconds,
            "release_days_ago": self.release_days_ago,
            "plays": self.plays,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Drama":
        return cls(
            id=str(d["id"]),
            title=str(d.get("title", d["id"])),
            genres=tuple(d.get("genres") or ()),
            tags=tuple(d.get("tags") or ()),
            episodes=int(d.get("episodes") or 0),
            episode_seconds=float(d.get("episode_seconds") or 0.0),
            release_days_ago=int(d.get("release_days_ago") or 0),
            plays=int(d.get("plays") or 0),
        )


@dataclass(frozen=True, slots=True)
class Event:
    """一条用户行为。

    kind    : watch | like | favorite | share
    episode : 第几集（1 起）；watch 必填，其余可空
    seconds : 本次观看时长（秒）；watch 必填
    ts      : ISO8601 时间戳，可空
    """

    user_id: str
    drama_id: str
    kind: str
    episode: int | None = None
    seconds: float = 0.0
    ts: str = ""

    def __post_init__(self) -> None:
        if self.kind not in EVENT_KINDS:
            raise ValueError(f"未知行为类型: {self.kind!r}")
        if self.kind == "watch" and self.seconds < 0:
            raise ValueError("观看时长不能为负")

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "drama_id": self.drama_id,
            "kind": self.kind,
            "episode": self.episode,
            "seconds": self.seconds,
            "ts": self.ts,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Event":
        kind = str(d.get("kind", "watch")).strip().lower()
        kind = KIND_ALIASES.get(kind, kind)
        episode = d.get("episode")
        return cls(
            user_id=str(d["user_id"]),
            drama_id=str(d["drama_id"]),
            kind=kind,
            episode=None if episode in (None, "", "null") else int(episode),
            seconds=float(d.get("seconds") or 0.0),
            ts=str(d.get("ts") or ""),
        )


@dataclass
class Dataset:
    dramas: dict[str, Drama] = field(default_factory=dict)
    events: list[Event] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dramas": [d.to_dict() for d in self.dramas.values()],
            "events": [e.to_dict() for e in self.events],
        }