# -*- coding: utf-8 -*-
"""数据库层：SQLite（本地开发）/ MySQL（服务器部署）双后端。

- 业务 SQL 统一用 `?` 占位符，MySQL 后端自动转成 `%s`；
- 所有表结构在 init_db() 里自动创建；
- 剧集 / 分类 / 充值套餐 / 支付方式首次启动从 content.py 种子化入库，
  之后以数据库为准（改库即改内容，无需改代码）。
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path

import settings
from content import CATEGORIES, DRAMAS

WRITE_LOCK = threading.Lock()

# 用户发布作品并入内容流时的 ID 偏移（避免与剧集 ID 冲突）
WORK_ID_BASE = 100000

# ------------------------------------------------------------------ DDL
_SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    pass_salt TEXT NOT NULL,
    pass_hash TEXT NOT NULL,
    nickname TEXT NOT NULL,
    uid TEXT NOT NULL UNIQUE,
    coins INTEGER NOT NULL DEFAULT 0,
    member_until REAL,
    created_at REAL NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions (user_id);
CREATE TABLE IF NOT EXISTS dramas (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    en TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    genres_json TEXT NOT NULL DEFAULT '[]',
    episodes INTEGER NOT NULL DEFAULT 0,
    rating REAL NOT NULL DEFAULT 0,
    plays TEXT NOT NULL DEFAULT '0',
    plays_num INTEGER NOT NULL DEFAULT 0,
    actors TEXT NOT NULL DEFAULT '',
    release_year TEXT NOT NULL DEFAULT '',
    tagline TEXT NOT NULL DEFAULT '',
    synopsis TEXT NOT NULL DEFAULT '',
    accent TEXT NOT NULL DEFAULT '#FF4D6D',
    featured INTEGER NOT NULL DEFAULT 0,
    heat INTEGER NOT NULL DEFAULT 0,
    likes_base INTEGER NOT NULL DEFAULT 0,
    favs_base INTEGER NOT NULL DEFAULT 0,
    episode_seconds REAL NOT NULL DEFAULT 120,
    release_days_ago INTEGER NOT NULL DEFAULT 0,
    video TEXT NOT NULL DEFAULT '/media/oceans.mp4',
    cover TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    sort INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS history (
    user_id INTEGER NOT NULL,
    drama_id INTEGER NOT NULL,
    episode INTEGER NOT NULL DEFAULT 1,
    position REAL NOT NULL DEFAULT 0,
    duration REAL NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (user_id, drama_id)
);
CREATE TABLE IF NOT EXISTS watch_events (
    user_id INTEGER NOT NULL,
    drama_id INTEGER NOT NULL,
    episode INTEGER NOT NULL,
    seconds REAL NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (user_id, drama_id, episode)
);
CREATE TABLE IF NOT EXISTS favorites (
    user_id INTEGER NOT NULL,
    drama_id INTEGER NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (user_id, drama_id)
);
CREATE TABLE IF NOT EXISTS likes (
    user_id INTEGER NOT NULL,
    drama_id INTEGER NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (user_id, drama_id)
);
CREATE TABLE IF NOT EXISTS recommends (
    user_id INTEGER NOT NULL,
    drama_id INTEGER NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (user_id, drama_id)
);
CREATE TABLE IF NOT EXISTS shares (
    user_id INTEGER NOT NULL,
    drama_id INTEGER NOT NULL,
    share_n INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (user_id, drama_id)
);
CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    drama_id INTEGER NOT NULL,
    episode INTEGER NOT NULL DEFAULT 1,
    nickname TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL,
    review_status TEXT NOT NULL DEFAULT 'pending'
);
CREATE INDEX IF NOT EXISTS idx_comments_drama ON comments (drama_id, created_at);
CREATE TABLE IF NOT EXISTS works (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    synopsis TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    video TEXT NOT NULL,
    cover TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    reviewed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_works_user ON works (user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_works_status ON works (status);
CREATE TABLE IF NOT EXISTS cdk_codes (
    code TEXT PRIMARY KEY,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS comment_rules (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    mode TEXT NOT NULL DEFAULT 'reject',
    words_json TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS work_episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id INTEGER NOT NULL,
    episode INTEGER NOT NULL,
    video TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    reviewed_at REAL,
    safety_note TEXT NOT NULL DEFAULT '',
    UNIQUE (work_id, episode)
);
CREATE INDEX IF NOT EXISTS idx_episodes_work ON work_episodes (work_id, episode);
CREATE TABLE IF NOT EXISTS video_words (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    word TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL
);
"""

