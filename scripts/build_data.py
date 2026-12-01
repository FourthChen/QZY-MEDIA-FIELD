#!/usr/bin/env python3
"""把 content/content.json 合并图片路径，生成 assets/js/data.js（站点唯一数据源）。

用法：python scripts/build_data.py
替换真实作品后重跑即可；作品图片命名规则：assets/img/works/<slug>.webp
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTENT = ROOT / "content" / "content.json"
OUT = ROOT / "assets" / "js" / "data.js"

CAT_ORDER = ["three-d", "motion", "generative", "interactive", "visual", "game"]
EXTS = [".webp", ".jpg", ".jpeg", ".png", ".mp4", ".webm"]


def pick(slug: str) -> tuple[str, bool]:
    """返回 (封面相对路径, 是否为视频)。优先 webp，其次其它图片，最后视频。"""
    for ext in EXTS:
        p = ROOT / "assets" / "img" / "works" / f"{slug}{ext}"
        if p.exists():
            rel = f"assets/img/works/{slug}{ext}"
            return rel, ext in (".mp4", ".webm")
    return f"assets/img/works/{slug}.webp", False


def main() -> None:
    data = json.loads(CONTENT.read_text(encoding="utf-8"))

    works = []
    for i, w in enumerate(data["works"], start=1):
        cover, is_video = pick(w["slug"])
        item = dict(w)
        item["index"] = i
        item["cover"] = cover
        item["thumb"] = f"assets/img/works/thumbs/{w['slug']}.webp"
        item["isVideo"] = is_video
        works.append(item)

    # 按方向固定顺序排序（不改变作者编号语义：编号按排序后的顺序重排）
    works.sort(key=lambda w: CAT_ORDER.index(w["catKey"]))
    for i, w in enumerate(works, start=1):
        w["index"] = i

    site = data["site"]
    payload = {
        "site": site,
        "disciplines": data["disciplines"],
        "works": works,
        "visit": data["visit"],
        "credits": data["credits"],
        "categories": [
            {"key": "all", "name": "全部", "en": "ALL"},
            *[
                {"key": d["key"], "name": d["name"], "en": d["en"]}
                for d in data["disciplines"]
            ],
        ],
    }

    js = (
        "/* 由 scripts/build_data.py 生成，请勿直接修改；改 content/content.json 后重跑 */\n"
        "window.MF = "
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + ";\n"
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(js, encoding="utf-8")

    missing = [w["slug"] for w in works if not (ROOT / w["cover"]).exists()]
    print(f"data.js 已生成：{OUT}（{len(works)} 件作品）")
    if missing:
        print("警告：以下作品封面缺失 ->", ", ".join(missing))


if __name__ == "__main__":
    main()
