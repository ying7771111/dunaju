#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""短剧 · 服务端（HTTP + MySQL/SQLite + 推荐算法 + Range 视频流）。

启动：  python server.py [--open]
本地：  http://127.0.0.1:8765（默认 SQLite，零第三方依赖）
服务器：DB_BACKEND=mysql HOST=0.0.0.0 PORT=8765 python server.py
"""
import json
import mimetypes
import re
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import api
import auth
import db
import settings
from db import CONTENT

MAX_BODY = 1024 * 1024  # 1MB


class Ctx:
    def __init__(self, conn, query, body, user, token, content, ip, form=None, files=None):
        self.conn = conn
        self.query = query
        self.body = body
        self.user = user
        self.token = token
        self.content = content
        self.ip = ip
        self.form = form or {}
        self.files = files or {}


# ------------------------------------------------------------------ 路由表
ROUTES = [
    ("POST", r"/api/register", lambda c: api.api_register(c), True),
    ("POST", r"/api/login", lambda c: api.api_login(c), True),
    ("POST", r"/api/logout", lambda c: api.api_logout(c), False),
    ("GET", r"/api/bootstrap", lambda c: api.api_bootstrap(c), False),
    ("GET", r"/api/drama/(\d+)", lambda c, m: api.api_drama(c, int(m.group(1))), False),
    ("GET", r"/api/search", lambda c: api.api_search(c), False),
    ("GET", r"/api/recommendations", lambda c: api.api_recommendations(c), False),
    ("GET", r"/api/history", lambda c: api.api_history(c), False),
    ("POST", r"/api/history", lambda c: api.api_history_save(c), False),
    ("DELETE", r"/api/history/(\d+)", lambda c, m: api.api_history_delete(c, int(m.group(1))), False),
    ("DELETE", r"/api/history", lambda c: api.api_history_delete(c, 0), False),
    ("GET", r"/api/favorites", lambda c: api.api_favorites(c), False),
    ("GET", r"/api/liked", lambda c: api.api_liked(c), False),
    ("GET", r"/api/me", lambda c: api.api_me(c), False),
    ("POST", r"/api/favorite", lambda c: api.api_favorite(c), False),
    ("POST", r"/api/like", lambda c: api.api_like(c), False),
    ("POST", r"/api/recommend", lambda c: api.api_recommend(c), False),
    ("POST", r"/api/share", lambda c: api.api_share(c), False),
    ("GET", r"/api/comments", lambda c: api.api_comments(c), False),
    ("POST", r"/api/comments", lambda c: api.api_comment_save(c), False),
    ("POST", r"/api/works", lambda c: api.api_work_create(c), False),
    ("GET", r"/api/works/mine", lambda c: api.api_works_mine(c), False),
    ("GET", r"/api/work/(\d+)", lambda c, m: api.api_work_detail(c, int(m.group(1))), False),
    ("GET", r"/api/admin/stats", lambda c: api.api_admin_stats(c), False),
    ("POST", r"/api/admin/register", lambda c: api.api_admin_register(c), True),
    ("GET", r"/api/admin/cdks", lambda c: api.api_admin_cdks(c), False),
    ("POST", r"/api/admin/cdks/generate", lambda c: api.api_admin_cdk_generate(c), False),
    ("POST", r"/api/admin/cdks/delete", lambda c: api.api_admin_cdk_delete(c), False),
    ("GET", r"/api/admin/works", lambda c: api.api_admin_works(c), False),
    ("POST", r"/api/admin/works/review", lambda c: api.api_admin_episode_review(c), False),
    ("POST", r"/api/admin/episodes/review", lambda c: api.api_admin_episode_review(c), False),
    ("POST", r"/api/works/(\d+)/episodes", lambda c, m: api.api_work_episode_add(c, int(m.group(1))), False),
    ("GET", r"/api/admin/comments", lambda c: api.api_admin_comments(c), False),
    ("POST", r"/api/admin/comments/review", lambda c: api.api_admin_comment_review(c), False),
    ("GET", r"/api/admin/comment-rules", lambda c: api.api_admin_comment_rules_get(c), False),
    ("POST", r"/api/admin/comment-rules", lambda c: api.api_admin_comment_rules_save(c), False),
    ("GET", r"/api/admin/video-words", lambda c: api.api_admin_video_words(c), False),
    ("POST", r"/api/admin/video-words", lambda c: api.api_admin_video_words_add(c), False),
    ("POST", r"/api/admin/video-words/delete", lambda c: api.api_admin_video_words_delete(c), False),
]
COMPILED = [(m, re.compile(p + "$"), fn, rl) for m, p, fn, rl in ROUTES]


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "ShortDrama/2.0"
    protocol_version = "HTTP/1.1"

    # ---------- 工具
    def send_json(self, payload, status=200):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def read_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise api.ApiError(413, "请求体过大")
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}

    def read_multipart(self):
        """流式解析 multipart/form-data：字段进 fields，文件落盘进 files。"""
        ctype = self.headers.get("Content-Type") or ""
        m = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', ctype)
        if not m:
            raise api.ApiError(400, "缺少 multipart boundary")
        boundary = ("--" + (m.group(1) or m.group(2)).strip()).encode()
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            raise api.ApiError(400, "上传内容为空")
        if length > settings.MAX_UPLOAD_BYTES:
            raise api.ApiError(413, f"上传超过 {settings.MAX_UPLOAD_BYTES // 1048576}MB 限制")
        stream = self.rfile
        uploads = settings.MEDIA_DIR / "uploads"
        uploads.mkdir(parents=True, exist_ok=True)

        def lines():
            carry = b""
            remaining = length
            while remaining > 0:
                chunk = stream.read(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                carry += chunk
                while True:
                    idx = carry.find(b"\n")
                    if idx < 0:
                        break
                    yield carry[: idx + 1]
                    carry = carry[idx + 1:]
            if carry:
                yield carry

        it = lines()
        fields, files = {}, {}
        final = boundary + b"--"
        for line in it:  # 跳过 preamble
            if line.rstrip(b"\r\n") == boundary:
                break
        while True:
            hdrs = {}
            exhausted = True
            for line in it:
                exhausted = False
                s = line.decode("utf-8", "replace").strip()
                if not s:
                    break
                if ":" in s:
                    k, v = s.split(":", 1)
                    hdrs[k.lower()] = v.strip()
            if exhausted:
                break
            disp = hdrs.get("content-disposition", "")
            nm = re.search(r'name="([^"]*)"', disp)
            fm = re.search(r'filename="([^"]*)"', disp)
            name = nm.group(1) if nm else ""
            end_line = None
            if fm:
                fname = fm.group(1) or "upload.bin"
                ext = Path(fname).suffix.lower()
                if name == "video":
                    if ext not in (".mp4", ".mov", ".m4v", ".webm"):
                        ext = ".mp4"
                elif ext not in (".jpg", ".jpeg", ".png", ".webp"):
                    ext = ".jpg"
                dest = uploads / (uuid.uuid4().hex + ext)
                pending = None
                with open(dest, "wb") as out:
                    for line in it:
                        stripped = line.rstrip(b"\r\n")
                        if stripped in (boundary, final):
                            end_line = stripped
                            if pending is not None:
                                out.write(pending.rstrip(b"\r\n"))
                            break
                        if pending is not None:
                            out.write(pending)
                        pending = line
                    else:
                        if pending is not None:
                            out.write(pending)
                files[name] = (fname, f"/media/uploads/{dest.name}")
            else:
                buf = b""
                for line in it:
                    stripped = line.rstrip(b"\r\n")
                    if stripped in (boundary, final):
                        end_line = stripped
                        break
                    buf += line
                fields[name] = buf.decode("utf-8", "replace").rstrip("\r\n")
            if end_line is None or end_line == final:
                break
        return fields, files

    def bearer_token(self) -> str:
        head = self.headers.get("Authorization") or ""
        if head.startswith("Bearer "):
            return head[7:].strip()
        return ""

    def serve_file(self, path: Path, cache_seconds=0):
        try:
            path = path.resolve()
            size = path.stat().st_size
        except (OSError, ValueError):
            return self.send_json({"error": "文件不存在"}, 404)
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"

        range_header = self.headers.get("Range")
        start, end = 0, size - 1
        status = 200
        if range_header:
            m = re.match(r"bytes=(\d*)-(\d*)", range_header)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else size - 1
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
                    end = size - 1
                if start >= size or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                end = min(end, size - 1)
                status = 206

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if cache_seconds:
            self.send_header("Cache-Control", f"public, max-age={cache_seconds}")
        else:
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        if self.command == "HEAD":
            return
        try:
            with open(path, "rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(128 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---------- 路由
    def do_GET(self):
        self.dispatch("GET")

    def do_HEAD(self):
        self.dispatch("HEAD")

    def do_POST(self):
        self.dispatch("POST")

    def do_DELETE(self):
        self.dispatch("DELETE")

    def dispatch(self, method):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)

        try:
            if path.startswith("/api/"):
                return self.handle_api(method, path, query)
            if method not in ("GET", "HEAD"):
                return self.send_json({"error": "不支持的方法"}, 405)

            static_dir = settings.STATIC_DIR
            media_dir = settings.MEDIA_DIR
            if path in ("/", "/index.html"):
                return self.serve_file(static_dir / "index.html")
            if path in ("/admin", "/admin/", "/admin/index.html"):
                return self.serve_file(static_dir / "admin.html")
            if path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path.startswith("/static/"):
                rel = path[len("/static/"):]
                target = (static_dir / rel).resolve()
                if static_dir.resolve() not in target.parents:
                    return self.send_json({"error": "Forbidden"}, 403)
                return self.serve_file(target, cache_seconds=86400)
            if path.startswith("/media/"):
                rel = path[len("/media/"):]
                target = (media_dir / rel).resolve()
                if media_dir.resolve() not in target.parents:
                    return self.send_json({"error": "Forbidden"}, 403)
                return self.serve_file(target)
            # 前端为 hash 路由，其余路径回落到首页
            if "." not in Path(path).name:
                return self.serve_file(static_dir / "index.html")
            return self.send_json({"error": "Not Found"}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001 - 服务兜底
            self.log_error("处理请求失败: %s", exc)
            try:
                self.send_json({"error": "服务器内部错误"}, 500)
            except Exception:
                pass

    def handle_api(self, method, path, query):
        route = None
        match = None
        for m, pattern, fn, rate_limited in COMPILED:
            match = pattern.fullmatch(path)
            if match and m == method:
                route = (fn, rate_limited)
                break
        if route is None:
            return self.send_json({"error": "接口不存在"}, 404)
        fn, rate_limited = route

        ip = self.client_address[0]
        if rate_limited and not auth.rate_ok(ip):
            return self.send_json({"error": "操作过于频繁，请稍后再试"}, 429)

        conn = db.connect()
        try:
            form, files = {}, {}
            if method == "POST" and (path == "/api/works" or re.fullmatch(r"/api/works/\d+/episodes", path)):
                form, files = self.read_multipart()
                body = {}
            else:
                body = self.read_body() if method == "POST" else {}
            token = self.bearer_token()
            user = auth.user_by_token(conn, token)
            ctx = Ctx(conn, query, body, user, token, CONTENT.get(), ip, form, files)
            result = fn(ctx, match) if match.lastindex else fn(ctx)
            if isinstance(result, tuple):
                status, payload = result
            else:
                status, payload = 200, result
            return self.send_json(payload, status)
        except api.ApiError as exc:
            payload = {"error": exc.message}
            if exc.code:
                payload["code"] = exc.code
            return self.send_json(payload, exc.status)
        finally:
            conn.close()

    def log_message(self, fmt, *args):  # 精简日志
        try:
            sys.stderr.write("%s  %s\n" % (time.strftime("%H:%M:%S"), fmt % args))
            sys.stderr.flush()
        except Exception:
            pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def say(message):
    """pythonw 下 stdout 可能为 None，日志失败不能影响服务。"""
    try:
        print(message, flush=True)
    except Exception:
        pass


def main():
    settings.validate_production_secrets()
    db.init_db()
    host = settings.HOST
    port = settings.PORT
    loopback = host in ("127.0.0.1", "localhost", "::1")
    httpd = None
    attempts = 30 if loopback else 1  # 本机演示自动顺延端口；服务器部署端口固定
    for _ in range(attempts):
        try:
            httpd = Server((host, port), Handler)
            break
        except OSError:
            if not loopback:
                raise SystemExit(f"端口 {port} 不可用，请检查 HOST/PORT 配置")
            port += 1
    if httpd is None:
        raise SystemExit("没有可用端口")
    if loopback:
        try:
            settings.SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
            (settings.SQLITE_PATH.parent / ".port").write_text(str(port), encoding="utf-8")
        except OSError:
            pass
    url = f"http://{host}:{port}"
    say("=" * 52)
    say("  短剧服务已启动")
    say(f"  {url}   (db={settings.DB_BACKEND})")
    say("  按 Ctrl+C 停止")
    say("=" * 52)
    if "--open" in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        say("\n已停止")


if __name__ == "__main__":
    main()
