#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""识别帧目录里的字幕文字（RapidOCR，只认字，不做任何判定）

先用 extract_frames.py 把视频抽成帧，再把帧目录丢进来：
    python extract_frames.py 视频.mp4                # → 视频_frames\
    python ocr_video.py 视频_frames                  # → 视频_frames\_ocr\

    python ocr_video.py 帧目录 --bottom 0.4          # 只认画面下方 40%
    python ocr_video.py 帧目录 --fps 0.5             # 帧目录没有 meta.json 时手动给帧率
    python ocr_video.py 帧目录 --scale 3             # 字幕小就放大再认

产出：_ocr/ocr.txt（带时间戳）、ocr.srt（字幕文件）、ocr.jsonl（逐帧明细）
"""

import argparse
import json
import sys
import time
from difflib import SequenceMatcher
from pathlib import Path

TOOL_DIR = Path(__file__).parent
PIC_EXTS = {".webp", ".jpg", ".jpeg", ".png"}
SIMILAR = 0.8          # 和上一句相似度超过它就当作同一句字幕


def clock(seconds: float) -> str:
    m, s = divmod(max(0.0, seconds), 60)
    h, m = divmod(int(m), 60)
    return f"{h:02d}:{m:02d}:{s:06.3f}"


def srt_time(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def writable_dir(preferred: Path) -> Path:
    """优先用 preferred；建不了（桌面/受控文件夹/只读盘）就退到程序目录，再退到临时目录。"""
    import tempfile

    for cand in (preferred, TOOL_DIR / preferred.name, Path(tempfile.gettempdir()) / preferred.name):
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError:
            continue
        if cand != preferred:
            print(f"[提示] {preferred} 不可写，改存到 {cand}")
        return cand
    sys.exit(f"[错误] 没有可写的目录：{preferred}")


def load_ocr():
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        sys.exit("缺少 OCR 引擎：.venv\\Scripts\\python -m pip install rapidocr_onnxruntime")
    print("加载 OCR 模型…", flush=True)
    return RapidOCR()


def read_text(engine, path: Path, bottom: float, min_score: float, scale: float = 0) -> str:
    """识别一帧，返回合并成一行的文字。"""
    import cv2

    img = cv2.imread(str(path))
    if img is None:
        return ""
    if bottom > 0:                      # 只保留画面下方一段，字幕基本都在这里
        h = img.shape[0]
        img = img[int(h * (1 - bottom)):, :]
    k = scale or (2 if img.shape[0] < 480 else 1)   # 小视频放大两倍，字才认得出
    if k > 1:
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    result, _ = engine(img)
    lines = []
    for item in result or []:
        text = str(item[1]).strip()
        score = float(item[2]) if len(item) > 2 else 1.0
        if text and score >= min_score:
            lines.append(text)
    return " ".join(lines)


def merge(entries):
    """逐帧文字合并成字幕段：相邻且相似的算同一句，同句里挑最“中间”的那次识别。"""
    segments = []
    for t, text in entries:
        if not text:
            continue
        if segments and SequenceMatcher(None, segments[-1]["raw"][-1], text).ratio() >= SIMILAR:
            segments[-1]["end"] = t
            segments[-1]["raw"].append(text)
        else:
            segments.append({"start": t, "end": t, "raw": [text]})
    for seg in segments:
        raws = seg["raw"]
        seg["text"] = max(raws, key=lambda a: sum(SequenceMatcher(None, a, b).ratio() for b in raws))
    return segments


def main():
    ap = argparse.ArgumentParser(description="识别帧目录里的字幕（只识别不判定）")
    ap.add_argument("folder", help="帧目录（extract_frames.py 的产出）")
    ap.add_argument("-o", "--out", default="", help="输出目录（默认 <帧目录>/_ocr）")
    ap.add_argument("--fps", type=float, default=0, help="抽帧时的 fps（默认读 meta.json）")
    ap.add_argument("--bottom", type=float, default=0.0, help="只识别画面下方这段比例（0=整幅）")
    ap.add_argument("--min-score", type=float, default=0.5, help="低于这个置信度的文字丢掉")
    ap.add_argument("--scale", type=float, default=0, help="识别前放大倍数，0=自动（高度<480 放大 2 倍）")
    args = ap.parse_args()

    folder = Path(args.folder.strip().strip('"'))
    if not folder.is_dir():
        print(f"[错误] 需要一个帧目录: {folder}")
        print("       视频请先抽帧：.venv\\Scripts\\python extract_frames.py 视频.mp4")
        return 2

    frames = sorted(p for p in folder.iterdir() if p.suffix.lower() in PIC_EXTS)
    if not frames:
        print(f"[提示] 目录里没有图片: {folder}")
        return 1

    fps = args.fps
    if not fps:
        meta = folder / "meta.json"
        fps = 1.0
        if meta.exists():
            try:
                fps = float(json.loads(meta.read_text(encoding="utf-8")).get("fps") or 1.0)
            except Exception:
                pass

    out_dir = writable_dir(Path(args.out) if args.out else folder / "_ocr")
    print(f"共 {len(frames)} 帧，按 {fps} fps 还原时间轴")

    engine = load_ocr()
    entries, start = [], time.time()
    for i, path in enumerate(frames, 1):
        text = read_text(engine, path, args.bottom, args.min_score, args.scale)
        t = (i - 1) / fps
        entries.append((t, text))
        if text:
            print(f"[{i:>4}/{len(frames)}] {clock(t)}  {text}", flush=True)

    segments = merge(entries)
    (out_dir / "ocr.txt").write_text(
        "\n".join(f"{clock(s['start'])}  {s['text']}" for s in segments) + ("\n" if segments else ""),
        encoding="utf-8")
    with (out_dir / "ocr.srt").open("w", encoding="utf-8") as fh:
        for n, s in enumerate(segments, 1):
            fh.write(f"{n}\n{srt_time(s['start'])} --> {srt_time(s['end'] + 1 / fps)}\n{s['text']}\n\n")
    with (out_dir / "ocr.jsonl").open("w", encoding="utf-8") as fh:
        for t, text in entries:
            if text:
                fh.write(json.dumps({"time": round(t, 3), "text": text}, ensure_ascii=False) + "\n")

    print(f"\n{len(segments)} 句字幕，耗时 {time.time() - start:.1f}s")
    print(f"结果：{out_dir / 'ocr.txt'}")
    print(f"字幕：{out_dir / 'ocr.srt'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())