#!/usr/bin/env python3
"""下载完整字体（Google Fonts 仓库）→ 按站点用字子集化 → 输出 assets/fonts/*.woff2。

用法：python scripts/build_fonts.py
- 中文：Noto Serif SC 可变字体（wght 300–600），保留字重轴
- 拉丁展示：Instrument Serif（常规 + 斜体）
- UI：Space Grotesk 可变字体
全部本地托管，页面不依赖任何 CDN。
"""
from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

try:  # Windows 控制台可能是 GBK，避免打印特殊字符时崩溃
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "fonts"
CACHE = ROOT / ".fonts-src"
OUT.mkdir(parents=True, exist_ok=True)
CACHE.mkdir(parents=True, exist_ok=True)

RAW = "https://raw.githubusercontent.com/google/fonts/main/ofl"

SOURCES = {
    "noto-serif-sc": (f"{RAW}/notoserifsc/NotoSerifSC%5Bwght%5D.ttf", "NotoSerifSC-var.ttf"),
    "instrument-serif": (f"{RAW}/instrumentserif/InstrumentSerif-Regular.ttf", "InstrumentSerif-Regular.ttf"),
    "instrument-serif-italic": (f"{RAW}/instrumentserif/InstrumentSerif-Italic.ttf", "InstrumentSerif-Italic.ttf"),
    "space-grotesk": (f"{RAW}/spacegrotesk/SpaceGrotesk%5Bwght%5D.ttf", "SpaceGrotesk-var.ttf"),
}

BASE_CHARS = (
    "".join(chr(c) for c in range(0x20, 0x7F))
    + "，。、；：？！“”‘’（）【】《》〈〉「」『』—…·×÷°′″§№→←↑↓↗↘↙↖◆◇●○■□▲△★☆✓✕／＼｜＋－×＝"
    + "0123456789０１２３４５６７８９％‰"
)


def collect_chars() -> set[str]:
    chars = set(BASE_CHARS)
    files = [ROOT / "index.html", ROOT / "content" / "content.json"]
    files += sorted((ROOT / "assets" / "js").glob("*.js"))
    for f in files:
        if f.exists():
            chars |= set(f.read_text(encoding="utf-8"))
    return {c for c in chars if c.strip() or c == " "}


def download(url: str, dest: Path) -> Path:
    if dest.exists() and dest.stat().st_size > 60_000:
        return dest
    req = urllib.request.Request(url, headers={"User-Agent": "media-field-build/1.0"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        dest.write_bytes(resp.read())
    return dest


def subset(src: Path, dest: Path, text: str) -> tuple[int, int]:
    from fontTools.subset import Options, Subsetter
    from fontTools.ttLib import TTFont

    font = TTFont(str(src))
    opts = Options()
    opts.flavor = "woff2"
    opts.layout_features = ["*"]
    opts.name_IDs = ["*"]
    opts.notdef_outline = True
    opts.hinting = False
    opts.desubroutinize = True
    sub = Subsetter(options=opts)
    sub.populate(text=text)
    sub.subset(font)
    font.flavor = "woff2"
    font.save(str(dest))

    # 校验
    check = TTFont(str(dest))
    cmap = check.getBestCmap()
    covered = sum(1 for ch in text if ord(ch) in cmap)
    missing = [ch for ch in text if ord(ch) not in cmap]
    axes = [a.axisTag for a in check["fvar"].axes] if "fvar" in check else []
    print(
        f"  {dest.name:32s} {dest.stat().st_size / 1024:6.1f} KB  "
        f"字形 {len(cmap):4d}  覆盖 {covered}/{len(text)}  轴 {axes or '-'}"
    )
    if missing:
        preview = "".join(missing[:24])
        print(f"    缺少字形（前 24 个）：{preview}")
    return covered, len(text)


def main() -> None:
    chars = collect_chars()
    text = "".join(sorted(chars))
    print(f"站点用字：{len(text)} 个字符")

    print("下载源字体 …")
    paths = {name: download(url, CACHE / fname) for name, (url, fname) in SOURCES.items()}
    for name, p in paths.items():
        print(f"  {p.name} {p.stat().st_size / 1024 / 1024:.1f} MB")

    print("子集化 …")
    subset(paths["noto-serif-sc"], OUT / "noto-serif-sc.woff2", text)
    subset(paths["instrument-serif"], OUT / "instrument-serif.woff2", text)
    subset(paths["instrument-serif-italic"], OUT / "instrument-serif-italic.woff2", text)
    subset(paths["space-grotesk"], OUT / "space-grotesk.woff2", text)

    for old in OUT.glob("noto-serif-sc-*.woff2"):
        old.unlink()

    total = sum(f.stat().st_size for f in OUT.glob("*.woff2"))
    print(f"完成：{len(list(OUT.glob('*.woff2')))} 个文件，合计 {total / 1024:.1f} KB")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("字体构建失败（页面回退系统字体）：", exc, file=sys.stderr)
        sys.exit(1)
