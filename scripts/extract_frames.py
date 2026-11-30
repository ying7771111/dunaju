"""
将视频导出为图片帧（智能版：1fps + 感知去重 + WebP 自适应质量）。

用法示例：
1. 每秒导出 1 帧（默认），去重 + WebP：
    python extract_frames.py input.mp4
2. 每秒 3 帧：
    python extract_frames.py input.mp4 --fps 3
3. 每隔 30 帧导出 1 帧（旧模式，JPEG 不去重）：
    python extract_frames.py input.mp4 --frame-step 30
4. 指定输出目录 / 关闭去重 / 保留 JPEG：
    python extract_frames.py input.mp4 -o frames --no-dedup --jpg

智能模式质量约束：
- WebP 质量从 90 起逐档上调（90/95/98/100），直到与原帧 SSIM >= 0.95；
- 去重参考 claude-video watch/frames.py：16x16 缩略图逐通道平均差 <= 2.0 视为近重复，
  贪心对比"最后保留帧"。

依赖：
    pip install opencv-python-headless numpy
"""

import argparse
from pathlib import Path

import cv2
import numpy as np

# ---- 去重参数（与参考实现一致） ----
DEDUP_THUMB = 16
DEDUP_THRESHOLD = 2.0
# ---- WebP 质量约束 ----
WEBP_MIN_SSIM = 0.95
WEBP_QUALITY_LADDER = (90, 95, 98, 100)


def _thumb(frame):
    small = cv2.resize(frame, (DEDUP_THUMB, DEDUP_THUMB), interpolation=cv2.INTER_AREA)
    return small.astype(np.float32)


def _frame_delta(a, b) -> float:
    return float(np.mean(np.abs(a - b)))


def ssim(a, b) -> float:
    """单尺度 SSIM（灰度、11x11 高斯窗 sigma=1.5），取值 [-1,1]，越接近 1 越像。"""
    ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.float64)
    gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY).astype(np.float64)
    c1 = (0.01 * 255) ** 2
    c2 = (0.03 * 255) ** 2
    k, s = (11, 11), 1.5
    mu_a = cv2.GaussianBlur(ga, k, s)
    mu_b = cv2.GaussianBlur(gb, k, s)
    mu_a2, mu_b2, mu_ab = mu_a * mu_a, mu_b * mu_b, mu_a * mu_b
    sa = cv2.GaussianBlur(ga * ga, k, s) - mu_a2
    sb = cv2.GaussianBlur(gb * gb, k, s) - mu_b2
    sab = cv2.GaussianBlur(ga * gb, k, s) - mu_ab
    num = (2 * mu_ab + c1) * (2 * sab + c2)
    den = (mu_a2 + mu_b2 + c1) * (sa + sb + c2)
    return float(np.mean(num / den))


def save_webp(frame, path: Path) -> int:
    """自适应质量写 WebP：保证 SSIM >= 0.95，返回所用质量。"""
    used = WEBP_QUALITY_LADDER[-1]
    for q in WEBP_QUALITY_LADDER:
        cv2.imwrite(str(path), frame, [cv2.IMWRITE_WEBP_QUALITY, q])
        dec = cv2.imread(str(path))
        used = q
        if dec is not None and dec.shape == frame.shape and ssim(frame, dec) >= WEBP_MIN_SSIM:
            break
    return used


def extract_smart(video_path: str, output_dir: Path, target_fps: float = 1.0,
                  dedup: bool = True, webp: bool = True) -> int:
    """按 fps 抽帧 + 近重复去除 + WebP 自适应质量保存。"""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频：{video_path}")
    fps = cap.get(cv2.CAP_PROP_FPS)
    if fps <= 0:
        cap.release()
        raise RuntimeError("无法读取视频帧率，请换用 --frame-step 模式。")
    interval = max(1, round(fps / target_fps))
    output_dir.mkdir(parents=True, exist_ok=True)
    saved = 0
    index = 0
    last_thumb = None
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if index % interval == 0:
            if dedup:
                thumb = _thumb(frame)
                if last_thumb is not None and _frame_delta(thumb, last_thumb) <= DEDUP_THRESHOLD:
                    index += 1
                    continue
                last_thumb = thumb
            ext = ".webp" if webp else ".jpg"
            path = output_dir / f"frame_{saved:06d}{ext}"
            if webp:
                save_webp(frame, path)
            else:
                cv2.imwrite(str(path), frame)
            saved += 1
        index += 1
    cap.release()
    print(f"按每秒 {target_fps} 帧抽帧，去重={dedup}，webp={webp}，已保存 {saved} 张图片。")
    return saved


def extract_by_fps(video_path: str, output_dir: Path, target_fps: float) -> int:
    """按目标抽帧频率保存（JPEG，不去重），target_fps 表示每秒保存几张。"""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频：{video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if fps <= 0:
        raise RuntimeError("无法读取视频帧率，请换用 --frame-step 模式。")

    frame_interval = max(1, round(fps / target_fps))
    saved = 0
    index = 0

    while True:
        ret, frame = cap.read()
        if not ret:
            break

        if index % frame_interval == 0:
            filename = output_dir / f"frame_{saved:06d}.jpg"
            cv2.imwrite(str(filename), frame)
            saved += 1

        index += 1

    cap.release()
    print(f"视频共 {total_frames} 帧，按每秒 {target_fps} 帧抽帧，已保存 {saved} 张图片。")
    return saved


def extract_by_frame(video_path: str, output_dir: Path, frame_step: int) -> int:
    """按帧间隔抽帧，每 frame_step 帧保存一张。"""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频：{video_path}")

    saved = 0
    index = 0

    while True:
        ret, frame = cap.read()
        if not ret:
            break

        if index % frame_step == 0:
            filename = output_dir / f"frame_{saved:06d}.jpg"
            cv2.imwrite(str(filename), frame)
            saved += 1

        index += 1

    cap.release()
    print(f"每 {frame_step} 帧保存 1 张，已保存 {saved} 张图片。")
    return saved


def main():
    parser = argparse.ArgumentParser(description="把视频导出为图片帧（默认 1fps+去重+WebP）")
    parser.add_argument("video", help="输入视频路径，例如 input.mp4")
    parser.add_argument("-o", "--output", default="frames", help="图片输出目录，默认 frames")
    parser.add_argument("--fps", type=float, default=1.0, help="每秒保存几张，默认 1")
    parser.add_argument("--frame-step", type=int, help="按帧数抽帧（旧模式 JPEG）")
    parser.add_argument("--no-dedup", action="store_true", help="关闭近重复去重")
    parser.add_argument("--jpg", action="store_true", help="保存 JPEG 而非 WebP")

    args = parser.parse_args()
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.frame_step is not None:
        extract_by_frame(args.video, output_dir, args.frame_step)
    else:
        extract_smart(args.video, output_dir, args.fps,
                      dedup=not args.no_dedup, webp=not args.jpg)


if __name__ == "__main__":
    main()
