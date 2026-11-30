# -*- coding: utf-8 -*-
"""静态校验 MySQL 方言 SQL：建表语句 + 代码里全部 DML。

用 ast 提取完整字符串（含隐式拼接与 f-string），sqlglot 按 mysql 方言解析。
运行：python scripts/validate_mysql_sql.py
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "data" / "pylibs"))

import sqlglot  # noqa: E402

import db  # noqa: E402

failures = []
checked = 0


def check(sql: str, origin: str):
    global checked
    sql = " ".join(sql.split()).strip().rstrip(";")
    if not sql:
        return
    checked += 1
    try:
        sqlglot.parse(sql, dialect="mysql")
    except Exception as exc:  # noqa: BLE001
        failures.append((origin, sql[:110], str(exc)[:180]))


def strings_from(path: Path, skip_names=()):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skip_nodes = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id in skip_names:
                    for sub in ast.walk(node.value):
                        skip_nodes.add(id(sub))
    out = []
    joined_parts = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            for sub in ast.walk(node):
                if isinstance(sub, ast.Constant):
                    joined_parts.add(id(sub))
    for node in ast.walk(tree):
        if id(node) in skip_nodes or id(node) in joined_parts:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.append(node.value)
        elif isinstance(node, ast.JoinedStr):
            parts = []
            for v in node.values:
                if isinstance(v, ast.Constant):
                    parts.append(str(v.value))
                else:
                    parts.append("likes")  # f-string 里的表名等
            out.append("".join(parts))
    return out


KEYWORDS = ("SELECT ", "INSERT ", "UPDATE ", "DELETE ", "CREATE ")

# 1) MySQL 建表语句
for stmt in db._MYSQL_SCHEMA:
    check(stmt, "db._MYSQL_SCHEMA")

# 2) 业务代码中的全部 SQL（跳过 SQLite 专用 DDL）
for name, skip in [
    ("api.py", ()), ("auth.py", ()), ("recservice.py", ()),
    ("db.py", ("_SQLITE_SCHEMA",)), ("scripts/migrate_sqlite.py", ()),
]:
    path = ROOT / name
    for s in strings_from(path, skip):
        up = " ".join(s.split()).upper()
        if not any(up.startswith(k) for k in KEYWORDS):
            continue
        check(s.replace("%s", "?"), name)

# 3) upsert 生成的 MySQL 方言（与 db.Connection.upsert 相同逻辑）
for table, cols, updates in [
    ("history", ["user_id", "drama_id", "episode", "position", "duration", "updated_at"],
     ["episode", "position", "duration", "updated_at"]),
    ("watch_events", ["user_id", "drama_id", "episode", "seconds", "updated_at"],
     ["seconds", "updated_at"]),
    ("shares", ["user_id", "drama_id", "share_n", "updated_at"], ["share_n", "updated_at"]),
]:
    sets = ", ".join(f"{c} = VALUES({c})" for c in updates)
    sql = (
        f"INSERT INTO {table} ({', '.join(cols)}) "
        f"VALUES ({', '.join('?' for _ in cols)}) "
        f"ON DUPLICATE KEY UPDATE {sets}"
    )
    check(sql, f"upsert:{table}")

print(f"checked={checked} failures={len(failures)}")
for origin, sql, err in failures:
    print("FAIL", origin, "|", sql, "|", err)
sys.exit(1 if failures else 0)
