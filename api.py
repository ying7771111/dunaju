# -*- coding: utf-8 -*-
"""业务 API：多用户、内容来自数据库、推荐来自 shortdrama 引擎。

每个处理函数签名 fn(ctx)；ctx 提供 conn / query / body / user / content。
返回 payload（200）或 (status, payload)。抛 ApiError 统一转 JSON 错误。
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import auth
import settings
from db import WRITE_LOCK
from recservice import REC


class ApiError(Exception):
    def __init__(self, status: int, message: str, code: str = ""):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


def require_user(ctx) -> dict:
    if not ctx.user:
        raise ApiError(401, "请先登录", "auth_required")
    return ctx.user


def _int(value, default=0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _drama_or_404(ctx, drama_id: int) -> dict:
    d = ctx.content["drama_map"].get(drama_id)
    if not d:
        raise ApiError(404, "剧集不存在")
    return d


# ------------------------------------------------------------------ 状态与序列化
def fetch_state(conn, user) -> dict:
    like_counts = {r["drama_id"]: r["n"] for r in conn.query(
        "SELECT drama_id, COUNT(*) AS n FROM likes GROUP BY drama_id")}
    fav_counts = {r["drama_id"]: r["n"] for r in conn.query(
        "SELECT drama_id, COUNT(*) AS n FROM favorites GROUP BY drama_id")}
    share_counts = {r["drama_id"]: r["n"] for r in conn.query(
        "SELECT drama_id, SUM(share_n) AS n FROM shares GROUP BY drama_id")}
    comment_counts = {r["drama_id"]: r["n"] for r in conn.query(
        "SELECT drama_id, COUNT(*) AS n FROM comments GROUP BY drama_id")}
    fav, liked, recommended = set(), set(), set()
    if user:
        fav = {r["drama_id"] for r in conn.query(
            "SELECT drama_id FROM favorites WHERE user_id = ?", (user["id"],))}
        liked = {r["drama_id"] for r in conn.query(
            "SELECT drama_id FROM likes WHERE user_id = ?", (user["id"],))}
        recommended = {r["drama_id"] for r in conn.query(
            "SELECT drama_id FROM recommends WHERE user_id = ?", (user["id"],))}
    return {
        "fav": fav, "liked": liked, "recommended": recommended,
        "like_counts": like_counts, "fav_counts": fav_counts,
        "share_counts": share_counts, "comment_counts": comment_counts,
    }


def drama_json(d: dict, state: dict, reason: str = "") -> dict:
    did = d["id"]
    is_fav = did in state["fav"]
    is_liked = did in state["liked"]
    is_rec = did in state["recommended"]
    return {
        "id": did,
        "title": d["title"],
        "en": d["en"],
        "tags": d["tags"],
        "episodes": d["episodes"],
        "rating": d["rating"],
        "plays": d["plays"],
        "actors": d["actors"],
        "year": d["year"],
        "tagline": d["tagline"],
        "synopsis": d["synopsis"],
        "accent": d["accent"],
        "cover": d["cover"] or f"/static/covers/{did}.jpg",
        "video": d["video"] or "/media/oceans.mp4",
        "featured": bool(d["featured"]),
        "heat": d["heat"],
        "fav": is_fav,
        "liked": is_liked,
        "recommended": is_rec,
        "like_count": int(d["likes_base"]) + int(state["like_counts"].get(did, 0)),
        "fav_count": int(d["favs_base"]) + int(state["fav_counts"].get(did, 0)),
        "recommend_count": 1 if is_rec else 0,
        "share_count": int(state["share_counts"].get(did, 0) or 0),
        "comment_count": int(state["comment_counts"].get(did, 0)),
        "rec_reason": reason,
        "videos": d.get("videos") or [],
    }


def _sorted_by_heat(content) -> list[dict]:
    return sorted(content["dramas"], key=lambda d: (-d["heat"], d["id"]))


# ------------------------------------------------------------------ 账号
def api_register(ctx):
    body = ctx.body
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    nickname = str(body.get("nickname") or "").strip()
    err = auth.validate_credentials(username, password)
    if err:
        raise ApiError(400, err)
    with WRITE_LOCK:
        if ctx.conn.one("SELECT id FROM users WHERE username = ?", (username,)):
            raise ApiError(409, "用户名已被注册")
        user = auth.create_user(ctx.conn, username, password, nickname)
        token = auth.issue_token(ctx.conn, user["id"])
        ctx.conn.commit()
        row = ctx.conn.one("SELECT * FROM users WHERE id = ?", (user["id"],))
    REC.invalidate()
    return {"token": token, "me": auth.me_json(row, ctx.conn)}


def api_login(ctx):
    username = str(ctx.body.get("username") or "").strip()
    password = str(ctx.body.get("password") or "")
    row = auth.verify_login(ctx.conn, username, password)
    if not row:
        raise ApiError(401, "用户名或密码错误")
    with WRITE_LOCK:
        token = auth.issue_token(ctx.conn, row["id"])
        ctx.conn.commit()
    return {"token": token, "me": auth.me_json(row, ctx.conn)}


def api_logout(ctx):
    if ctx.token:
        with WRITE_LOCK:
            auth.revoke_token(ctx.conn, ctx.token)
            ctx.conn.commit()
    return {"ok": True}


def api_me(ctx):
    if not ctx.user:
        return {"me": None}
    return {"me": auth.me_json(ctx.user, ctx.conn)}


# ------------------------------------------------------------------ 内容
def api_bootstrap(ctx):
    state = fetch_state(ctx.conn, ctx.user)
    uid = ctx.user["id"] if ctx.user else None
    ordered, reasons = REC.personalized(uid, ctx.content)
    me = auth.me_json(ctx.user, ctx.conn) if ctx.user else None
    return {
        "categories": ctx.content["categories"],
        "featured": [drama_json(d, state) for d in _sorted_by_heat(ctx.content) if d["featured"]],
        "dramas": [drama_json(d, state, reasons.get(d["id"], "")) for d in ordered],
        "me": me,
        "personalized": bool(uid and reasons),
    }


def api_drama(ctx, drama_id: int):
    d = _drama_or_404(ctx, drama_id)
    state = fetch_state(ctx.conn, ctx.user)
    history = None
    if ctx.user:
        hist = ctx.conn.one(
            "SELECT * FROM history WHERE user_id = ? AND drama_id = ?",
            (ctx.user["id"], drama_id),
        )
        if hist:
            history = {
                "episode": hist["episode"],
                "position": round(hist["position"], 2),
                "duration": round(hist["duration"], 2),
                "updated_at": hist["updated_at"],
            }
    related_ids = REC.related(drama_id, n=4)
    related = [ctx.content["drama_map"][i] for i in related_ids if i in ctx.content["drama_map"]]
    if len(related) < 4:
        for dd in _sorted_by_heat(ctx.content):
            if dd["id"] != drama_id and dd not in related:
                related.append(dd)
            if len(related) >= 4:
                break
    return {
        "drama": drama_json(d, state),
        "history": history,
        "recommend": [drama_json(x, state) for x in related[:4]],
        "video": d["video"] or "/media/oceans.mp4",
    }


def api_search(ctx):
    q = (ctx.query.get("q", [""])[0] or "").strip()
    state = fetch_state(ctx.conn, ctx.user)
    if not q:
        return {"q": q, "dramas": []}
    keys = [k.lower() for k in q.split() if k] or [q.lower()]
    scored = []
    for d in ctx.content["dramas"]:
        title = d["title"].lower()
        en = d["en"].lower()
        tags = " ".join(d["tags"]).lower()
        actors = d["actors"].lower()
        synopsis = d["synopsis"].lower()
        score = 0
        for k in keys:
            if k in title:
                score += 10
            if k in en:
                score += 5
            if k in tags:
                score += 4
            if k in actors:
                score += 3
            if k in synopsis:
                score += 1
        if score > 0:
            scored.append((score, d))
    scored.sort(key=lambda pair: (-pair[0], -pair[1]["heat"], pair[1]["id"]))
    return {"q": q, "dramas": [drama_json(d, state) for _, d in scored]}


def api_recommendations(ctx):
    user = require_user(ctx)
    n = max(1, min(_int(ctx.query.get("n", ["10"])[0], 10), 50))
    state = fetch_state(ctx.conn, user)
    items = []
    for r in REC.top_n(user["id"], n=n):
        d = ctx.content["drama_map"].get(int(r["drama_id"]))
        if d:
            items.append({"drama": drama_json(d, state), "reasons": r["reasons"], "score": r["score"]})
    return {"items": items, "profile": REC.profile(user["id"])}


# ------------------------------------------------------------------ 观看历史 / 行为埋点
def api_history(ctx):
    user = require_user(ctx)
    state = fetch_state(ctx.conn, user)
    rows = ctx.conn.query(
        "SELECT * FROM history WHERE user_id = ? ORDER BY updated_at DESC", (user["id"],)
    )
    items = []
    for r in rows:
        d = ctx.content["drama_map"].get(r["drama_id"])
        if not d:
            continue
        items.append({
            "drama": drama_json(d, state),
            "episode": r["episode"],
            "position": round(r["position"], 2),
            "duration": round(r["duration"], 2),
            "updated_at": r["updated_at"],
        })
    return {"items": items}


def api_history_save(ctx):
    user = require_user(ctx)
    drama_id = _int(ctx.body.get("drama_id"))
    d = _drama_or_404(ctx, drama_id)
    episode = max(1, min(_int(ctx.body.get("episode"), 1), d["episodes"]))
    position = max(0.0, _float(ctx.body.get("position")))
    duration = max(0.0, _float(ctx.body.get("duration")))
    now = time.time()
    with WRITE_LOCK:
        ctx.conn.upsert(
            "history", ["user_id", "drama_id"],
            {"user_id": user["id"], "drama_id": drama_id, "episode": episode,
             "position": position, "duration": duration, "updated_at": now},
            ["episode", "position", "duration", "updated_at"],
        )
        # 推荐埋点：同一集取最长观看时长（防重复刷分）
        old = ctx.conn.one(
            "SELECT seconds FROM watch_events WHERE user_id = ? AND drama_id = ? AND episode = ?",
            (user["id"], drama_id, episode),
        )
        seconds = max(position, float(old["seconds"]) if old else 0.0)
        ctx.conn.upsert(
            "watch_events", ["user_id", "drama_id", "episode"],
            {"user_id": user["id"], "drama_id": drama_id, "episode": episode,
             "seconds": seconds, "updated_at": now},
            ["seconds", "updated_at"],
        )
        ctx.conn.execute(
            "DELETE FROM history WHERE user_id = ? AND drama_id NOT IN "
            "(SELECT drama_id FROM (SELECT drama_id FROM history WHERE user_id = ? "
            " ORDER BY updated_at DESC LIMIT 50) t)",
            (user["id"], user["id"]),
        )
        ctx.conn.commit()
    REC.invalidate()
    return {"ok": True}


def api_history_delete(ctx, drama_id: int):
    user = require_user(ctx)
    with WRITE_LOCK:
        if drama_id:
            ctx.conn.execute(
                "DELETE FROM history WHERE user_id = ? AND drama_id = ?", (user["id"], drama_id)
            )
        else:
            ctx.conn.execute("DELETE FROM history WHERE user_id = ?", (user["id"],))
        ctx.conn.commit()
    return {"ok": True}


# ------------------------------------------------------------------ 收藏 / 点赞 / 推荐 / 转发
def _toggle(ctx, table: str, drama_id: int) -> bool:
    user = require_user(ctx)
    _drama_or_404(ctx, drama_id)
    with WRITE_LOCK:
        exists = ctx.conn.one(
            f"SELECT 1 AS x FROM {table} WHERE user_id = ? AND drama_id = ?",
            (user["id"], drama_id),
        )
        if exists:
            ctx.conn.execute(
                f"DELETE FROM {table} WHERE user_id = ? AND drama_id = ?", (user["id"], drama_id)
            )
            on = False
        else:
            ctx.conn.execute(
                f"INSERT INTO {table} (user_id, drama_id, created_at) VALUES (?,?,?)",
                (user["id"], drama_id, time.time()),
            )
            on = True
        ctx.conn.commit()
    REC.invalidate()
    return on


def _global_count(ctx, table: str, drama_id: int) -> int:
    return ctx.conn.one(
        f"SELECT COUNT(*) AS n FROM {table} WHERE drama_id = ?", (drama_id,)
    )["n"]


def api_favorite(ctx):
    drama_id = _int(ctx.body.get("drama_id"))
    on = _toggle(ctx, "favorites", drama_id)
    d = ctx.content["drama_map"][drama_id]
    user = ctx.user
    favorite_count = ctx.conn.one(
        "SELECT COUNT(*) AS n FROM favorites WHERE user_id = ?", (user["id"],)
    )["n"]
    return {
        "fav": on,
        "fav_count": int(d["favs_base"]) + _global_count(ctx, "favorites", drama_id),
        "favorite_count": favorite_count,
    }


def api_like(ctx):
    drama_id = _int(ctx.body.get("drama_id"))
    on = _toggle(ctx, "likes", drama_id)
    d = ctx.content["drama_map"][drama_id]
    liked_count = ctx.conn.one(
        "SELECT COUNT(*) AS n FROM likes WHERE user_id = ?", (ctx.user["id"],)
    )["n"]
    return {
        "liked": on,
        "like_count": int(d["likes_base"]) + _global_count(ctx, "likes", drama_id),
        "liked_count": liked_count,
    }


def api_recommend(ctx):
    drama_id = _int(ctx.body.get("drama_id"))
    on = _toggle(ctx, "recommends", drama_id)
    return {"recommended": on, "recommend_count": 1 if on else 0}


def api_share(ctx):
    user = require_user(ctx)
    drama_id = _int(ctx.body.get("drama_id"))
    _drama_or_404(ctx, drama_id)
    now = time.time()
    with WRITE_LOCK:
        row = ctx.conn.one(
            "SELECT share_n FROM shares WHERE user_id = ? AND drama_id = ?",
            (user["id"], drama_id),
        )
        n = int(row["share_n"]) + 1 if row else 1
        ctx.conn.upsert(
            "shares", ["user_id", "drama_id"],
            {"user_id": user["id"], "drama_id": drama_id, "share_n": n, "updated_at": now},
            ["share_n", "updated_at"],
        )
        ctx.conn.commit()
    REC.invalidate()
    total = ctx.conn.one(
        "SELECT SUM(share_n) AS n FROM shares WHERE drama_id = ?", (drama_id,)
    )["n"]
    return {"share_count": int(total or 0)}


def api_favorites(ctx):
    user = require_user(ctx)
    state = fetch_state(ctx.conn, user)
    dramas = [drama_json(d, state) for d in _sorted_by_heat(ctx.content) if d["id"] in state["fav"]]
    return {"dramas": dramas}


def api_liked(ctx):
    user = require_user(ctx)
    state = fetch_state(ctx.conn, user)
    dramas = [drama_json(d, state) for d in _sorted_by_heat(ctx.content) if d["id"] in state["liked"]]
    return {"dramas": dramas}


# ------------------------------------------------------------------ 评论
def api_comments(ctx):
    drama_id = _int(ctx.query.get("drama_id", ["0"])[0])
    _drama_or_404(ctx, drama_id)
    rows = ctx.conn.query(
        "SELECT id, drama_id, episode, nickname, content, created_at FROM comments "
        "WHERE drama_id = ? ORDER BY created_at DESC LIMIT 50",
        (drama_id,),
    )
    count = ctx.conn.one(
        "SELECT COUNT(*) AS n FROM comments WHERE drama_id = ?", (drama_id,)
    )["n"]
    return {"items": rows, "count": count}


def api_comment_save(ctx):
    user = require_user(ctx)
    drama_id = _int(ctx.body.get("drama_id"))
    d = _drama_or_404(ctx, drama_id)
    content = str(ctx.body.get("content") or "").strip()
    if not content:
        raise ApiError(400, "评论不能为空")
    content = content[:300]
    # 敏感词规则：reject=拒发 / replace=替换为 *
    rule = ctx.conn.one("SELECT mode, words_json FROM comment_rules WHERE id = 1")
    if rule:
        words = __import__("json").loads(rule["words_json"] or "[]")
        low = content.lower()
        hit = [w for w in words if w and str(w).lower() in low]
        if hit:
            if rule["mode"] == "reject":
                raise ApiError(400, f"评论包含违规词：{hit[0]}")
            for w in hit:
                content = re.sub(re.escape(str(w)), "*" * len(str(w)), content, flags=re.I)
    episode = max(1, min(_int(ctx.body.get("episode"), 1), d["episodes"]))
    now = time.time()
    with WRITE_LOCK:
        comment_id, _ = ctx.conn.execute(
            "INSERT INTO comments (user_id, drama_id, episode, nickname, content, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (user["id"], drama_id, episode, user["nickname"], content, now),
        )
        count = ctx.conn.one(
            "SELECT COUNT(*) AS n FROM comments WHERE drama_id = ?", (drama_id,)
        )["n"]
        ctx.conn.commit()
    return {
        "comment": {
            "id": comment_id, "drama_id": drama_id, "episode": episode,
            "nickname": user["nickname"], "content": content, "created_at": now,
        },
        "count": count,
    }


# ------------------------------------------------------------------ 用户发布作品
WORK_TAGS = None  # 延迟从内容分类取


def _work_tags(ctx):
    return [c for c in ctx.content["categories"] if c != "推荐"]


def work_json(w: dict, nickname: str = "", episodes: list | None = None) -> dict:
    from db import WORK_ID_BASE

    eps = episodes if episodes is not None else []
    return {
        "id": w["id"],
        "drama_id": WORK_ID_BASE + w["id"],
        "user_id": w["user_id"],
        "author": nickname,
        "title": w["title"],
        "synopsis": w["synopsis"],
        "tags": __import__("json").loads(w["tags_json"] or "[]"),
        "video": w["video"],
        "cover": w["cover"],
        "status": w["status"],
        "created_at": w["created_at"],
        "reviewed_at": w["reviewed_at"],
        "episodes": eps,
        "episode_count": sum(1 for e in eps if e["status"] == "approved"),
    }


def _work_dir(work_id: int):
    d = settings.MEDIA_DIR / "uploads" / f"work_{work_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _move_into_work(work_id: int, url: str, rename: str = "") -> str:
    """把 multipart 落盘在 uploads 根的文件移进作品独立文件夹。"""
    import shutil

    rel = url[len("/media/uploads/"):]
    src = settings.MEDIA_DIR / "uploads" / rel
    name = rename or src.name
    dest = _work_dir(work_id) / name
    shutil.move(str(src), str(dest))
    return f"/media/uploads/work_{work_id}/{name}"


def _ep_json(e: dict) -> dict:
    return {
        "id": e["id"], "episode": e["episode"], "video": e["video"],
        "status": e["status"], "created_at": e["created_at"],
        "reviewed_at": e["reviewed_at"],
        "safety_note": e.get("safety_note") or "",
    }


def _make_cover(work_id: int, title: str) -> str:
    """无上传封面时在作品文件夹内生成 SVG 海报。"""
    import html

    palette = ["#FF4D6D", "#E8B36A", "#4FD1C5", "#FFB347", "#8EE4FF", "#FF7A2F"]
    accent = palette[work_id % len(palette)]
    safe = html.escape(title[:12])
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="600" height="800">'
        f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{accent}"/><stop offset="1" stop-color="#14141b"/>'
        f'</linearGradient></defs>'
        f'<rect width="600" height="800" fill="url(#g)"/>'
        f'<circle cx="480" cy="140" r="180" fill="rgba(255,255,255,.14)"/>'
        f'<circle cx="90" cy="660" r="140" fill="rgba(0,0,0,.25)"/>'
        f'<text x="50" y="620" font-size="56" font-family="sans-serif" font-weight="700" fill="#fff">{safe}</text>'
        f'<text x="50" y="680" font-size="26" font-family="sans-serif" fill="rgba(255,255,255,.75)">用户作品 · 短剧</text>'
        f'</svg>'
    )
    dest = _work_dir(work_id) / "cover.svg"
    dest.write_text(svg, encoding="utf-8")
    return f"/media/uploads/work_{work_id}/cover.svg"


def api_work_create(ctx):
    """创建作品（剧集容器）：独立文件夹；可同时带第一集视频，也可之后逐集添加。"""
    user = require_user(ctx)
    form = ctx.form
    files = ctx.files
    title = str(form.get("title") or "").strip()
    synopsis = str(form.get("synopsis") or "").strip()
    if not title or len(title) > 60:
        raise ApiError(400, "标题需为 1-60 字")
    if len(synopsis) > 500:
        raise ApiError(400, "简介最多 500 字")
    try:
        tags = __import__("json").loads(form.get("tags") or "[]")
    except ValueError:
        tags = []
    allowed = _work_tags(ctx)
    tags = [t for t in tags if t in allowed][:5]
    if not tags:
        raise ApiError(400, "请至少选择 1 个标签")
    now = time.time()
    with WRITE_LOCK:
        work_id, _ = ctx.conn.execute(
            """INSERT INTO works (user_id, title, synopsis, tags_json, video, cover, status, created_at)
               VALUES (?,?,?,?, '', '', 'pending', ?)""",
            (user["id"], title, synopsis, __import__("json").dumps(tags, ensure_ascii=False), now),
        )
        cover = ""
        if "cover" in files:
            cover = _move_into_work(work_id, files["cover"][1], "cover" + Path(files["cover"][1]).suffix)
        else:
            cover = _make_cover(work_id, title)
        first_video = ""
        if "video" in files:
            first_video = _move_into_work(work_id, files["video"][1], "ep1_" + Path(files["video"][1]).name)
            ctx.conn.execute(
                """INSERT INTO work_episodes (work_id, episode, video, status, created_at, safety_note)
                   VALUES (?,?,?, 'checking', ?, '')""",
                (work_id, 1, first_video, now),
            )
        ctx.conn.execute(
            "UPDATE works SET cover = ?, video = ? WHERE id = ?", (cover, first_video, work_id)
        )
        ctx.conn.commit()
        w = ctx.conn.one("SELECT * FROM works WHERE id = ?", (work_id,))
        eps = ctx.conn.query(
            "SELECT * FROM work_episodes WHERE work_id = ? ORDER BY episode", (work_id,)
        )
    from db import CONTENT

    CONTENT.invalidate()
    if first_video and eps:
        import moderation

        moderation.start(work_id, eps[0]["id"], 1, first_video, synopsis)
    return {"ok": True, "work": work_json(w, user["nickname"], [_ep_json(e) for e in eps])}


def api_work_episode_add(ctx, work_id: int):
    """给作品追加一集（自动编号），先进入自动机审。"""
    user = require_user(ctx)
    w = ctx.conn.one("SELECT * FROM works WHERE id = ?", (work_id,))
    if not w:
        raise ApiError(404, "作品不存在")
    if w["user_id"] != user["id"]:
        raise ApiError(403, "只能给自己的作品加集")
    if "video" not in ctx.files:
        raise ApiError(400, "请上传本集视频")
    now = time.time()
    with WRITE_LOCK:
        row = ctx.conn.one(
            "SELECT MAX(episode) AS m FROM work_episodes WHERE work_id = ?", (work_id,)
        )
        ep = int(row["m"] or 0) + 1
        url = _move_into_work(work_id, ctx.files["video"][1], f"ep{ep}_" + Path(ctx.files["video"][1]).name)
        eid, _ = ctx.conn.execute(
            """INSERT INTO work_episodes (work_id, episode, video, status, created_at, safety_note)
               VALUES (?,?,?, 'checking', ?, '')""",
            (work_id, ep, url, now),
        )
        if not w["video"]:
            ctx.conn.execute("UPDATE works SET video = ? WHERE id = ?", (url, work_id))
        ctx.conn.commit()
        e = ctx.conn.one("SELECT * FROM work_episodes WHERE id = ?", (eid,))
    import moderation

    moderation.start(work_id, eid, ep, url, w["synopsis"])
    return {"ok": True, "episode": _ep_json(e)}


def api_works_mine(ctx):
    user = require_user(ctx)
    rows = ctx.conn.query(
        "SELECT * FROM works WHERE user_id = ? ORDER BY created_at DESC", (user["id"],)
    )
    items = []
    for w in rows:
        eps = ctx.conn.query(
            "SELECT * FROM work_episodes WHERE work_id = ? ORDER BY episode", (w["id"],)
        )
        items.append(work_json(w, user["nickname"], [_ep_json(e) for e in eps]))
    return {"items": items}


def api_work_detail(ctx, work_id: int):
    w = ctx.conn.one("SELECT * FROM works WHERE id = ?", (work_id,))
    if not w:
        raise ApiError(404, "作品不存在")
    is_author = bool(ctx.user and ctx.user["id"] == w["user_id"])
    if w["status"] != "approved" and not is_author:
        raise ApiError(403, "作品审核中，仅作者可预览")
    eps = ctx.conn.query(
        "SELECT * FROM work_episodes WHERE work_id = ? ORDER BY episode", (work_id,)
    )
    if not is_author:
        eps = [e for e in eps if e["status"] == "approved"]
    author = ctx.conn.one("SELECT nickname FROM users WHERE id = ?", (w["user_id"],))
    return {"work": work_json(w, author["nickname"] if author else "", [_ep_json(e) for e in eps])}


# ------------------------------------------------------------------ 管理后台
def require_admin(ctx) -> dict:
    user = require_user(ctx)
    if not user.get("is_admin"):
        raise ApiError(403, "需要管理员权限")
    return user


def api_admin_register(ctx):
    """后台注册：必须提供数据库池中有效 CDK；用掉即删除并补生成一个。"""
    cdk = str(ctx.body.get("cdk") or "").strip().upper()
    username = str(ctx.body.get("username") or "").strip()
    password = str(ctx.body.get("password") or "")
    err = auth.validate_credentials(username, password)
    if err:
        raise ApiError(400, err)
    from db import add_cdks

    with WRITE_LOCK:
        if not ctx.conn.one("SELECT code FROM cdk_codes WHERE code = ?", (cdk,)):
            raise ApiError(403, "CDK 码不正确或已被使用")
        if ctx.conn.one("SELECT id FROM users WHERE username = ?", (username,)):
            raise ApiError(409, "用户名已被注册")
        user = auth.create_user(ctx.conn, username, password, "管理员")
        ctx.conn.execute("UPDATE users SET is_admin = 1 WHERE id = ?", (user["id"],))
        ctx.conn.execute("DELETE FROM cdk_codes WHERE code = ?", (cdk,))
        add_cdks(ctx.conn, 1)  # 用掉一个补一个，池保持 10 个
        token = auth.issue_token(ctx.conn, user["id"])
        ctx.conn.commit()
        row = ctx.conn.one("SELECT * FROM users WHERE id = ?", (user["id"],))
    return {"token": token, "me": auth.me_json(row, ctx.conn)}


def api_admin_cdks(ctx):
    require_admin(ctx)
    rows = ctx.conn.query("SELECT code, created_at FROM cdk_codes ORDER BY created_at, code")
    return {"items": rows}


def api_admin_cdk_generate(ctx):
    require_admin(ctx)
    from db import add_cdks, CDK_BATCH

    with WRITE_LOCK:
        made = add_cdks(ctx.conn, CDK_BATCH)
        ctx.conn.commit()
    return {"ok": True, "generated": made}


def api_admin_cdk_delete(ctx):
    require_admin(ctx)
    code = str(ctx.body.get("code") or "").strip().upper()
    with WRITE_LOCK:
        _, n = ctx.conn.execute("DELETE FROM cdk_codes WHERE code = ?", (code,))
        ctx.conn.commit()
    if not n:
        raise ApiError(404, "CDK 不存在")
    return {"ok": True}


def api_admin_stats(ctx):
    require_admin(ctx)
    c = ctx.conn
    now = time.time()
    day = 86400
    plays_trend = []
    for i in range(6, -1, -1):
        start = now - (i + 1) * day
        end = now - i * day
        plays_trend.append(c.one(
            "SELECT COUNT(*) AS n FROM watch_events WHERE updated_at >= ? AND updated_at < ?",
            (start, end))["n"])
    return {
        "users": c.one("SELECT COUNT(*) AS n FROM users")["n"],
        "works_total": c.one("SELECT COUNT(*) AS n FROM works")["n"],
        "works_checking": c.one("SELECT COUNT(*) AS n FROM work_episodes WHERE status='checking'")["n"],
        "works_pending": c.one("SELECT COUNT(*) AS n FROM work_episodes WHERE status='pending'")["n"],
        "works_approved": c.one("SELECT COUNT(*) AS n FROM work_episodes WHERE status='approved'")["n"],
        "works_rejected": c.one("SELECT COUNT(*) AS n FROM work_episodes WHERE status='rejected'")["n"],
        "comments_pending": c.one("SELECT COUNT(*) AS n FROM comments WHERE review_status='pending'")["n"],
        "comments_approved": c.one("SELECT COUNT(*) AS n FROM comments WHERE review_status='approved'")["n"],
        "plays_total": c.one("SELECT COUNT(*) AS n FROM watch_events")["n"],
        "dramas": len(ctx.content["dramas"]),
        "plays_trend": plays_trend,
    }


def api_admin_works(ctx):
    require_admin(ctx)
    status = ctx.query.get("status", ["all"])[0]
    works = ctx.conn.query(
        "SELECT w.*, u.nickname AS author FROM works w JOIN users u ON u.id = w.user_id "
        "ORDER BY w.created_at DESC LIMIT 200"
    )
    items = []
    for w in works:
        eps = ctx.conn.query(
            "SELECT * FROM work_episodes WHERE work_id = ? ORDER BY episode", (w["id"],)
        )
        if status in ("checking", "pending", "approved", "rejected"):
            eps = [e for e in eps if e["status"] == status]
            if not eps:
                continue
        items.append(work_json(w, w["author"], [_ep_json(e) for e in eps]))
    return {"items": items}


def api_admin_episode_review(ctx):
    require_admin(ctx)
    eid = _int(ctx.body.get("id"))
    action = str(ctx.body.get("action") or "")
    if action not in ("approve", "reject"):
        raise ApiError(400, "无效操作")
    e = ctx.conn.one("SELECT * FROM work_episodes WHERE id = ?", (eid,))
    if not e:
        raise ApiError(404, "剧集不存在")
    if e["status"] == "checking":
        raise ApiError(409, "该剧正在机审，请稍后再审")
    status = "approved" if action == "approve" else "rejected"
    now = time.time()
    with WRITE_LOCK:
        ctx.conn.execute(
            "UPDATE work_episodes SET status = ?, reviewed_at = ? WHERE id = ?",
            (status, now, eid),
        )
        # 作品状态：有任一通过集即上架，否则待审核
        n_ok = ctx.conn.one(
            "SELECT COUNT(*) AS n FROM work_episodes WHERE work_id = ? AND status = 'approved'",
            (e["work_id"],),
        )["n"]
        ctx.conn.execute(
            "UPDATE works SET status = ?, reviewed_at = ? WHERE id = ?",
            ("approved" if n_ok else "pending", now, e["work_id"]),
        )
        ctx.conn.commit()
    from db import CONTENT

    CONTENT.invalidate()
    from recservice import REC

    REC.invalidate()
    return {"ok": True, "status": status}


def api_admin_comments(ctx):
    require_admin(ctx)
    status = ctx.query.get("status", ["all"])[0]
    sql = ("SELECT c.*, u.nickname AS author FROM comments c "
           "JOIN users u ON u.id = c.user_id")
    params = ()
    if status in ("pending", "approved"):
        sql += " WHERE c.review_status = ?"
        params = (status,)
    sql += " ORDER BY c.created_at DESC LIMIT 300"
    rows = ctx.conn.query(sql, params)
    items = []
    for r in rows:
        d = ctx.content["drama_map"].get(r["drama_id"])
        items.append({
            "id": r["id"], "drama_id": r["drama_id"],
            "drama_title": d["title"] if d else f"作品{r['drama_id']}",
            "episode": r["episode"], "nickname": r["nickname"],
            "content": r["content"], "created_at": r["created_at"],
            "review_status": r["review_status"],
        })
    return {"items": items}


def api_admin_comment_rules_get(ctx):
    require_admin(ctx)
    row = ctx.conn.one("SELECT mode, words_json FROM comment_rules WHERE id = 1")
    words = __import__("json").loads(row["words_json"] or "[]") if row else []
    return {"mode": row["mode"] if row else "reject", "words": words}


def api_admin_comment_rules_save(ctx):
    require_admin(ctx)
    mode = str(ctx.body.get("mode") or "reject")
    if mode not in ("reject", "replace"):
        raise ApiError(400, "模式无效")
    raw = ctx.body.get("words") or []
    if isinstance(raw, str):
        raw = raw.splitlines()
    words, seen = [], set()
    for w in raw:
        w = str(w).strip()
        if w and len(w) <= 32 and w.lower() not in seen:
            seen.add(w.lower())
            words.append(w)
        if len(words) >= 500:
            break
    with WRITE_LOCK:
        ctx.conn.upsert(
            "comment_rules", ["id"],
            {"id": 1, "mode": mode,
             "words_json": __import__("json").dumps(words, ensure_ascii=False),
             "updated_at": time.time()},
            ["mode", "words_json", "updated_at"],
        )
        ctx.conn.commit()
    return {"ok": True, "mode": mode, "count": len(words)}


# ------------------------------------------------------------------ 视频违规词库
def api_admin_video_words(ctx):
    require_admin(ctx)
    rows = ctx.conn.query("SELECT id, word, created_at FROM video_words ORDER BY created_at, id")
    return {"items": rows}


def api_admin_video_words_add(ctx):
    require_admin(ctx)
    raw = ctx.body.get("words") or ctx.body.get("word") or []
    if isinstance(raw, str):
        raw = raw.splitlines()
    added, dup = [], 0
    with WRITE_LOCK:
        for w in raw:
            w = str(w).strip()
            if not w or len(w) > 64:
                continue
            if ctx.conn.one("SELECT id FROM video_words WHERE word = ?", (w,)):
                dup += 1
                continue
            ctx.conn.execute(
                "INSERT INTO video_words (word, created_at) VALUES (?, ?)", (w, time.time())
            )
            added.append(w)
        ctx.conn.commit()
    return {"ok": True, "added": added, "duplicate": dup}


def api_admin_video_words_delete(ctx):
    require_admin(ctx)
    wid = _int(ctx.body.get("id"))
    with WRITE_LOCK:
        _, n = ctx.conn.execute("DELETE FROM video_words WHERE id = ?", (wid,))
        ctx.conn.commit()
    if not n:
        raise ApiError(404, "词条不存在")
    return {"ok": True}


def api_admin_comment_review(ctx):
    require_admin(ctx)
    cid = _int(ctx.body.get("id"))
    action = str(ctx.body.get("action") or "")
    row = ctx.conn.one("SELECT * FROM comments WHERE id = ?", (cid,))
    if not row:
        raise ApiError(404, "评论不存在")
    with WRITE_LOCK:
        if action == "delete":
            ctx.conn.execute("DELETE FROM comments WHERE id = ?", (cid,))
        elif action == "approve":
            ctx.conn.execute(
                "UPDATE comments SET review_status = 'approved' WHERE id = ?", (cid,)
            )
        else:
            raise ApiError(400, "无效操作")
        ctx.conn.commit()
    return {"ok": True, "action": action}
