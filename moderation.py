# -*- coding: utf-8 -*-
"""发布视频自动机审管线。

上传一集后后台执行：
  1. 抽帧（img-safety 的 extract_frames：WebP + SSIM/MS-SSIM 门限 + 去重）
  2. 图片违规检测（视觉模型，命中即停）→ 违规直接 rejected
  3. 无图片违规时：OCR 字幕 + 简介 → 视频违规词库匹配 → 命中 rejected
  4. 全部通过 → pending（进入人工待审核）

任何环节缺依赖/失败都不阻塞发布：降级为转人工 pending 并记录原因。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import settings

_ENGINE = None
_ENGINE_TRIED = False


def start(work_id: int, ep_id: int, episode: int, video_url: str, synopsis: str):
    threading.Thread(
        target=_run, args=(work_id, ep_id, episode, video_url, synopsis), daemon=True
    ).start()


def _run(work_id: int, ep_id: int, episode: int, video_url: str, synopsis: str):
    notes = []
    status = "pending"
    try:
        frames = _extract(video_url)
        if frames is None:
            notes.append("抽帧不可用（缺 opencv 或视频损坏），跳过图片/字幕机审")
        else:
            _maybe_cover(work_id, episode, frames)
            verdict, detail = _image_check(frames)
            if verdict == "chux":
                status = "rejected"
                notes.append(f"图片违规：{detail}")
            elif verdict == "skip":
                notes.append("图片机审跳过（未配置 SAFETY_API_KEY）")
            elif verdict == "error":
                notes.append(f"图片机审失败（{detail}），转人工")
        if status == "pending":
            ocr = _ocr_text(frames) if frames else ""
            hit = _word_hit(synopsis, ocr)
            if hit:
                word, src = hit
                status = "rejected"
                notes.append(f"违规词：{word}（{src}）")
            else:
                notes.append("机审通过")
    except Exception as exc:  # noqa: BLE001 - 机审异常不阻塞发布
        notes.append(f"机审异常：{exc}")
    _finalize(work_id, ep_id, status, "；".join(notes))


# ------------------------------------------------------------------ 抽帧
def _extract(video_url: str):
    try:
        from safety.extract_frames import extract_video
    except Exception:  # noqa: BLE001
        return None
    try:
        disk = settings.MEDIA_DIR / video_url[len("/media/"):]
        out = disk.parent / f"{disk.stem}_frames"
        frames = extract_video(disk, out, settings.FRAMES_FPS, True, False)
        n = len([p for p in frames.glob("*.webp")])
        return frames if n else None
    except (Exception, SystemExit):  # noqa: BLE001 - extract_video 内部会 sys.exit
        return None


def _maybe_cover(work_id: int, episode: int, frames: Path):
    first = frames / "frame_000000.webp"
    if episode != 1 or not first.exists():
        return
    import db as _db

    with _db.connect() as conn:
        w = conn.one("SELECT cover FROM works WHERE id = ?", (work_id,))
        if w and (not w["cover"] or w["cover"].endswith("/cover.svg")):
            conn.execute(
                "UPDATE works SET cover = ? WHERE id = ?",
                (f"/media/uploads/work_{work_id}/{frames.name}/frame_000000.webp", work_id),
            )
            conn.commit()
    from db import CONTENT

    CONTENT.invalidate()


# ------------------------------------------------------------------ 图片违规
def _image_check(frames: Path):
    from safety import image_check

    files = sorted(frames.glob("*.webp"))
    if not files:
        return "skip", "无帧"
    batch = settings.SAFETY_BATCH
    saw_error = None
    saw_meiy = False
    for i in range(0, len(files), batch):
        chunk = files[i:i + batch]
        results, _tokens = image_check.check_batch(chunk, "high", settings.SAFETY_MAX_SIDE)
        for path, (verdict, types, reason) in zip(chunk, results):
            if verdict == "chux":
                label = ",".join(types) or "违规"
                return "chux", f"{label}｜{reason}（{path.name}）"
            if verdict == "error":
                saw_error = reason
            elif verdict == "meiy":
                saw_meiy = True
    if saw_meiy:
        return "meiy", ""
    if saw_error:
        return "error", saw_error
    return "skip", ""


# ------------------------------------------------------------------ OCR
def _ocr_text(frames: Path) -> str:
    global _ENGINE, _ENGINE_TRIED
    try:
        from safety import ocr
    except Exception:  # noqa: BLE001
        return ""
    try:
        if not _ENGINE_TRIED:
            _ENGINE_TRIED = True
            _ENGINE = ocr.load_ocr()
        if _ENGINE is None:
            return ""
        entries = []
        files = sorted(frames.glob("*.webp"))
        for i, path in enumerate(files, 1):
            text = ocr.read_text(_ENGINE, path, 0.0, 0.5, 0)
            entries.append(((i - 1) / max(0.1, settings.FRAMES_FPS), text))
        segments = ocr.merge(entries)
        return " ".join(s["text"] for s in segments)
    except (Exception, SystemExit):  # noqa: BLE001
        return ""


# ------------------------------------------------------------------ 违规词
def _word_hit(synopsis: str, ocr_text: str):
    import db as _db

    with _db.connect() as conn:
        words = [r["word"] for r in conn.query("SELECT word FROM video_words")]
    low_syn = (synopsis or "").lower()
    low_ocr = (ocr_text or "").lower()
    for word in words:
        w = str(word).lower()
        if not w:
            continue
        if w in low_syn:
            return word, "简介"
        if w in low_ocr:
            return word, "字幕"
    return None


# ------------------------------------------------------------------ 收尾
def _finalize(work_id: int, ep_id: int, status: str, note: str):
    import db as _db

    now = time.time()
    with _db.WRITE_LOCK, _db.connect() as conn:
        conn.execute(
            "UPDATE work_episodes SET status = ?, safety_note = ?, reviewed_at = ? WHERE id = ?",
            (status, note, now if status == "rejected" else None, ep_id),
        )
        n_ok = conn.one(
            "SELECT COUNT(*) AS n FROM work_episodes WHERE work_id = ? AND status = 'approved'",
            (work_id,),
        )["n"]
        conn.execute(
            "UPDATE works SET status = ? WHERE id = ?",
            ("approved" if n_ok else "pending", work_id),
        )
        conn.commit()
    from db import CONTENT
    from recservice import REC

    CONTENT.invalidate()
    REC.invalidate()
