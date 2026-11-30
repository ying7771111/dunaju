# -*- coding: utf-8 -*-
"""账号系统：注册 / 登录 / 会话令牌（纯标准库）。

- 密码：PBKDF2-HMAC-SHA256，20 万次迭代，随机盐；
- 令牌：secrets.token_urlsafe(32)，存 sessions 表，默认 30 天有效；
- 请求头：Authorization: Bearer <token>。
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time

import settings
from db import Connection

_ITERATIONS = 200_000
_USERNAME_RE = re.compile(r"^[\w\u4e00-\u9fff]{2,20}$")

# 简单内存频控：注册/登录 每 IP 每分钟最多 30 次
_RATE_LOCK = threading.Lock()
_RATE: dict[str, list[float]] = {}
_RATE_LIMIT = settings.AUTH_RATE_LIMIT
_RATE_WINDOW = 60.0


def rate_ok(ip: str) -> bool:
    now = time.time()
    with _RATE_LOCK:
        bucket = [t for t in _RATE.get(ip, []) if now - t < _RATE_WINDOW]
        if len(bucket) >= _RATE_LIMIT:
            _RATE[ip] = bucket
            return False
        bucket.append(now)
        _RATE[ip] = bucket
        if len(_RATE) > 10000:
            _RATE.clear()
        return True


def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), _ITERATIONS
    ).hex()


def validate_credentials(username: str, password: str) -> str | None:
    if not _USERNAME_RE.fullmatch(username or ""):
        return "用户名需为 2-20 位字母、数字、下划线或中文"
    if not isinstance(password, str) or len(password) < 8 or len(password) > 16:
        return "密码长度需为 8-16 位"
    return None


def _gen_uid(conn: Connection) -> str:
    for _ in range(50):
        uid = "DJ" + str(secrets.randbelow(900000) + 100000)
        if not conn.one("SELECT id FROM users WHERE uid = ?", (uid,)):
            return uid
    raise RuntimeError("生成 UID 失败")


def create_user(conn: Connection, username: str, password: str, nickname: str = "") -> dict:
    salt = secrets.token_hex(16)
    now = time.time()
    nickname = (nickname or "").strip()[:20] or f"剧友_{secrets.randbelow(9000) + 1000}"
    uid = _gen_uid(conn)
    user_id, _ = conn.execute(
        """INSERT INTO users (username, pass_salt, pass_hash, nickname, uid, created_at)
           VALUES (?,?,?,?,?,?)""",
        (username, salt, hash_password(password, salt), nickname, uid, now),
    )
    return {"id": user_id, "username": username, "nickname": nickname, "uid": uid}


def issue_token(conn: Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    conn.execute(
        "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?,?,?,?)",
        (token, user_id, now, now + settings.TOKEN_TTL_SECONDS),
    )
    # 顺手清理过期会话
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
    return token


def user_by_token(conn: Connection, token: str) -> dict | None:
    if not token:
        return None
    row = conn.one(
        """SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
           WHERE s.token = ? AND s.expires_at > ?""",
        (token, time.time()),
    )
    return row


def revoke_token(conn: Connection, token: str):
    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def verify_login(conn: Connection, username: str, password: str) -> dict | None:
    row = conn.one("SELECT * FROM users WHERE username = ?", (username,))
    if not row:
        # 常数时间兜底，避免用户名枚举的时间侧信道
        hash_password(password or "", "00" * 16)
        return None
    expect = row["pass_hash"]
    actual = hash_password(password or "", row["pass_salt"])
    if not hmac.compare_digest(expect, actual):
        return None
    return row


def me_json(user: dict, conn: Connection) -> dict:
    history_count = conn.one(
        "SELECT COUNT(*) AS n FROM history WHERE user_id = ?", (user["id"],)
    )["n"]
    favorite_count = conn.one(
        "SELECT COUNT(*) AS n FROM favorites WHERE user_id = ?", (user["id"],)
    )["n"]
    liked_count = conn.one(
        "SELECT COUNT(*) AS n FROM likes WHERE user_id = ?", (user["id"],)
    )["n"]
    last = conn.one(
        "SELECT drama_id, episode FROM history WHERE user_id = ? ORDER BY updated_at DESC LIMIT 1",
        (user["id"],),
    )
    member_until = user.get("member_until")
    return {
        "id": user["id"],
        "username": user["username"],
        "nickname": user["nickname"],
        "uid": user["uid"],
        "member": bool(member_until and member_until > time.time()),
        "created_at": user["created_at"],
        "history_count": history_count,
        "favorite_count": favorite_count,
        "liked_count": liked_count,
        "last_drama_id": last["drama_id"] if last else None,
        "last_episode": last["episode"] if last else 1,
    }
