"""推荐引擎：行为偏好矩阵 → 三路打分（协同 / 内容 / 热度）→ MMR 重排 → 解释。

只依赖标准库。

思路
----
1. 把每个用户的偏好分归一化成单位向量（消除"重度用户 vs 轻度用户"的尺度差）；
2. 物品协同过滤：用同看共现算短剧相似度，取 Top-K 邻居；
3. 内容画像：题材/标签 TF-IDF，解决新剧冷启动；
4. 热度先验：播放量 + 时间衰减，解决新用户冷启动；
5. MMR 重排：避免一次推荐里全是同一题材；
6. 给每条推荐生成可读理由。
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Mapping

from .config import DEFAULT_REC, RecConfig
from .profile import TasteProfile, build_taste_profiles
from .scoring import Preference
from .schema import Drama, Event

_EPS = 1e-12


def _norm(v: Mapping[str, float]) -> dict[str, float]:
    n = math.sqrt(sum(x * x for x in v.values()))
    if n <= _EPS:
        return {}
    return {k: x / n for k, x in v.items() if abs(x) > _EPS}


def _cos(a: Mapping[str, float], b: Mapping[str, float]) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(k, 0.0) for k, x in a.items())


def _len_bucket(episodes: int) -> str:
    if episodes <= 24:
        return "短"
    if episodes <= 48:
        return "中"
    return "长"


def _dur_bucket(seconds: float) -> str:
    if seconds <= 120:
        return "1-2min"
    if seconds <= 300:
        return "3-5min"
    return "长集"


@dataclass
class Recommendation:
    """单条推荐结果。"""

    drama_id: str
    title: str
    score: float
    cf: float = 0.0
    content: float = 0.0
    popularity: float = 0.0
    genres: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    detail: dict[str, float] = field(default_factory=dict)
    # MMR 重排后的排序分：(1-λ)·相关性 − λ·题材重复度
    rank_score: float = 0.0

    def to_dict(self) -> dict:
        return {
            "drama_id": self.drama_id,
            "title": self.title,
            "score": round(self.score, 4),
            "rank_score": round(self.rank_score or self.score, 4),
            "signals": {
                "cf": round(self.cf, 4),
                "content": round(self.content, 4),
                "popularity": round(self.popularity, 4),
            },
            "genres": list(self.genres),
            "reasons": list(self.reasons),
            **({"detail": self.detail} if self.detail else {}),
        }


class Recommender:
    """短剧推荐器。

    参数
    ----
    dramas      : {drama_id: Drama}
    preferences : build_preferences() 的输出
    cfg         : RecConfig
    """

    def __init__(
        self,
        dramas: Mapping[str, Drama],
        preferences: Mapping[str, Mapping[str, Preference]],
        cfg: RecConfig | None = None,
        events: Iterable[Event] | None = None,
    ) -> None:
        self.dramas: dict[str, Drama] = dict(dramas)
        self.prefs: dict[str, dict[str, Preference]] = {
            u: dict(items) for u, items in preferences.items()
        }
        self.cfg = cfg or DEFAULT_REC
        self.events: list[Event] = list(events or [])

        self.user_items: dict[str, dict[str, float]] = {}
        self.user_profiles: dict[str, dict[str, float]] = {}
        self.profiles: dict[str, TasteProfile] = {}
        self.item_vec: dict[str, dict[str, float]] = {}
        self.genre_vec: dict[str, dict[str, float]] = {}
        self.tag_vec: dict[str, dict[str, float]] = {}
        self.sims: dict[str, dict[str, float]] = {}
        self.pop_norm: dict[str, float] = {}
        self._fit()

    # ------------------------------------------------------------------ fit
    def _fit(self) -> None:
        for user_id, items in self.prefs.items():
            vector = {
                did: pref.score
                for did, pref in items.items()
                if pref.score > 0 and did in self.dramas
            }
            if not vector:
                continue
            self.user_items[user_id] = _norm(vector)

        self.item_vec = self._build_content_vectors()
        self.sims = self._build_item_similarities()

        raw_pop = {
            did: math.log1p(max(0, d.plays))
            * (0.5 ** (max(0, d.release_days_ago) / max(1.0, self.cfg.popularity_half_life_days)))
            for did, d in self.dramas.items()
        }
        top = max(raw_pop.values(), default=0.0) or 1.0
        self.pop_norm = {did: v / top for did, v in raw_pop.items()}

        self.profiles = build_taste_profiles(
            self.events, self.dramas, self.prefs, self.cfg
        )
        self.genre_vec = self._build_token_vectors("genres")
        self.tag_vec = self._build_token_vectors("tags")

        for user_id, items in self.user_items.items():
            profile: dict[str, float] = defaultdict(float)
            for did, weight in items.items():
                for token, value in self.item_vec.get(did, {}).items():
                    profile[token] += weight * value
            self.user_profiles[user_id] = _norm(profile)

    def _build_token_vectors(self, attribute: str) -> dict[str, dict[str, float]]:
        """题材/标签的 IDF 加权向量，稀有题材更有区分度。"""
        tokens_by_drama = {
            did: set(getattr(drama, attribute)) for did, drama in self.dramas.items()
        }
        document_freq: Counter[str] = Counter()
        for tokens in tokens_by_drama.values():
            document_freq.update(tokens)
        n_docs = max(1, len(tokens_by_drama))
        idf = {
            token: math.log((n_docs + 1) / (freq + 0.5)) + 1.0
            for token, freq in document_freq.items()
        }
        return {
            did: _norm({token: idf[token] for token in tokens})
            for did, tokens in tokens_by_drama.items()
        }

    def _build_content_vectors(self) -> dict[str, dict[str, float]]:
        tokens_by_drama: dict[str, set[str]] = {}
        for did, drama in self.dramas.items():
            tokens = {f"g:{g}" for g in drama.genres}
            tokens |= {f"t:{t}" for t in drama.tags}
            if drama.episodes:
                tokens.add(f"len:{_len_bucket(drama.episodes)}")
            if drama.episode_seconds:
                tokens.add(f"dur:{_dur_bucket(drama.episode_seconds)}")
            tokens_by_drama[did] = tokens or {f"id:{did}"}

        document_freq: Counter[str] = Counter()
        for tokens in tokens_by_drama.values():
            document_freq.update(tokens)
        n_docs = max(1, len(tokens_by_drama))
        idf = {
            token: math.log((n_docs + 1) / (freq + 0.5)) + 1.0
            for token, freq in document_freq.items()
        }
        return {
            did: _norm({token: idf[token] for token in tokens})
            for did, tokens in tokens_by_drama.items()
        }

    def _build_item_similarities(self) -> dict[str, dict[str, float]]:
        """同看共现 + 余弦 + 收缩，只保留 Top-K 邻居。"""
        cfg = self.cfg
        cooc: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        counts: Counter[tuple[str, str]] = Counter()
        norms: dict[str, float] = defaultdict(float)

        for items in self.user_items.values():
            ids = list(items)
            for i in ids:
                norms[i] += items[i] * items[i]
                for j in ids:
                    if i == j:
                        continue
                    cooc[i][j] += items[i] * items[j]
                    counts[(i, j)] += 1
        norms = {did: math.sqrt(value) for did, value in norms.items()}

        sims: dict[str, dict[str, float]] = {}
        for i, row in cooc.items():
            scored = []
            for j, dot in row.items():
                if counts[(i, j)] < cfg.min_cooccurrence:
                    continue
                denominator = norms.get(i, 0.0) * norms.get(j, 0.0) + cfg.shrinkage
                if denominator <= _EPS:
                    continue
                scored.append((j, dot / denominator))
            scored.sort(key=lambda pair: (-pair[1], pair[0]))
            sims[i] = dict(scored[: cfg.neighbor_k])
        return sims

    # ------------------------------------------------------------- scoring
    def _cf_score(self, user_id: str, drama_id: str) -> float:
        items = self.user_items.get(user_id)
        if not items:
            return 0.0
        total = sum(items.values())
        if total <= _EPS:
            return 0.0
        numerator = sum(
            weight * self.sims.get(other, {}).get(drama_id, 0.0)
            for other, weight in items.items()
        )
        return max(0.0, numerator / total)

    def _channels(self, user_id: str, drama_id: str) -> dict[str, float]:
        """单个候选短剧的各路原始分。"""
        profile = self.profiles.get(user_id)
        items = self.user_items.get(user_id, {})
        return {
            "genre": _cos(profile.genres, self.genre_vec.get(drama_id, {})) if profile else 0.0,
            "tag": _cos(profile.tags, self.tag_vec.get(drama_id, {})) if profile else 0.0,
            "cf": self._cf_score(user_id, drama_id) if items else 0.0,
            "content": _cos(
                self.user_profiles.get(user_id, {}), self.item_vec.get(drama_id, {})
            ),
            "pop": self.pop_norm.get(drama_id, 0.0),
        }

    @staticmethod
    def _zscore(values: list[float]) -> list[float]:
        n = len(values)
        if n == 0:
            return []
        mean = sum(values) / n
        variance = sum((value - mean) ** 2 for value in values) / n
        if variance <= 1e-12:
            return [0.0] * n
        std = math.sqrt(variance)
        return [(value - mean) / std for value in values]

    # ----------------------------------------------------------- recommend
    def recommend(
        self,
        user_id: str,
        n: int = 10,
        exclude: Iterable[str] | None = None,
        allow_seen: bool = False,
    ) -> list[Recommendation]:
        """给用户出推荐列表。"""
        if n <= 0:
            return []
        cfg = self.cfg
        seen = set(self.prefs.get(user_id, {}))
        if not allow_seen and self.cfg.exclude_interacted:
            blocked = set(seen)
        else:
            blocked = set()
        if exclude:
            blocked |= set(exclude)

        rows: list[Recommendation] = []
        channels: dict[str, list[float]] = {
            "genre": [], "tag": [], "cf": [], "content": [], "pop": []
        }
        for drama_id, drama in self.dramas.items():
            if drama_id in blocked:
                continue
            values = self._channels(user_id, drama_id)
            for key in channels:
                channels[key].append(values[key])
            rows.append(
                Recommendation(
                    drama_id=drama_id,
                    title=drama.title,
                    score=0.0,
                    cf=values["cf"],
                    content=values["content"],
                    popularity=values["pop"],
                    genres=drama.genres,
                    detail={
                        "genre_match": round(values["genre"], 4),
                        "tag_match": round(values["tag"], 4),
                    },
                )
            )
        if not rows:
            return []

        profile = self.profiles.get(user_id)
        cold = profile is None or profile.empty
        if cold:
            weights = {"pop": 1.0}
        else:
            weights = {
                "genre": cfg.genre_weight,
                "tag": cfg.tag_weight,
                "cf": cfg.cf_weight,
                "content": cfg.content_weight,
                "pop": cfg.pop_weight,
            }
        weights = {key: weight for key, weight in weights.items() if weight > 0}
        denominator = sum(weights.values()) or 1.0
        normalized = {key: self._zscore(channels[key]) for key in weights}
        for index, rec in enumerate(rows):
            rec.score = (
                sum(weights[key] * normalized[key][index] for key in weights)
                / denominator
            )

        rows.sort(key=lambda r: (-r.score, r.drama_id))
        selected = self._diversify(rows, n)
        for rec in selected:
            rec.reasons = self._explain(user_id, rec)
        return selected

    def _diversify(self, rows: list[Recommendation], n: int) -> list[Recommendation]:
        """MMR：相关性减掉与已选剧的内容相似度。"""
        lam = self.cfg.diversity_lambda
        if lam <= 0 or len(rows) <= 1:
            for rec in rows[:n]:
                rec.rank_score = rec.score
            return rows[:n]

        selected: list[Recommendation] = []
        pool = list(rows)
        while pool and len(selected) < n:
            if not selected:
                best = max(pool, key=lambda r: (r.score, r.drama_id))
                best.rank_score = best.score
            else:
                def adjusted(r: Recommendation) -> float:
                    penalty = max(
                        _cos(self.item_vec.get(r.drama_id, {}), self.item_vec.get(s.drama_id, {}))
                        for s in selected
                    )
                    return (1 - lam) * r.score - lam * penalty

                best = max(pool, key=lambda r: (adjusted(r), r.score, r.drama_id))
                best.rank_score = adjusted(best)
            selected.append(best)
            pool.remove(best)
        return selected

    def _explain(self, user_id: str, rec: Recommendation) -> tuple[str, ...]:
        reasons: list[str] = []
        profile = self.profiles.get(user_id)
        pref = self.prefs.get(user_id, {}).get(rec.drama_id)

        if profile is None or profile.empty:
            cold = ["新用户冷启动：按全站热度推荐"]
            if rec.popularity >= 0.75:
                cold.append("近期播放热度领先")
            return tuple(cold)

        if pref and 0 < pref.progress < 1:
            reasons.append(f"已看 {pref.episodes_watched}/{pref.total_episodes} 集，继续追")

        matched = [genre for genre in rec.genres if genre in profile.genres]
        if matched and len(reasons) < 3:
            genre = max(matched, key=lambda g: profile.genres[g])
            share = profile.genre_share(genre)
            drama = self.dramas.get(rec.drama_id)
            tags = [tag for tag in (drama.tags if drama else ()) if tag in profile.tags]
            if tags:
                tag = max(tags, key=lambda t: profile.tags[t])
                reasons.append(
                    f"「{genre} + {tag}」正对你的口味（{genre} 占你偏好 {share:.0%}）"
                )
            else:
                reasons.append(f"「{genre}」是你的主要口味（占你偏好 {share:.0%}）")

        if rec.cf > 0.05 and len(reasons) < 3:
            best_item, best_sim = "", 0.0
            for other in self.user_items.get(user_id, {}):
                sim = self.sims.get(other, {}).get(rec.drama_id, 0.0)
                if sim > best_sim:
                    best_item, best_sim = other, sim
            if best_item:
                reasons.append(f"看过《{self.dramas[best_item].title}》的用户也在看")

        if not reasons:
            reasons.append("按你的口味画像综合推荐")
        return tuple(reasons[:3])

    # ----------------------------------------------------- continue watch
    def continue_watching(self, user_id: str, n: int = 5) -> list[Recommendation]:
        """追剧提醒：看过但没看完的剧，按偏好分排序。"""
        rows: list[Recommendation] = []
        for drama_id, pref in self.prefs.get(user_id, {}).items():
            if pref.total_episodes <= 0 or not (0 < pref.progress < 1):
                continue
            drama = self.dramas.get(drama_id)
            if drama is None:
                continue
            rows.append(
                Recommendation(
                    drama_id=drama_id,
                    title=drama.title,
                    score=pref.score,
                    genres=drama.genres,
                    reasons=(f"已看 {pref.episodes_watched}/{pref.total_episodes} 集，继续追",),
                    detail=pref.breakdown(),
                    rank_score=pref.score,
                )
            )
        rows.sort(key=lambda r: (-r.score, r.drama_id))
        return rows[:n]

    # --------------------------------------------------------------- stats
    def stats(self) -> dict[str, float]:
        return {
            "users": len(self.user_items),
            "dramas": len(self.dramas),
            "interactions": sum(len(v) for v in self.user_items.values()),
            "profiles": len(self.profiles),
            "similarity_edges": sum(len(v) for v in self.sims.values()),
            "neighbor_coverage": round(
                len({d for v in self.sims for d in v}) / max(1, len(self.dramas)), 4
            ),
        }