"""命令行入口。

    python -m shortdrama.cli demo
    python -m shortdrama.cli weights
    python -m shortdrama.cli recommend --data data/sample_dataset.json --user U014
    python -m shortdrama.cli evaluate --data data/sample_dataset.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import unicodedata
from pathlib import Path

from .config import DEFAULT_SCORING
from .data import generate_dataset, load_dataset, save_dataset
from .evaluate import evaluate, split_by_time
from .model import Recommender
from .scoring import build_preferences, progress_bonus, watch_tier_score

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "outputs"


# --------------------------------------------------------------- 表格渲染
def _width(text: str) -> int:
    return sum(
        2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        for ch in str(text)
    )


def _pad(text: str, width: int, align: str = "left") -> str:
    gap = max(0, width - _width(text))
    return (" " * gap + text) if align == "right" else (text + " " * gap)


def render_table(
    headers: list[str],
    rows: list[list[str]],
    aligns: list[str] | None = None,
) -> str:
    aligns = aligns or ["left"] * len(headers)
    widths = [_width(h) for h in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], _width(cell))
    lines = ["  ".join(_pad(h, widths[i]) for i, h in enumerate(headers))]
    lines.append("  ".join("-" * width for width in widths))
    for row in rows:
        lines.append(
            "  ".join(_pad(cell, widths[i], aligns[i]) for i, cell in enumerate(row))
        )
    return "\n".join(lines)


def _print_weights() -> None:
    sc = DEFAULT_SCORING
    rows = [
        ["点赞", f"{sc.like_weight:g}", "每部剧计一次"],
        ["收藏", f"{sc.favorite_weight:g}", "每部剧计一次"],
        ["转发", f"{sc.share_weight:g}", "每部剧计一次"],
        ["观看 < 30 秒", f"{sc.watch_tier_scores[0]:g}", "单集，未形成有效观看"],
        ["观看 30–180 秒", f"{sc.watch_tier_scores[1]:g}", "单集"],
        ["观看 180–600 秒", f"{sc.watch_tier_scores[2]:g}", "单集"],
        ["观看 ≥ 600 秒", f"{sc.watch_tier_scores[2]:g}", "单集，封顶不再增长"],
        ["观看集数 ≥ 50%", f"+{sc.half_progress_weight:g}", "每部剧"],
        ["观看全集", f"+{sc.full_progress_weight:g}", "每部剧，默认覆盖 +3 不叠加"],
    ]
    print("行为权重")
    print(render_table(["行为", "分值", "口径"], rows, ["left", "right", "left"]))
    print()
    print("时长分档实测")
    examples = [("10 秒", 10), ("30 秒", 30), ("90 秒", 90), ("179 秒", 179),
                ("180 秒", 180), ("4 分钟", 240), ("10 分钟", 600), ("20 分钟", 1200)]
    print(
        render_table(
            ["观看时长", "得分"],
            [[label, f"{watch_tier_score(sec):g}"] for label, sec in examples],
            ["left", "right"],
        )
    )
    print()
    print("集数奖励")
    print(
        render_table(
            ["完成度", "奖励"],
            [
                ["12/24 集（过半）", f"+{progress_bonus(12, 24):g}"],
                ["24/24 集（看完）", f"+{progress_bonus(24, 24):g}"],
                ["5/24 集（未过半）", f"+{progress_bonus(5, 24):g}"],
            ],
            ["left", "right"],
        )
    )


def _print_preference_sample(prefs, dramas) -> None:
    if not prefs:
        return
    user_id, drama_id = max(
        ((u, d) for u, items in prefs.items() for d in items),
        key=lambda pair: prefs[pair[0]][pair[1]].score,
    )
    pref = prefs[user_id][drama_id]
    drama = dramas.get(drama_id)
    title = f"《{drama.title}》" if drama else drama_id
    print(f"偏好分样例：{user_id} → {title}（{pref.episodes_watched}/{pref.total_episodes} 集）")
    print(
        f"  点赞 {pref.like:.2f} + 收藏 {pref.favorite:.2f} + 转发 {pref.share:.2f}"
        f" + 观看 {pref.watch:.2f} + 集数奖励 {pref.progress_bonus:.2f}"
        f" = {pref.score:.2f}"
    )
    print()


def _print_taste_profile(profile, dramas, half_life_days: float) -> None:
    genres = " | ".join(f"{genre} {share:.0%}" for genre, share in profile.top_genres(3))
    tags = " | ".join(f"{tag} {share:.0%}" for tag, share in profile.top_tags(5))
    last = dramas.get(profile.last_drama_id)
    last_title = f"《{last.title}》" if last else "暂无"
    print(f"{profile.user_id} 的口味画像（近 {profile.items} 部剧，{half_life_days:.0f} 天半衰期）")
    print(f"  题材：{genres}")
    print(f"  标签：{tags}")
    print(
        f"  平均完成度 {profile.avg_progress:.0%} | 最近在看 {last_title}"
        f"（{profile.last_active_days:.0f} 天前）"
    )
    print()


def _print_recommendations(user_id: str, recs, note: bool = True) -> None:
    rows = []
    for index, rec in enumerate(recs, 1):
        rows.append(
            [
                str(index),
                f"《{rec.title}》",
                f"{rec.detail.get('genre_match', 0.0):.0%}",
                f"{rec.cf:.2f}",
                f"{rec.rank_score:.3f}",
                "；".join(rec.reasons),
            ]
        )
    print(f"{user_id} 的推荐")
    print(
        render_table(
            ["#", "短剧", "题材匹配", "协同", "排序分", "理由"],
            rows,
            ["right", "left", "right", "right", "right", "left"],
        )
    )
    if note:
        print("  （排序分为 MMR 重排后的分数；题材匹配 = 口味画像与短剧题材/标签的余弦相似度）")
    print()


def _pick_showcase(prefs, model, n: int = 3) -> list[str]:
    """优先挑口味差异大的用户，演示个性化。"""
    picked: list[str] = []
    used_genres: set[str] = set()
    for user_id in sorted(prefs):
        profile = model.profiles.get(user_id)
        if profile is None or profile.empty:
            continue
        top_genre = profile.top_genres(1)[0][0]
        if top_genre in used_genres:
            continue
        used_genres.add(top_genre)
        picked.append(user_id)
        if len(picked) >= n:
            return picked
    for user_id in sorted(prefs):
        if user_id not in picked:
            picked.append(user_id)
        if len(picked) >= n:
            break
    return picked


# ------------------------------------------------------------------ 命令
def _build(dataset):
    prefs = build_preferences(dataset.events, dataset.dramas)
    return prefs, Recommender(dataset.dramas, prefs, events=dataset.events)


def cmd_weights(_: argparse.Namespace) -> int:
    _print_weights()
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    dataset = generate_dataset(args.users, args.dramas, args.seed)
    generated = time.perf_counter()
    data_path = save_dataset(dataset, DATA_DIR / "sample_dataset.json")
    prefs, model = _build(dataset)
    built = time.perf_counter()

    print("=" * 78)
    print(f"短剧推荐系统 v2 demo | {len(dataset.dramas)} 部短剧 / "
          f"{len(dataset.events)} 条行为 / {len(prefs)} 个用户")
    print(f"数据已保存：{data_path}")
    print("=" * 78)
    print()
    _print_weights()
    print()
    _print_preference_sample(prefs, dataset.dramas)

    showcase = _pick_showcase(prefs, model, n=3)
    for index, user_id in enumerate(showcase):
        _print_taste_profile(model.profiles[user_id], dataset.dramas, model.cfg.taste_half_life_days)
        _print_recommendations(user_id, model.recommend(user_id, n=6), note=index == 0)

    if len(showcase) >= 2:
        first = {rec.drama_id for rec in model.recommend(showcase[0], n=10)}
        second = {rec.drama_id for rec in model.recommend(showcase[1], n=10)}
        overlap = len(first & second) / max(1, len(first | second))
        print(
            f"个性化对照：{showcase[0]} 与 {showcase[1]} 的 Top-10 重合度 {overlap:.0%}"
            f"（越低说明越贴合各自口味）"
        )
        print()

    continue_rows = []
    for user_id in showcase:
        for rec in model.continue_watching(user_id, n=3):
            continue_rows.append([user_id, f"《{rec.title}》", f"{rec.score:.2f}",
                                  "；".join(rec.reasons)])
    if continue_rows:
        print("追剧提醒（看过但没看完）")
        print(render_table(["用户", "短剧", "偏好分", "说明"], continue_rows))
        print()

    cold = model.recommend("U_COLD_START", n=5)
    print("冷启动：无任何行为的新用户（纯热度 + 题材兜底）")
    print(render_table(
        ["#", "短剧", "热度", "理由"],
        [[str(i), f"《{r.title}》", f"{r.popularity:.2f}", "；".join(r.reasons)]
         for i, r in enumerate(cold, 1)],
        ["right", "left", "right", "left"],
    ))
    print()

    train_events, test_pairs = split_by_time(dataset.events)
    metrics = evaluate(dataset.dramas, train_events, test_pairs, k=10)
    print("离线评估（留出每个用户最近 25% 的追剧记录，K=10）")
    if metrics.get("cases"):
        model_hr = metrics["model"]["hit_rate"]
        base_hr = metrics["popularity_baseline"]["hit_rate"]
        lift = metrics["lift"]["hit_rate"]
        print(render_table(
            ["指标", "本系统", "热门基线", "提升"],
            [
                ["HR@10", f"{model_hr:.4f}", f"{base_hr:.4f}",
                 f"{lift:.2f}x" if lift else "-"],
                ["NDCG@10", f"{metrics['model']['ndcg']:.4f}",
                 f"{metrics['popularity_baseline']['ndcg']:.4f}", "-"],
                ["推荐覆盖率", f"{metrics['coverage']:.2%}", "-", "-"],
                ["Top-5 题材命中率", f"{metrics['genre_match_at_5']:.2%}", "-", "-"],
                ["平均题材数/列表", f"{metrics['avg_genres_per_list']:.2f}", "-", "-"],
            ],
            ["left", "right", "right", "right"],
        ))
        print(f"评估样本：{metrics['cases']} 个「用户×剧」对，覆盖 {metrics['users']} 个用户")
    else:
        print("样本不足，无法评估")
    print()

    stats = model.stats()
    print(f"模型统计：{stats}")

    probe = list(prefs)[:30]
    probe_start = time.perf_counter()
    for user_id in probe:
        model.recommend(user_id, n=10)
    latency_ms = (time.perf_counter() - probe_start) / max(1, len(probe)) * 1000
    print(
        f"耗时：造数 {generated - started:.2f}s | 偏好+建模 {built - generated:.2f}s"
        f" | 单用户推荐 {latency_ms:.1f}ms"
    )
    print()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "metrics": metrics,
        "stats": stats,
        "weights": {
            "like": DEFAULT_SCORING.like_weight,
            "favorite": DEFAULT_SCORING.favorite_weight,
            "share": DEFAULT_SCORING.share_weight,
            "watch_tiers": {
                "<30s": DEFAULT_SCORING.watch_tier_scores[0],
                "30-180s": DEFAULT_SCORING.watch_tier_scores[1],
                "180-600s": DEFAULT_SCORING.watch_tier_scores[2],
            },
            "half_progress": DEFAULT_SCORING.half_progress_weight,
            "full_progress": DEFAULT_SCORING.full_progress_weight,
        },
        "recommendations": {
            user_id: [rec.to_dict() for rec in model.recommend(user_id, n=10)]
            for user_id in showcase
        },
    }
    (OUTPUT_DIR / "metrics.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"评估结果已保存：{OUTPUT_DIR / 'metrics.json'}")
    return 0


def cmd_recommend(args: argparse.Namespace) -> int:
    if args.data:
        try:
            dataset = load_dataset(args.data)
        except FileNotFoundError:
            print(f"找不到数据文件：{args.data}", file=sys.stderr)
            return 1
    else:
        dataset = generate_dataset(args.users, args.dramas, args.seed)
        print(f"未指定 --data，使用合成数据（{len(dataset.dramas)} 部短剧）\n")
    prefs, model = _build(dataset)
    user_id = args.user
    if user_id not in prefs:
        print(f"用户 {user_id} 没有行为记录，走冷启动逻辑\n")
    elif args.show_profile:
        _print_taste_profile(model.profiles[user_id], dataset.dramas, model.cfg.taste_half_life_days)

    if args.continue_watching:
        recs = model.continue_watching(user_id, n=args.top)
        print("追剧提醒")
        print(render_table(
            ["#", "短剧", "偏好分", "说明"],
            [[str(i), f"《{r.title}》", f"{r.score:.2f}", "；".join(r.reasons)]
             for i, r in enumerate(recs, 1)],
            ["right", "left", "right", "left"],
        ))
    else:
        recs = model.recommend(user_id, n=args.top)
        _print_recommendations(user_id, recs)

    if args.json:
        print(json.dumps([rec.to_dict() for rec in recs], ensure_ascii=False, indent=2))
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    if args.data:
        try:
            dataset = load_dataset(args.data)
        except FileNotFoundError:
            print(f"找不到数据文件：{args.data}", file=sys.stderr)
            return 1
    else:
        dataset = generate_dataset(args.users, args.dramas, args.seed)
    train_events, test_pairs = split_by_time(dataset.events)
    metrics = evaluate(dataset.dramas, train_events, test_pairs, k=args.k)
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0


# ------------------------------------------------------------------ 入口
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shortdrama",
        description="短剧推荐系统：行为加权打分 + 协同/内容/热度融合 + 多样性重排",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--users", type=int, default=240, help="合成数据用户数")
    common.add_argument("--dramas", type=int, default=90, help="合成数据短剧数")
    common.add_argument("--seed", type=int, default=7, help="随机种子")

    sub.add_parser("demo", parents=[common], help="端到端演示：造数据 → 打分 → 推荐 → 评估")
    sub.add_parser("weights", help="打印权重表与打分示例")

    recommend = sub.add_parser("recommend", parents=[common], help="给指定用户出推荐")
    recommend.add_argument("--data", type=str, default="", help="数据集 JSON 路径")
    recommend.add_argument("--user", type=str, required=True)
    recommend.add_argument("--top", type=int, default=10)
    recommend.add_argument("--json", action="store_true", help="额外输出 JSON")
    recommend.add_argument(
        "--no-profile", action="store_false", dest="show_profile",
        help="不打印用户口味画像",
    )
    recommend.add_argument("--continue-watching", action="store_true", dest="continue_watching")
    evaluate_parser = sub.add_parser("evaluate", parents=[common], help="离线评估")
    evaluate_parser.add_argument("--data", type=str, default="")
    evaluate_parser.add_argument("--k", type=int, default=10)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "demo": cmd_demo,
        "weights": cmd_weights,
        "recommend": cmd_recommend,
        "evaluate": cmd_evaluate,
    }
    return handlers[args.command](args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

