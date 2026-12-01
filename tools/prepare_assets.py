#!/usr/bin/env python3
"""Convert transparent WebM clips into cropped PNG frame sequences.

Source clips: https://github.com/PC2005-cloud/dsh-pet (CC BY-NC-SA 4.0 character art).
Requires: ffmpeg on PATH or FFMPEG env var, Pillow.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
WEBM_DIR = ROOT / "assets" / "webm"
OUT_DIR = ROOT / "assets" / "animations"
TMP_DIR = ROOT / "assets" / "_tmp_frames"
FFMPEG = Path(os.environ.get("FFMPEG", "ffmpeg"))

FPS = 12
SOURCE_WIDTH = 480
PAD = 10

# key -> (webm stem, loop)
CLIPS: dict[str, tuple[str, bool]] = {
    "idle": ("待机呼吸休闲", True),
    "request": ("点击回应-元气挥手", False),
    "agree": ("女仆屈膝礼仪", False),
    "deny": ("点击回应-傲娇生气", False),
    "occupied": ("写代码", True),
    "waiting": ("睡觉-循环", True),
    "done": ("工作状态-雀跃庆祝", False),
    "paused": ("被吓一跳", False),
    "thinking": ("工作状态-思考冒泡", True),
    "look": ("东张西望", False),
}


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def clean_alpha(im: Image.Image) -> Image.Image:
    """Drop the near-zero alpha haze left by VP9 alpha compression."""
    im = im.convert("RGBA")
    a = im.getchannel("A").point(lambda x: 0 if x <= 16 else x)
    im.putalpha(a)
    return im


def alpha_bbox(im: Image.Image):
    return clean_alpha(im).getchannel("A").getbbox()


def extract_clip(key: str, stem: str) -> Path:
    src = WEBM_DIR / f"{stem}.webm"
    if not src.exists():
        raise SystemExit(f"missing webm: {src}")
    tmp = TMP_DIR / key
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    run([
        str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error",
        # libvpx-vp9 is required to decode the WebM alpha plane; the default
        # vp9 decoder returns an opaque yuv420p frame.
        "-c:v", "libvpx-vp9",
        "-i", str(src),
        "-vf", f"fps={FPS},scale={SOURCE_WIDTH}:-1:flags=lanczos",
        "-pix_fmt", "rgba",
        str(tmp / "%04d.png"),
    ])
    return tmp


def main() -> int:
    if not FFMPEG.exists():
        print(f"ffmpeg not found: {FFMPEG}", file=sys.stderr)
        return 1

    print("== extracting ==")
    tmp_dirs: dict[str, Path] = {}
    for key, (stem, _loop) in CLIPS.items():
        tmp = extract_clip(key, stem)
        n = len(list(tmp.glob("*.png")))
        tmp_dirs[key] = tmp
        print(f"  {key:9s} {stem} -> {n} frames")

    print("== computing global alpha bbox ==")
    minx, miny = SOURCE_WIDTH, 10**9
    maxx, maxy = 0, 0
    frame_h = 0
    for key, tmp in tmp_dirs.items():
        for p in tmp.glob("*.png"):
            im = Image.open(p)
            frame_h = max(frame_h, im.height)
            bbox = alpha_bbox(im)
            if bbox:
                minx = min(minx, bbox[0])
                miny = min(miny, bbox[1])
                maxx = max(maxx, bbox[2])
                maxy = max(maxy, bbox[3])
    minx = max(0, minx - PAD)
    miny = max(0, miny - PAD)
    maxx = min(SOURCE_WIDTH, maxx + PAD)
    maxy = min(frame_h, maxy + PAD)
    width, height = maxx - minx, maxy - miny
    print(f"  crop=({minx},{miny})-({maxx},{maxy}) size={width}x{height}")

    print("== writing cropped sequences ==")
    manifest: dict[str, dict] = {}
    for key, (stem, loop) in CLIPS.items():
        out = OUT_DIR / key
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        frames = sorted(tmp_dirs[key].glob("*.png"))
        for i, p in enumerate(frames, 1):
            im = clean_alpha(Image.open(p)).crop((minx, miny, maxx, maxy))
            im.save(out / f"{i:04d}.png", optimize=True)
        manifest[key] = {
            "frames": len(frames),
            "fps": FPS,
            "width": width,
            "height": height,
            "loop": loop,
            "source": f"dsh-pet/assets/webm/{stem}.webm",
        }
        print(f"  {key:9s} {len(frames):3d} frames -> {out}")

    (OUT_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    shutil.rmtree(TMP_DIR, ignore_errors=True)
    print("done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
