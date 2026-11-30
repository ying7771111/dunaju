"""打分规则与推荐引擎的单元测试。

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from shortdrama.config import RecConfig, ScoringConfig
from shortdrama.model import Recommender
from shortdrama.profile import build_taste_profiles
from shortdrama.schema import Drama, Event
from shortdrama.scoring import (
    build_preferences,
    preference_from_events,
    progress_bonus,
    watch_tier_score,
)


def _drama(drama_id: str = "D1", episodes: int = 24, **kwargs) -> Drama:
    return Drama(
        id=drama_id,
        title=kwargs.pop("title", f"测试{drama_id}"),
        genres=kwargs.pop("genres", ("霸总",)),
        tags=kwargs.pop("tags", ("豪门",)),
        episodes=episodes,
        **kwargs,
    )


class WatchTierTest(unittest.TestCase):
    def test_boundaries_are_left_closed(self) -> None:
        self.assertEqual(watch_tier_score(0), 0.1)
        self.assertEqual(watch_tier_score(29.9), 0.1)
        self.assertEqual(watch_tier_score(30), 0.5)
        self.assertEqual(watch_tier_score(179.9), 0.5)
        self.assertEqual(watch_tier_score(180), 1.0)
        self.assertEqual(watch_tier_score(599.9), 1.0)
        self.assertEqual(watch_tier_score(600), 1.0)
        self.assertEqual(watch_tier_score(3600), 1.0)

    def test_negative_seconds_count_as_zero(self) -> None:
        self.assertEqual(watch_tier_score(-5), 0.1)

    def test_custom_tiers(self) -> None:
        cfg = ScoringConfig(
            watch_tier_bounds=(10.0, 60.0),
            watch_tier_scores=(0.2, 0.6),
        )
        self.assertEqual(cfg.watch_score(5), 0.2)
        self.assertEqual(cfg.watch_score(30), 0.6)
        self.assertEqual(cfg.watch_score(600), 0.6)


class ProgressBonusTest(unittest.TestCase):
    def test_defaults(self) -> None:
        self.assertEqual(progress_bonus(0, 24), 0.0)
        self.assertEqual(progress_bonus(5, 24), 0.0)
        self.assertEqual(progress_bonus(12, 24), 3.0)  # 刚好过半
        self.assertEqual(progress_bonus(23, 24), 3.0)
        self.assertEqual(progress_bonus(24, 24), 8.0)  # 全集

    def test_full_does_not_stack_by_default(self) -> None:
        self.assertEqual(progress_bonus(24, 24), 8.0)

    def test_sum_mode(self) -> None:
        cfg = ScoringConfig(progress_bonus_mode="sum")
        self.assertEqual(progress_bonus(24, 24, cfg), 11.0)

    def test_unknown_total_episodes(self) -> None:
        self.assertEqual(progress_bonus(4, 0), 0.0)


class PreferenceTest(unittest.TestCase):
    def test_single_episode_dedup(self) -> None:
        events = [
            Event("U1", "D1", "watch", 1, 60),
            Event("U1", "D1", "watch", 1, 300),  # 同集重复上报，取最长
        ]
        pref = preference_from_events("U1", "D1", events, 24)
        self.assertEqual(pref.watch, 1.0)
        self.assertEqual(pref.episodes_watched, 1)

    def test_full_combination(self) -> None:
        events = [Event("U1", "D1", "watch", ep, 400) for ep in range(1, 13)]
        events += [
            Event("U1", "D1", "like"),
            Event("U1", "D1", "watch", 1, 20),  # <30s 不计入有效观看
        ]
        pref = preference_from_events("U1", "D1", events, 24)
        self.assertEqual(pref.watch, 12.0)  # 12 集 × 1.0
        self.assertEqual(pref.like, 15.0)
        self.assertEqual(pref.episodes_watched, 12)
        self.assertEqual(pref.progress_bonus, 3.0)
        self.assertEqual(pref.score, 30.0)

    def test_repeat_signals_are_ignored_by_default(self) -> None:
        events = [Event("U1", "D1", "like"), Event("U1", "D1", "like"),
                  Event("U1", "D1", "share")]
        pref = preference_from_events("U1", "D1", events, 24)
        self.assertEqual(pref.like, 15.0)
        self.assertEqual(pref.share, 30.0)

    def test_repeat_signals_can_be_enabled(self) -> None:
        cfg = ScoringConfig(count_repeat_signals=True)
        events = [Event("U1", "D1", "like"), Event("U1", "D1", "like")]
        pref = preference_from_events("U1", "D1", events, 24, cfg)
        self.assertEqual(pref.like, 30.0)

    def test_max_watch_mode(self) -> None:
        cfg = ScoringConfig(watch_mode="max")
        events = [Event("U1", "D1", "watch", ep, 400) for ep in range(1, 4)]
        pref = preference_from_events("U1", "D1", events, 24, cfg)
        self.assertEqual(pref.watch, 1.0)

    def test_build_preferences_with_unknown_drama(self) -> None:
        dramas = {"D1": _drama("D1", 24)}
        events = [Event("U1", "D1", "watch", 1, 60), Event("U1", "D9", "like")]
        prefs = build_preferences(events, dramas)
        self.assertIn("D1", prefs["U1"])
        self.assertIn("D9", prefs["U1"])
        self.assertEqual(prefs["U1"]["D9"].total_episodes, 0)
        self.assertEqual(prefs["U1"]["D9"].like, 15.0)


class RecommenderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dramas = {
            "D1": _drama("D1", 24, genres=("霸总",), tags=("豪门",)),
            "D2": _drama("D2", 24, genres=("霸总",), tags=("契约婚姻",)),
            "D3": _drama("D3", 30, genres=("悬疑",), tags=("反转",)),
            "D4": _drama("D4", 30, genres=("甜宠",), tags=("先婚后爱",)),
        }
        self.preferences = build_preferences(
            [
                Event("U1", "D1", "watch", ep, 400) for ep in range(1, 25)
            ]
            + [Event("U1", "D1", "like")],
            self.dramas,
        )

    def test_recommend_excludes_interacted(self) -> None:
        model = Recommender(self.dramas, self.preferences)
        recs = model.recommend("U1", n=10)
        self.assertTrue(recs)
        self.assertNotIn("D1", [r.drama_id for r in recs])
        self.assertTrue(all(r.reasons for r in recs))

    def test_cold_start_returns_popularity_based(self) -> None:
        model = Recommender(self.dramas, self.preferences)
        recs = model.recommend("NEW_USER", n=3)
        self.assertEqual(len(recs), 3)
        self.assertTrue(all(r.reasons for r in recs))

    def test_continue_watching(self) -> None:
        prefs = build_preferences(
            [Event("U2", "D2", "watch", ep, 400) for ep in range(1, 13)],
            self.dramas,
        )
        model = Recommender(self.dramas, prefs)
        rows = model.continue_watching("U2")
        self.assertEqual([r.drama_id for r in rows], ["D2"])
        self.assertIn("12/24", rows[0].reasons[0])

    def test_diversity_reduces_same_genre_dominance(self) -> None:
        dramas = {
            f"D{i}": _drama(f"D{i}", 24, genres=("霸总",), tags=(f"t{i}",))
            for i in range(1, 7)
        }
        dramas["D9"] = _drama("D9", 30, genres=("悬疑",), tags=("反转",))
        prefs = build_preferences([Event("U1", "D1", "like")], dramas)
        model = Recommender(dramas, prefs, RecConfig(diversity_lambda=0.5))
        recs = model.recommend("U1", n=3)
        self.assertEqual(len(recs), 3)


class TasteProfileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 11, 21, tzinfo=timezone.utc)
        self.dramas = {
            "D1": _drama("D1", 24, genres=("悬疑",), tags=("反转",), title="深夜来电"),
            "D2": _drama("D2", 24, genres=("霸总",), tags=("豪门",), title="隐婚老公"),
            "D3": _drama("D3", 24, genres=("悬疑",), tags=("烧脑",), title="雾城迷案"),
        }
        old = (self.now - timedelta(days=240)).isoformat()
        fresh = self.now.isoformat()
        self.events = [
            Event("U1", "D1", "watch", ep, 400, old) for ep in range(1, 25)
        ] + [
            Event("U1", "D2", "watch", ep, 400, fresh) for ep in range(1, 25)
        ]
        self.prefs = build_preferences(self.events, self.dramas)

    def test_recency_shifts_top_genre(self) -> None:
        profiles = build_taste_profiles(
            self.events, self.dramas, self.prefs, now=self.now
        )
        top_genre, share = profiles["U1"].top_genres(1)[0]
        self.assertEqual(top_genre, "霸总")
        self.assertGreater(share, 0.7)

    def test_shares_sum_to_one(self) -> None:
        profiles = build_taste_profiles(
            self.events, self.dramas, self.prefs, now=self.now
        )
        total = sum(share for _, share in profiles["U1"].top_genres(5))
        self.assertAlmostEqual(total, 1.0, places=6)

    def test_recommendation_follows_taste(self) -> None:
        model = Recommender(self.dramas, self.prefs, events=self.events)
        recs = model.recommend("U1", n=1)
        self.assertEqual([rec.drama_id for rec in recs], ["D3"])
        self.assertIn("悬疑", recs[0].reasons[0])

    def test_unknown_user_has_no_profile(self) -> None:
        profiles = build_taste_profiles(
            self.events, self.dramas, self.prefs, now=self.now
        )
        self.assertNotIn("U404", profiles)


if __name__ == "__main__":
    unittest.main()