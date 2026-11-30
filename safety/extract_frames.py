#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把视频抽成图片帧（WebP，带画质门限 + 近重复去重）

用法：
    python extract_frames.py 视频.mp4                  # 1fps → <视频名>_frames/
    python extract_frames.py 视频.mp4 --fps 2          # 每秒 2 帧
    python extract_frames.py 视频.mp4 -o D:\帧目录      # 指定输出目录
    python extract_frames.py 视频.mp4 --no-dedup       # 关闭去重
    python extract_frames.py 视频.mp4 --min-ssim 0.93  # 放宽画质门限，帧更小

质量门限：每帧压成 WebP，SSIM 与 MS-SSIM 都要 >= 0.95（可调），
90/95/98/100 逐档升质量，都不达标就上无损；装了 lpips 还可加 --lpips 复核。
"""

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

# ---------------------------------------------------------------- 视频抽帧
# WebP 压缩会丢细节，这里用质量门限卡住：SSIM、MS-SSIM 都 >= 0.95 才收，
# 装了 lpips 的话再要求 LPIPS <= 0.02（越低越像）。
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".wmv", ".webm", ".m4v", ".ts", ".mpg"}
WEBP_LADDER = (90, 95, 98, 100)
MIN_SSIM = 0.95
MIN_MS_SSIM = 0.95
MAX_LPIPS = 0.02
DEDUP_THUMB = 16
DEDUP_THRESHOLD = 2.0

_lpips_model = None
_lpips_tried = False


def _cv():
    try:
        import cv2
        import numpy as np
    except ImportError:
        sys.exit("抽帧需要 opencv：.venv\\Scripts\\python -m pip install opencv-python-headless numpy")
    return cv2, np


def _gray(cv, np, img):
    return cv.cvtColor(img, cv.COLOR_BGR2GRAY).astype(np.float64)


def _ssim_parts(cv, np, ga, gb):
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    mu_a = cv.GaussianBlur(ga, (11, 11), 1.5)
    mu_b = cv.GaussianBlur(gb, (11, 11), 1.5)
    sa = cv.GaussianBlur(ga * ga, (11, 11), 1.5) - mu_a ** 2
    sb = cv.GaussianBlur(gb * gb, (11, 11), 1.5) - mu_b ** 2
    sab = cv.GaussianBlur(ga * gb, (11, 11), 1.5) - mu_a * mu_b
    lum = (2 * mu_a * mu_b + c1) / (mu_a ** 2 + mu_b ** 2 + c1)
    cs = (2 * sab + c2) / (sa + sb + c2)
    return lum, cs


def _ssim(cv, np, a, b):
    lum, cs = _ssim_parts(cv, np, _gray(cv, np, a), _gray(cv, np, b))
    return float(np.mean(lum * cs))


def _ms_ssim(cv, np, a, b, weights=(0.0448, 0.2856, 0.3001, 0.2363, 0.1333)):
    """5 尺度 MS-SSIM：低尺度看结构，高尺度看亮度。"""
    ga, gb = _gray(cv, np, a), _gray(cv, np, b)
    cs_list, lum = [], 1.0
    for i in range(len(weights)):
        m_lum, m_cs = _ssim_parts(cv, np, ga, gb)
        lum, cs = float(np.mean(m_lum)), float(np.mean(m_cs))
        cs_list.append(cs)
        if i < len(weights) - 1:
            h, w = max(1, ga.shape[0] // 2), max(1, ga.shape[1] // 2)
            ga = cv.resize(ga, (w, h), interpolation=cv.INTER_AREA)
            gb = cv.resize(gb, (w, h), interpolation=cv.INTER_AREA)
    prod = float(np.prod([c ** w for c, w in zip(cs_list[:-1], weights[:-1])]))
    return prod * lum ** weights[-1]


def _lpips(cv, np, a, b):
    """有 torch+lpips 才算，没有返回 None（不影响主流程）。"""
    global _lpips_model, _lpips_tried
    if not _lpips_tried:
        _lpips_tried = True
        try:
            import lpips
            import torch

            _lpips_model = (torch, lpips.LPIPS(net="alex", verbose=False).eval())
        except Exception as exc:
            print(f"[提示] 没装 torch/lpips，跳过 LPIPS（{type(exc).__name__}）")
            _lpips_model = None
    if not _lpips_model:
        return None
    torch, model = _lpips_model

    def prep(img):
        rgb = cv.cvtColor(img, cv.COLOR_BGR2RGB).astype(np.float32) / 127.5 - 1
        t = torch.from_numpy(rgb.transpose(2, 0, 1))[None]
        return torch.nn.functional.interpolate(t, size=(256, 256), mode="bilinear", align_corners=False)

    with torch.no_grad():
        return float(model(prep(a), prep(b)).item())


def _thumb(cv, np, frame):
    return cv.resize(frame, (DEDUP_THUMB, DEDUP_THUMB), interpolation=cv.INTER_AREA).astype(np.float32)


def _delta(np, a, b):
    return float(np.mean(np.abs(a - b)))


def _save_webp(cv, np, frame, path, use_lpips, min_ssim=MIN_SSIM, min_ms=MIN_MS_SSIM):
    """按质量阶梯写 WebP，返回 (质量, SSIM, MS-SSIM, LPIPS)。"""
    fallback = (WEBP_LADDER[-1], 0.0, 0.0, None)
    # 100 档还不过线就上无损（OpenCV 里 WebP 质量 >100 即无损）
    for q in tuple(WEBP_LADDER) + (101,):
        # 用 imencode + Python 写盘，cv.imwrite 处理不了中文路径
        ok, buf = cv.imencode(".webp", frame, [cv.IMWRITE_WEBP_QUALITY, q])
        if not ok:
            continue
        path.write_bytes(buf.tobytes())
        dec = cv.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv.IMREAD_COLOR)
        if dec is None or dec.shape != frame.shape:
            continue
        s, m = _ssim(cv, np, frame, dec), _ms_ssim(cv, np, frame, dec)
        fallback = (q, s, m, None)
        if s < min_ssim or m < min_ms:
            continue
        lp = _lpips(cv, np, a=frame, b=dec) if use_lpips else None
        if lp is not None and lp > MAX_LPIPS:
            continue
        return q, s, m, lp
    return fallback


TOOL_DIR = Path(__file__).parent


def writable_dir(preferred: Path) -> Path:
    """优先用 preferred；建不了（桌面/受控文件夹/只读盘）就退到程序目录，再退到临时目录。"""
    for cand in (preferred, TOOL_DIR / preferred.name, Path(tempfile.gettempdir()) / preferred.name):
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError:
            continue
        if cand != preferred:
            print(f"[提示] {preferred} 不可写，帧改存到 {cand}")
        return cand
    sys.exit(f"[错误] 没有可写的目录：{preferred}（程序目录和临时目录也写不了）")


def extract_video(src: Path, out_dir: Path, fps: float, dedup: bool, use_lpips: bool,
                  threshold: float = DEDUP_THRESHOLD,
                  min_ssim: float = MIN_SSIM, min_ms: float = MIN_MS_SSIM) -> Path:
    """视频 → WebP 帧（质量门限 + 近重复去重）。"""
    cv, np = _cv()
    cap = cv.VideoCapture(str(src))
    if not cap.isOpened():
        sys.exit(f"[错误] 打不开视频：{src}")
    native = cap.get(cv.CAP_PROP_FPS) or 0
    if native <= 0:
        cap.release()
        sys.exit("[错误] 读不到视频帧率")
    interval = max(1, round(native / fps))
    out_dir = writable_dir(out_dir)
    print(f"抽帧：{src.name} → {out_dir}（{native:.2f}fps，每 {interval} 帧取 1 → 约 {fps}fps）")

    qs, ss, ms, lps = [], [], [], []
    saved = dropped = index = 0
    last = None
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if index % interval == 0:
            if dedup:
                thumb = _thumb(cv, np, frame)
                if last is not None and _delta(np, thumb, last) <= threshold:
                    dropped += 1
                    index += 1
                    continue
                last = thumb
            q, s, m, lp = _save_webp(cv, np, frame, out_dir / f"frame_{saved:06d}.webp",
                                     use_lpips, min_ssim, min_ms)
            qs.append(q), ss.append(s), ms.append(m)
            if lp is not None:
                lps.append(lp)
            saved += 1
        index += 1
    cap.release()

    if not saved:
        print("[提示] 没抽到帧")
        return out_dir
    line = (f"保存 {saved} 帧，去重丢弃 {dropped} 帧，平均质量 q{sum(qs) / len(qs):.0f}"
            f"  SSIM {sum(ss) / len(ss):.4f}  MS-SSIM {sum(ms) / len(ms):.4f}")
    if qs.count(101):
        line += f"（其中无损 {qs.count(101)} 帧）"
    if lps:
        line += f"  LPIPS {sum(lps) / len(lps):.4f}"
    print(line)
    return out_dir


def main():
    ap = argparse.ArgumentParser(description="视频抽帧：WebP + 画质门限 + 去重")
    ap.add_argument("video", help="视频文件")
    ap.add_argument("-o", "--out", default="", help="帧目录（默认 <视频名>_frames）")
    ap.add_argument("--fps", type=float, default=1.0, help="每秒抽几帧，默认 1")
    ap.add_argument("--no-dedup", action="store_true", help="关闭近重复去重")
    ap.add_argument("--dedup-threshold", type=float, default=DEDUP_THRESHOLD,
                    help="去重阈值（16x16 缩略图平均差，越小越严格）")
    ap.add_argument("--min-ssim", type=float, default=MIN_SSIM, help="SSIM 下限")
    ap.add_argument("--min-ms-ssim", type=float, default=MIN_MS_SSIM, help="MS-SSIM 下限")
    ap.add_argument("--lpips", action="store_true", help="额外用 LPIPS 校验（需要 torch+lpips，很慢）")
    args = ap.parse_args()

    src = Path(args.video.strip().strip('"'))
    if not src.is_file():
        print(f"[错误] 视频不存在: {src}")
        return 2
    out_dir = Path(args.out) if args.out else src.parent / f"{src.stem[:40]}_frames"
    start = time.time()
    frames_dir = extract_video(src, out_dir, args.fps, not args.no_dedup,
                               args.lpips, args.dedup_threshold,
                               args.min_ssim, args.min_ms_ssim)
    n = len([p for p in frames_dir.glob("*") if p.suffix.lower() in {".webp", ".jpg", ".png"}])
    # 记下 fps，后面识别文字要靠它还原时间轴
    (frames_dir / "meta.json").write_text(
        json.dumps({"video": src.name, "fps": args.fps, "frames": n}, ensure_ascii=False),
        encoding="utf-8")
    print(f"帧目录：{frames_dir}（{n} 张，用时 {time.time() - start:.1f}s）")
    print("下一步：")
    print(f'  违规检测  .venv\\Scripts\\python check_images.py "{frames_dir}"')
    print(f'  识别文字  .venv\\Scripts\\python ocr_video.py "{frames_dir}"')
    return 0 if n else 1


if __name__ == "__main__":
    sys.exit(main())
