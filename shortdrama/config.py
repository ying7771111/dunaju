"""短剧推荐系统 · 全部可调参数。

权重严格对应需求：

    点赞            15
    收藏            20
    转发            30
    观看 <30s       0.1
    观看 30–180s    0.5
    观看 180–600s   1
    观看 ≥600s      1（封顶，不再增长）
    观看集数过半    +3
    观看全集        +8

所有魔数只在这里出现一次，业务代码一律读 config。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScoringConfig:
    """行为 → 偏好分（preference score）。

    设计说明
    --------
    * 观看时长按「单集」分档，`watch_mode="sum"` 时逐集累加，
      重度追剧用户会自然获得更高偏好分；改为 "max" 则只看最高一集。
    * 集数奖励按「剧」计算，默认 `progress_bonus_mode="max"`：
      看完 +8，不再额外叠加过半的 +3。改成 "sum" 则 +11。
    * 点赞/收藏/转发默认每个用户每部剧只计一次（防刷）。
    """

    # --- 互动行为 ---
    like_weight: float = 15.0
    favorite_weight: float = 20.0
    share_weight: float = 30.0

    # --- 观看时长分档：左闭右开 [0,30) / [30,180) / [180,600) / [600,∞) ---
    watch_tier_bounds: tuple[float, ...] = (30.0, 180.0, 600.0)
    watch_tier_scores: tuple[float, ...] = (0.1, 0.5, 1.0)

    # --- 集数完成度奖励 ---
    half_progress_weight: float = 3.0
    full_progress_weight: float = 8.0
    progress_bonus_mode: str = "max"  # max: 取高者；sum: 叠加
    half_progress_threshold: float = 0.5
    full_progress_threshold: float = 1.0

    # --- 聚合口径 ---
    watch_mode: str = "sum"  # sum: 逐集累加；max: 取单集最高分
    count_episode_min_seconds: float = 30.0  # 看满 30s 才算"看过这一集"
    count_repeat_signals: bool = False  # 同一种互动重复触发是否重复计分

    def __post_init__(self) -> None:
        if not self.watch_tier_bounds:
            raise ValueError("watch_tier_bounds 不能为空")
        if len(self.watch_tier_bounds) != len(self.watch_tier_scores):
            raise ValueError("watch_tier_bounds 与 watch_tier_scores 长度必须一致")
        if any(b <= 0 for b in self.watch_tier_bounds):
            raise ValueError("时长分档边界必须为正数")
        if any(s < 0 for s in self.watch_tier_scores):
            raise ValueError("时长权重不能为负")
        if self.watch_mode not in {"sum", "max"}:
            raise ValueError("watch_mode 只支持 'sum' 或 'max'")
        if self.progress_bonus_mode not in {"max", "sum"}:
            raise ValueError("progress_bonus_mode 只支持 'max' 或 'sum'")
        if not 0 < self.half_progress_threshold <= self.full_progress_threshold <= 1:
            raise ValueError("完成度阈值需满足 0 < half <= full <= 1")

    def watch_score(self, seconds: float) -> float:
        """单次观看（单集）的时长得分。"""
        seconds = max(0.0, float(seconds))
        for bound, score in zip(self.watch_tier_bounds, self.watch_tier_scores):
            if seconds < bound:
                return score
        return self.watch_tier_scores[-1]  # ≥ 最大边界：封顶


@dataclass(frozen=True)
class RecConfig:
    """召回/排序参数。

    口味画像（题材 0.70 + 标签 0.20）是主信号，协同过滤只做补充；
    热度权重留给没有画像的冷启动用户，默认不计入老用户排序。
    """

    # 通道权重（推荐时逐用户 z-score 标准化后再加权）
    genre_weight: float = 0.70
    tag_weight: float = 0.20
    cf_weight: float = 0.10
    content_weight: float = 0.0
    pop_weight: float = 0.0

    # 口味画像的时间衰减与互动加成
    taste_half_life_days: float = 180.0
    profile_signal_coef: float = 0.02  # 点赞/收藏/转发对画像权重的额外加成

    # 物品协同过滤
    neighbor_k: int = 30
    shrinkage: float = 1.0  # 相似度收缩，压制小样本偶然共现
    min_cooccurrence: int = 2  # 至少 N 个用户共同看过才算邻居

    # 热度先验（仅冷启动使用）
    popularity_half_life_days: float = 120.0

    # 多样性重排（MMR）：lambda 越大越强调多样性
    diversity_lambda: float = 0.03

    # 推荐时是否排除用户已互动过的剧
    exclude_interacted: bool = True

    def __post_init__(self) -> None:
        weights = (
            self.genre_weight,
            self.tag_weight,
            self.cf_weight,
            self.content_weight,
            self.pop_weight,
        )
        if any(w < 0 for w in weights):
            raise ValueError("通道权重不能为负")
        if sum(weights) <= 0:
            raise ValueError("通道权重之和必须为正")
        if not 0.0 <= self.diversity_lambda <= 1.0:
            raise ValueError("diversity_lambda 需在 [0, 1]")
        if self.neighbor_k <= 0:
            raise ValueError("neighbor_k 需为正整数")
        if self.min_cooccurrence < 1:
            raise ValueError("min_cooccurrence 需 >= 1")


# 演示/文档里直接引用的默认值
DEFAULT_SCORING = ScoringConfig()
DEFAULT_REC = RecConfig()