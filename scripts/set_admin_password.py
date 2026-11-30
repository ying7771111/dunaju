# -*- coding: utf-8 -*-
"""修改任意账号（含管理员）的登录密码：python scripts/set_admin_password.py --username admin --password 新密码"""
from __future__ import annotations

import argparse
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import auth  # noqa: E402
import db  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--username", required=True)
    ap.add_argument("--password", required=True)
    args = ap.parse_args()
    err = auth.validate_credentials(args.username, args.password)
    if err:
        raise SystemExit(err)
    with db.connect() as conn:
        row = conn.one("SELECT id FROM users WHERE username = ?", (args.username,))
        if not row:
            raise SystemExit(f"账号不存在：{args.username}")
        salt = secrets.token_hex(16)
        with db.WRITE_LOCK:
            conn.execute(
                "UPDATE users SET pass_salt = ?, pass_hash = ? WHERE id = ?",
                (salt, auth.hash_password(args.password, salt), row["id"]),
            )
            # 改密后吊销该账号全部会话，强制重新登录
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],))
            conn.commit()
    print(f"已更新 {args.username} 的密码，并吊销其全部登录会话")


if __name__ == "__main__":
    main()
