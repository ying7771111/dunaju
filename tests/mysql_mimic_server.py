# -*- coding: utf-8 -*-
"""测试用 MySQL 协议仿真器（mysql-mimic + sqlglot + SQLite 存储）。

用途：在没有真实 MySQL 的机器上，把应用的 MySQL 代码路径
（PyMySQL 连接、%s 占位符、MySQL DDL、ON DUPLICATE KEY UPDATE）
完整跑一遍：客户端 SQL 按 MySQL 方言解析，再转译到 SQLite 执行。
注意：这是方言/链路验证，不替代真实 MySQL 的最终验收。
"""
from __future__ import annotations

import asyncio
import contextvars
import sqlite3
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data" / "pylibs"))

from sqlglot import exp  # noqa: E402
from mysql_mimic import MysqlServer, Session  # noqa: E402
from mysql_mimic.auth import (  # noqa: E402
    IdentityProvider,
    NativePasswordAuthPlugin,
    User,
)
from mysql_mimic.connection import Connection  # noqa: E402


class _TestIdentity(IdentityProvider):
    """测试账号：任意用户名 + 固定密码 test。"""

    async def get_user(self, username):
        return User(
            name=username,
            auth_plugin=NativePasswordAuthPlugin.name,
            auth_string=NativePasswordAuthPlugin.create_auth_string("test"),
        )

_orig_ok_or_eof = Connection.ok_or_eof


def _ok_or_eof(self, affected_rows=0, last_insert_id=0, warnings=0, flags=0):
    sess = getattr(self, "session", None)
    return _orig_ok_or_eof(
        self,
        affected_rows=affected_rows or getattr(sess, "_affected", 0),
        last_insert_id=last_insert_id or getattr(sess, "_last_id", 0),
        warnings=warnings,
        flags=flags,
    )


Connection.ok_or_eof = _ok_or_eof

_orig_ok = Connection.ok


def _ok(self, **kwargs):
    sess = getattr(self, "session", None)
    kwargs.setdefault("last_insert_id", getattr(sess, "_last_id", 0))
    kwargs.setdefault("affected_rows", getattr(sess, "_affected", 0))
    return _orig_ok(self, **kwargs)


Connection.ok = _ok


class SqliteBackedSession(Session):
    """MySQL 方言进，SQLite 执行出。"""

    def __init__(self, db_path: str):
        super().__init__()
        self.conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)

    async def query(self, expression, sql, attrs):
        self._last_id = 0
        self._affected = 0
        e = expression

        if isinstance(e, exp.Create):
            indexes = list(e.find_all(exp.IndexColumnConstraint))
            for idx in indexes:
                idx.pop()
            self.conn.execute(e.sql(dialect="sqlite"))
            table = e.this.this.name if isinstance(e.this, exp.Schema) else e.this.name
            for idx in indexes:
                name = idx.this.name if idx.this is not None else ""
                cols = [c.name for c in idx.find_all(exp.Column)]
                if name and cols:
                    self.conn.execute(
                        f'CREATE INDEX IF NOT EXISTS "{name}" ON "{table}" ({", ".join(cols)})'
                    )
            return [], []

        if isinstance(e, exp.Insert) and e.args.get("conflict"):
            conflict = e.args["conflict"]
            schema = e.this
            table = schema.this.name if isinstance(schema, exp.Schema) else schema.name
            cols = [c.name for c in schema.expressions] if isinstance(schema, exp.Schema) else []
            pk = [r[1] for r in self.conn.execute(f'PRAGMA table_info("{table}")') if r[5]]
            values_sql = e.expression.sql(dialect="sqlite")
            sets = ", ".join(
                f"{eq.this.name} = excluded.{eq.this.name}" for eq in conflict.expressions
            )
            stmt = (
                f'INSERT INTO "{table}" ({", ".join(cols)}) {values_sql} '
                f'ON CONFLICT({", ".join(pk)}) DO UPDATE SET {sets}'
            )
            cur = self.conn.execute(stmt)
            self._last_id = cur.lastrowid or 0
            self._affected = cur.rowcount or 0
            return [], []

        stmt = e.sql(dialect="sqlite")
        cur = self.conn.execute(stmt)
        if cur.description:
            cols = [d[0] for d in cur.description]
            return [tuple(r) for r in cur.fetchall()], cols
        self._last_id = cur.lastrowid or 0
        self._affected = cur.rowcount or 0
        return [], []


def start_mimic(db_path: str) -> int:
    """启动仿真 MySQL，返回监听端口（127.0.0.1）。"""
    loop = asyncio.new_event_loop()
    server = MysqlServer(
        session_factory=lambda: SqliteBackedSession(db_path),
        identity_provider=_TestIdentity(),
    )

    async def _start():
        await server.start_server(host="127.0.0.1", port=0)
        return server.sockets()[0].getsockname()[1]

    port = loop.run_until_complete(_start())
    threading.Thread(target=loop.run_forever, daemon=True).start()
    return port
