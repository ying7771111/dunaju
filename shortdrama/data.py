"""数据层：合成短剧行为日志 + JSON / CSV 读写。

合成数据刻意埋了可学习的结构（题材偏好 → 观看深度 → 点赞/收藏/转发），
这样离线评估才有意义：模型应该能打赢纯热门基线。
"""

from __future__ import annotations

import csv
import json
import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .schema import Dataset, Drama, Event

GENRES = (
    "霸总", "甜宠", "古装", "穿越", "逆袭", "悬疑",
    "复仇", "战神", "都市", "宫斗", "重生", "校园",
)

TAG_POOL: dict[str, tuple[str, ...]] = {
    "霸总": ("豪门", "契约婚姻", "追妻火葬场", "隐婚"),
    "甜宠": ("双向奔赴", "先婚后爱", "宠妻", "日常撒糖"),
    "古装": ("权谋", "江湖", "医妃", "宫廷"),
    "穿越": ("现代穿古代", "系统", "金手指", "倒计时"),
    "逆袭": ("打脸", "逆天改命", "草根", "复仇爽文"),
    "悬疑": ("反转", "烧脑", "连环案", "暗线"),
    "复仇": ("蛰伏", "归来", "以牙还牙", "身世之谜"),
    "战神": ("兵王", "马甲", "护国", "身份曝光"),
    "都市": ("职场", "婆媳", "买房", "中年危机"),
    "宫斗": ("争宠", "嫡庶", "太后", "废后"),
    "重生": ("重生归来", "先知", "改写命运", "虐恋"),
    "校园": ("青梅竹马", "暗恋", "高考", "校霸"),
}

# 每个题材一套标题词根，保证「战神」不会配到「悬疑」剧，演示更像真实片库
TITLE_PARTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "霸总": (
        ("隐婚", "闪婚", "契约", "豪门", "替嫁", "离婚", "总裁", "夫人"),
        ("老公", "新娘", "少爷", "千金", "宠妻", "追妻", "归来", "的秘密"),
    ),
    "甜宠": (
        ("闪婚", "先婚后爱", "青梅", "团宠", "娇妻", "初恋", "奶凶", "心动"),
        ("有点甜", "宠上天", "双向奔赴", "日常", "小娇妻", "告白", "日记", "超甜"),
    ),
    "古装": (
        ("医妃", "长公主", "将军", "宫墙", "锦绣", "凤鸣", "王爷", "王妃"),
        ("惊华", "在上", "令", "柳", "未央", "天下", "不好惹", "归来"),
    ),
    "穿越": (
        ("穿成", "穿越", "八零", "系统", "回到", "我在", "王妃", "首富"),
        ("当后妈", "王妃", "躺赢", "逼我当首富", "十八岁", "开超市", "逆袭", "日常"),
    ),
    "逆袭": (
        ("草根", "打脸", "赘婿", "退婚", "离婚", "废柴", "寒门", "归来"),
        ("逆袭", "翻盘", "翻身", "我不当了", "后悔了", "崛起", "贵女", "之路"),
    ),
    "悬疑": (
        ("深夜", "雾城", "第七个", "消失的", "无声", "暗巷", "凌晨", "迷案"),
        ("来电", "证人", "嫌疑人", "真相", "档案", "谜局", "回声", "名单"),
    ),
    "复仇": (
        ("归来", "蛰伏", "以牙还牙", "离婚", "假千金", "替身", "身世", "复仇"),
        ("复仇记", "她回来了", "不好惹", "反击", "之谜", "归来", "千金", "计划"),
    ),
    "战神": (
        ("战神", "兵王", "龙王", "护国", "最强", "王牌", "镇国", "铁血"),
        ("归来", "之王", "战神", "赘婿", "将军", "兵王", "令", "出击"),
    ),
    "都市": (
        ("职场", "婆婆", "买房", "中年", "加班", "北漂", "离婚", "小城"),
        ("浮沉", "的算盘", "日记", "危机", "爱情", "故事", "逆袭", "生活"),
    ),
    "宫斗": (
        ("后宫", "嫡女", "废后", "太后", "贵妃", "冷宫", "皇后", "宫墙"),
        ("风云", "为后", "重生", "驾到", "上位", "心计", "传", "深深"),
    ),
    "重生": (
        ("重生", "回到", "重回", "二次", "重启", "梦醒", "再世", "逆光"),
        ("改写命运", "十八岁", "九零年代", "复仇", "当首富", "人生", "千金", "之路"),
    ),
    "校园": (
        ("暗恋", "校霸", "学霸", "高考", "同桌", "青春", "毕业", "初恋"),
        ("这件事", "的心尖宠", "有点甜", "那年", "日记", "告白", "季", "进行时"),
    ),
}


