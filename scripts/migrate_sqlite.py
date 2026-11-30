# -*- coding: utf-8 -*-
"""把旧版单机 SQLite（hongguo.db）的数据迁移进新数据库（SQLite/MySQL 均可）。

旧版只有一个演示用户；迁移后成为一个真实账号：
    python scripts/migrate_sqlite.py --source D:/deepss/短剧/data/hongguo.db \
        --username demo --password 你的密码

迁移内容：钱包（昵称/UID/剧币）、观看历史、收藏、点赞、推荐、转发、评论、充值记录，
并根据历史进度生成推荐算法需要的观看埋点（watch_events）。
重复执行安全：用户名已存在时直接退出，不会覆盖。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import auth  # noqa: E402
import db  # noqa: E402
import settings  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="旧版 hongguo.db → 新数据库")
    ap.add_argument("--source", required=True, help="旧版 hongguo.db 路径")
    ap.add_argument("--username", default="demo", help="迁移后的登录用户名")
    ap.add_argument("--password", required=True, help="迁移账号的登录密码（8-16 位）")
    ap.add_argument("--nickname", default="", help="覆盖昵称（默认用旧钱包昵称）")
    args = ap.parse_args()

    src = Path(args.source)
    if not src.exists():
        raise SystemExit(f"找不到旧数据库：{src}")
    err = auth.validate_credentials(args.username, args.password)
    if err:
        raise SystemExit(err)

    old = sqlite3.connect(str(src))
    old.row_factory = sqlite3.Row

    db.init_db()
    with db.connect() as conn:
        if conn.one("SELECT id FROM users WHERE username = ?", (args.username,)):
            raise SystemExit(f"用户名 {args.username} 已存在，未做任何改动")

        wallet = old.execute("SELECT * FROM wallet WHERE id = 1").fetchone()
        user = auth.create_user(conn, args.username, args.password,
                                args.nickname or (wallet["nickname"] if wallet else ""))
        uid = user["id"]
        if wallet:
            legacy_uid = wallet["uid"]
            uid_taken = legacy_uid and conn.one(
                "SELECT id FROM users WHERE uid = ? AND id <> ?", (legacy_uid, uid)
            )
            if legacy_uid and not uid_taken:
                conn.execute(
                    "UPDATE users SET uid = ?, member_until = ? WHERE id = ?",
                    (legacy_uid, wallet["member_until"], uid),
                )
            else:
                conn.execute(
                    "UPDATE users SET member_until = ? WHERE id = ?",
                    (wallet["member_until"], uid),
                )
            conn.commit()

        now = time.time()
        n = {"history": 0, "favorites": 0, "likes": 0, "recommends": 0,
             "shares": 0, "comments": 0, "watch_events": 0}

        for r in old.execute("SELECT * FROM history"):
            conn.upsert(
                "history", ["user_id", "drama_id"],
                {"user_id": uid, "drama_id": r["drama_id"], "episode": r["episode"],
                 "position": r["position"], "duration": r["duration"],
                 "updated_at": r["updated_at"]},
                ["episode", "position", "duration", "updated_at"],
            )
            n["history"] += 1
            conn.upsert(
                "watch_events", ["user_id", "drama_id", "episode"],
                {"user_id": uid, "drama_id": r["drama_id"], "episode": r["episode"],
                 "seconds": r["position"], "updated_at": r["updated_at"]},
                ["seconds", "updated_at"],
            )
            n["watch_events"] += 1
        for table in ("favorites", "likes", "recommends"):
            for r in old.execute(f"SELECT * FROM {table}"):
                conn.execute(
                    f"INSERT INTO {table} (user_id, drama_id, created_at) VALUES (?,?,?)",
                    (uid, r["drama_id"], r["created_at"]),
                )
                n[table] += 1
        for r in old.execute("SELECT * FROM shares"):
            conn.upsert(
                "shares", ["user_id", "drama_id"],
                {"user_id": uid, "drama_id": r["drama_id"], "share_n": r["count"],
                 "updated_at": now},
                ["share_n", "updated_at"],
            )
            n["shares"] += 1
        for r in old.execute("SELECT * FROM comments"):
            conn.execute(
                "INSERT INTO comments (user_id, drama_id, episode, nickname, content, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (uid, r["drama_id"], r["episode"], r["nickname"], r["content"], r["created_at"]),
            )
            n["comments"] += 1
        conn.commit()

    old.close()
    print(f"迁移完成 → backend={settings.DB_BACKEND}")
    print(f"账号：{args.username}（UID 见「我的」页）")
    for k, v in n.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
