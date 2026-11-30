"""离线评估：按时间切分，留出每个用户最近的行为做测试集。

指标
----
HR@K     命中率：留出的短剧是否出现在 Top-K
NDCG@K   排序质量：命中位置越靠前分越高
Coverage 推荐覆盖率：Top-K 一共覆盖了多少比例的短剧
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Mapping, Sequence

from .config import DEFAULT_REC, DEFAULT_SCORING, RecConfig, ScoringConfig
from .model import Recommender
from .schema import Drama, Event
from .scoring import build_preferences


def split_by_time(
    events: Sequence[Event],
    test_ratio: float = 0.25,
    min_train_pairs: int = 2,
) -> tuple[list[Event], list[tuple[str, str]]]:
    """把每个用户最近活动的若干部剧留作测试集。

    返回 (训练事件, [(user_id, drama_id), ...])。
    训练集里会彻底移除测试剧的所有行为，避免信息泄漏。
    """
    by_user: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for event in events:
        by_user[event.user_id][event.drama_id].append(event.ts)

    holdout: dict[str, set[str]] = {}
    for user_id, pairs in by_user.items():
        if len(pairs) < min_train_pairs + 1:
            continue
        n_test = max(1, int(round(len(pairs) * test_ratio)))
        n_test = min(n_test, len(pairs) - min_train_pairs)
        ordered = sorted(pairs, key=lambda did: max(pairs[did]))
        holdout[user_id] = set(ordered[-n_test:])

    train_events = [
        event
        for event in events
        if event.drama_id not in holdout.get(event.user_id, ())
    ]
    test_pairs = [(user_id, did) for user_id, ids in holdout.items() for did in ids]
    return train_events, test_pairs


def _rank_metrics(ranked: Sequence[str], target: str, k: int) -> tuple[float, float]:
    relevant = ranked[:k]
    if target not in relevant:
        return 0.0, 0.0
    rank = relevant.index(target) + 1
    return 1.0, 1.0 / math.log2(rank + 1)


def evaluate(
    dramas: Mapping[str, Drama],
    train_events: Sequence[Event],
    test_pairs: Sequence[tuple[str, str]],
    scoring_cfg: ScoringConfig = DEFAULT_SCORING,
    rec_cfg: RecConfig = DEFAULT_REC,
    k: int = 10,
) -> dict:
    """模型 vs 热门基线。"""
    preferences = build_preferences(train_events, dramas, scoring_cfg)
    model = Recommender(dramas, preferences, rec_cfg, events=train_events)

    top_genre: dict[str, str] = {}
    for user_id, items in preferences.items():
        counts: dict[str, float] = defaultdict(float)
        for drama_id, pref in items.items():
            for genre in dramas[drama_id].genres:
                counts[genre] += pref.score
        if counts:
            top_genre[user_id] = max(counts, key=counts.get)

    popularity_order = sorted(
        dramas, key=lambda did: (-dramas[did].plays, did)
    )

    model_hits = model_ndcg = pop_hits = pop_ndcg = 0.0
    evaluated = 0
    evaluated_users: set[str] = set()
    recommended: set[str] = set()
    genre_counts: list[int] = []
    genre_top5_match = genre_top5_total = 0

    for user_id, target in test_pairs:
        if user_id not in preferences or target not in dramas:
            continue
        seen = set(preferences[user_id])

        recs = model.recommend(user_id, n=k)
        ranked = [rec.drama_id for rec in recs]
        hit, ndcg = _rank_metrics(ranked, target, k)
        model_hits += hit
        model_ndcg += ndcg
        recommended.update(ranked)
        genre_counts.append(len({g for rec in recs for g in rec.genres}))

        favorite_genre = top_genre.get(user_id)
        if favorite_genre:
            for rec in recs[:5]:
                genre_top5_total += 1
                if favorite_genre in rec.genres:
                    genre_top5_match += 1

        baseline = [did for did in popularity_order if did not in seen][:k]
        hit, ndcg = _rank_metrics(baseline, target, k)
        pop_hits += hit
        pop_ndcg += ndcg
        evaluated += 1
        evaluated_users.add(user_id)

    if evaluated == 0:
        return {"cases": 0, "k": k}

    model_hr = model_hits / evaluated
    pop_hr = pop_hits / evaluated
    return {
        "cases": evaluated,
        "users": len(evaluated_users),
        "k": k,
        "model": {
            "hit_rate": round(model_hr, 4),
            "ndcg": round(model_ndcg / evaluated, 4),
        },
        "popularity_baseline": {
            "hit_rate": round(pop_hr, 4),
            "ndcg": round(pop_ndcg / evaluated, 4),
        },
        "lift": {
            "hit_rate": round(model_hr / pop_hr, 3) if pop_hr else None,
        },
        "coverage": round(len(recommended) / max(1, len(dramas)), 4),
        "genre_match_at_5": round(
            genre_top5_match / max(1, genre_top5_total), 4
        ),
        "avg_genres_per_list": round(
            sum(genre_counts) / max(1, len(genre_counts)), 2
        ),
    }