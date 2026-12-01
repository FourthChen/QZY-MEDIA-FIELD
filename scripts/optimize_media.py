#!/usr/bin/env python3
"""把真实作品素材批量处理成站点规格：1500×1875 封面 + 600×750 缩略图（WebP）。

用法：
    python scripts/optimize_media.py --input "D:/作业/数媒作品" --fit cover
    python scripts/optimize_media.py --input ./raw --fit contain --quality 88

规则：
- 文件名（去扩展名）即 slug，例如 `wuxiang.jpg` → assets/img/works/wuxiang.webp
- 支持的图片：jpg / jpeg / png / webp / bmp / tif / tiff
- 视频（mp4 / webm / mov）会被跳过并提示：视频请直接放到 assets/img/works/<slug>.mp4，
  站点会在作品详情中以 <video> 播放（需要 ffmpeg 时可自行抽出封面帧，命名为 <slug>.jpg）。
- 处理完记得运行 scripts/build_data.py 重新生成数据。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent.parent
WORKS = ROOT / "assets" / "img" / "works"
THUMBS = WORKS / "thumbs"

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".webm", ".mov", ".m4v"}

COVER = (1500, 1875)
THUMB = (600, 750)


def process(path: Path, fit: str, quality: int) -> tuple[str, int]:
    from PIL import Image, ImageFilter, ImageOps

    im = Image.open(path)
    im = ImageOps.exif_transpose(im).convert("RGB")

    if fit == "contain":
        # 保留完整画面：等比缩放后放在模糊放大的自身底图上，避免裁切作品
        bg = ImageOps.fit(im, COVER, method=Image.LANCZOS).filter(ImageFilter.GaussianBlur(28))
        bg = Image.blend(bg, Image.new("RGB", COVER, (11, 11, 12)), 0.45)
        inner = ImageOps.contain(im, COVER, method=Image.LANCZOS)
        off = ((COVER[0] - inner.width) // 2, (COVER[1] - inner.height) // 2)
        bg.paste(inner, off)
        cover = bg
    else:
        cover = ImageOps.fit(im, COVER, method=Image.LANCZOS, centering=(0.5, 0.5))

    slug = path.stem.lower().replace(" ", "-")
    WORKS.mkdir(parents=True, exist_ok=True)
    THUMBS.mkdir(parents=True, exist_ok=True)

    cover_path = WORKS / f"{slug}.webp"
    thumb_path = THUMBS / f"{slug}.webp"
    cover.save(cover_path, "WEBP", quality=quality, method=6)
    cover.resize(THUMB, Image.LANCZOS).save(thumb_path, "WEBP", quality=max(70, quality - 8), method=6)
    return slug, cover_path.stat().st_size + thumb_path.stat().st_size


def main() -> None:
    ap = argparse.ArgumentParser(description="批量处理课程作品素材为站点规格")
    ap.add_argument("--input", required=True, help="原始素材目录")
    ap.add_argument("--fit", choices=["cover", "contain"], default="cover",
                    help="cover=裁切填满（默认，适合摄影/海报）；contain=完整保留画面（适合有文字的海报）")
    ap.add_argument("--quality", type=int, default=90, help="WebP 质量，默认 90")
    args = ap.parse_args()

    src = Path(args.input).expanduser().resolve()
    if not src.is_dir():
        sys.exit(f"目录不存在：{src}")

    files = sorted(p for p in src.rglob("*") if p.suffix.lower() in IMAGE_EXT | VIDEO_EXT)
    images = [p for p in files if p.suffix.lower() in IMAGE_EXT]
    videos = [p for p in files if p.suffix.lower() in VIDEO_EXT]

    if not images:
        sys.exit("没找到图片素材。")
    print(f"发现 {len(images)} 张图片、{len(videos)} 个视频，开始处理（fit={args.fit}）…")

    total = 0
    for p in images:
        slug, size = process(p, args.fit, args.quality)
        total += size
        print(f"  ✓ {p.name:36s} → works/{slug}.webp  (+thumb)  {size / 1024:.0f} KB")

    if videos:
        print("\n视频素材需要单独处理（站点支持直接播放）：")
        for v in videos:
            print(f"  - {v.name} → 复制为 assets/img/works/{v.stem.lower()}.mp4 即可")
        print("  建议同时提供同名封面图（或 jpg），用于列表缩略图。")

    print(f"\n完成：{len(images)} 张，共 {total / 1024 / 1024:.1f} MB")
    print("下一步：python scripts/build_data.py  →  刷新页面")


if __name__ == "__main__":
    main()
