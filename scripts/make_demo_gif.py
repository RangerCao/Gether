#!/usr/bin/env python3
"""生成 docs/assets/gether-demo.gif。

原理：
  1. docs/assets/demo.html 用 `#s=<场景>&f=<帧号>` 确定性渲染每一帧；
  2. Edge / Chrome headless 逐帧截图为 PNG；
  3. ffmpeg（优先用 venv 内 imageio_ffmpeg 自带二进制）做 palettegen /
     paletteuse 两步合成调色板 GIF；没有 ffmpeg 时用 Pillow 兜底。

用法：
  python scripts/make_demo_gif.py                    # 生成正式 GIF
  python scripts/make_demo_gif.py --only 3:6,5:12   # 只出预览帧到 .run/demo_preview
  python scripts/make_demo_gif.py --fps 8           # 调整帧率
  python scripts/make_demo_gif.py --keep            # 保留临时 PNG 帧

依赖：Edge/Chrome（Windows 自带）、Pillow；ffmpeg 可选（有则体积更小、画质更好）。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "docs" / "assets" / "demo.html"
OUT = ROOT / "docs" / "assets" / "gether-demo.gif"
PREVIEW = ROOT / ".run" / "demo_preview"

# 场景 -> 帧数；与 demo.html 里的 FRAMES 保持一致
SCENES: list[tuple[int, int]] = [(1, 8), (2, 12), (3, 14), (4, 12), (5, 14), (6, 8)]
WIDTH, HEIGHT = 1200, 750
PAPER = (243, 240, 228)  # --bold-paper #f3f0e4

BROWSER_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


def find_browser() -> str:
    override = os.environ.get("GETHER_BROWSER")
    if override and Path(override).exists():
        return override
    for p in BROWSER_CANDIDATES:
        if Path(p).exists():
            return p
    for name in ("msedge", "chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError("找不到 Edge/Chrome，可用 GETHER_BROWSER 指定浏览器路径")


def find_ffmpeg() -> str | None:
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:
        pass
    return shutil.which("ffmpeg")


def shot(browser: str, profile: Path, url: str, png: Path) -> None:
    cmd = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--force-device-scale-factor=1",
        f"--window-size={WIDTH},{HEIGHT}",
        "--virtual-time-budget=900",
        f"--user-data-dir={profile}",
        f"--screenshot={png}",
        url,
    ]
    proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
    if proc.returncode != 0 or not png.exists():
        raise RuntimeError(
            f"截图失败 (rc={proc.returncode}): {proc.stderr.decode('utf-8', 'ignore')[-500:]}"
        )


def render_frames(only: list[tuple[int, int]] | None, keep: bool) -> tuple[Path, int]:
    from PIL import Image

    browser = find_browser()
    print(f"browser: {browser}")
    tmp = Path(tempfile.mkdtemp(prefix="gether-demo-"))
    profile = tmp / "profile"
    profile.mkdir()

    pairs: list[tuple[int, int]] = []
    if only:
        pairs = list(only)
    else:
        for s, n in SCENES:
            pairs.extend((s, f) for f in range(n))

    base_url = HTML.as_posix()
    if not base_url.startswith("file:"):
        base_url = "file:///" + base_url.lstrip("/")

    target_dir = PREVIEW if only else tmp
    target_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    for i, (s, f) in enumerate(pairs):
        png = target_dir / (f"preview_s{s}_f{f:02d}.png" if only else f"frame_{i:04d}.png")
        url = f"{base_url}#s={s}&f={f}"
        try:
            shot(browser, profile, url, png)
        except Exception:
            # headless 偶发瞬断，重试一次
            if png.exists():
                png.unlink()
            shot(browser, profile, url, png)
        with Image.open(png) as im:
            if im.size != (WIDTH, HEIGHT):
                raise RuntimeError(f"帧尺寸异常 {png}: {im.size}")
        if (i + 1) % 10 == 0 or i == len(pairs) - 1:
            print(f"  frames {i + 1}/{len(pairs)}  ({time.time() - t0:.1f}s)", flush=True)

    if only:
        print(f"preview frames -> {target_dir}")
        return target_dir, len(pairs)

    # 末尾 3 帧淡出到纸白，让循环回到第一帧时不突兀
    last = sorted(target_dir.glob("frame_*.png"))
    for k, alpha in enumerate((0.34, 0.67, 1.0)):
        p = last[-3 + k]
        with Image.open(p).convert("RGB") as im:
            faded = Image.blend(im, Image.new("RGB", im.size, PAPER), alpha)
            faded.save(p, optimize=True)

    return target_dir, len(pairs)


def compose_ffmpeg(frame_dir: Path, count: int, fps: int, out: Path) -> bool:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return False
    print(f"ffmpeg: {ffmpeg}")
    pattern = str(frame_dir / "frame_%04d.png")
    palette = frame_dir / "palette.png"
    base = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]

    gen = base + [
        "-framerate", str(fps), "-start_number", "0", "-i", pattern,
        "-vf", "palettegen=stats_mode=diff", str(palette),
    ]
    use = base + [
        "-framerate", str(fps), "-start_number", "0", "-i", pattern,
        "-i", str(palette),
        "-lavfi", "paletteuse=dither=bayer:bayer_scale=3:diff_mode=rectangle",
        "-loop", "0", str(out),
    ]
    for cmd in (gen, use):
        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=300)
        if proc.returncode != 0:
            print("ffmpeg 失败，回退 Pillow:", proc.stderr.decode("utf-8", "ignore")[-400:])
            return False
    return True


def compose_pillow(frame_dir: Path, fps: int, out: Path) -> None:
    from PIL import Image

    files = sorted(frame_dir.glob("frame_*.png"))
    frames = []
    for p in files:
        with Image.open(p).convert("RGB") as im:
            frames.append(im.quantize(colors=128, method=Image.Quantize.MEDIANCUT))
    duration = int(1000 / fps)
    frames[0].save(
        out, save_all=True, append_images=frames[1:],
        duration=duration, loop=0, optimize=True, disposal=2,
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fps", type=int, default=10)
    ap.add_argument("--only", default="", help="逗号分隔的 s:f，例如 3:6,5:12")
    ap.add_argument("--keep", action="store_true", help="保留临时帧目录")
    args = ap.parse_args()

    if not HTML.exists():
        print(f"缺少分镜页: {HTML}", file=sys.stderr)
        return 1
    try:
        from PIL import Image  # noqa: F401
    except ImportError:
        print("需要 Pillow：pip install pillow", file=sys.stderr)
        return 1

    only = None
    if args.only:
        only = []
        for token in args.only.split(","):
            s, f = token.strip().split(":")
            only.append((int(s), int(f)))

    frame_dir, count = render_frames(only, args.keep)
    if only:
        return 0

    OUT.parent.mkdir(parents=True, exist_ok=True)
    ok = compose_ffmpeg(frame_dir, count, args.fps, OUT)
    if not ok:
        compose_pillow(frame_dir, args.fps, OUT)

    from PIL import Image

    with Image.open(OUT) as im:
        n = getattr(im, "n_frames", 1)
        size = im.size
    print(f"\n输出: {OUT}")
    print(f"帧数: {n}  尺寸: {size[0]}x{size[1]}  体积: {OUT.stat().st_size / 1024:.0f} KiB  fps: {args.fps}")

    if not args.keep:
        shutil.rmtree(frame_dir, ignore_errors=True)
    else:
        print(f"保留帧目录: {frame_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