def _weighted_sample(
    rng: random.Random,
    population: list[tuple[str, float]],
    k: int,
) -> list[str]:
    """按权重不放回抽样。"""
    pool = list(population)
    picked: list[str] = []
    k = min(k, len(pool))
    for _ in range(k):
        total = sum(w for _, w in pool)
        if total <= 0:
            break
        threshold = rng.random() * total
        acc = 0.0
        for idx, (item, weight) in enumerate(pool):
            acc += weight
            if acc >= threshold:
                picked.append(item)
                pool.pop(idx)
                break
        else:  # pragma: no cover - 浮点兜底
            picked.append(pool.pop()[0])
    return picked


def _make_title(rng: random.Random, genres: list[str], used: set[str]) -> str:
    """按题材选标题词根，保证标题和内容一致。"""
    primary = genres[0] if genres else rng.choice(GENRES)
    prefixes, suffixes = TITLE_PARTS[primary]
    for _ in range(200):
        title = rng.choice(prefixes) + rng.choice(suffixes)
        if title not in used:
            used.add(title)
            return title
    fallback = f"{rng.choice(prefixes)}{rng.choice(suffixes)}{len(used) + 1}"
    used.add(fallback)
    return fallback  # pragma: no cover


def generate_dataset(
    n_users: int = 240,
    n_dramas: int = 90,
    seed: int = 7,
) -> Dataset:
    """生成一份带真实信号结构的短剧日志。"""
    rng = random.Random(seed)
    now = datetime.now(timezone.utc).replace(microsecond=0)

    genre_popularity = {genre: rng.uniform(0.6, 1.8) for genre in GENRES}

    dramas: dict[str, Drama] = {}
    used_titles: set[str] = set()
    for index in range(1, n_dramas + 1):
        drama_id = f"D{index:03d}"
        genres = _weighted_sample(
            rng,
            [(genre, genre_popularity[genre]) for genre in GENRES],
            k=2 if rng.random() < 0.7 else 1,
        )
        tags: set[str] = set()
        for genre in genres:
            pool = TAG_POOL[genre]
            tags.update(rng.sample(pool, k=rng.randint(1, min(2, len(pool)))))
        episodes = rng.choice((20, 24, 30, 36, 40, 48, 60, 80))
        episode_seconds = rng.choice((60, 90, 120, 180, 300, 600, 900))
        days_ago = rng.randint(0, 200)
        base = sum(genre_popularity[g] for g in genres) / len(genres)
        plays = int(900 * base * math.exp(rng.gauss(0.0, 0.55)) * rng.uniform(0.4, 1.8))
        dramas[drama_id] = Drama(
            id=drama_id,
            title=_make_title(rng, genres, used_titles),
            genres=tuple(genres),
            tags=tuple(sorted(tags)),
            episodes=episodes,
            episode_seconds=episode_seconds,
            release_days_ago=days_ago,
            plays=max(120, plays),
        )

    events: list[Event] = []
    for user_index in range(1, n_users + 1):
        user_id = f"U{user_index:03d}"
        preferred = rng.sample(GENRES, k=rng.randint(2, 3))
        affinity = {genre: rng.uniform(0.45, 1.0) for genre in preferred}

        weighted: list[tuple[str, float]] = []
        for drama_id, drama in dramas.items():
            base_affinity = max((affinity.get(g, 0.0) for g in drama.genres), default=0.0)
            weight = (0.04 + base_affinity) * (drama.plays ** 0.10)
            weight *= math.exp(rng.gauss(0.0, 0.55))
            weighted.append((drama_id, weight))

        for drama_id in _weighted_sample(rng, weighted, k=rng.randint(6, 24)):
            drama = dramas[drama_id]
            base_affinity = max((affinity.get(g, 0.0) for g in drama.genres), default=0.0)
            engagement = min(1.0, max(0.0, base_affinity * rng.uniform(0.55, 1.25) + 0.08))

            if engagement >= 0.72 and rng.random() < 0.5:
                reached = drama.episodes
            elif engagement >= 0.55:
                reached = max(1, int(round(drama.episodes * rng.uniform(0.55, 1.0))))
            else:
                reached = max(1, int(round(drama.episodes * rng.uniform(0.05, 0.5))))

            ts = now - timedelta(days=rng.randint(0, 90), hours=rng.randint(0, 20))
            for episode in range(1, reached + 1):
                ts += timedelta(minutes=rng.randint(15, 600))
                episode_len = drama.episode_seconds * rng.uniform(0.9, 1.1)
                if episode == reached and engagement < 0.6 and rng.random() < 0.45:
                    seconds = episode_len * rng.uniform(0.03, 0.25)  # 弃剧
                elif engagement >= 0.5:
                    seconds = episode_len * rng.uniform(0.75, 1.0)
                else:
                    seconds = episode_len * rng.uniform(0.25, 0.7)
                events.append(
                    Event(
                        user_id=user_id,
                        drama_id=drama_id,
                        kind="watch",
                        episode=episode,
                        seconds=round(max(2.0, seconds), 1),
                        ts=ts.isoformat(),
                    )
                )

            signal_ts = ts + timedelta(minutes=rng.randint(1, 600))
            signal_time = signal_ts.isoformat()
            if engagement > 0.25 and rng.random() < 0.08 + 0.55 * engagement:
                events.append(Event(user_id, drama_id, "like", None, 0.0, signal_time))
            if engagement > 0.45 and rng.random() < 0.04 + 0.32 * engagement:
                events.append(Event(user_id, drama_id, "favorite", None, 0.0, signal_time))
            if engagement > 0.55 and rng.random() < 0.02 + 0.28 * engagement:
                events.append(Event(user_id, drama_id, "share", None, 0.0, signal_time))

    return Dataset(dramas=dramas, events=events)


