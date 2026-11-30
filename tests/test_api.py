# -*- coding: utf-8 -*-
"""端到端 API 测试：多用户隔离 / 鉴权 / 推荐 / 充值 / 历史 / 静态文件。

运行：python -m unittest tests.test_api -v   （在 duanju/ 目录下）
使用临时 SQLite 数据库，不影响真实数据。
"""
import json
import os
import sys
import uuid
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "data" / "pylibs"))

# 注意：不要用 tempfile.mkdtemp —— 它建的目录带阻断继承的受限权限，
# 在沙箱/受限进程下不可写；普通 mkdir 会继承工作区授权。
(ROOT / "data").mkdir(exist_ok=True)
_TMP = ROOT / "data" / ("duanju_test_" + uuid.uuid4().hex[:8])
_TMP.mkdir()
os.environ["REC_CACHE_SECONDS"] = "0"
os.environ["CONTENT_CACHE_SECONDS"] = "0"
os.environ["AUTH_RATE_LIMIT"] = "1000"
os.environ.setdefault("ADMIN_PASSWORD", "admin123")  # 模拟部署 config.json 提供管理员密码

_BACKEND = os.environ.get("DUANJU_TEST_BACKEND", "sqlite").lower()
if _BACKEND == "mysql":
    # 用 mysql-mimic 仿真 MySQL 协议，验证应用的 MySQL 代码路径
    from tests.mysql_mimic_server import start_mimic

    _port = start_mimic(str(_TMP / "mimic.db"))
    os.environ["DB_BACKEND"] = "mysql"
    os.environ["MYSQL_HOST"] = "127.0.0.1"
    os.environ["MYSQL_PORT"] = str(_port)
    os.environ["MYSQL_USER"] = "duanju"
    os.environ["MYSQL_PASSWORD"] = "test"
    os.environ["MYSQL_DB"] = "duanju"
else:
    os.environ["DB_BACKEND"] = "sqlite"
    os.environ["SQLITE_PATH"] = str(_TMP / "test.db")

