# -*- coding: utf-8 -*-
"""推荐服务：把数据库里的真实行为喂给 shortdrama 推荐引擎。

链路：watch_events / likes / favorites / shares
      → 行为加权偏好 → 口味画像 → 分通道 z-score 融合 → MMR 重排 → 推荐理由。

模型带 TTL 缓存；任何行为写入调用 invalidate() 立即失效，下次请求重建。
当前片库规模（几十部剧）下重建为毫秒级；上万部剧时应改为离线批处理 + 向量召回。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

import settings
from db import connect
from shortdrama import Recommender, build_preferences
from shortdrama.model import _cos
from shortdrama.schema import Drama, Event


def _iso(ts: float) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


class RecService:
    def __init__(self):
        self._lock = threading.Lock()
        self._model: Recommender | None = None
        self._at = 0.0
        self._dirty = True

    def invalidate(self):
        with self._lock:
            self._dirty = True

    def model(self) -> Recommender:
        now = time.time()
        with self._lock:
            if (
                self._model is not None
                and not self._dirty
                and now - self._at < settings.REC_CACHE_SECONDS
            ):
                return self._model
        model = self._build()
        with self._lock:
            self._model = model
            self._at = time.time()
            self._dirty = False
        return model

    def _build(self) -> Recommender:
        with connect() as conn:
            rows = conn.query("SELECT * FROM dramas ORDER BY id")
            import json as _json

            dramas = {}
            for r in rows:
                dramas[str(r["id"])] = Drama(
                    id=str(r["id"]),
                    title=r["title"],
                    genres=tuple(_json.loads(r["genres_json"] or "[]")),
                    tags=tuple(_json.loads(r["tags_json"] or "[]")),
                    episodes=int(r["episodes"]),
                    episode_seconds=float(r["episode_seconds"]),
                    release_days_ago=int(r["release_days_ago"]),
                    plays=int(r["plays_num"]),
                )
            from db import WORK_ID_BASE

            for w in conn.query("SELECT * FROM works WHERE status = 'approved'"):
                n_eps = conn.one(
                    "SELECT COUNT(*) AS n FROM work_episodes WHERE work_id = ? AND status = 'approved'",
                    (w["id"],),
                )["n"]
                if not n_eps:
                    continue
                tags = tuple(_json.loads(w["tags_json"] or "[]"))
                dramas[str(WORK_ID_BASE + w["id"])] = Drama(
                    id=str(WORK_ID_BASE + w["id"]),
                    title=w["title"],
                    genres=tags[:1],
                    tags=tags,
                    episodes=int(n_eps),
                    episode_seconds=120.0,
                    release_days_ago=0,
                    plays=0,
                )
            events: list[Event] = []
            for r in conn.query("SELECT user_id, drama_id, episode, seconds, updated_at FROM watch_events"):
                events.append(Event(
                    user_id=str(r["user_id"]), drama_id=str(r["drama_id"]), kind="watch",
                    episode=int(r["episode"]), seconds=float(r["seconds"]), ts=_iso(r["updated_at"]),
                ))
            for table, kind in (("likes", "like"), ("favorites", "favorite")):
                for r in conn.query(f"SELECT user_id, drama_id, created_at FROM {table}"):
                    events.append(Event(
                        user_id=str(r["user_id"]), drama_id=str(r["drama_id"]),
                        kind=kind, ts=_iso(r["created_at"]),
                    ))
            for r in conn.query("SELECT user_id, drama_id, updated_at FROM shares WHERE share_n > 0"):
                events.append(Event(
                    user_id=str(r["user_id"]), drama_id=str(r["drama_id"]),
                    kind="share", ts=_iso(r["updated_at"]),
                ))
        prefs = build_preferences(events, dramas)
        return Recommender(dramas, prefs, events=events)

    # ------------------------------------------------------------ 对外能力
    def personalized(self, user_id: int | None, content: dict) -> tuple[list[dict], dict]:
        """返回 (按推荐排序的剧集列表, {drama_id: 推荐理由})。游客按热度。"""
        dramas = list(content["dramas"])
        if user_id is None:
            dramas.sort(key=lambda d: (-d["heat"], d["id"]))
            return dramas, {}
        model = self.model()
        recs = model.recommend(str(user_id), n=len(dramas), allow_seen=True)
        order = {int(r.drama_id): i for i, r in enumerate(recs)}
        reasons = {int(r.drama_id): (r.reasons[0] if r.reasons else "") for r in recs}
        dramas.sort(key=lambda d: (order.get(d["id"], 10**9), -d["heat"], d["id"]))
        return dramas, reasons

    def related(self, drama_id: int, n: int = 4) -> list[int]:
        """相似剧集：协同共现 + 内容向量余弦，排除自身。"""
        model = self.model()
        did = str(drama_id)
        scores: dict[str, float] = {}
        for other, sim in model.sims.get(did, {}).items():
            scores[other] = max(scores.get(other, 0.0), sim)
        vec = model.item_vec.get(did, {})
        for other, ov in model.item_vec.items():
            if other == did:
                continue
            scores[other] = max(scores.get(other, 0.0), 0.6 * _cos(vec, ov))
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        return [int(k) for k, _ in ranked[:n]]

    def top_n(self, user_id: int, n: int = 10) -> list[dict]:
        model = self.model()
        return [r.to_dict() for r in model.recommend(str(user_id), n=n)]

    def profile(self, user_id: int) -> dict | None:
        p = self.model().profiles.get(str(user_id))
        return p.to_dict() if p else None


REC = RecService()