# --------------------------------------------------------------- JSON I/O
def save_dataset(dataset: Dataset, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "meta": {
            "dramas": len(dataset.dramas),
            "events": len(dataset.events),
            "users": len({e.user_id for e in dataset.events}),
        },
        **dataset.to_dict(),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def load_dataset(path: str | Path) -> Dataset:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    dramas = {d["id"]: Drama.from_dict(d) for d in raw.get("dramas", [])}
    events = [Event.from_dict(e) for e in raw.get("events", [])]
    return Dataset(dramas=dramas, events=events)


# ---------------------------------------------------------------- CSV I/O
def load_dramas_csv(path: str | Path) -> dict[str, Drama]:
    """短剧表：id,title,genres,tags,episodes,episode_seconds,release_days_ago,plays

    genres / tags 用 `|` 分隔。
    """
    dramas: dict[str, Drama] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            drama = Drama(
                id=row["id"].strip(),
                title=(row.get("title") or row["id"]).strip(),
                genres=tuple(x.strip() for x in (row.get("genres") or "").split("|") if x.strip()),
                tags=tuple(x.strip() for x in (row.get("tags") or "").split("|") if x.strip()),
                episodes=int(row.get("episodes") or 0),
                episode_seconds=float(row.get("episode_seconds") or 0),
                release_days_ago=int(row.get("release_days_ago") or 0),
                plays=int(row.get("plays") or 0),
            )
            dramas[drama.id] = drama
    return dramas


def load_events_csv(path: str | Path) -> list[Event]:
    """行为表：user_id,drama_id,kind,episode,seconds,ts"""
    events: list[Event] = []
    with Path(path).open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            events.append(Event.from_dict(row))
    return events