_MYSQL_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id INT AUTO_INCREMENT PRIMARY KEY,
        username VARCHAR(64) NOT NULL UNIQUE,
        pass_salt VARCHAR(32) NOT NULL,
        pass_hash VARCHAR(64) NOT NULL,
        nickname VARCHAR(64) NOT NULL,
        uid VARCHAR(16) NOT NULL UNIQUE,
        coins INT NOT NULL DEFAULT 0,
        member_until DOUBLE NULL,
        created_at DOUBLE NOT NULL,
        is_admin INT NOT NULL DEFAULT 0
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sessions (
        token VARCHAR(64) PRIMARY KEY,
        user_id INT NOT NULL,
        created_at DOUBLE NOT NULL,
        expires_at DOUBLE NOT NULL,
        KEY idx_sessions_user (user_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS dramas (
        id INT PRIMARY KEY,
        title VARCHAR(128) NOT NULL,
        en VARCHAR(128) NOT NULL DEFAULT '',
        tags_json TEXT NOT NULL,
        genres_json TEXT NOT NULL,
        episodes INT NOT NULL DEFAULT 0,
        rating DOUBLE NOT NULL DEFAULT 0,
        plays VARCHAR(32) NOT NULL DEFAULT '0',
        plays_num BIGINT NOT NULL DEFAULT 0,
        actors VARCHAR(255) NOT NULL DEFAULT '',
        release_year VARCHAR(8) NOT NULL DEFAULT '',
        tagline VARCHAR(255) NOT NULL DEFAULT '',
        synopsis TEXT NOT NULL,
        accent VARCHAR(16) NOT NULL DEFAULT '#FF4D6D',
        featured TINYINT NOT NULL DEFAULT 0,
        heat INT NOT NULL DEFAULT 0,
        likes_base INT NOT NULL DEFAULT 0,
        favs_base INT NOT NULL DEFAULT 0,
        episode_seconds DOUBLE NOT NULL DEFAULT 120,
        release_days_ago INT NOT NULL DEFAULT 0,
        video VARCHAR(255) NOT NULL DEFAULT '/media/oceans.mp4',
        cover VARCHAR(255) NOT NULL DEFAULT ''
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS categories (
        id INT AUTO_INCREMENT PRIMARY KEY,
        name VARCHAR(32) NOT NULL UNIQUE,
        sort INT NOT NULL DEFAULT 0
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS history (
        user_id INT NOT NULL,
        drama_id INT NOT NULL,
        episode INT NOT NULL DEFAULT 1,
        position DOUBLE NOT NULL DEFAULT 0,
        duration DOUBLE NOT NULL DEFAULT 0,
        updated_at DOUBLE NOT NULL,
        PRIMARY KEY (user_id, drama_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS watch_events (
        user_id INT NOT NULL,
        drama_id INT NOT NULL,
        episode INT NOT NULL,
        seconds DOUBLE NOT NULL DEFAULT 0,
        updated_at DOUBLE NOT NULL,
        PRIMARY KEY (user_id, drama_id, episode)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS favorites (
        user_id INT NOT NULL,
        drama_id INT NOT NULL,
        created_at DOUBLE NOT NULL,
        PRIMARY KEY (user_id, drama_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS likes (
        user_id INT NOT NULL,
        drama_id INT NOT NULL,
        created_at DOUBLE NOT NULL,
        PRIMARY KEY (user_id, drama_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS recommends (
        user_id INT NOT NULL,
        drama_id INT NOT NULL,
        created_at DOUBLE NOT NULL,
        PRIMARY KEY (user_id, drama_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS shares (
        user_id INT NOT NULL,
        drama_id INT NOT NULL,
        share_n INT NOT NULL DEFAULT 0,
        updated_at DOUBLE NOT NULL,
        PRIMARY KEY (user_id, drama_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS comments (
        id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        drama_id INT NOT NULL,
        episode INT NOT NULL DEFAULT 1,
        nickname VARCHAR(64) NOT NULL,
        content VARCHAR(600) NOT NULL,
        created_at DOUBLE NOT NULL,
        review_status VARCHAR(16) NOT NULL DEFAULT 'pending',
        KEY idx_comments_drama (drama_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS works (
        id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        title VARCHAR(128) NOT NULL,
        synopsis TEXT NOT NULL,
        tags_json TEXT NOT NULL,
        video VARCHAR(255) NOT NULL,
        cover VARCHAR(255) NOT NULL DEFAULT '',
        status VARCHAR(16) NOT NULL DEFAULT 'pending',
        created_at DOUBLE NOT NULL,
        reviewed_at DOUBLE NULL,
        KEY idx_works_user (user_id, created_at),
        KEY idx_works_status (status)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS cdk_codes (
        code VARCHAR(11) PRIMARY KEY,
        created_at DOUBLE NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS comment_rules (
        id INT PRIMARY KEY,
        mode VARCHAR(16) NOT NULL DEFAULT 'reject',
        words_json TEXT NOT NULL,
        updated_at DOUBLE NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS work_episodes (
        id INT AUTO_INCREMENT PRIMARY KEY,
        work_id INT NOT NULL,
        episode INT NOT NULL,
        video VARCHAR(255) NOT NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'pending',
        created_at DOUBLE NOT NULL,
        reviewed_at DOUBLE NULL,
        safety_note TEXT NOT NULL,
        UNIQUE (work_id, episode),
        KEY idx_episodes_work (work_id, episode)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS video_words (
        id INT AUTO_INCREMENT PRIMARY KEY,
        word VARCHAR(64) NOT NULL UNIQUE,
        created_at DOUBLE NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
]


# ------------------------------------------------------------------ 连接
class Connection:
    """统一封装：query 返回 dict 列表；execute 返回 (lastrowid, rowcount)。"""

    def __init__(self, raw, backend: str):
        self.raw = raw
        self.backend = backend

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.backend == "mysql" else sql

    def query(self, sql: str, params=()) -> list[dict]:
        sql = self._sql(sql)
        if self.backend == "mysql":
            with self.raw.cursor() as cur:
                cur.execute(sql, params)
                return list(cur.fetchall())
        cur = self.raw.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]

    def one(self, sql: str, params=()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params=()) -> tuple[int, int]:
        sql = self._sql(sql)
        if self.backend == "mysql":
            with self.raw.cursor() as cur:
                cur.execute(sql, params)
                return cur.lastrowid, cur.rowcount
        cur = self.raw.execute(sql, params)
        return cur.lastrowid, cur.rowcount

    def upsert(self, table: str, key_cols: list[str], row: dict, update_cols: list[str]):
        """按主键 upsert，两种后端各自生成方言 SQL。"""
        cols = list(row.keys())
        if self.backend == "mysql":
            sets = ", ".join(f"{c} = VALUES({c})" for c in update_cols)
            sql = (
                f"INSERT INTO {table} ({', '.join(cols)}) "
                f"VALUES ({', '.join('?' for _ in cols)}) "
                f"ON DUPLICATE KEY UPDATE {sets}"
            )
            return self.execute(sql, [row[c] for c in cols])
        sets = ", ".join(f"{c} = excluded.{c}" for c in update_cols)
        sql = (
            f"INSERT INTO {table} ({', '.join(cols)}) "
            f"VALUES ({', '.join('?' for _ in cols)}) "
            f"ON CONFLICT({', '.join(key_cols)}) DO UPDATE SET {sets}"
        )
        return self.execute(sql, [row[c] for c in cols])

    def commit(self):
        self.raw.commit()

    def rollback(self):
        try:
            self.raw.rollback()
        except Exception:
            pass

    def close(self):
        try:
            self.raw.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        self.close()
        return False


def connect() -> Connection:
    if settings.DB_BACKEND == "mysql":
        import pymysql  # 延迟导入：SQLite 模式零第三方依赖
        from pymysql.cursors import DictCursor

        raw = pymysql.connect(
            host=settings.MYSQL["host"],
            port=settings.MYSQL["port"],
            user=settings.MYSQL["user"],
            password=settings.MYSQL["password"],
            database=settings.MYSQL["database"],
            charset="utf8mb4",
            cursorclass=DictCursor,
            autocommit=False,
            connect_timeout=10,
            read_timeout=30,
            write_timeout=30,
        )
        return Connection(raw, "mysql")
    settings.SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(settings.SQLITE_PATH, timeout=15)
    raw.row_factory = sqlite3.Row
    raw.execute("PRAGMA journal_mode=WAL")
    raw.execute("PRAGMA foreign_keys=ON")
    return Connection(raw, "sqlite")


# ------------------------------------------------------------------ 初始化与种子数据
def _plays_to_num(text: str) -> int:
    m = re.match(r"([\d.]+)\s*(亿|万)?", str(text))
    if not m:
        return 0
    value = float(m.group(1))
    unit = {"亿": 100_000_000, "万": 10_000}.get(m.group(2), 1)
    return int(value * unit)


def init_db():
    with connect() as conn:
        if conn.backend == "mysql":
            for stmt in _MYSQL_SCHEMA:
                conn.execute(stmt)
        else:
            conn.raw.executescript(_SQLITE_SCHEMA)
        _migrate(conn)
        _recover_stuck_checking(conn)
        _seed_content(conn)
        _seed_admin(conn)
        _seed_cdks(conn)
        _seed_comment_rules(conn)


def _recover_stuck_checking(conn: Connection):
    """上次进程退出时仍在机审的集会永远卡在 checking，启动时转人工待审。"""
    conn.execute(
        "UPDATE work_episodes SET status = 'pending', "
        "safety_note = '服务重启，机审中断，转人工待审' WHERE status = 'checking'"
    )
    conn.commit()


CDK_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 去掉易混淆的 I/O/0/1
CDK_LENGTH = 11
CDK_BATCH = 10


def gen_cdk() -> str:
    import secrets

    return "".join(secrets.choice(CDK_ALPHABET) for _ in range(CDK_LENGTH))


def add_cdks(conn: Connection, n: int) -> list[str]:
    """生成 n 个不重复的 11 位 CDK 入库。"""
    made = []
    now = time.time()
    for _ in range(n):
        for _try in range(50):
            code = gen_cdk()
            if not conn.one("SELECT code FROM cdk_codes WHERE code = ?", (code,)):
                conn.execute("INSERT INTO cdk_codes (code, created_at) VALUES (?, ?)", (code, now))
                made.append(code)
                break
    return made


def _seed_cdks(conn: Connection):
    if conn.one("SELECT code FROM cdk_codes LIMIT 1"):
        return
    add_cdks(conn, CDK_BATCH)
    conn.commit()


DEFAULT_BANNED_WORDS = ["代刷", "刷单", "加微信", "加QQ", "博彩", "赌博", "色情", "代充"]


def _seed_comment_rules(conn: Connection):
    if conn.one("SELECT id FROM comment_rules WHERE id = 1"):
        return
    conn.execute(
        "INSERT INTO comment_rules (id, mode, words_json, updated_at) VALUES (1, 'reject', ?, ?)",
        (json.dumps(DEFAULT_BANNED_WORDS, ensure_ascii=False), time.time()),
    )
    conn.commit()


def _migrate(conn: Connection):
    """老库升级：补列（已存在则忽略）。"""
    for table, column, ddl in (
        ("comments", "review_status", "VARCHAR(16) NOT NULL DEFAULT 'pending'"),
        ("users", "is_admin", "INT NOT NULL DEFAULT 0"),
        ("work_episodes", "safety_note", "TEXT"),
    ):
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
            conn.commit()
        except Exception:  # noqa: BLE001 - 列已存在
            conn.rollback()
    # 存量评论默认进入待处理审核队列
    conn.execute("UPDATE comments SET review_status = 'pending' WHERE review_status IS NULL")
    conn.execute("UPDATE work_episodes SET safety_note = '' WHERE safety_note IS NULL")
    conn.commit()
    _migrate_works_to_episodes(conn)


def _migrate_works_to_episodes(conn: Connection):
    """旧版"一作品=单视频"升级为逐集存储：建作品独立文件夹并生成第 1 集记录。"""
    if not conn.one("SELECT id FROM works LIMIT 1"):
        return
    if conn.one("SELECT id FROM work_episodes LIMIT 1"):
        return
    import shutil

    for w in conn.query("SELECT * FROM works"):
        wdir = settings.MEDIA_DIR / "uploads" / f"work_{w['id']}"
        wdir.mkdir(parents=True, exist_ok=True)
        video = w["video"] or ""
        if video.startswith("/media/"):
            old = settings.MEDIA_DIR / video[len("/media/"):]
            if old.exists():
                dest = wdir / old.name
                shutil.move(str(old), str(dest))
                video = f"/media/uploads/work_{w['id']}/{old.name}"
        status = "approved" if w["status"] == "approved" else "pending"
        conn.execute(
            """INSERT INTO work_episodes (work_id, episode, video, status, created_at, reviewed_at, safety_note)
               VALUES (?,?,?,?,?,?,'')""",
            (w["id"], 1, video, status, w["created_at"], w["reviewed_at"]),
        )
        conn.execute("UPDATE works SET video = ? WHERE id = ?", (video, w["id"]))
    conn.commit()


def _seed_admin(conn: Connection):
    import auth  # 局部导入避免循环

    name = settings.ADMIN_USERNAME
    if conn.one("SELECT id FROM users WHERE username = ?", (name,)):
        conn.execute("UPDATE users SET is_admin = 1 WHERE username = ?", (name,))
        conn.commit()
        return
    salt = __import__("secrets").token_hex(16)
    now = time.time()
    conn.execute(
        """INSERT INTO users (username, pass_salt, pass_hash, nickname, uid, created_at, is_admin)
           VALUES (?,?,?,?,?,?,1)""",
        (name, salt, auth.hash_password(settings.ADMIN_PASSWORD, salt),
         "管理员", auth._gen_uid(conn), now),
    )
    conn.commit()


def _seed_content(conn: Connection):
    if conn.one("SELECT id FROM dramas LIMIT 1"):
        return
    genre_set = {c for c in CATEGORIES if c != "推荐"}
    now_year = time.localtime().tm_year
    for d in DRAMAS:
        tags = list(d["tags"])
        genres = [t for t in tags if t in genre_set] or tags[:1]
        year = str(d.get("year", now_year))
        try:
            age = max(0, (now_year - int(year)) * 365 + 30)
        except ValueError:
            age = 30
        conn.execute(
            """INSERT INTO dramas
               (id, title, en, tags_json, genres_json, episodes, rating, plays, plays_num,
                actors, release_year, tagline, synopsis, accent, featured, heat,
                likes_base, favs_base, episode_seconds, release_days_ago, video, cover)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                d["id"], d["title"], d.get("en", ""), json.dumps(tags, ensure_ascii=False),
                json.dumps(genres, ensure_ascii=False), d["episodes"], d["rating"],
                d.get("plays", "0"), _plays_to_num(d.get("plays", "0")),
                d.get("actors", ""), year, d.get("tagline", ""), d.get("synopsis", ""),
                d.get("accent", "#FF4D6D"), int(d.get("featured", 0)), d.get("heat", 0),
                int(d.get("likes", 0)), int(d.get("favs", 0)), 120.0, age,
                "/media/oceans.mp4", f"/static/covers/{d['id']}.jpg",
            ),
        )
    for i, name in enumerate(CATEGORIES):
        conn.execute("INSERT INTO categories (name, sort) VALUES (?, ?)", (name, i))


# ------------------------------------------------------------------ 内容读取（带缓存）
class ContentStore:
    """剧集 / 分类 / 套餐 / 支付方式：从数据库读，短 TTL 缓存。"""

    def __init__(self, ttl: float | None = None):
        self.ttl = ttl if ttl is not None else settings.CONTENT_CACHE_SECONDS
        self._lock = threading.Lock()
        self._at = 0.0
        self._data = None

    def invalidate(self):
        with self._lock:
            self._at = 0.0

    def get(self) -> dict:
        now = time.time()
        with self._lock:
            if self._data is not None and now - self._at < self.ttl:
                return self._data
        with connect() as conn:
            rows = conn.query("SELECT * FROM dramas ORDER BY id")
            dramas = []
            for r in rows:
                r["tags"] = json.loads(r.pop("tags_json") or "[]")
                r["genres"] = json.loads(r.pop("genres_json") or "[]")
                r["year"] = r.pop("release_year")
                r["featured"] = bool(r["featured"])
                dramas.append(r)
            categories = [r["name"] for r in conn.query("SELECT name FROM categories ORDER BY sort, id")]
            genre_set = {c for c in categories if c != "推荐"}
            # 审核通过的用户作品并入内容流（逐集：只计审核通过的集）
            for w in conn.query("SELECT * FROM works WHERE status = 'approved' ORDER BY id"):
                eps = conn.query(
                    "SELECT episode, video FROM work_episodes "
                    "WHERE work_id = ? AND status = 'approved' ORDER BY episode",
                    (w["id"],),
                )
                if not eps:
                    continue
                tags = json.loads(w["tags_json"] or "[]")
                dramas.append({
                    "id": WORK_ID_BASE + w["id"],
                    "title": w["title"], "en": "",
                    "tags": tags,
                    "genres": [t for t in tags if t in genre_set] or tags[:1],
                    "episodes": len(eps), "rating": 8.0, "plays": "0", "plays_num": 0,
                    "actors": "", "year": str(time.localtime().tm_year),
                    "tagline": (w["synopsis"] or "")[:40], "synopsis": w["synopsis"],
                    "accent": "#FF4D6D", "featured": False, "heat": 10,
                    "likes_base": 0, "favs_base": 0, "episode_seconds": 120.0,
                    "release_days_ago": 0, "video": eps[0]["video"],
                    "videos": [e["video"] for e in eps],
                    "cover": w["cover"],
                    "work_id": w["id"], "work_user_id": w["user_id"],
                })
        data = {
            "dramas": dramas,
            "drama_map": {d["id"]: d for d in dramas},
            "categories": categories,
        }
        with self._lock:
            self._data = data
            self._at = time.time()
        return data


CONTENT = ContentStore()


def mysql_schema_sql() -> str:
    """导出 MySQL 建表语句（部署文档 / 手工初始化用）。"""
    return ";\n\n".join(_MYSQL_SCHEMA) + ";\n"


if __name__ == "__main__":
    import sys

    if "--print-schema" in sys.argv:
        print(mysql_schema_sql())
    else:
        settings.validate_production_secrets()
        init_db()
        print(f"init_db 完成（backend={settings.DB_BACKEND}）")
