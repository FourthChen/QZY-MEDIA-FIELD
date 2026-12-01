#!/usr/bin/env python3
"""合成社交分享图 assets/img/og.jpg（1200×630），与站点版式一致。

用法：python scripts/make_og.py
依赖：Pillow + numpy；字体取自 .fonts-src/（先运行 scripts/build_fonts.py）。
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / ".fonts-src"
IMG = ROOT / "assets" / "img"
W, H = 1200, 630
INK = np.array([11, 11, 12], dtype=np.float32)
BONE = (237, 233, 224)
DIM = (150, 146, 138)
DIM2 = (122, 118, 112)
LIME = (216, 255, 62)
VIOLET = (124, 92, 255)


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    path = SRC / name
    if not path.exists():
        raise SystemExit(f"缺少字体 {path}，请先运行 python scripts/build_fonts.py")
    return ImageFont.truetype(str(path), size)


def add_glow(arr: np.ndarray, cx: float, cy: float, rx: float, ry: float,
             color: tuple[int, int, int], strength: float) -> None:
    h, w = arr.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    d = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2
    m = np.clip(1 - d, 0, 1) ** 2
    arr += m[..., None] * (np.array(color, dtype=np.float32) * strength)


def main() -> None:
    # 1) 背景：主视觉纹理压暗
    poster = IMG / "hero-poster.jpg"
    if poster.exists():
        bg = Image.open(poster).convert("RGB").resize((W, H), Image.LANCZOS)
        bg = bg.filter(ImageFilter.GaussianBlur(1.2))
        arr = np.asarray(bg, dtype=np.float32) * 0.55
    else:
        arr = np.tile(INK, (H, W, 1))

    # 2) 氛围光 + 暗角
    add_glow(arr, W * 0.16, H * 0.70, W * 0.55, H * 0.75, LIME, 0.16)
    add_glow(arr, W * 0.74, H * 0.32, W * 0.50, H * 0.70, VIOLET, 0.20)

    h, w = arr.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    nx = (xx - w / 2) / (w / 2)
    ny = (yy - h / 2) / (h / 2)
    vignette = np.clip(1 - 0.72 * (nx**2 + ny**2) ** 0.9, 0.28, 1)
    arr *= vignette[..., None]
    arr = np.clip(arr, 0, 255).astype(np.uint8)
    canvas = Image.fromarray(arr, "RGB")

    draw = ImageDraw.Draw(canvas)

    # 3) 标题（衬线）
    f_title = font("NotoSerifSC-var.ttf", 176)
    draw.text((72, 14), "媒介场", font=f_title, fill=BONE)

    # 4) 拉丁字（宽字距）
    f_en = font("InstrumentSerif-Regular.ttf", 34)
    x = 78
    for ch in "MEDIA FIELD":
        if ch == " ":
            x += 16
            continue
        draw.text((x, 268), ch, font=f_en, fill=(198, 194, 184))
        x += f_en.getlength(ch) + 10

    # 5) 强调线 + 中文说明
    draw.line([(78, 336), (78 + 150, 336)], fill=LIME, width=2)
    f_cn = font("NotoSerifSC-var.ttf", 24)
    f_small = font("SpaceGrotesk-var.ttf", 14)
    draw.text((78, 372), "数字媒体艺术专业 · 2026 课程作品展", font=f_cn, fill=(206, 201, 191))
    draw.text((78, 420), "12 WORKS   /   6 DISCIPLINES   /   1 REHEARSAL", font=f_small, fill=DIM)
    draw.text((78, H - 52), "COURSE EXHIBITION  /  DIGITAL MEDIA ART  /  VOL.01", font=f_small, fill=DIM2)

    # 6) 右下信息
    lines = [
        ("2026.12.12 — 2027.01.09", 15, DIM),
        ("白鹿美术学院 数字艺术中心 · A 展厅", 13, DIM2),
    ]
    y = H - 150
    for text, size, color in lines:
        f = font("SpaceGrotesk-var.ttf", size) if text[0].isdigit() else font("NotoSerifSC-var.ttf", size)
        tw = draw.textlength(text, font=f)
        draw.text((W - 72 - tw, y), text, font=f, fill=color)
        y += 30

    out = IMG / "og.jpg"
    canvas.save(out, "JPEG", quality=92, optimize=True, progressive=True)
    print(f"已生成 {out}（{out.stat().st_size / 1024:.0f} KB，{W}×{H}）")


if __name__ == "__main__":
    main()
