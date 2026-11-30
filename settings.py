# -*- coding: utf-8 -*-
"""运行配置：环境变量 > config.json > 默认值。

本地开发默认 SQLite（零依赖）；服务器部署（宝塔）用 MySQL：
    DB_BACKEND=mysql  MYSQL_HOST=127.0.0.1  MYSQL_USER=duanju
    MYSQL_PASSWORD=xxx  MYSQL_DB=duanju
也可以把同样的键写进程序目录下的 config.json。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent

# 沙箱/便携部署：把随包解压的第三方库（data/pylibs）加入搜索路径。
# 真实服务器用 venv + requirements.txt 安装依赖时该目录不存在，此段自动失效。
_PYLIBS = BASE / "data" / "pylibs"
if _PYLIBS.is_dir():
    import sys

    if str(_PYLIBS) not in sys.path:
        sys.path.insert(0, str(_PYLIBS))

_DEFAULTS = {
    "DB_BACKEND": "sqlite",          # sqlite | mysql
    "SQLITE_PATH": str(BASE / "data" / "duanju.db"),
    "MYSQL_HOST": "127.0.0.1",
    "MYSQL_PORT": "3306",
    "MYSQL_USER": "duanju",
    "MYSQL_PASSWORD": "",
    "MYSQL_DB": "duanju",
    "HOST": "127.0.0.1",             # 服务器部署设 0.0.0.0 或保持 127.0.0.1 由 Nginx 反代
    "PORT": "8765",
    "STATIC_DIR": str(BASE / "static"),
    "MEDIA_DIR": str(BASE / "media"),
    "TOKEN_TTL_DAYS": "30",
    "REC_CACHE_SECONDS": "30",       # 推荐模型缓存秒数（行为写入会立即失效）
    "CONTENT_CACHE_SECONDS": "30",   # 剧集内容缓存秒数（改库后最迟这么久生效）
    "ADMIN_PASSWORD": "",            # 后台管理员初始密码：服务器(mysql)模式必须显式设置
    "ADMIN_USERNAME": "admin",       # 初始管理员用户名（非秘密，可自定义）
    "AUTH_RATE_LIMIT": "30",         # 每 IP 每分钟注册/登录次数上限
    "MAX_UPLOAD_MB": "200",          # 单个上传视频上限
    "FRAMES_FPS": "1",               # 发布视频抽帧频率（每秒几张），cv2 缺失时自动跳过
    "SAFETY_API_KEY": "",            # 图片违规检测视觉模型 key（也可用环境变量 SILICONFLOW_API_KEY）；不填则跳过图片机审
    "SAFETY_API_BASE": "https://api.siliconflow.cn/v1",
    "SAFETY_MODEL": "Qwen/Qwen3-VL-8B-Instruct",
    "SAFETY_BATCH": "4",             # 一次请求审几张图
    "SAFETY_MAX_SIDE": "1280",       # 送检图片长边上限
    "SAFETY_TIMEOUT": "180",
}


def _load() -> dict:
    cfg = dict(_DEFAULTS)
    file_cfg = BASE / "config.json"
    if file_cfg.exists():
        try:
            data = json.loads(file_cfg.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update({k: str(v) for k, v in data.items()})
        except (OSError, ValueError):
            pass
    for key in cfg:
        if os.environ.get(key) is not None:
            cfg[key] = os.environ[key]
    return cfg


CFG = _load()

DB_BACKEND = CFG["DB_BACKEND"].strip().lower()
SQLITE_PATH = Path(CFG["SQLITE_PATH"])
MYSQL = {
    "host": CFG["MYSQL_HOST"],
    "port": int(CFG["MYSQL_PORT"]),
    "user": CFG["MYSQL_USER"],
    "password": CFG["MYSQL_PASSWORD"],
    "database": CFG["MYSQL_DB"],
}
HOST = CFG["HOST"]
PORT = int(CFG["PORT"])
STATIC_DIR = Path(CFG["STATIC_DIR"])
MEDIA_DIR = Path(CFG["MEDIA_DIR"])
TOKEN_TTL_SECONDS = float(CFG["TOKEN_TTL_DAYS"]) * 86400
REC_CACHE_SECONDS = float(CFG["REC_CACHE_SECONDS"])
CONTENT_CACHE_SECONDS = float(CFG["CONTENT_CACHE_SECONDS"])
ADMIN_PASSWORD = CFG["ADMIN_PASSWORD"]
ADMIN_USERNAME = CFG["ADMIN_USERNAME"] or "admin"
if DB_BACKEND != "mysql":
    # 本地 SQLite 演示 convenience 默认值；服务器模式不提供任何公开默认值
    ADMIN_PASSWORD = ADMIN_PASSWORD or "admin123"


def validate_production_secrets():
    """服务器模式禁止空/弱默认 secrets，避免公开仓库里的初始值被直接利用。"""
    if DB_BACKEND == "mysql":
        if not ADMIN_PASSWORD or len(ADMIN_PASSWORD) < 8:
            raise SystemExit(
                "服务器模式必须在 config.json 或环境变量设置 ADMIN_PASSWORD（≥8 位），代码不提供默认值"
            )
AUTH_RATE_LIMIT = int(CFG["AUTH_RATE_LIMIT"])
MAX_UPLOAD_BYTES = int(CFG["MAX_UPLOAD_MB"]) * 1024 * 1024
FRAMES_FPS = float(CFG["FRAMES_FPS"])
SAFETY_API_KEY = CFG["SAFETY_API_KEY"] or os.environ.get("SILICONFLOW_API_KEY", "")
SAFETY_API_BASE = CFG["SAFETY_API_BASE"]
SAFETY_MODEL = CFG["SAFETY_MODEL"]
SAFETY_BATCH = max(1, int(CFG["SAFETY_BATCH"]))
SAFETY_MAX_SIDE = int(CFG["SAFETY_MAX_SIDE"])
SAFETY_TIMEOUT = float(CFG["SAFETY_TIMEOUT"])
