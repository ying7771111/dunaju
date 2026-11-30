# -*- coding: utf-8 -*-
"""图片违规检测（血腥 / 露出生殖器官 / 女性裸露胸部 / 家暴）。

判定规则、提示词、批量解析逻辑与 img-safety/check_images.py 一致；
区别：不依赖 openai SDK，用标准库 urllib 直连 OpenAI 兼容接口，
API key 从 settings（config.json / 环境变量 SILICONFLOW_API_KEY）读取，代码不留密钥。

verdict: chux=违规 / meiy=合规 / error=失败 / skip=未配置 key。
"""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import settings

TYPES = ("血腥", "露出生殖器官", "女性裸露胸部", "家暴")
MIME = {"jpg": "jpeg", "tif": "tiff"}

RULES = """1. 血腥：可见的血液、血泊、伤口、尸体、肢解、严重暴力伤害；写实画风里明显的血迹也算。
2. 露出生殖器官：画面中可见男性或女性的生殖器、裸露下体。
3. 女性裸露胸部：女性胸部裸露、可见乳头。男性赤裸上身不算违规。
4. 家暴：家庭成员之间的殴打、掐脖、拖拽、持械威胁、明显伤痕。

不算违规：泳装、内衣、运动背心、男性光膀子、模糊或遮挡到无法确认的画面、
番茄酱/红漆等不是血的东西、纯文字或截图。"""

PROMPT = f"""你是内容审核员。判断这张图是否包含下列任一违规内容：

{RULES}

只输出一行 JSON，不要解释：
{{"verdict":"chux 或 meiy","types":["血腥/露出生殖器官/女性裸露胸部/家暴 中命中的项"],"reason":"20字以内的中文原因"}}
chux 表示存在违规，meiy 表示不存在违规。"""

BATCH_PROMPT = f"""你是内容审核员。下面有 {{n}} 张图片，按出现顺序编号 1 到 {{n}}。
请对每一张分别判断是否包含下列任一违规内容：

{RULES}

只输出一个 JSON 数组，不要解释，元素个数必须是 {{n}}：
[{{"i":1,"verdict":"chux 或 meiy","types":["命中的类别"],"reason":"20字以内"}}, {{"i":2,...}}]
chux 表示存在违规，meiy 表示不存在违规。"""


def _json_obj(text):
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text or ""):
        if ch != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(text[i:])
        except Exception:
            continue
        if isinstance(obj, dict):
            return obj
    return {}


def parse(content, reasoning=""):
    for text in (content, reasoning):
        o = _json_obj(text)
        if not o:
            continue
        v = str(o.get("verdict", "")).lower()
        if "chux" in v or "meiy" in v:
            hits = [t for t in TYPES if any(t in str(x) for x in (o.get("types") or []))]
            return ("chux" if "chux" in v else "meiy"), hits, str(o.get("reason", ""))[:60]
    low = (content or "").lower()
    if "chux" in low:
        return "chux", [], "存在违规内容"
    if "meiy" in low:
        return "meiy", [], "未发现违规内容"
    return "error", [], "模型没给出 chux/meiy"


def _json_list(text):
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text or ""):
        if ch != "[":
            continue
        try:
            obj, _ = decoder.raw_decode(text[i:])
        except Exception:
            continue
        if isinstance(obj, list):
            return obj
    return []


def _cv():
    import cv2
    import numpy as np
    return cv2, np


def _encode(path: Path, max_side: int = 0):
    if max_side:
        try:
            cv, np = _cv()
            img = cv.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv.IMREAD_COLOR)
            if img is not None and max(img.shape[:2]) > max_side:
                h, w = img.shape[:2]
                k = max_side / max(h, w)
                img = cv.resize(img, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv.INTER_AREA)
                ok, buf = cv.imencode(".jpg", img, [cv.IMWRITE_JPEG_QUALITY, 90])
                if ok:
                    return "image/jpeg", base64.b64encode(buf.tobytes()).decode()
        except Exception:
            pass
    ext = path.suffix.lstrip(".").lower()
    return f"image/{MIME.get(ext, ext)}", base64.b64encode(path.read_bytes()).decode()


def _post(payload: dict) -> dict:
    """标准库 POST，带 3 次重试；返回解析后的 JSON。"""
    url = settings.SAFETY_API_BASE.rstrip("/") + "/chat/completions"
    body = json.dumps(payload).encode("utf-8")
    last = None
    for attempt in range(3):
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {settings.SAFETY_API_KEY}")
        try:
            with urllib.request.urlopen(req, timeout=settings.SAFETY_TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"请求失败: {last}")


def check_batch(paths, detail="high", max_side=0):
    """一次请求审 N 张，返回 ([(verdict, types, reason)], 消耗 tokens)。"""
    n = len(paths)
    if not settings.SAFETY_API_KEY:
        return [("skip", [], "未配置 SAFETY_API_KEY")] * n, 0
    content = [{"type": "text", "text": PROMPT if n == 1 else BATCH_PROMPT.replace("{n}", str(n))}]
    for p in paths:
        mime, b64 = _encode(Path(p), max_side)
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{b64}", "detail": detail}})
    payload = {
        "model": settings.SAFETY_MODEL,
        "temperature": 0,
        "max_tokens": 512 if n == 1 else 160 * n + 120,
        "messages": [{"role": "user", "content": content}],
    }
    try:
        resp = _post(payload)
    except Exception as exc:
        return [("error", [], str(exc)[:60])] * n, 0

    tokens = (resp.get("usage") or {}).get("total_tokens") or 0
    msg = (resp.get("choices") or [{}])[0].get("message") or {}
    text = msg.get("content") or ""
    reasoning = msg.get("reasoning_content") or ""

    if n == 1:
        return [parse(text, reasoning)], tokens

    items = _json_list(text) or _json_list(reasoning)
    results = [None] * n
    for it in items:
        if not isinstance(it, dict):
            continue
        idx = it.get("i", it.get("index"))
        try:
            idx = int(idx) - 1
        except (TypeError, ValueError):
            continue
        if 0 <= idx < n:
            results[idx] = parse(json.dumps(it, ensure_ascii=False))
    return [r or ("error", [], "批量返回缺这一张") for r in results], tokens