import db  # noqa: E402
import server  # noqa: E402


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.Server(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def req(self, method, path, body=None, token=None, headers=None):
        url = self.base + path
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            r.add_header("Content-Type", "application/json")
        if token:
            r.add_header("Authorization", f"Bearer {token}")
        for k, v in (headers or {}).items():
            r.add_header(k, v)
        try:
            with urllib.request.urlopen(r, timeout=15) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                if "json" in ctype:
                    return resp.status, json.loads(raw)
                return resp.status, raw
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, raw

    def register(self, username, password="secret123", nickname=""):
        status, data = self.req("POST", "/api/register", {
            "username": username, "password": password, "nickname": nickname,
        })
        assert status == 200, data
        return data["token"], data["me"]

    # ------------------------------------------------------------ 基础
    def test_01_guest_bootstrap(self):
        status, data = self.req("GET", "/api/bootstrap")
        self.assertEqual(status, 200)
        self.assertIsNone(data["me"])
        self.assertEqual(len(data["dramas"]), 10)
        self.assertEqual(len(data["categories"]), 8)
        self.assertNotEqual(data["dramas"][0]["plays"], "0")
        self.assertTrue(data["dramas"][0]["video"])

    def test_02_register_validation(self):
        status, data = self.req("POST", "/api/register", {"username": "x", "password": "secret123"})
        self.assertEqual(status, 400)
        status, data = self.req("POST", "/api/register", {"username": "goodname", "password": "123"})
        self.assertEqual(status, 400)
        # 密码 8-16 位边界
        status, _ = self.req("POST", "/api/register", {"username": "pw7", "password": "1234567"})
        self.assertEqual(status, 400)
        status, _ = self.req("POST", "/api/register", {"username": "pw17", "password": "12345678901234567"})
        self.assertEqual(status, 400)
        status, _ = self.req("POST", "/api/register", {"username": "pw8", "password": "12345678"})
        self.assertEqual(status, 200)
        status, _ = self.req("POST", "/api/register", {"username": "pw16", "password": "1234567890123456"})
        self.assertEqual(status, 200)

    def test_03_register_login(self):
        token, me = self.register("alice", nickname="爱丽丝")
        self.assertEqual(me["nickname"], "爱丽丝")
        self.assertTrue(me["uid"].startswith("DJ"))
        status, data = self.req("POST", "/api/login", {"username": "alice", "password": "wrongpw"})
        self.assertEqual(status, 401)
        status, data = self.req("POST", "/api/login", {"username": "alice", "password": "secret123"})
        self.assertEqual(status, 200)
        self.assertTrue(data["token"])
        status, data = self.req("POST", "/api/register", {"username": "alice", "password": "secret123"})
        self.assertEqual(status, 409)

    def test_04_auth_required(self):
        for method, path, body in [
            ("POST", "/api/like", {"drama_id": 1}),
            ("POST", "/api/history", {"drama_id": 1}),
            ("GET", "/api/history", None),
            ("GET", "/api/favorites", None),
            ("POST", "/api/favorite", {"drama_id": 1}),
        ]:
            status, data = self.req(method, path, body)
            self.assertEqual(status, 401, (method, path))
            self.assertEqual(data.get("code"), "auth_required")

    # ------------------------------------------------------------ 用户数据隔离
    def test_05_history_isolation(self):
        ta, _ = self.register("hist_a")
        tb, _ = self.register("hist_b")
        status, _ = self.req("POST", "/api/history", {
            "drama_id": 5, "episode": 12, "position": 40.0, "duration": 46.1,
        }, token=ta)
        self.assertEqual(status, 200)
        status, data = self.req("GET", "/api/history", token=ta)
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["episode"], 12)
        status, data = self.req("GET", "/api/history", token=tb)
        self.assertEqual(len(data["items"]), 0)
        # 删除单条 / 清空
        status, _ = self.req("DELETE", "/api/history/5", token=ta)
        self.assertEqual(status, 200)
        status, data = self.req("GET", "/api/history", token=ta)
        self.assertEqual(len(data["items"]), 0)

    def test_06_like_counts_global_flags_personal(self):
        ta, _ = self.register("like_a")
        tb, _ = self.register("like_b")
        status, data = self.req("POST", "/api/like", {"drama_id": 1}, token=ta)
        self.assertEqual(status, 200)
        self.assertTrue(data["liked"])
        self.assertEqual(data["like_count"], 86401)
        status, boot = self.req("GET", "/api/bootstrap", token=tb)
        d1 = next(d for d in boot["dramas"] if d["id"] == 1)
        self.assertFalse(d1["liked"])
        self.assertEqual(d1["like_count"], 86401)
        # 取消点赞
        status, data = self.req("POST", "/api/like", {"drama_id": 1}, token=ta)
        self.assertFalse(data["liked"])
        self.assertEqual(data["like_count"], 86400)

    def test_07_favorites(self):
        ta, _ = self.register("fav_a")
        status, data = self.req("POST", "/api/favorite", {"drama_id": 2}, token=ta)
        self.assertTrue(data["fav"])
        self.assertEqual(data["favorite_count"], 1)
        status, data = self.req("GET", "/api/favorites", token=ta)
        self.assertEqual([d["id"] for d in data["dramas"]], [2])
        status, data = self.req("POST", "/api/favorite", {"drama_id": 2}, token=ta)
        self.assertFalse(data["fav"])

    def test_08_comments(self):
        ta, me = self.register("cmt_a", nickname="评论员")
        status, data = self.req("POST", "/api/comments", {
            "drama_id": 3, "episode": 2, "content": "太好看了！",
        }, token=ta)
        self.assertEqual(status, 200)
        self.assertEqual(data["comment"]["nickname"], "评论员")
        status, data = self.req("GET", "/api/comments?drama_id=3")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(data["count"], 1)
        self.assertEqual(data["items"][0]["content"], "太好看了！")
        status, data = self.req("POST", "/api/comments", {"drama_id": 3, "content": "  "}, token=ta)
        self.assertEqual(status, 400)

    def test_10_share(self):
        ta, _ = self.register("share_a")
        self.req("POST", "/api/share", {"drama_id": 2}, token=ta)
        status, data = self.req("POST", "/api/share", {"drama_id": 2}, token=ta)
        self.assertEqual(data["share_count"], 2)

    # ------------------------------------------------------------ 推荐算法
    def test_11_personalized_recommendations(self):
        ta, _ = self.register("rec悬疑")
        tb, _ = self.register("rec甜宠")
        # A：深度观看悬疑剧 4、8（每集 200 秒 → 1.0 档），并点赞
        for did in (4, 8):
            for ep in range(1, 6):
                self.req("POST", "/api/history", {
                    "drama_id": did, "episode": ep, "position": 200.0, "duration": 200.0,
                }, token=ta)
            self.req("POST", "/api/like", {"drama_id": did}, token=ta)
        # B：深度观看甜宠剧 3、7
        for did in (3, 7):
            for ep in range(1, 6):
                self.req("POST", "/api/history", {
                    "drama_id": did, "episode": ep, "position": 200.0, "duration": 200.0,
                }, token=tb)
            self.req("POST", "/api/favorite", {"drama_id": did}, token=tb)
        status, ra = self.req("GET", "/api/recommendations?n=5", token=ta)
        self.assertEqual(status, 200)
        self.assertTrue(ra["items"])
        self.assertTrue(ra["items"][0]["reasons"])
        self.assertIsNotNone(ra["profile"])
        status, rb = self.req("GET", "/api/recommendations?n=5", token=tb)
        ids_a = [it["drama"]["id"] for it in ra["items"]]
        ids_b = [it["drama"]["id"] for it in rb["items"]]
        self.assertNotEqual(ids_a, ids_b, "不同口味用户应得到不同推荐")
        # A 的推荐前列应含悬疑题材
        genres_a = set()
        for it in ra["items"][:3]:
            genres_a.update(it["drama"]["tags"])
        self.assertTrue(genres_a & {"悬疑", "罪案", "商战", "烧脑", "复仇"})
        # bootstrap 个性化排序 + 理由
        status, boot = self.req("GET", "/api/bootstrap", token=ta)
        self.assertTrue(boot["personalized"])
        self.assertTrue(any(d["rec_reason"] for d in boot["dramas"]))

    def test_12_drama_detail_related(self):
        status, data = self.req("GET", "/api/drama/4")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["recommend"]), 4)
        self.assertNotIn(4, [d["id"] for d in data["recommend"]])
        self.assertEqual(data["video"], "/media/oceans.mp4")
        status, data = self.req("GET", "/api/drama/999")
        self.assertEqual(status, 404)

    def test_13_search_ranking(self):
        status, data = self.req("GET", "/api/search?q=%E5%A4%9C%E8%89%B2")  # 夜色
        self.assertEqual(status, 200)
        self.assertEqual(data["dramas"][0]["id"], 1)
        status, data = self.req("GET", "/api/search?q=%E7%94%9C%E5%AE%A0")  # 甜宠
        self.assertGreaterEqual(len(data["dramas"]), 3)
        status, data = self.req("GET", "/api/search?q=zzzz%E4%B8%8D%E5%AD%98%E5%9C%A8")
        self.assertEqual(len(data["dramas"]), 0)

    def test_14_logout(self):
        token, _ = self.register("bye_user")
        status, data = self.req("GET", "/api/me", token=token)
        self.assertIsNotNone(data["me"])
        status, _ = self.req("POST", "/api/logout", {}, token=token)
        self.assertEqual(status, 200)
        status, data = self.req("GET", "/api/me", token=token)
        self.assertIsNone(data["me"])
        status, data = self.req("GET", "/api/history", token=token)
        self.assertEqual(status, 401)

    # ------------------------------------------------------------ 静态 / 视频
    def test_15_static_and_range(self):
        status, raw = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", raw.lower())
        status, raw = self.req("GET", "/static/js/app.js")
        self.assertEqual(status, 200)
        status, raw = self.req("GET", "/static/../server.py")
        self.assertIn(status, (403, 404))
        status, raw = self.req("GET", "/media/oceans.mp4", headers={"Range": "bytes=0-1023"})
        self.assertEqual(status, 206)
        self.assertEqual(len(raw), 1024)


    # ------------------------------------------------------------ 发布作品 / 后台审核
    def _multipart(self, fields, files):
        boundary = "----duanjutestboundary"
        parts = []
        for k, v in fields.items():
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
            )
        for k, (fname, data) in files.items():
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\n'
                f"Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n"
            )
        parts.append(f"--{boundary}--\r\n".encode())
        return b"".join(parts), f"multipart/form-data; boundary={boundary}"

    def _upload_work(self, token, title="我的第一部作品"):
        body, ctype = self._multipart(
            {"title": title, "synopsis": "这是一个测试简介", "tags": '["都市","逆袭"]'},
            {"video": ("test.mp4", b"\x00\x00\x00\x18ftypmp42" + b"x" * 2048)},
        )
        return self._raw_post("/api/works", body, ctype, token)

    def _raw_post(self, path, body, ctype, token=None):
        r = urllib.request.Request(self.base + path, data=body, method="POST")
        r.add_header("Content-Type", ctype)
        if token:
            r.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def _admin_token(self):
        status, data = self.req("POST", "/api/login", {"username": "admin", "password": "admin123"})
        assert status == 200, data
        return data["token"]

    def _wait_settled(self, work_id, token, timeout=60):
        """轮询直到该作品所有集都结束机审（离开 checking）。"""
        import time as _t
        deadline = _t.time() + timeout
        while _t.time() < deadline:
            status, data = self.req("GET", f"/api/work/{work_id}", token=token)
            if status == 200:
                eps = data["work"]["episodes"]
                if eps and all(e["status"] != "checking" for e in eps):
                    return data["work"]
            _t.sleep(0.3)
        raise AssertionError(f"作品 {work_id} 机审未在 {timeout}s 内结束")

    def test_16_work_publish_review_flow(self):
        ta, _ = self.register("uploader_a")
        status, data = self._upload_work(ta)
        self.assertEqual(status, 200, data)
        work = data["work"]
        self.assertEqual(work["status"], "pending")
        self.assertTrue(work["video"].startswith("/media/uploads/"))
        self.assertIn(f"/media/uploads/work_{work['id']}/", work["video"])
        self.assertTrue(work["cover"])
        self.assertEqual(len(work["episodes"]), 1)
        ep1 = work["episodes"][0]
        self._wait_settled(work["id"], ta)  # 等机审结束（假视频→快速转 pending）
        # 待审核作品不出现在内容流
        status, boot = self.req("GET", "/api/bootstrap")
        self.assertNotIn(work["drama_id"], [d["id"] for d in boot["dramas"]])
        # 我的作品列表
        status, mine = self.req("GET", "/api/works/mine", token=ta)
        self.assertEqual(len(mine["items"]), 1)
        # 非管理员不能审核
        status, _ = self.req("POST", "/api/admin/episodes/review",
                             {"id": ep1["id"], "action": "approve"}, token=ta)
        self.assertEqual(status, 403)
        # 管理员按集审核通过 → 上架
        admin = self._admin_token()
        status, queue = self.req("GET", "/api/admin/works?status=pending", token=admin)
        self.assertIn(work["id"], [w["id"] for w in queue["items"]])
        status, r = self.req("POST", "/api/admin/episodes/review",
                             {"id": ep1["id"], "action": "approve"}, token=admin)
        self.assertEqual(r["status"], "approved")
        status, boot = self.req("GET", "/api/bootstrap")
        d = next(x for x in boot["dramas"] if x["id"] == work["drama_id"])
        self.assertEqual(d["episodes"], 1)
        self.assertEqual(len(d["videos"]), 1)
        # 追加第二集 → 待审核 → 通过后变 2 集
        body, ctype = self._multipart({}, {"video": ("ep2.mp4", b"\x00\x00\x00\x18ftypmp42" + b"y" * 1024)})
        status, r2 = self._raw_post(f"/api/works/{work['id']}/episodes", body, ctype, ta)
        self.assertEqual(status, 200, r2)
        self.assertEqual(r2["episode"]["episode"], 2)
        self._wait_settled(work["id"], ta)
        status, boot = self.req("GET", "/api/bootstrap")
        d = next(x for x in boot["dramas"] if x["id"] == work["drama_id"])
        self.assertEqual(d["episodes"], 1)  # 第二集未过审不计
        status, r = self.req("POST", "/api/admin/episodes/review",
                             {"id": r2["episode"]["id"], "action": "approve"}, token=admin)
        status, detail = self.req("GET", f"/api/drama/{work['drama_id']}")
        self.assertEqual(detail["drama"]["episodes"], 2)
        self.assertEqual(len(detail["drama"]["videos"]), 2)
        # 别人不能给该作品加集
        tb, _ = self.register("uploader_b")
        body, ctype = self._multipart({}, {"video": ("x.mp4", b"zz")})
        status, _ = self._raw_post(f"/api/works/{work['id']}/episodes", body, ctype, tb)
        self.assertEqual(status, 403)
        # 第二部作品走拒绝流程
        status, data2 = self._upload_work(ta, title="第二部作品")
        w2 = data2["work"]
        self._wait_settled(w2["id"], ta)
        status, r = self.req("POST", "/api/admin/episodes/review",
                             {"id": w2["episodes"][0]["id"], "action": "reject"}, token=admin)
        self.assertEqual(r["status"], "rejected")
        status, boot = self.req("GET", "/api/bootstrap")
        self.assertNotIn(w2["drama_id"], [d["id"] for d in boot["dramas"]])

    def test_17_work_preview_permission(self):
        ta, _ = self.register("preview_a")
        tb, _ = self.register("preview_b")
        status, data = self._upload_work(ta, title="预览权限测试")
        wid = data["work"]["id"]
        status, _ = self.req("GET", f"/api/work/{wid}", token=ta)
        self.assertEqual(status, 200)  # 作者可预览待审核作品
        status, _ = self.req("GET", f"/api/work/{wid}", token=tb)
        self.assertEqual(status, 403)

    def test_18_comment_review_flow(self):
        ta, _ = self.register("cmt_rev_a")
        admin = self._admin_token()
        status, c1 = self.req("POST", "/api/comments",
                              {"drama_id": 1, "episode": 1, "content": "审核测试评论一"}, token=ta)
        cid1 = c1["comment"]["id"]
        status, c2 = self.req("POST", "/api/comments",
                              {"drama_id": 1, "episode": 1, "content": "审核测试评论二"}, token=ta)
        cid2 = c2["comment"]["id"]
        # 评论立即出现在作品里，同时进入待处理队列
        status, pub = self.req("GET", "/api/comments?drama_id=1")
        self.assertIn(cid1, [c["id"] for c in pub["items"]])
        status, queue = self.req("GET", "/api/admin/comments?status=pending", token=admin)
        ids = [c["id"] for c in queue["items"]]
        self.assertIn(cid1, ids)
        self.assertIn(cid2, ids)
        # 通过 → 按钮隐藏（队列不再待处理），评论保留
        status, r = self.req("POST", "/api/admin/comments/review",
                             {"id": cid1, "action": "approve"}, token=admin)
        self.assertEqual(status, 200)
        status, queue = self.req("GET", "/api/admin/comments?status=pending", token=admin)
        self.assertNotIn(cid1, [c["id"] for c in queue["items"]])
        status, approved = self.req("GET", "/api/admin/comments?status=approved", token=admin)
        self.assertIn(cid1, [c["id"] for c in approved["items"]])
        status, pub = self.req("GET", "/api/comments?drama_id=1")
        self.assertIn(cid1, [c["id"] for c in pub["items"]])
        # 删除 → 作品评论与审核队列都消失
        status, r = self.req("POST", "/api/admin/comments/review",
                             {"id": cid2, "action": "delete"}, token=admin)
        self.assertEqual(status, 200)
        status, pub = self.req("GET", "/api/comments?drama_id=1")
        self.assertNotIn(cid2, [c["id"] for c in pub["items"]])
        status, queue = self.req("GET", "/api/admin/comments?status=all", token=admin)
        self.assertNotIn(cid2, [c["id"] for c in queue["items"]])

    def test_19_admin_stats(self):
        admin = self._admin_token()
        status, s = self.req("GET", "/api/admin/stats", token=admin)
        self.assertEqual(status, 200)
        for key in ("users", "works_pending", "works_approved", "comments_pending",
                    "plays_total", "plays_trend"):
            self.assertIn(key, s)
        self.assertEqual(len(s["plays_trend"]), 7)
        self.assertNotIn("revenue_total", s)
        self.assertNotIn("revenue_trend", s)
        # 普通用户不能看后台
        tu, _ = self.register("stats_u")
        status, _ = self.req("GET", "/api/admin/stats", token=tu)
        self.assertEqual(status, 403)


    def test_20_admin_register_cdk(self):
        admin = self._admin_token()
        status, pool = self.req("GET", "/api/admin/cdks", token=admin)
        self.assertEqual(status, 200)
        self.assertEqual(len(pool["items"]), 10)
        code = pool["items"][0]["code"]
        self.assertEqual(len(code), 11)
        status, _ = self.req("POST", "/api/admin/register",
                             {"username": "cdk_bad", "password": "cdkpass123", "cdk": "XXXXXXXXXXX"})
        self.assertEqual(status, 403)
        status, data = self.req("POST", "/api/admin/register",
                                {"username": "cdk_admin", "password": "cdkpass123", "cdk": code})
        self.assertEqual(status, 200, data)
        tok = data["token"]
        status, _ = self.req("GET", "/api/admin/stats", token=tok)
        self.assertEqual(status, 200)
        # 用掉即删除并补生成：池仍 10 个且不含旧码
        status, pool2 = self.req("GET", "/api/admin/cdks", token=admin)
        self.assertEqual(len(pool2["items"]), 10)
        self.assertNotIn(code, [c["code"] for c in pool2["items"]])
        status, _ = self.req("POST", "/api/admin/register",
                             {"username": "cdk_admin2", "password": "cdkpass123", "cdk": code})
        self.assertEqual(status, 403)
        # 批量生成 / 作废
        status, g = self.req("POST", "/api/admin/cdks/generate", {}, token=admin)
        self.assertEqual(len(g["generated"]), 10)
        status, pool3 = self.req("GET", "/api/admin/cdks", token=admin)
        self.assertEqual(len(pool3["items"]), 20)
        status, _ = self.req("POST", "/api/admin/cdks/delete", {"code": g["generated"][0]}, token=admin)
        self.assertEqual(status, 200)


    def test_21_comment_banned_words(self):
        ta, _ = self.register("words_a")
        admin = self._admin_token()
        # 默认 reject 模式 + 默认禁词
        status, _ = self.req("POST", "/api/comments",
                             {"drama_id": 1, "content": "专业代刷剧币"}, token=ta)
        self.assertEqual(status, 400)
        # 改 replace 模式 + 自定义词
        status, r = self.req("POST", "/api/admin/comment-rules",
                             {"mode": "replace", "words": ["坏词", "BAD"]}, token=admin)
        self.assertEqual(status, 200)
        status, data = self.req("POST", "/api/comments",
                                {"drama_id": 1, "content": "这是坏词和bad测试"}, token=ta)
        self.assertEqual(status, 200)
        self.assertIn("**", data["comment"]["content"])
        self.assertNotIn("坏词", data["comment"]["content"])
        self.assertNotIn("bad", data["comment"]["content"].lower())
        # reject 模式拒发
        status, _ = self.req("POST", "/api/admin/comment-rules",
                             {"mode": "reject", "words": ["坏词"]}, token=admin)
        status, _ = self.req("POST", "/api/comments",
                             {"drama_id": 1, "content": "坏词再来"}, token=ta)
        self.assertEqual(status, 400)
        # 正常评论不受影响
        status, _ = self.req("POST", "/api/comments",
                             {"drama_id": 1, "content": "正常评论"}, token=ta)
        self.assertEqual(status, 200)
        # 非管理员不能改规则
        status, _ = self.req("POST", "/api/admin/comment-rules",
                             {"mode": "reject", "words": []}, token=ta)
        self.assertEqual(status, 403)


    def test_22_frames_and_auto_cover(self):
        try:
            import cv2  # noqa: F401
        except Exception:
            self.skipTest("cv2 未安装，跳过抽帧测试")
        import settings
        import time as _t

        ta, _ = self.register("frames_a")
        video = (ROOT / "media" / "oceans.mp4").read_bytes()
        body, ctype = self._multipart(
            {"title": "抽帧测试", "synopsis": "s", "tags": '["都市"]'},
            {"video": ("oceans.mp4", video)},
        )
        status, data = self._raw_post("/api/works", body, ctype, ta)
        self.assertEqual(status, 200, data)
        deadline = _t.time() + 90
        cover = data["work"]["cover"]
        while _t.time() < deadline:
            status, mine = self.req("GET", "/api/works/mine", token=ta)
            cover = mine["items"][0]["cover"]
            if cover.endswith(".webp"):
                break
            _t.sleep(1)
        self.assertTrue(cover.endswith(".webp"), cover)
        self.assertIn("_frames/", cover)
        frames_dir = (settings.MEDIA_DIR / cover[len("/media/"):]).parent
        self.assertTrue((frames_dir / "frame_000000.webp").exists())
        self.assertTrue(len(list(frames_dir.glob("frame_*.webp"))) > 10)
        # WebP 质量约束：首帧与原视频首帧 SSIM >= 0.95
        import cv2
        from scripts.extract_frames import ssim
        orig = cv2.VideoCapture(str(ROOT / "media" / "oceans.mp4"))
        ok, frame0 = orig.read()
        orig.release()
        dec = cv2.imread(str(frames_dir / "frame_000000.webp"))
        self.assertTrue(ok and dec is not None)
        self.assertGreaterEqual(ssim(frame0, dec), 0.95)


    def _upload_with_synopsis(self, token, title, synopsis):
        body, ctype = self._multipart(
            {"title": title, "synopsis": synopsis, "tags": '["都市"]'},
            {"video": ("test.mp4", b"\x00\x00\x00\x18ftypmp42" + b"x" * 2048)},
        )
        return self._raw_post("/api/works", body, ctype, token)

    def test_23_video_word_library_and_auto_reject(self):
        admin = self._admin_token()
        ta, _ = self.register("vword_a")
        # 词库 CRUD
        status, r = self.req("POST", "/api/admin/video-words", {"words": ["赌博", "代刷"]}, token=admin)
        self.assertEqual(status, 200)
        self.assertEqual(len(r["added"]), 2)
        status, r = self.req("POST", "/api/admin/video-words", {"words": ["赌博"]}, token=admin)
        self.assertEqual(r["duplicate"], 1)  # 重复跳过
        status, lst = self.req("GET", "/api/admin/video-words", token=admin)
        words = [w["word"] for w in lst["items"]]
        self.assertIn("赌博", words)
        # 非管理员不能加词
        status, _ = self.req("POST", "/api/admin/video-words", {"words": ["x"]}, token=ta)
        self.assertEqual(status, 403)
        # 简介命中违规词 → 自动 rejected
        status, data = self._upload_with_synopsis(ta, "含违规词", "这个剧涉及赌博情节")
        wid = data["work"]["id"]
        w = self._wait_settled(wid, ta)
        ep = w["episodes"][0]
        self.assertEqual(ep["status"], "rejected")
        self.assertIn("违规词", ep["safety_note"])
        self.assertIn("赌博", ep["safety_note"])
        # 干净简介 → pending（进人工待审核）
        status, data2 = self._upload_with_synopsis(ta, "干净剧", "一个普通的都市故事")
        w2 = self._wait_settled(data2["work"]["id"], ta)
        self.assertEqual(w2["episodes"][0]["status"], "pending")
        # 删除词条
        target = next(w for w in lst["items"] if w["word"] == "代刷")
        status, _ = self.req("POST", "/api/admin/video-words/delete", {"id": target["id"]}, token=admin)
        self.assertEqual(status, 200)
        status, lst2 = self.req("GET", "/api/admin/video-words", token=admin)
        self.assertNotIn("代刷", [w["word"] for w in lst2["items"]])

    def test_24_image_violation_auto_reject(self):
        try:
            import cv2  # noqa: F401
        except Exception:
            self.skipTest("cv2 未安装，跳过图片机审测试")
        from unittest.mock import patch
        import moderation
        from safety import image_check

        ta, _ = self.register("imgviol_a")
        video = (ROOT / "media" / "oceans.mp4").read_bytes()

        def upload():
            body, ctype = self._multipart(
                {"title": "图片机审", "synopsis": "正常简介", "tags": '["都市"]'},
                {"video": ("oceans.mp4", video)},
            )
            return self._raw_post("/api/works", body, ctype, ta)

        # 图片判违规 → 直接 rejected（不再走 OCR/词检）
        with patch.object(image_check, "check_batch",
                          return_value=([("chux", ["血腥"], "画面有血迹")], 10)), \
             patch.object(moderation, "_ocr_text", return_value=""):
            status, data = upload()
            w = self._wait_settled(data["work"]["id"], ta)
            ep = w["episodes"][0]
            self.assertEqual(ep["status"], "rejected")
            self.assertIn("图片违规", ep["safety_note"])
        # 图片合规 → 进入 pending
        with patch.object(image_check, "check_batch",
                          return_value=([("meiy", [], "正常")], 10)), \
             patch.object(moderation, "_ocr_text", return_value=""):
            status, data2 = upload()
            w2 = self._wait_settled(data2["work"]["id"], ta)
            self.assertEqual(w2["episodes"][0]["status"], "pending")

    def test_25_ocr_engine_reads_text(self):
        try:
            import cv2
            import numpy as np
            from safety import ocr
        except Exception:
            self.skipTest("cv2/rapidocr 未安装，跳过 OCR 测试")
        import settings
        d = settings.MEDIA_DIR / "uploads" / "_ocr_test"
        d.mkdir(parents=True, exist_ok=True)
        img = np.full((200, 600, 3), 255, np.uint8)
        cv2.putText(img, "HELLO 123", (30, 120), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 4)
        p = d / "frame_000000.webp"
        cv2.imwrite(str(p), img)
        try:
            engine = ocr.load_ocr()
            text = ocr.read_text(engine, p, 0.0, 0.5, 0)
        except (Exception, SystemExit):
            self.skipTest("RapidOCR 引擎不可用")
        # OCR 可能把 O 认成 0，故断言 HELL 与数字部分
        self.assertIn("123", text)
        self.assertIn("HELL", text.upper())


if __name__ == "__main__":
    unittest.main(verbosity=2)
