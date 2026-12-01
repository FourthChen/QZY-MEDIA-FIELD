#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
媒介场 MEDIA FIELD — 全站视觉资源生成器
=========================================
纯程序化生成（Pillow + numpy），无任何外部素材 / 无联网。

产出（全部在 media-field/assets/img/ 下）：
  works/{slug}.webp        1500x1875  q90
  works/thumbs/{slug}.webp  600x750   q82
  og.jpg                   1200x630
  hero-poster.jpg          1920x1080
  grain.png                 200x200 RGBA 可平铺
  ../_gen/contact.jpg       12 图联系表（4x3，带 slug 标注）

运行：
  python generate.py                # 全部生成
  python generate.py wuxiang yeye   # 只生成指定 slug（调试）
  python generate.py poster         # 只生成 og / hero / grain / contact
  python generate.py verify         # 只做文件校验

视觉方法（全组统一）：
  底色渐变 -> 结构层(几何/粒子/条纹/线框) -> 发光层(emit, 线性相加)
  -> 色调映射 -> 亮部 bloom(高斯模糊后 screen) -> 对比/饱和 -> 暗角
  -> 胶片颗粒(正态 ±6) -> 镜头色差(径向 RGB 位移，中心为零)
"""

import gc
import math
import os
import sys
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# ----------------------------------------------------------------------------
# 0. 常量与坐标
# ----------------------------------------------------------------------------

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMG_DIR = os.path.join(ROOT, "assets", "img")
WORKS_DIR = os.path.join(IMG_DIR, "works")
THUMB_DIR = os.path.join(WORKS_DIR, "thumbs")
GEN_DIR = os.path.join(ROOT, "_gen")

SS = 2                      # 结构层超采样倍数（绘制 2x 再降采样 -> 抗锯齿）
W, H = 1500, 1875           # 4:5 封面

X = Y = XI = YI = None      # 归一化坐标（x 按宽，y 按高）
FONT_SIMSUN = r"C:\Windows\Fonts\simsun.ttc"
FONT_MSYH = r"C:\Windows\Fonts\msyh.ttc"
FONT_MSYHBD = r"C:\Windows\Fonts\msyhbd.ttc"
FONT_DENG = r"C:\Windows\Fonts\Deng.ttf"

SLUGS = [
    "wuxiang", "kongjian", "yeye", "danse", "chao-xi", "shengwuyu",
    "nishizhen", "xitong", "huanxiang", "jing-xiang", "guji", "mian",
]


def set_size(w, h):
    """切换当前输出分辨率，重建全局坐标网格（单线程顺序调用是安全的）。"""
    global W, H, X, Y, XI, YI
    W, H = int(w), int(h)
    XI = ((np.arange(W, dtype=np.float32) + 0.5) / W)
    YI = ((np.arange(H, dtype=np.float32) + 0.5) / H)
    X = XI[None, :]
    Y = YI[:, None]


set_size(1500, 1875)


# ----------------------------------------------------------------------------
# 1. 基础工具
# ----------------------------------------------------------------------------

def to_u8(a):
    return (np.clip(a, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def from_img(img):
    return np.asarray(img, dtype=np.float32) / 255.0


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0 + 1e-9), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def fbm(w=None, h=None, scale=0.02, octaves=4, seed=0, gain=0.5):
    """分形值噪声，返回 (h,w) float32。scale 是首层网格相对宽度的密度。"""
    w = W if w is None else w
    h = H if h is None else h
    rng = np.random.default_rng(seed)
    out = np.zeros((h, w), np.float32)
    amp, tot, sc = 1.0, 0.0, float(scale)
    for i in range(octaves):
        gw = max(2, int(round(w * sc)))
        gh = max(2, int(round(h * sc)))
        g = rng.random((gh, gw)).astype(np.float32)
        layer = from_img(Image.fromarray(to_u8(g)).resize((w, h), Image.BICUBIC))
        out += layer * amp
        tot += amp
        amp *= gain
        sc *= 2.0
    return out / max(tot, 1e-6)


def g2(cx, cy, sx, sy=None):
    """椭圆高斯（物理圆形：默认 sy = sx*W/H）。返回 (H,W)。"""
    if sy is None:
        sy = sx * W / H
    gx = np.exp(-((XI - cx) / sx) ** 2)
    gy = np.exp(-((YI - cy) / sy) ** 2)
    return (gy[:, None] * gx[None, :]).astype(np.float32)


def vgrad(stops):
    """竖直线性渐变。stops=[(pos, (r,g,b)), ...] -> (H,W,3)。"""
    pos = np.array([s[0] for s in stops], np.float32)
    cols = np.array([s[1] for s in stops], np.float32)
    vals = np.empty((H, 3), np.float32)
    for c in range(3):
        vals[:, c] = np.interp(YI, pos, cols[:, c])
    out = np.empty((H, W, 3), np.float32)
    out[:] = vals[:, None, :]
    return out


def radgrad(cx, cy, stops, power=1.0):
    """径向渐变（用于底面光晕）。stops=[(r, (r,g,b)), ...]，r 为 0..1.4。"""
    dx = (XI - cx)
    dy = (YI - cy) * W / H
    r = np.sqrt(dx * dx + dy * dy) / power
    pos = np.array([s[0] for s in stops], np.float32)
    cols = np.array([s[1] for s in stops], np.float32)
    out = np.empty((H, W, 3), np.float32)
    for c in range(3):
        out[..., c] = np.interp(r, pos, cols[:, c])[..., :]
    return out


def blur(a, r):
    """高斯模糊（uint8 中转 + 大半径先降采样再升采样）。支持 (H,W) / (H,W,3)。"""
    if r <= 0.25:
        return a.astype(np.float32)
    arr = np.clip(a, 0.0, 1.0).astype(np.float32)
    if arr.ndim == 3 and arr.shape[-1] == 1:
        arr = arr[..., 0]
    h, w = arr.shape[:2]
    f = 1.0 if r < 20 else max(2.0, r / 10.0)
    if f > 1.0:
        sw, sh = max(2, int(round(w / f))), max(2, int(round(h / f)))
        im = Image.fromarray(to_u8(arr)).resize((sw, sh), Image.BILINEAR)
        im = im.filter(ImageFilter.GaussianBlur(max(0.6, r / f)))
        im = im.resize((w, h), Image.BICUBIC)
    else:
        im = Image.fromarray(to_u8(arr)).filter(ImageFilter.GaussianBlur(r))
    return from_img(im)


def screen(a, b):
    a = np.clip(a, 0.0, 1.0)
    b = np.clip(b, 0.0, 1.0)
    return 1.0 - (1.0 - a) * (1.0 - b)


def shift_xy(a, dx=0, dy=0):
    """边缘复制的整数位移。"""
    if dx == 0 and dy == 0:
        return a
    return np.roll(np.roll(a, dy, axis=0), dx, axis=1)


def rim_light(mask, dx=0, dy=0, soft=0.0):
    """定向边缘轮廓光：mask - 位移后的 mask。"""
    m = shift_xy(mask, dx, dy)
    r = np.clip(mask - m, 0.0, 1.0)
    if soft > 0:
        r = blur(r, soft)
    return r


def crop01(a):
    return np.clip(a, 0.0, 1.0)


# ----------------------------------------------------------------------------
# 2. 2x 结构层绘制器（超采样后降采样，得到干净抗锯齿线条）
# ----------------------------------------------------------------------------

class Draft:
    """归一化坐标绘制。fill 0..255。width 单位 = 1x 像素。"""

    def __init__(self, mode="L", color=0):
        self.mode = mode
        self.ss = SS
        self.im = Image.new(mode, (W * SS, H * SS), color)
        self.d = ImageDraw.Draw(self.im)

    def _p(self, pts):
        return [((p[0]) * W * self.ss, (p[1]) * H * self.ss) for p in pts]

    def line(self, pts, fill=255, width=2):
        w = max(1, int(round(width * self.ss)))
        self.d.line(self._p(pts), fill=fill, width=w, joint="curve")

    def poly(self, pts, fill=255, outline=None, width=2):
        w = max(1, int(round(width * self.ss)))
        self.d.polygon(self._p(pts), fill=fill, outline=outline, width=w)

    def rect(self, x0, y0, x1, y1, fill=255, outline=None, width=2):
        w = max(1, int(round(width * self.ss)))
        self.d.rectangle(self._p([(x0, y0), (x1, y1)]), fill=fill,
                         outline=outline, width=w)

    def ellipse(self, x0, y0, x1, y1, fill=255, outline=None, width=2):
        w = max(1, int(round(width * self.ss)))
        self.d.ellipse(self._p([(x0, y0), (x1, y1)]), fill=fill,
                       outline=outline, width=w)

    def arc(self, x0, y0, x1, y1, a0, a1, fill=255, width=2):
        w = max(1, int(round(width * self.ss)))
        self.d.arc(self._p([(x0, y0), (x1, y1)]),
                   start=a0, end=a1, fill=fill, width=w)

    def dot(self, cx, cy, r, fill=255):
        """r 单位 = 1x 像素。"""
        rx, ry = r / W, r / H
        self.ellipse(cx - rx, cy - ry, cx + rx, cy + ry, fill=fill)

    def px_poly(self, pts, fill=255):
        """像素坐标多边形。"""
        self.d.polygon([(x * self.ss, y * self.ss) for x, y in pts], fill=fill)

    def px_line(self, pts, fill=255, width=2):
        w = max(1, int(round(width * self.ss)))
        self.d.line([(x * self.ss, y * self.ss) for x, y in pts],
                    fill=fill, width=w, joint="curve")

    def px_ellipse(self, cx, cy, rx, ry, fill=255, outline=None, width=2):
        w = max(1, int(round(width * self.ss)))
        self.d.ellipse([(cx - rx) * self.ss, (cy - ry) * self.ss,
                        (cx + rx) * self.ss, (cy + ry) * self.ss],
                       fill=fill, outline=outline, width=w)

    def result(self):
        im = self.im.resize((W, H), Image.LANCZOS)
        a = from_img(im)
        return a if self.mode == "L" else a


def v_weights(y0, y1, inv=False):
    """垂直方向 1->0 的渐变权重 (H,1)。"""
    t = smoothstep(y0, y1, YI)
    return (t if not inv else 1.0 - t)[:, None]


# ----------------------------------------------------------------------------
# 3. 统一后处理
# ----------------------------------------------------------------------------

_FINISH_DEFAULTS = dict(
    bloom=0.95, br=34.0, thr=0.40,
    grain=6.0, vig=0.52, vig_pow=1.7,
    ca=0.0016, contrast=0.20, sat=1.0,
    shoulder=0.45, lift=(0.0035, 0.0034, 0.0042),
    scan=0.0, seed=1, bloom_b=0.55,
)

_VIG_CACHE = {}


def _vig(strength, power):
    key = (W, H, round(strength, 3), round(power, 3))
    if key not in _VIG_CACHE:
        dx = (X - 0.5) / 0.5
        dy = (Y - 0.5) / 0.5
        r = np.sqrt(dx * dx * 0.80 + dy * dy)
        v = np.clip((r - 0.10) / 1.32, 0.0, 1.0)
        _VIG_CACHE[key] = (1.0 - strength * v ** power).astype(np.float32)
    return _VIG_CACHE[key]


def chroma_aberration(f, amt):
    """径向轻微色差（低内存：uint8 通道处理）。"""
    if amt <= 0.0:
        return f
    pad = 14
    im = Image.fromarray(to_u8(f), "RGB")
    w, h = im.size
    pw, ph = w + 2 * pad, h + 2 * pad
    cx, cy = pw / 2.0, ph / 2.0
    chans = im.split()
    out = []
    for i, s in enumerate((1.0 + amt, 1.0, 1.0 - amt)):
        a = np.pad(np.asarray(chans[i], np.uint8), pad, mode="reflect")
        ai = Image.fromarray(a, "L")
        inv = 1.0 / s
        ai = ai.transform((pw, ph), Image.AFFINE,
                          (inv, 0, cx - cx * inv, 0, inv, cy - cy * inv),
                          resample=Image.BILINEAR)
        ai = ai.crop((pad, pad, pw - pad, ph - pad))
        out.append(ai)
    return from_img(Image.merge("RGB", out))


def _screen_inplace(f, b, gain):
    """f = screen(f, b*gain)，就地完成。"""
    if gain != 1.0:
        b *= gain
    np.subtract(1.0, f, out=f)
    np.subtract(1.0, b, out=b)
    f *= b
    np.subtract(1.0, f, out=f)


def finish(f, params=None):
    """统一调色管线。f 为已合并的 (H,W,3) float32，就地处理并返回。"""
    p = dict(_FINISH_DEFAULTS)
    if params:
        p.update(params)
    np.clip(f, 0.0, 4.0, out=f)
    if p["shoulder"] > 0:
        tmp = f * p["shoulder"]
        tmp += 1.0
        f /= tmp
        del tmp

    # --- bloom：亮部阈值 -> 高斯 -> screen
    lum = f[..., 0] * 0.2126
    lum += f[..., 1] * 0.7152
    lum += f[..., 2] * 0.0722
    t = lum - p["thr"]
    t *= 1.0 / (1.0 - p["thr"] + 1e-6)
    np.clip(t, 0.0, 1.0, out=t)
    np.power(t, 1.15, out=t)
    src = f * t[..., None]
    del t, lum
    b1 = blur(src, p["br"])
    b2 = blur(src, p["br"] * 3.4)
    del src
    _screen_inplace(f, b1, p["bloom"])
    del b1
    _screen_inplace(f, b2, p["bloom_b"])
    del b2

    if p["scan"] > 0:
        period = p.get("scan_period", 7.0)
        s = (0.5 + 0.5 * np.cos(2.0 * np.pi * YI * H / period))[:, None, None]
        s *= -p["scan"]
        s += 1.0
        f *= s
        del s

    # --- 饱和度
    lum = f[..., 0] * 0.2126
    lum += f[..., 1] * 0.7152
    lum += f[..., 2] * 0.0722
    f -= lum[..., None]
    if p["sat"] != 1.0:
        f *= p["sat"]
    f += lum[..., None]
    del lum
    np.clip(f, 0.0, 1.0, out=f)

    # --- 对比（smoothstep 混合）
    if p["contrast"] > 0:
        sm = f * f
        one_m = 1.0 - f
        one_m *= 2.0
        one_m += 1.0
        sm *= one_m
        del one_m
        sm -= f
        sm *= p["contrast"]
        f += sm
        del sm
        np.clip(f, 0.0, 1.0, out=f)

    # --- 暗角
    f *= _vig(p["vig"], p["vig_pow"])[..., None]

    # --- 颗粒（亮度噪声 + 轻微彩噪）
    rng = np.random.default_rng(p["seed"] * 977 + 13)
    f += rng.normal(0.0, p["grain"] / 255.0, (H, W)).astype(np.float32)[..., None]
    f += rng.normal(0.0, p["grain"] * 0.34 / 255.0,
                    (H, W, 3)).astype(np.float32)
    np.clip(f, 0.0, 1.0, out=f)

    # --- 轻微镜头色差（径向，中心为零）
    f = chroma_aberration(f, p["ca"])
    f += np.asarray(p["lift"], np.float32) * (1.0 - f)
    return np.clip(f, 0.0, 1.0, out=f)


# ----------------------------------------------------------------------------
# 4. 文字渲染工具
# ----------------------------------------------------------------------------

_FONT_CACHE = {}


def font(path, size, index=0):
    key = (path, size, index)
    if key not in _FONT_CACHE:
        _FONT_CACHE[key] = ImageFont.truetype(path, int(size), index=index)
    return _FONT_CACHE[key]


def draw_tracked(d, xy, text, fnt, fill, tracking=0.0, anchor="la"):
    """逐字绘制以支持字距。xy 为 1x 像素坐标。tracking 单位 1x 像素。"""
    x, y = xy
    for ch in text:
        d.text((x * SS, y * SS), ch, font=fnt, fill=fill, anchor=anchor)
        x += fnt.getlength(ch) / SS + tracking


def tracked_width(text, fnt, tracking=0.0):
    if not text:
        return 0.0
    return (sum(fnt.getlength(c) for c in text) / SS) + tracking * (len(text) - 1)


def fit_font(path, text, max_w, start, tracking=0.0, index=0):
    """找到使文字宽度 <= max_w 的最大字号。"""
    size = start
    while size > 8:
        f = font(path, size, index)
        if tracked_width(text, f, tracking) <= max_w:
            return f
        size -= max(1, int(size * 0.04))
    return font(path, max(8, size), index)


# ============================================================================
# 5. 作品主视觉 — 每个 slug 一个 motif 函数
#    返回 (base, emit, finish_params)
# ============================================================================

LIME = (0.847, 1.0, 0.243)
AMBER = (1.0, 0.72, 0.36)
CYAN = (0.20, 0.90, 1.0)
MAGENTA = (1.0, 0.18, 0.66)
VERM = (0.784, 0.196, 0.118)   # #C8321E
BONE = (0.929, 0.914, 0.878)   # #EDE9E0


# ---------------------------------------------------------------- 1. wuxiang
def m_wuxiang(seed=11):
    """无相之城：灰阶巨构 / 垂直线性光柱 / 雾 / 单点荧光绿"""
    base = vgrad([(0.00, (0.004, 0.005, 0.006)),
                  (0.20, (0.010, 0.011, 0.013)),
                  (0.44, (0.038, 0.041, 0.044)),
                  (0.60, (0.078, 0.081, 0.085)),
                  (0.76, (0.040, 0.042, 0.045)),
                  (0.90, (0.012, 0.013, 0.015)),
                  (1.00, (0.006, 0.007, 0.008))])
    emit = np.zeros((H, W, 3), np.float32)

    # ---- 背景体积雾 + 中央深景发光
    fog = fbm(scale=0.008, octaves=4, seed=seed + 1)
    fog = blur(fog, 36)
    fog = (fog - fog.min()) / (fog.max() - fog.min() + 1e-6)
    yw = np.exp(-((YI - 0.60) / 0.19) ** 2)[:, None]
    glow = (0.28 + 0.95 * fog) * yw
    base += glow[..., None] * np.array([0.055, 0.058, 0.062], np.float32)
    emit += glow[..., None] * np.array([0.100, 0.104, 0.108], np.float32)
    emit += g2(0.50, 0.585, 0.155, 0.135)[..., None] * np.array([0.26, 0.27, 0.28], np.float32)
    emit += g2(0.50, 0.600, 0.060, 0.050)[..., None] * np.array([0.20, 0.21, 0.22], np.float32)

    # ---- 雾中远景细光柱
    for (bx, bw, gn) in ((0.438, 0.0035, 0.55), (0.500, 0.0050, 1.00),
                         (0.562, 0.0035, 0.55)):
        col = np.exp(-((XI - bx) / bw) ** 2)[None, :] * \
            smoothstep(0.80, 0.10, YI)[:, None]
        emit += col[..., None] * np.array([0.55, 0.56, 0.55], np.float32) * gn
        emit += blur(col, 30)[..., None] * np.array([0.30, 0.31, 0.31], np.float32) * gn

    # ---- 远景：过街天桥 + 层叠窗带
    bd = Draft()
    bd.rect(-0.02, 0.150, 1.02, 0.196, fill=255)
    bd.rect(-0.02, 0.330, 1.02, 0.352, fill=165)
    for k in range(15):
        yy = 0.512 + k * 0.0205
        bd.rect(-0.02, yy, 1.02, yy + 0.0042, fill=int(195 - k * 9))
    B = bd.result()
    emit += B[..., None] * np.array([0.30, 0.31, 0.31], np.float32) * 0.55

    # ---- 中央远塔（剪影，压住雾光）
    td = Draft()
    td.rect(0.470, 0.315, 0.530, 0.770, fill=255)
    td.rect(0.493, 0.240, 0.507, 0.315, fill=255)
    td.rect(0.452, 0.700, 0.548, 0.728, fill=255)
    T = td.result()
    base *= (1.0 - 0.74 * T[..., None])
    emit *= (1.0 - 0.64 * T[..., None])

    # ---- 左右巨构列（贯穿画面，光从中央来）
    cols = [(-0.140, 0.012), (0.040, 0.168), (0.196, 0.300),
            (0.700, 0.804), (0.832, 0.960), (0.988, 1.140)]
    md = Draft()
    me = Draft()
    for idx, (x0, x1) in enumerate(cols):
        top = -0.06 if idx in (0, 2, 3, 5) else 0.10
        md.poly([(x0, top), (x1, top), (x1 + 0.010, 1.06),
                 (x0 - 0.010, 1.06)], fill=255)
        yy = top + 0.10
        while yy < 1.02:
            me.line([(x0, yy), (x1, yy)],
                    fill=int(34 + 16 * math.sin(yy * 31.0)), width=1)
            yy += 0.155
    M = md.result()
    base *= (1.0 - 0.975 * M[..., None])
    emit *= (1.0 - 0.86 * M[..., None])
    emit += (me.result() * np.exp(-((YI - 0.35) / 0.42) ** 2)[:, None])[..., None] \
        * np.array([0.13, 0.135, 0.14], np.float32)

    # 列的内侧轮廓光
    inner = rim_light(M, dx=-5) + rim_light(M, dx=5)
    inner *= np.exp(-((YI - 0.55) / 0.34) ** 2)[:, None]
    emit += inner[..., None] * np.array([0.45, 0.47, 0.48], np.float32) * 0.85

    # ---- 前景横雾
    bank = fbm(scale=0.012, octaves=3, seed=seed + 6)
    bank = blur(bank, 14)
    bankm = bank * np.exp(-((YI - 0.845) / 0.078) ** 2)[:, None]
    base += bankm[..., None] * np.array([0.032, 0.033, 0.035], np.float32)
    emit += bankm[..., None] * np.array([0.065, 0.067, 0.070], np.float32)

    # 地面光池
    emit += g2(0.50, 0.905, 0.34, 0.050)[..., None] * np.array([0.10, 0.104, 0.107], np.float32)

    # ---- 单点荧光绿（远塔上的信号灯）
    dx, dy = 0.500, 0.657
    emit += g2(dx, dy, 0.0022, 0.0022)[..., None] * np.array(LIME, np.float32) * 6.5
    emit += g2(dx, dy, 0.009, 0.009)[..., None] * np.array([0.42, 0.62, 0.10], np.float32) * 1.0
    emit += g2(dx, dy, 0.045, 0.045)[..., None] * np.array([0.13, 0.18, 0.035], np.float32) * 0.9

    # ---- 中央光柱里的浮尘
    rng = np.random.default_rng(seed + 4)
    dd = Draft()
    for _ in range(220):
        dd.dot(0.50 + rng.normal(0, 0.14), rng.uniform(0.05, 0.78),
               rng.uniform(0.6, 2.1), fill=int(rng.uniform(30, 170)))
    dust = blur(dd.result(), 0.7) * np.exp(-((XI - 0.50) / 0.26) ** 2)[None, :] * \
        smoothstep(0.86, 0.05, YI)[:, None]
    emit += dust[..., None] * np.array([0.70, 0.72, 0.72], np.float32) * 1.6

    return base, emit, dict(bloom=1.15, br=30, grain=6.0, vig=0.55,
                            ca=0.0014, contrast=0.30, sat=0.72, seed=seed,
                            thr=0.30, shoulder=0.32, bloom_b=0.60)


# ---------------------------------------------------------------- 2. kongjian
def m_kongjian(seed=22):
    """空间疗养：暖白柔光无限房间 / 琥珀 / 体积光雾"""
    base = vgrad([(0.00, (0.052, 0.040, 0.028)),
                  (0.30, (0.082, 0.064, 0.045)),
                  (0.62, (0.060, 0.046, 0.032)),
                  (1.00, (0.030, 0.023, 0.017))])
    emit = np.zeros((H, W, 3), np.float32)
    cx, cy = 0.500, 0.450

    # 核心暖白
    emit += g2(cx, cy, 0.34, 0.40)[..., None] * np.array([0.55, 0.42, 0.27], np.float32) * 0.60
    emit += g2(cx, cy, 0.13, 0.16)[..., None] * np.array([0.92, 0.82, 0.68], np.float32) * 0.85
    emit += g2(cx, cy, 0.045, 0.055)[..., None] * np.array([1.0, 0.96, 0.90], np.float32) * 1.5

    # ---- 无限房间：逐层内缩的矩形框（轻微偏心产生走廊感）
    fd = Draft()
    n = 15
    for i in range(n):
        t = i / (n - 1)
        s = 0.905 ** i
        offx = 0.020 * t
        offy = -0.014 * t
        hw = 0.455 * s
        hh = 0.555 * s
        v = int(40 + 215 * t ** 1.5)
        fd.rect(cx - hw + offx, cy - hh + offy, cx + hw + offx, cy + hh + offy,
                fill=0, outline=v, width=2.2 + 2.2 * s)
    F = fd.result()
    room = F[..., None] * np.array([0.85, 0.70, 0.50], np.float32)
    emit += room * 1.15
    emit += blur(F, 22)[..., None] * np.array([0.55, 0.40, 0.24], np.float32) * 0.42

    # 框间柔光墙体：大半径低频雾
    haze = fbm(scale=0.012, octaves=3, seed=seed + 2)
    haze = blur(haze, 30)
    hz = np.exp(-((YI - 0.46) / 0.34) ** 2)[:, None] * haze
    emit += hz[..., None] * np.array([0.33, 0.24, 0.14], np.float32) * 0.8
    base += hz[..., None] * np.array([0.05, 0.038, 0.024], np.float32)

    # 右侧竖向暖光缝
    slit = np.exp(-((XI - 0.812) / 0.012) ** 2)[None, :] * \
        smoothstep(0.90, 0.20, YI)[:, None]
    emit += slit[..., None] * np.array([1.0, 0.80, 0.52], np.float32) * 0.55
    emit += blur(slit, 40)[..., None] * np.array([0.6, 0.44, 0.26], np.float32) * 0.35

    # 浮尘
    rng = np.random.default_rng(seed + 9)
    dd = Draft()
    for _ in range(140):
        a = rng.normal(0.0, 0.22)
        b = rng.normal(0.0, 0.24)
        x, y = cx + a, cy + b
        dd.dot(x, y, rng.uniform(0.8, 2.0), fill=int(rng.uniform(50, 190)))
    dust = blur(dd.result(), 1.0) * g2(cx, cy, 0.34, 0.40)
    emit += dust[..., None] * np.array([0.95, 0.86, 0.70], np.float32) * 1.4

    return base, emit, dict(bloom=1.25, br=42, grain=5.0, vig=0.50,
                            ca=0.0015, contrast=0.12, sat=0.94, seed=seed,
                            thr=0.30, bloom_b=0.75)


# ---------------------------------------------------------------- 3. yeye
def m_yeye(seed=33):
    """夜游者：夜景霓虹青 + 洋红散景 / 雨雾 / 颗粒"""
    base = vgrad([(0.00, (0.010, 0.014, 0.024)),
                  (0.34, (0.020, 0.030, 0.045)),
                  (0.62, (0.030, 0.042, 0.052)),
                  (0.70, (0.018, 0.022, 0.030)),
                  (1.00, (0.008, 0.010, 0.015))])
    emit = np.zeros((H, W, 3), np.float32)
    wet = np.zeros((H, W, 3), np.float32)     # 会被地面反射的部分
    hor = 0.695

    # ---- 城市剪影
    bd = Draft()
    rng = np.random.default_rng(seed)
    x = -0.02
    while x < 1.02:
        bw = rng.uniform(0.035, 0.10)
        top = rng.uniform(0.545, 0.660)
        bd.rect(x, top, x + bw, hor + 0.01, fill=255)
        # 楼顶小灯
        x += bw + rng.uniform(0.004, 0.02)
    B = bd.result()
    base *= (1.0 - 0.90 * B[..., None])

    # 楼间霓虹：横向灯带
    nd = Draft()
    signs = [(0.06, 0.60, 0.20, 0.014), (0.27, 0.575, 0.115, 0.010),
             (0.53, 0.62, 0.16, 0.012), (0.72, 0.585, 0.09, 0.008),
             (0.86, 0.635, 0.12, 0.010)]
    for (sx, sy, sw, sh) in signs:
        nd.rect(sx, sy, sx + sw, sy + sh, fill=200)
    signs2 = [(0.145, 0.40, 0.010, 0.10), (0.585, 0.44, 0.008, 0.075),
              (0.79, 0.47, 0.007, 0.065)]
    for (sx, sy, sw, sh) in signs2:
        nd.rect(sx, sy, sx + sw, sy + sh, fill=170)
    NS = blur(nd.result(), 7)
    emit += NS[..., None] * np.array(CYAN, np.float32) * 0.95
    wet += NS[..., None] * np.array(CYAN, np.float32) * 0.85

    # ---- 散景（青 / 洋红）
    rng = np.random.default_rng(seed + 4)
    for color, count, pass_seed in ((CYAN, 15, 0), (MAGENTA, 13, 1)):
        bd2 = Draft()
        for _ in range(count):
            bx = rng.uniform(0.02, 0.98)
            by = rng.uniform(0.10, 0.60)
            r = rng.uniform(10, 62) * (1.4 if rng.random() > 0.75 else 1.0)
            bd2.dot(bx, by, r, fill=int(rng.uniform(70, 200)))
        bk = blur(bd2.result(), 9) ** 0.85
        glow = bk[..., None] * np.array(color, np.float32) * 0.62
        emit += glow
        wet += glow * 0.9

    # 洋红侧雾气
    emit += g2(0.86, 0.30, 0.30, 0.36)[..., None] * np.array([0.30, 0.045, 0.16], np.float32) * 0.55
    emit += g2(0.16, 0.52, 0.30, 0.30)[..., None] * np.array([0.03, 0.20, 0.26], np.float32) * 0.45

    # ---- 雨幕（斜向细线）
    rd = Draft()
    rng = np.random.default_rng(seed + 6)
    for _ in range(260):
        rx = rng.uniform(-0.05, 1.05)
        ry = rng.uniform(0.0, 0.90)
        ln = rng.uniform(0.018, 0.075)
        rd.line([(rx, ry), (rx - 0.28 * ln, ry + ln)],
                fill=int(rng.uniform(18, 80)), width=1)
    R = blur(rd.result(), 1.1)
    emit += R[..., None] * np.array([0.55, 0.70, 0.85], np.float32) * 0.22
    # 雨雾（整体雾化）
    mist = fbm(scale=0.010, octaves=3, seed=seed + 12)
    mist = blur(mist, 44)
    mm = np.exp(-((YI - 0.48) / 0.32) ** 2)[:, None] * mist
    emit += mm[..., None] * np.array([0.035, 0.055, 0.075], np.float32) * 1.4

    # ---- 撑伞的行人剪影
    fd = Draft()
    fx = 0.615 * W
    feet = 0.930 * H
    # 伞
    urn = 232
    ucy = 0.660 * H
    fd.px_ellipse(fx, ucy, urn, urn * 0.32, fill=255)
    fd.px_line([(fx, ucy), (fx, ucy + 0.115 * H)], fill=255, width=9)
    # 身体
    fd.px_poly([(fx - 34, 0.760 * H), (fx + 34, 0.760 * H),
                (fx + 46, 0.905 * H), (fx - 46, 0.905 * H)], fill=255)
    fd.px_ellipse(fx, 0.745 * H, 40, 48, fill=255)          # 头
    fd.px_poly([(fx - 46, 0.895 * H), (fx - 10, 0.895 * H),
                (fx - 18, feet), (fx - 52, feet)], fill=255)   # 左腿
    fd.px_poly([(fx + 14, 0.895 * H), (fx + 46, 0.895 * H),
                (fx + 58, feet), (fx + 24, feet)], fill=255)   # 右腿
    Fg = fd.result()
    base *= (1.0 - 0.95 * Fg[..., None])
    # 轮廓光：左青、右洋红
    left = rim_light(Fg, dx=7) * np.exp(-((YI - 0.80) / 0.30) ** 2)[:, None]
    right = rim_light(Fg, dx=-8) * np.exp(-((YI - 0.80) / 0.30) ** 2)[:, None]
    emit += left[..., None] * np.array(CYAN, np.float32) * 1.05
    emit += right[..., None] * np.array(MAGENTA, np.float32) * 1.25
    emit += blur(Fg, 26)[..., None] * np.array([0.06, 0.05, 0.075], np.float32) * 0.6

    # ---- 湿地反射（水面 = 水平线以下）
    em_ref = np.zeros_like(emit)
    ys = np.arange(H)
    src_y = (2.0 * hor * H - ys)
    valid = (src_y >= 0) & (src_y < H)
    idx = np.clip(src_y.astype(np.int32), 0, H - 1)
    ref = emit[idx] * 0.34
    ref[~valid] = 0.0
    # 水面波纹扰动
    for k in range(H):
        pass
    amp = (YI[:, None] - hor).clip(0, 1) * 26.0
    ref = ref * 0.9
    em_ref += ref
    emit += em_ref

    return base, emit, dict(bloom=1.30, br=38, grain=8.0, vig=0.60,
                            ca=0.0024, contrast=0.24, sat=1.06, seed=seed,
                            thr=0.32, bloom_b=0.70)


# ---------------------------------------------------------------- 4. danse
def m_danse(seed=44):
    """断电舞步：高对比黑白 + 朱橙 / 波形扭曲条纹 / 频闪余晖"""
    base = vgrad([(0.0, (0.014, 0.013, 0.012)), (0.48, (0.014, 0.013, 0.012)),
                  (0.70, (0.011, 0.010, 0.009)), (1.0, (0.006, 0.006, 0.005))])
    emit = np.zeros((H, W, 3), np.float32)
    WHITE = np.array([0.94, 0.93, 0.90], np.float32)

    # ---- 上半部：被扭曲的扫描条纹（高对比黑白）
    yy = Y + 0.060 * np.sin(2 * np.pi * (X * 0.95 + 0.10)) \
        + 0.015 * np.sin(2 * np.pi * X * 2.9 + 0.8)
    phase = 0.5 + 0.5 * np.sin(2 * np.pi * yy * 15.0)
    bars = smoothstep(0.39, 0.61, phase)
    top = smoothstep(0.615, 0.597, YI)[:, None]
    vfade = (0.62 + 0.38 * smoothstep(0.60, 0.06, YI))[:, None]
    flick = 0.93 + 0.07 * fbm(scale=0.045, octaves=2, seed=seed + 1)
    region = bars * top * vfade * flick
    emit += region[..., None] * WHITE * 1.05

    # ---- 断电：硬边黑斜切
    liney = 0.330 + 0.430 * (X - 0.45)
    dist = np.abs(Y - liney)
    cut = 1.0 - smoothstep(0.050, 0.062, dist)
    emit *= (1.0 - 0.96 * cut[..., None])
    cutedge = (1.0 - smoothstep(0.000, 0.011, np.abs(dist - 0.058)))
    emit += cutedge[..., None] * np.array([1.0, 0.40, 0.12], np.float32) * 1.25
    emit += blur(cut, 9)[..., None] * np.array([0.34, 0.09, 0.02], np.float32) * 0.9

    # ---- 频闪竖条（顶部橙光）
    for sx in (0.150, 0.192, 0.236):
        bar = np.exp(-((XI - sx) / 0.0030) ** 2)[None, :] \
            * smoothstep(0.36, 0.03, YI)[:, None]
        emit += bar[..., None] * np.array([1.0, 0.42, 0.13], np.float32) * 0.85
        emit += blur(bar, 20)[..., None] * np.array([0.85, 0.26, 0.07], np.float32) * 0.45

    # ---- 下半部：朱橙波形（主视觉的「舞步」）
    yw = 0.782 + 0.040 * np.sin(2 * np.pi * X * 1.45 + 0.25) \
        + 0.009 * np.sin(2 * np.pi * X * 6.3 + 1.1)
    band = np.exp(-((Y - yw) / 0.0062) ** 2)
    core = np.exp(-((Y - yw) / 0.0021) ** 2)
    emit += band[..., None] * np.array([1.0, 0.27, 0.055], np.float32) * 1.30
    emit += core[..., None] * np.array([1.0, 0.80, 0.58], np.float32) * 2.2
    emit += blur(band, 18)[..., None] * np.array([0.95, 0.24, 0.04], np.float32) * 0.95
    emit += blur(band, 70)[..., None] * np.array([0.30, 0.06, 0.01], np.float32) * 1.0

    # 第二条暗白回声波形
    yw2 = 0.858 + 0.028 * np.sin(2 * np.pi * X * 1.15 + 1.7)
    band2 = np.exp(-((Y - yw2) / 0.0040) ** 2)
    emit += band2[..., None] * np.array([0.78, 0.76, 0.72], np.float32) * 0.55
    emit += blur(band2, 14)[..., None] * np.array([0.10, 0.10, 0.10], np.float32) * 0.8

    # 底部接地辉光
    emit += g2(0.50, 0.985, 0.50, 0.10)[..., None] \
        * np.array([0.22, 0.05, 0.01], np.float32) * 0.9

    # 断口处的小方块（信号丢失残片）
    gd = Draft()
    rng = np.random.default_rng(seed + 7)
    for _ in range(7):
        gx = rng.uniform(0.06, 0.94)
        gy = rng.uniform(0.60, 0.72)
        gw = rng.uniform(0.010, 0.045)
        gd.rect(gx, gy, gx + gw, gy + rng.uniform(0.002, 0.006), fill=255)
    gl = gd.result() * 0.65
    emit += gl[..., None] * WHITE * 0.75
    emit += blur(gl, 6)[..., None] * WHITE * 0.25

    return base, emit, dict(bloom=0.80, br=18, grain=8.5, vig=0.60,
                            ca=0.0024, contrast=0.36, sat=0.92, seed=seed,
                            thr=0.48, scan=0.055, scan_period=4.0,
                            shoulder=0.14, bloom_b=0.45)


# ---------------------------------------------------------------- 5. chao-xi
def _vortex_velocity(px, py, vorts):
    vx = np.zeros_like(px)
    vy = np.zeros_like(py)
    for (cx, cy, rad, strg) in vorts:
        dx = px - cx * W
        dy = py - cy * H
        f = strg * np.exp(-(dx * dx + dy * dy) / (rad * rad))
        vx += -dy * f
        vy += dx * f
    return vx, vy


def particle_flow(seed=0, n=70000, steps=56, vorts=None,
                  x0=0.5, y0=0.55, sx=0.22, sy=0.26, inflow=0.0,
                  drift=(0.0, 0.0), color_stops=None, c0=None,
                  keep=1.0, streamlines=0, streamline_steps=110):
    """返回 (emit, density) —— 粒子密度累积 + 可选流线。"""
    rng = np.random.default_rng(seed)
    px = (x0 + rng.normal(0.0, sx, n)) * W
    py = (y0 + rng.normal(0.0, sy, n)) * H
    acc_d = np.zeros(H * W, np.float64)
    acc_r = np.zeros(H * W, np.float64)
    for s in range(steps):
        vx, vy = _vortex_velocity(px, py, vorts)
        if inflow:
            vx += vx * 0.0
            for (cx, cy, rad, strg) in vorts:
                dx = px - cx * W
                dy = py - cy * H
                vx += -dx * inflow * strg * np.exp(-(dx * dx + dy * dy) / (rad * rad))
                vy += -dy * inflow * strg * np.exp(-(dx * dx + dy * dy) / (rad * rad))
        vx += drift[0]
        vy += drift[1]
        px = px + vx * 0.62
        py = py + vy * 0.62
        ix = px.astype(np.int32)
        iy = py.astype(np.int32)
        m = (ix >= 0) & (ix < W) & (iy >= 0) & (iy < H)
        idx = iy[m] * W + ix[m]
        r = np.sqrt(((px[m] / W - 0.5) * 1.0) ** 2 +
                    ((py[m] / H - 0.5) * 1.25) ** 2)
        wgt = np.full(idx.shape, (1.0 - s / steps) ** 0.42, np.float32)
        acc_d += np.bincount(idx, weights=wgt, minlength=H * W)
        acc_r += np.bincount(idx, weights=wgt * r, minlength=H * W)
    dens = acc_d.reshape(H, W)
    mean_r = (acc_r.reshape(H, W) / np.maximum(dens, 1e-9)).astype(np.float32)
    dens = np.log1p(dens * 3.2).astype(np.float32)
    dens = dens / (dens.max() + 1e-6)

    # 颜色：按平均半径插值
    stops = color_stops
    if stops is None:
        stops = [(0.0, CYAN), (0.45, (0.10, 0.55, 0.85)), (1.0, (0.03, 0.12, 0.35))]
    pos = np.array([s[0] for s in stops], np.float32)
    cols = np.array([s[1] for s in stops], np.float32) * np.array(
        c0 if c0 is not None else (1.0, 1.0, 1.0), np.float32)
    emit = np.empty((H, W, 3), np.float32)
    mr = np.clip(mean_r * 1.6, 0.0, 1.0)
    for c in range(3):
        emit[..., c] = np.interp(mr, pos, cols[:, c]) * dens
    emit *= keep

    # 流线
    if streamlines:
        ld = Draft()
        rng2 = np.random.default_rng(seed + 31)
        spx = (x0 + rng2.normal(0.0, sx, streamlines)) * W
        spy = (y0 + rng2.normal(0.0, sy, streamlines)) * H
        for i in range(streamlines):
            pts = [(spx[i], spy[i])]
            x, y = spx[i], spy[i]
            for _ in range(streamline_steps):
                vx, vy = _vortex_velocity(np.array([x], np.float32), np.array([y], np.float32), vorts)
                x = x + vx[0] * 0.65
                y = y + vy[0] * 0.65
                if x < -10 or x > W + 10 or y < -10 or y > H + 10:
                    break
                pts.append((x, y))
            if len(pts) > 2:
                ld.px_line(pts, fill=int(rng2.uniform(50, 130)), width=1.4)
        SL = ld.result()
        SL = blur(SL, 1.0)
        emit += SL[..., None] * np.array([0.30, 0.95, 0.95], np.float32) * 0.55
    return emit, dens


def m_chao_xi(seed=55):
    """潮汐算法：深海流场粒子洋流 / 青绿到深蓝 / 发光曲线"""
    base = vgrad([(0.00, (0.004, 0.014, 0.026)),
                  (0.28, (0.006, 0.030, 0.050)),
                  (0.52, (0.008, 0.042, 0.060)),
                  (0.78, (0.004, 0.020, 0.042)),
                  (1.00, (0.002, 0.008, 0.020))])
    emit = np.zeros((H, W, 3), np.float32)

    # 海面焦散光
    caust = fbm(scale=0.018, octaves=3, seed=seed + 2)
    cw = np.exp(-((YI - 0.16) / 0.22) ** 2)[:, None]
    emit += (caust * cw)[..., None] * np.array([0.05, 0.20, 0.28], np.float32) * 0.9
    emit += g2(0.50, 0.10, 0.55, 0.28)[..., None] * np.array([0.04, 0.14, 0.18], np.float32) * 0.7

    vorts = [(0.520, 0.555, 330.0, 0.060),
             (0.430, 0.470, 210.0, -0.030),
             (0.610, 0.640, 240.0, 0.028)]
    em, dens = particle_flow(
        seed=seed, n=64000, steps=52, vorts=vorts,
        x0=0.515, y0=0.555, sx=0.15, sy=0.17, inflow=0.30,
        drift=(0.0, -0.55),
        color_stops=[(0.0, (0.55, 1.0, 0.92)),
                     (0.22, (0.20, 0.92, 0.82)),
                     (0.45, (0.06, 0.55, 0.72)),
                     (0.70, (0.03, 0.25, 0.52)),
                     (1.0, (0.01, 0.08, 0.22))],
        keep=1.0, streamlines=48, streamline_steps=120)
    # 抑制画面边缘（构图呼吸区）
    disc = g2(0.515, 0.555, 0.46, 0.52) ** 0.55
    emit += em * disc[..., None]

    # 洋流体积光
    emit += g2(0.515, 0.560, 0.28, 0.34)[..., None] * np.array([0.02, 0.16, 0.20], np.float32) * 0.9
    # 中心高亮湍点
    emit += g2(0.515, 0.555, 0.055, 0.055)[..., None] * np.array([0.35, 0.95, 0.85], np.float32) * 0.55

    return base, emit, dict(bloom=1.15, br=32, grain=6.0, vig=0.58,
                            ca=0.0020, contrast=0.22, sat=1.12, seed=seed,
                            thr=0.30, bloom_b=0.65)


# ---------------------------------------------------------------- 6. shengwuyu
def m_shengwuyu(seed=66):
    """生物语：荧光绿声纹同心涟漪 / 黑底细密干涉纹"""
    base = np.zeros((H, W, 3), np.float32) + np.array([0.006, 0.009, 0.006], np.float32)
    base += vgrad([(0.0, (0.002, 0.004, 0.002)), (0.45, (0.008, 0.013, 0.007)),
                   (1.0, (0.003, 0.005, 0.003))])
    emit = np.zeros((H, W, 3), np.float32)
    cx, cy = 0.500, 0.395
    DX = (X - cx) * W
    DY = (Y - cy) * H
    D = np.sqrt(DX * DX + DY * DY)
    theta = np.arctan2(DY, DX)

    env = np.exp(-((D - 330.0) / 300.0) ** 2)
    env *= 1.0 - 0.35 * smoothstep(0.55, 1.0, YI)[:, None]

    # 主涟漪：间距受角度调制 -> 干涉纹
    spacing = 15.5 * (1.0 + 0.10 * np.sin(theta * 6.0 + D / 55.0))
    ring1 = 0.5 + 0.5 * np.cos(D * 2 * np.pi / spacing)
    DX2 = (X - (cx + 0.021)) * W
    DY2 = (Y - (cy - 0.013)) * H
    D2 = np.sqrt(DX2 * DX2 + DY2 * DY2)
    ring2 = 0.5 + 0.5 * np.cos(D2 * 2 * np.pi / 19.5)
    ring3 = 0.5 + 0.5 * np.cos(D * 2 * np.pi / 7.0)
    inter = (ring1 ** 1.6) * (0.58 + 0.42 * ring2) + 0.16 * ring3 * ring1
    inter = inter * env

    lime = np.array([0.72, 1.0, 0.24], np.float32)
    emit += (inter ** 1.25)[..., None] * lime * 1.55
    # 中心核
    emit += np.exp(-(D / 105.0) ** 2)[..., None] * np.array([0.62, 0.95, 0.30], np.float32) * 0.85
    emit += np.exp(-(D / 34.0) ** 2)[..., None] * np.array([0.95, 1.0, 0.72], np.float32) * 1.5

    # 声纹环：角度上振幅变化的发光闭合曲线
    for k, (rad, amp, fill, w) in enumerate(((0.372, 0.026, 210, 2.2),
                                             (0.455, 0.022, 130, 1.6),
                                             (0.575, 0.030, 90, 1.4))):
        th = np.linspace(0, 2 * np.pi, 1400)
        rr = rad * W + amp * W * np.sin(th * (9 + k * 3) + k * 1.1) * \
            (0.6 + 0.4 * np.sin(th * 2 + 0.4))
        pxr = cx * W + rr * np.cos(th)
        pyr = cy * H + rr * np.sin(th)
        wd = Draft()
        wd.px_line(list(zip(pxr.tolist(), pyr.tolist())), fill=fill, width=w)
        q = wd.result()
        emit += q[..., None] * np.array([0.55, 0.95, 0.20], np.float32) * 1.15
        emit += blur(q, 10)[..., None] * np.array([0.30, 0.70, 0.10], np.float32) * 0.45

    # 底部频谱条
    rng = np.random.default_rng(seed + 3)
    pd = Draft()
    for i in range(64):
        bx = 0.06 + i * 0.0138
        hgt = rng.uniform(0.008, 0.055) * (0.5 + 0.5 * math.sin(i * 0.7))
        pd.rect(bx, 0.955 - hgt, bx + 0.0052, 0.955, fill=int(rng.uniform(70, 200)))
    SP = pd.result()
    emit += SP[..., None] * np.array([0.35, 0.80, 0.12], np.float32) * 0.55

    # 极淡的细密竖纹干涉（整个画面统一质感）
    vert = 0.5 + 0.5 * np.cos(XI * W * 2 * np.pi / 2.7)
    emit += (vert[None, :] * env * 0.012)[..., None]

    return base, emit, dict(bloom=1.45, br=30, grain=6.5, vig=0.62,
                            ca=0.0016, contrast=0.30, sat=1.06, seed=seed,
                            thr=0.28, bloom_b=0.80)


# ------------------------------------------------------------- 7. nishizhen
def draw_figure(d, cx, top, bot, fill=255):
    """站立人体剪影（像素坐标，比例约 1:7.6）"""
    h = float(bot - top)

    def X(v):
        return cx + v * h

    def YV(v):
        return top + v * h

    # 头
    d.px_ellipse(cx, YV(0.050), 0.031 * h, 0.043 * h, fill=fill)
    # 颈
    d.px_poly([(X(-0.017), YV(0.086)), (X(0.017), YV(0.086)),
               (X(0.023), YV(0.120)), (X(-0.023), YV(0.120))], fill=fill)
    # 肩 / 躯干
    d.px_poly([(X(-0.098), YV(0.122)), (X(0.098), YV(0.122)),
               (X(0.086), YV(0.250)), (X(0.064), YV(0.430)),
               (X(-0.064), YV(0.430)), (X(-0.086), YV(0.250))], fill=fill)
    # 髋
    d.px_poly([(X(-0.066), YV(0.420)), (X(0.066), YV(0.420)),
               (X(0.082), YV(0.492)), (X(-0.082), YV(0.492))], fill=fill)
    # 双臂（与躯干之间留缝）
    d.px_poly([(X(-0.094), YV(0.128)), (X(-0.066), YV(0.134)),
               (X(-0.072), YV(0.462)), (X(-0.100), YV(0.456))], fill=fill)
    d.px_poly([(X(0.094), YV(0.128)), (X(0.066), YV(0.134)),
               (X(0.072), YV(0.462)), (X(0.100), YV(0.456))], fill=fill)
    # 双腿（分开站立）
    d.px_poly([(X(-0.072), YV(0.478)), (X(-0.008), YV(0.478)),
               (X(-0.020), YV(0.930)), (X(-0.064), YV(0.930))], fill=fill)
    d.px_poly([(X(0.008), YV(0.478)), (X(0.072), YV(0.478)),
               (X(0.086), YV(0.930)), (X(0.040), YV(0.930))], fill=fill)
    # 脚
    d.px_poly([(X(-0.066), YV(0.922)), (X(-0.022), YV(0.922)),
               (X(-0.018), YV(0.972)), (X(-0.078), YV(0.972))], fill=fill)
    d.px_poly([(X(0.036), YV(0.922)), (X(0.082), YV(0.922)),
               (X(0.094), YV(0.972)), (X(0.034), YV(0.972))], fill=fill)


def m_nishizhen(seed=77):
    """拟时诊室：暗室投影网格 + 人体轮廓镂空 / 紫罗兰光束"""
    VIOLET = (0.49, 0.36, 1.0)
    base = vgrad([(0.00, (0.020, 0.016, 0.032)),
                  (0.42, (0.036, 0.028, 0.058)),
                  (0.66, (0.026, 0.020, 0.042)),
                  (1.00, (0.008, 0.007, 0.015))])
    emit = np.zeros((H, W, 3), np.float32)

    vp = (0.500, 0.455)
    gd = Draft()
    gd.line([(vp[0], vp[1]), (0.0, 1.02)], fill=105, width=1)
    gd.line([(vp[0], vp[1]), (0.0, 0.02)], fill=70, width=1)
    gd.line([(vp[0], vp[1]), (1.0, 1.02)], fill=105, width=1)
    gd.line([(vp[0], vp[1]), (1.0, 0.02)], fill=70, width=1)
    bx0, bx1, by0, by1 = 0.300, 0.700, 0.300, 0.640
    for i in range(11):
        t = i / 10.0
        gd.line([(bx0 + (bx1 - bx0) * t, by0), (bx0 + (bx1 - bx0) * t, by1)],
                fill=95, width=1)
        gd.line([(bx0, by0 + (by1 - by0) * t), (bx1, by0 + (by1 - by0) * t)],
                fill=95, width=1)
    for i in range(13):
        t = i / 12.0 if i else 0.006
        gd.line([(vp[0], vp[1]), (vp[0] + (t - 0.5) * 2.5, 1.04)], fill=64, width=1)
    for k in range(1, 11):
        yy = vp[1] + (1.02 - vp[1]) * (k / 11.0) ** 2.05
        gd.line([(0.0, yy), (1.0, yy)], fill=46, width=1)
    # 后墙标定圆环 + 十字
    gd.ellipse(0.405, 0.360, 0.595, 0.585, fill=None, outline=110, width=1)
    gd.line([(0.500, 0.340), (0.500, 0.605)], fill=60, width=1)
    gd.line([(0.385, 0.472), (0.615, 0.472)], fill=60, width=1)
    G = gd.result()
    emit += (G * 0.55)[..., None] * np.array(VIOLET, np.float32) * 0.85
    emit += blur(G, 6)[..., None] * np.array(VIOLET, np.float32) * 0.22

    # ---- 人体轮廓（剪影镂空）
    fd = Draft()
    cx_px = 0.575 * W
    top_px, bot_px = 0.455 * H, 0.952 * H
    draw_figure(fd, cx_px, top_px, bot_px, fill=255)
    Fg = fd.result()
    base *= (1.0 - 0.95 * Fg[..., None])

    # 结构光：投在人体上的扫描线
    scan = ((0.5 + 0.5 * np.cos(YI * H * 2 * np.pi / 23.0)) ** 2)[:, None]
    emit += (Fg * scan)[..., None] * np.array(VIOLET, np.float32) * 1.15
    emit += (Fg * (0.5 + 0.5 * np.cos(XI * W * 2 * np.pi / 44.0)))[..., None] \
        * np.array(VIOLET, np.float32) * 0.30
    # 轮廓光
    emit += rim_light(Fg, dx=9)[..., None] * np.array(VIOLET, np.float32) * 1.8
    emit += rim_light(Fg, dx=-6)[..., None] * np.array([0.35, 0.55, 0.85], np.float32) * 0.55

    # ---- 紫罗兰光束（左上 -> 右下斜切，三层宽窄）
    for (x0, w0, gain, ytop, ybot) in ((0.02, 0.020, 0.95, 0.95, 0.10),
                                       (0.10, 0.011, 0.60, 0.90, 0.15),
                                       (0.24, 0.007, 0.40, 0.80, 0.20)):
        ax = (X - x0) * W
        ay = (Y - 0.02) * H
        dist = ay - 0.62 * ax
        bm = np.exp(-(dist / (w0 * W)) ** 2) * np.exp(-((X - 0.42) / 0.42) ** 2)
        fall = smoothstep(ybot, ytop * 0.2, YI)[:, None]
        beam = bm * fall
        emit += beam[..., None] * np.array(VIOLET, np.float32) * gain
        emit += blur(beam, 30)[..., None] * np.array(VIOLET, np.float32) * gain * 0.55
        emit += blur(beam, 100)[..., None] * np.array(VIOLET, np.float32) * gain * 0.30

    # 顶部灯口
    emit += g2(0.10, 0.00, 0.26, 0.20)[..., None] * np.array(VIOLET, np.float32) * 0.75
    emit += g2(0.10, 0.00, 0.09, 0.07)[..., None] * np.array([0.85, 0.80, 1.0], np.float32) * 0.9

    # 地面光池 + 人物脚下阴影
    emit += g2(0.575, 0.955, 0.20, 0.030)[..., None] * np.array(VIOLET, np.float32) * 0.9
    emit += g2(0.300, 0.940, 0.22, 0.030)[..., None] * np.array(VIOLET, np.float32) * 0.35

    # 烟尘
    rng = np.random.default_rng(seed + 2)
    dd = Draft()
    for _ in range(160):
        dd.dot(rng.uniform(0.0, 1.0), rng.uniform(0.02, 0.92),
               rng.uniform(0.6, 1.9), fill=int(rng.uniform(30, 160)))
    dust = blur(dd.result(), 0.9) * (0.35 + 0.65 * smoothstep(0.15, 0.0, YI)[:, None])
    emit += dust[..., None] * np.array([0.55, 0.48, 0.95], np.float32) * 0.75

    return base, emit, dict(bloom=1.20, br=32, grain=6.0, vig=0.64,
                            ca=0.0020, contrast=0.28, sat=0.98, seed=seed,
                            thr=0.28, bloom_b=0.65)


# ---------------------------------------------------------------- 8. xitong
def _bez(p0, p1, p2, n=90):
    t = np.linspace(0.0, 1.0, n)[:, None]
    p = (1 - t) ** 2 * np.array(p0, np.float32) + 2 * (1 - t) * t * np.array(p1, np.float32) \
        + t ** 2 * np.array(p2, np.float32)
    return p


def m_xitong(seed=88):
    """系统风景：点阵地图 + 连线网络 / 冷白 + 钢蓝"""
    STEEL = (0.40, 0.60, 0.78)
    WHITE = (0.86, 0.93, 0.98)
    base = vgrad([(0.00, (0.010, 0.017, 0.026)),
                  (0.38, (0.018, 0.031, 0.044)),
                  (0.72, (0.014, 0.024, 0.035)),
                  (1.00, (0.006, 0.010, 0.016))])
    emit = np.zeros((H, W, 3), np.float32)
    emit += g2(0.42, 0.66, 0.42, 0.34)[..., None] * np.array([0.05, 0.10, 0.15], np.float32) * 0.9
    emit += g2(0.76, 0.24, 0.35, 0.28)[..., None] * np.array([0.05, 0.09, 0.14], np.float32) * 0.9

    # ---- 大陆形状（软形状 + 噪声，只保留陆地点阵）
    n = fbm(scale=0.0045, octaves=5, seed=seed + 1)
    wob = fbm(scale=0.0022, octaves=3, seed=seed + 8) * 0.30
    shape = g2(0.40, 0.655, 0.275, 0.235) + 0.55 * g2(0.63, 0.50, 0.17, 0.18) \
        + 0.35 * g2(0.24, 0.42, 0.14, 0.16)
    land = smoothstep(0.548, 0.568, n * 0.92 + wob + shape * 0.80)
    land = blur(land, 2.2)

    grid = 8
    xs = np.arange(int(0.045 * W), int(0.955 * W), grid)
    ys = np.arange(int(0.105 * H), int(0.945 * H), grid)
    gd = Draft()
    rng = np.random.default_rng(seed + 3)
    fv = fbm(scale=0.008, octaves=3, seed=seed + 4)
    for yy in ys:
        iy = min(H - 1, int(yy))
        row = land[iy]
        for xx in xs:
            ix = min(W - 1, int(xx))
            v = row[ix]
            if v < 0.22:
                continue
            if rng.random() > 0.30 + 0.70 * v:
                continue
            r = 0.85 + 1.35 * v + 0.45 * fv[iy, ix]
            b = int(np.clip(70 + 175 * v * (0.45 + 0.55 * fv[iy, ix]), 0, 255))
            gd.px_ellipse(xx, yy, r, r, fill=b)
    Dots = gd.result()
    emit += Dots[..., None] * np.array(STEEL, np.float32) * 0.95
    # 海岸线
    coast = np.clip(blur(land, 1.0) - blur(land, 3.6), 0.0, 1.0)
    emit += (coast * 3.0)[..., None] * np.array(STEEL, np.float32) * 0.7

    # ---- 网络节点 + 贝塞尔弧
    nodes = [(0.17, 0.30), (0.30, 0.46), (0.44, 0.28), (0.55, 0.52),
             (0.70, 0.34), (0.80, 0.52), (0.63, 0.68), (0.36, 0.72),
             (0.88, 0.24)]
    nd = Draft()
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            if abs(i - j) > 4 or (i * 7 + j * 3) % 4 not in (0, 1):
                continue
            a, b = nodes[i], nodes[j]
            mx = (a[0] + b[0]) / 2
            my = min(a[1], b[1]) - 0.12 - 0.03 * ((i + j) % 4)
            pts = _bez((a[0], a[1]), (mx, my), (b[0], b[1]), 120)
            nd.px_line([(px * W, py * H) for px, py in pts], fill=255, width=1.25)
    arcs = nd.result()
    emit += (arcs ** 0.85)[..., None] * np.array(WHITE, np.float32) * 0.75
    emit += blur(arcs, 14)[..., None] * np.array([0.14, 0.30, 0.44], np.float32) * 1.2
    emit += blur(arcs, 45)[..., None] * np.array([0.05, 0.12, 0.18], np.float32) * 1.0

    hd = Draft()
    for (nx, ny) in nodes:
        hd.px_ellipse(nx * W, ny * H, 3.4, 3.4, fill=255)
        hd.px_ellipse(nx * W, ny * H, 15, 15, fill=None, outline=150, width=1)
        hd.px_ellipse(nx * W, ny * H, 26, 26, fill=None, outline=60, width=1)
    hub = hd.result()
    emit += hub[..., None] * np.array(WHITE, np.float32) * 1.5
    emit += blur(hub, 18)[..., None] * np.array([0.22, 0.42, 0.58], np.float32) * 1.3

    # ---- 数据 HUD
    ud = Draft()
    for i in range(13):
        t = i / 12.0
        ud.rect(0.055, 0.058 + t * 0.884, 0.0585, 0.063 + t * 0.884, fill=70)
        ud.rect(0.9415, 0.058 + t * 0.884, 0.945, 0.063 + t * 0.884, fill=52)
    ud.rect(0.055, 0.058, 0.945, 0.942, fill=None, outline=60, width=1)
    ud.line([(0.075, 0.115), (0.290, 0.115)], fill=70, width=1)
    ud.line([(0.075, 0.120), (0.230, 0.120)], fill=46, width=1)
    bars = [0.014, 0.022, 0.036, 0.028, 0.050, 0.034, 0.058, 0.041, 0.066,
            0.039, 0.052, 0.031, 0.044]
    for i, hh in enumerate(bars):
        bx = 0.075 + i * 0.0148
        ud.rect(bx, 0.955 - hh, bx + 0.0062, 0.955, fill=80 + i * 6)
    U = ud.result()
    emit += U[..., None] * np.array(STEEL, np.float32) * 0.40

    return base, emit, dict(bloom=1.10, br=26, grain=5.5, vig=0.58,
                            ca=0.0015, contrast=0.30, sat=0.92, seed=seed,
                            thr=0.30, bloom_b=0.60)


# ----------------------------------------------------------- 10. jing-xiang
def m_jing_xiang(seed=101):
    """镜巷：黑金长曝光光轨 + 镜面倒影 + 建筑线条"""
    GOLD = (1.0, 0.78, 0.40)
    GOLD2 = (0.85, 0.60, 0.24)
    base = np.zeros((H, W, 3), np.float32) + np.array([0.008, 0.007, 0.006], np.float32)
    base += vgrad([(0.0, (0.005, 0.004, 0.003)), (0.42, (0.020, 0.014, 0.008)),
                   (1.0, (0.005, 0.004, 0.003))])
    emit = np.zeros((H, W, 3), np.float32)
    vp = (0.500, 0.320)

    ts = [0.03, 0.09, 0.16, 0.25, 0.36, 0.50, 0.66, 0.84]
    wd = Draft()      # 墙柱 / 透视格
    ld = Draft()      # 顶部灯带
    for i, t in enumerate(ts):
        xl = 0.500 * t
        xr = 1.0 - 0.500 * t
        yt = -0.05 + (vp[1] + 0.05) * t
        yb = 1.05 + (vp[1] - 1.05) * t
        fill = int(24 * (0.86 ** i)) + 6
        wd.line([(xl, yt), (xl, yb)], fill=int(150 * (0.84 ** i)) + 20, width=1)
        wd.line([(xr, yt), (xr, yb)], fill=int(150 * (0.84 ** i)) + 20, width=1)
        # 天花 / 地面 横向透视线
        if yt > 0.0:
            wd.line([(0.0, yt), (xl, yt)], fill=int(70 * (0.86 ** i)) + 8, width=1)
            wd.line([(xr, yt), (1.0, yt)], fill=int(70 * (0.86 ** i)) + 8, width=1)
        wd.line([(0.0, yb), (xl, yb)], fill=fill, width=1)
        wd.line([(xr, yb), (1.0, yb)], fill=fill, width=1)
        ld.line([(xl, yt + 0.012), (0.0, yt + 0.012)],
                fill=int(200 * (0.80 ** i)) + 30, width=1)
        ld.line([(xr, yt + 0.012), (1.0, yt + 0.012)],
                fill=int(200 * (0.80 ** i)) + 30, width=1)
    # 墙柱之间的暗面
    for i in range(len(ts) - 1):
        t0, t1 = ts[i], ts[i + 1]
        for side in (0, 1):
            xa = 0.5 * t0 if side == 0 else 1 - 0.5 * t0
            xb = 0.5 * t1 if side == 0 else 1 - 0.5 * t1
            yta = -0.05 + (vp[1] + 0.05) * t0
            ytb = -0.05 + (vp[1] + 0.05) * t1
            yba = 1.05 + (vp[1] - 1.05) * t0
            ybb = 1.05 + (vp[1] - 1.05) * t1
            if yta < 0.52 and ytb < 0.52:
                wd.poly([(xa, max(0.0, yta)), (xb, max(0.0, ytb)),
                         (xb, ybb), (xa, yba)], fill=int(14 * (0.9 ** i)))
    Wd = wd.result()
    emit += Wd[..., None] * np.array(GOLD2, np.float32) * 0.55
    Ld = ld.result()
    emit += (Ld ** 1.2)[..., None] * np.array(GOLD, np.float32) * 1.5
    emit += blur(Ld, 18)[..., None] * np.array(GOLD2, np.float32) * 0.75
    emit += blur(Ld, 70)[..., None] * np.array([0.10, 0.06, 0.02], np.float32) * 1.0

    # 灯带上的光晕点
    for i in (1, 3, 5):
        t = ts[i]
        gy = -0.05 + (vp[1] + 0.05) * t
        gx = 0.5 * t
        if gy > 0.0:
            emit += g2(gx, gy, 0.03, 0.02)[..., None] * np.array(GOLD, np.float32) * 0.8
            emit += g2(1 - gx, gy, 0.03, 0.02)[..., None] * np.array(GOLD, np.float32) * 0.7

    # ---- 长曝光光轨（不对称）
    td = Draft()
    trails = [
        ((0.03, 1.04), (0.34, 0.52), (0.492, 0.335), 8.5),
        ((0.16, 1.04), (0.44, 0.46), (0.505, 0.335), 5.0),
        ((0.97, 1.04), (0.62, 0.55), (0.508, 0.335), 7.0),
        ((0.88, 1.04), (0.58, 0.62), (0.512, 0.340), 4.0),
        ((0.06, 0.62), (0.46, 0.24), (0.94, 0.50), 6.0),
        ((0.10, 0.68), (0.50, 0.28), (0.90, 0.56), 3.0),
    ]
    for (p0, p1, p2, w) in trails:
        pts = _bez(p0, p1, p2, 220)
        td.px_line([(px * W, py * H) for px, py in pts], fill=255, width=w)
    T = td.result()
    emit += (T ** 0.85)[..., None] * np.array(GOLD, np.float32) * 2.1
    emit += blur(T, 24)[..., None] * np.array([0.65, 0.40, 0.13], np.float32) * 1.1
    emit += blur(T, 90)[..., None] * np.array([0.22, 0.13, 0.05], np.float32) * 1.1

    # 灭点处的强光
    slit = np.exp(-((XI - vp[0]) / 0.008) ** 2)[None, :] * \
        np.exp(-((YI - vp[1]) / 0.14) ** 2)[:, None]
    emit += slit[..., None] * np.array([1.0, 0.92, 0.70], np.float32) * 2.6
    emit += blur(slit, 40)[..., None] * np.array(GOLD, np.float32) * 1.0
    emit += g2(vp[0], vp[1], 0.10, 0.11)[..., None] * np.array([0.60, 0.40, 0.16], np.float32) * 0.8

    # ---- 镜面倒影（y=0.5 轴）
    axis_row = int(round(0.500 * H))
    top_base = base[:axis_row]
    top_emit = emit[:axis_row]
    hh = H - axis_row
    fb = top_base[::-1][:hh] * 0.60
    fe = top_emit[::-1][:hh] * 0.46
    shift = (16.0 * np.sin((np.arange(hh) + 0.5) / 38.0)).astype(np.int32)
    idx = np.clip(np.arange(W)[None, :] - shift[:, None], 0, W - 1)
    idx3 = np.broadcast_to(idx[..., None], fb.shape)
    fb = np.take_along_axis(fb, idx3, axis=1)
    fe = np.take_along_axis(fe, idx3, axis=1)
    fb = blur(fb, 1.8)
    fe = blur(fe, 1.8)
    # 水面近处的暗压
    fade = np.exp(-((np.arange(hh) / float(hh)) ** 2) * 2.2)[:, None, None]
    fb *= (0.35 + 0.65 * fade)
    fe *= (0.30 + 0.70 * fade)
    base = np.concatenate([top_base, fb], axis=0)
    emit = np.concatenate([top_emit, fe], axis=0)
    axis_y = axis_row / float(H)
    line = np.exp(-((YI - axis_y) / 0.0030) ** 2)[:, None]
    emit += line[..., None] * np.array([0.45, 0.32, 0.12], np.float32) * 1.1
    emit += blur(line, 12)[..., None] * np.array([0.20, 0.14, 0.05], np.float32) * 0.8

    return base, emit, dict(bloom=1.30, br=28, grain=6.0, vig=0.64,
                            ca=0.0020, contrast=0.28, sat=0.98, seed=seed,
                            thr=0.30, bloom_b=0.72)


# ------------------------------------------------------------------ 11. guji
def m_guji(seed=111):
    """孤击：暗红橙角色剪影 + 能量武器光刃 + 扫描线（游戏 key visual）"""
    base = vgrad([(0.00, (0.020, 0.008, 0.008)),
                  (0.30, (0.040, 0.015, 0.012)),
                  (0.58, (0.032, 0.012, 0.010)),
                  (1.00, (0.008, 0.004, 0.004))])
    emit = np.zeros((H, W, 3), np.float32)
    ORANGE = (1.0, 0.40, 0.10)

    # ---- 背光血月
    emit += g2(0.640, 0.390, 0.215, 0.230)[..., None] * np.array([0.42, 0.10, 0.035], np.float32) * 0.9
    emit += g2(0.640, 0.390, 0.095, 0.100)[..., None] * np.array([0.95, 0.26, 0.07], np.float32) * 0.65
    emit += blur(g2(0.640, 0.390, 0.10, 0.105), 22)[..., None] * np.array([1.0, 0.42, 0.15], np.float32) * 0.4

    # ---- 角色剪影（厚重盔甲 + 披风，前倾突进）
    HX = 0.400 * W
    FEET = 0.945 * H
    HEAD = 0.430 * H
    hgt = FEET - HEAD
    fd = Draft()

    def X(v):
        return HX + v * hgt

    def YV(v):
        return HEAD + v * hgt

    # 头 / 头盔
    fd.px_ellipse(HX + 0.010 * hgt, YV(0.052), 0.040 * hgt, 0.048 * hgt, fill=255)
    fd.px_poly([(X(-0.028), YV(0.030)), (X(0.050), YV(0.030)),
                (X(0.058), YV(0.062)), (X(0.010), YV(0.070)),
                (X(-0.032), YV(0.062))], fill=255)          # 盔檐
    fd.px_poly([(X(-0.030), YV(0.090)), (X(0.055), YV(0.090)),
                (X(0.060), YV(0.125)), (X(-0.030), YV(0.125))], fill=255)  # 颈甲
    # 肩甲
    fd.px_poly([(X(-0.090), YV(0.110)), (X(0.030), YV(0.100)),
                (X(0.115), YV(0.150)), (X(0.095), YV(0.230)),
                (X(-0.075), YV(0.235)), (X(-0.115), YV(0.160))], fill=255)
    # 胸甲 / 躯干
    fd.px_poly([(X(-0.085), YV(0.140)), (X(0.100), YV(0.165)),
                (X(0.115), YV(0.420)), (X(-0.075), YV(0.430))], fill=255)
    # 披风（向左后方飘裂）
    fd.px_poly([(X(-0.080), YV(0.130)), (X(0.030), YV(0.300)),
                (X(-0.060), YV(0.470)), (X(-0.230), YV(0.640)),
                (X(-0.300), YV(0.720)), (X(-0.190), YV(0.735)),
                (X(-0.225), YV(0.800)), (X(-0.070), YV(0.640)),
                (X(-0.010), YV(0.760)), (X(0.040), YV(0.520))], fill=255)
    # 持刃右臂（向右上伸出）
    fd.px_poly([(X(0.060), YV(0.155)), (X(0.130), YV(0.120)),
                (X(0.285), YV(0.010)), (X(0.330), YV(0.050)),
                (X(0.180), YV(0.190)), (X(0.120), YV(0.230))], fill=255)
    fd.px_poly([(X(0.270), YV(0.005)), (X(0.345), YV(-0.035)),
                (X(0.365), YV(0.010)), (X(0.300), YV(0.060))], fill=255)  # 手
    # 左臂后摆
    fd.px_poly([(X(-0.080), YV(0.165)), (X(-0.150), YV(0.250)),
                (X(-0.250), YV(0.430)), (X(-0.300), YV(0.410)),
                (X(-0.205), YV(0.215))], fill=255)
    # 前腿（弓步踩地）
    fd.px_poly([(X(0.040), YV(0.400)), (X(0.130), YV(0.420)),
                (X(0.255), YV(0.680)), (X(0.230), YV(0.710)),
                (X(0.120), YV(0.700)), (X(0.150), YV(0.925)),
                (X(0.045), YV(0.930))], fill=255)
    # 后腿（向后蹬）
    fd.px_poly([(X(-0.060), YV(0.400)), (X(0.030), YV(0.420)),
                (X(-0.090), YV(0.650)), (X(-0.140), YV(0.760)),
                (X(-0.120), YV(0.930)), (X(-0.230), YV(0.935)),
                (X(-0.255), YV(0.740))], fill=255)
    # 脚
    fd.px_poly([(X(0.030), YV(0.915)), (X(0.160), YV(0.915)),
                (X(0.175), YV(0.955)), (X(0.020), YV(0.960))], fill=255)
    fd.px_poly([(X(-0.250), YV(0.915)), (X(-0.110), YV(0.920)),
                (X(-0.100), YV(0.962)), (X(-0.260), YV(0.958))], fill=255)
    Fg = fd.result()
    base *= (1.0 - 0.97 * Fg[..., None])
    # 轮廓光（刃侧暖橙，背侧暗红）
    emit += rim_light(Fg, dx=-9)[..., None] * np.array([1.0, 0.55, 0.18], np.float32) * 2.0
    emit += rim_light(Fg, dx=8)[..., None] * np.array([0.55, 0.10, 0.04], np.float32) * 0.9
    emit += blur(Fg, 42)[..., None] * np.array([0.10, 0.030, 0.012], np.float32) * 0.8

    # ---- 能量光刃
    hx, hy = X(0.320), YV(0.010)
    tipx, tipy = X(0.760), YV(-0.540)
    bd = Draft()
    bd.px_line([(hx, hy), (tipx, tipy)], fill=255, width=18.0)
    blade = bd.result()
    emit += blade[..., None] * np.array([1.0, 0.40, 0.09], np.float32) * 2.0
    emit += blur(blade, 5)[..., None] * np.array([1.0, 0.66, 0.30], np.float32) * 1.3
    emit += blur(blade, 28)[..., None] * np.array([1.0, 0.34, 0.07], np.float32) * 1.2
    emit += blur(blade, 95)[..., None] * np.array([0.55, 0.15, 0.03], np.float32) * 1.0
    cd = Draft()
    cd.px_line([(hx, hy), (tipx, tipy)], fill=255, width=4.5)
    emit += cd.result()[..., None] * np.array([1.0, 0.95, 0.85], np.float32) * 5.0
    # 火星
    rng = np.random.default_rng(seed + 5)
    sdd = Draft()
    for _ in range(110):
        t = rng.uniform(0.02, 1.0)
        px = hx + (tipx - hx) * t + rng.normal(0, 30)
        py = hy + (tipy - hy) * t + rng.normal(0, 26)
        sdd.dot(px / W, py / H, rng.uniform(0.6, 2.8), fill=int(rng.uniform(90, 255)))
    spark = sdd.result()
    emit += spark[..., None] * np.array([1.0, 0.55, 0.18], np.float32) * 2.0
    emit += blur(spark, 7)[..., None] * np.array([1.0, 0.33, 0.09], np.float32) * 0.9
    emit += g2(hx / W, hy / H, 0.030, 0.030)[..., None] * np.array([1.0, 0.58, 0.22], np.float32) * 1.9
    emit += g2(hx / W, hy / H, 0.11, 0.11)[..., None] * np.array([0.55, 0.16, 0.04], np.float32) * 0.9

    # ---- 地面红光 + 余尘
    emit += g2(0.50, 0.975, 0.55, 0.085)[..., None] * np.array([0.35, 0.09, 0.03], np.float32) * 0.9
    rng = np.random.default_rng(seed + 9)
    ed = Draft()
    for _ in range(170):
        ed.dot(rng.uniform(0.03, 0.97), rng.uniform(0.16, 0.97),
               rng.uniform(0.5, 1.9), fill=int(rng.uniform(40, 180)))
    emb = blur(ed.result(), 1.2)
    emit += emb[..., None] * np.array([1.0, 0.38, 0.10], np.float32) * 0.9
    emit += g2(0.62, 0.70, 0.34, 0.30)[..., None] * np.array([0.20, 0.035, 0.015], np.float32) * 0.8

    return base, emit, dict(bloom=1.30, br=34, grain=7.5, vig=0.66,
                            ca=0.0022, contrast=0.32, sat=1.06, seed=seed,
                            thr=0.30, scan=0.065, scan_period=4.0, bloom_b=0.70)


# ------------------------------------------------------------------ 12. mian
def m_mian(seed=121):
    """面：面部拓扑线框点云 + 扫描网格 / 青紫"""
    CY = (0.28, 0.90, 1.0)
    VI = (0.55, 0.35, 1.0)
    base = vgrad([(0.00, (0.012, 0.010, 0.026)),
                  (0.38, (0.024, 0.018, 0.048)),
                  (0.68, (0.016, 0.013, 0.034)),
                  (1.00, (0.006, 0.006, 0.014))])
    emit = np.zeros((H, W, 3), np.float32)

    cx, cy = 0.470, 0.455
    RX, RY = 0.205 * W, 0.250 * H
    px = (X - cx) * W
    py = (Y - cy) * H
    u = px / RX
    v = py / RY
    d = np.sqrt(u * u + v * v)
    mask = 1.0 - smoothstep(0.965, 1.0, d)

    # 背景紫光
    emit += g2(cx, cy - 0.02, 0.40, 0.44)[..., None] * np.array([0.10, 0.035, 0.28], np.float32) * 0.75
    emit += g2(cx, cy, 0.20, 0.24)[..., None] * np.array([0.04, 0.12, 0.22], np.float32) * 0.6

    def blob2(dx, dy, sx, sy, amp):
        return amp * np.exp(-(((px - dx) / sx) ** 2 + ((py - dy) / sy) ** 2))

    # 面部高度场（穹顶 + 解剖结构）
    z = np.sqrt(np.clip(1.0 - (u * 0.94) ** 2 - (v * 0.94) ** 2, 0.0, 1.0)) * 0.80
    z += blob2(0, -170, 190, 120, 0.05)          # 额头
    z += blob2(-105, -95, 80, 30, 0.10)          # 眉骨
    z += blob2(105, -95, 80, 30, 0.10)
    z -= blob2(-100, -38, 66, 40, 0.15)          # 眼窝
    z -= blob2(100, -38, 66, 40, 0.15)
    z += blob2(0, -5, 30, 130, 0.16)             # 鼻梁
    z += blob2(0, 92, 36, 34, 0.10)              # 鼻尖
    z -= blob2(-34, 104, 22, 20, 0.05)           # 鼻翼
    z -= blob2(34, 104, 22, 20, 0.05)
    z += blob2(-152, 66, 86, 64, 0.06)           # 颧骨
    z += blob2(152, 66, 86, 64, 0.06)
    z += blob2(0, 176, 84, 28, 0.07)             # 上唇
    z -= blob2(0, 196, 74, 9, 0.06)              # 唇缝
    z += blob2(0, 224, 62, 24, 0.03)             # 下唇
    z += blob2(0, 268, 58, 44, 0.04)             # 下巴
    z -= blob2(-196, 210, 46, 120, 0.05)         # 下颌侧影
    z -= blob2(196, 210, 46, 120, 0.05)
    z = (z * 0.80 + 0.26) * mask

    # 拓扑等高线
    levels = 58.0
    ph = z * levels
    frac = ph - np.floor(ph)
    line = 1.0 - smoothstep(0.035, 0.115, np.minimum(frac, 1.0 - frac))
    line *= mask
    # 颜色随高度：低处青，高处紫
    tz = np.clip(z / (z.max() + 1e-6), 0.0, 1.0)
    col = (np.array(CY, np.float32)[None, None, :] * (1.0 - tz[..., None]) +
           np.array(VI, np.float32)[None, None, :] * tz[..., None]).astype(np.float32)
    emit += (line ** 1.4)[..., None] * col * 1.55
    emit += (line * 0.35)[..., None] * col * 0.9

    # 等高线之间的淡面（让脸部可读）
    shade = (mask * (0.18 + 0.30 * z)) ** 1.2
    emit += shade[..., None] * np.array([0.03, 0.09, 0.13], np.float32)

    # 经纬网格（扫描网格）
    grid = (0.5 + 0.5 * np.cos(px * 2 * np.pi / 46.0)) ** 6 * mask
    grid += (0.5 + 0.5 * np.cos(py * 2 * np.pi / 56.0)) ** 6 * mask
    emit += grid[..., None] * np.array([0.10, 0.35, 0.45], np.float32) * 0.55

    # 点云
    rng = np.random.default_rng(seed + 3)
    N = 7000
    ax = rng.normal(0, 1, N)
    ay = rng.normal(0, 1, N)
    inside = (ax * ax + ay * ay) < 1.0
    ax, ay = ax[inside], ay[inside]
    qx = cx * W + ax * RX * 0.98
    qy = cy * H + ay * RY * 0.98
    pd = Draft()
    for i in range(len(ax)):
        t = (ax[i] * ax[i] + ay[i] * ay[i]) ** 0.5
        fill = int(np.clip(60 + 180 * (1 - t) * (0.5 + 0.5 * rng.random()), 0, 255))
        pd.px_ellipse(qx[i], qy[i], rng.uniform(0.6, 1.5), rng.uniform(0.6, 1.5), fill=fill)
    dots = blur(pd.result(), 0.6)
    emit += dots[..., None] * np.array([0.45, 0.85, 1.0], np.float32) * 1.5

    # 扫描光条（右侧）
    sx = 0.735
    bar = np.exp(-((XI - sx) / 0.0022) ** 2)[None, :]
    emit += bar[..., None] * np.array([0.55, 0.95, 1.0], np.float32) * 3.2
    emit += blur(bar, 22)[..., None] * np.array([0.15, 0.45, 0.55], np.float32) * 1.4
    emit += g2(sx, 0.455, 0.02, 0.30)[..., None] * np.array([0.10, 0.30, 0.38], np.float32) * 0.6

    # glitch 水平错位带
    gd = Draft()
    for _ in range(11):
        gy = rng.uniform(0.10, 0.90)
        gh = rng.uniform(0.0015, 0.006)
        gd.rect(sx - 0.09, gy, sx + 0.09, gy + gh, fill=int(rng.uniform(60, 160)))
    gl = blur(gd.result(), 0.8)
    emit += gl[..., None] * np.array([0.6, 0.95, 1.0], np.float32) * 2.0

    # 面部轮廓光
    emit += rim_light(mask, dx=6)[..., None] * np.array([0.30, 0.75, 0.95], np.float32) * 0.8
    emit += rim_light(mask, dx=-6)[..., None] * np.array([0.50, 0.30, 0.95], np.float32) * 0.7

    # 悬浮测量刻线
    md = Draft()
    md.line([(0.25, 0.155), (0.25, 0.115)], fill=110, width=1)
    md.line([(0.25, 0.115), (0.42, 0.115)], fill=80, width=1)
    md.line([(0.68, 0.795), (0.68, 0.835)], fill=110, width=1)
    md.line([(0.52, 0.835), (0.68, 0.835)], fill=80, width=1)
    md.rect(0.255, 0.125, 0.395, 0.128, fill=70)
    md.rect(0.545, 0.822, 0.665, 0.825, fill=55)
    md2 = md.result()
    emit += md2[..., None] * np.array([0.35, 0.70, 0.85], np.float32) * 0.9

    return base, emit, dict(bloom=1.22, br=30, grain=5.5, vig=0.60,
                            ca=0.0020, contrast=0.28, sat=1.04, seed=seed,
                            thr=0.30, bloom_b=0.68)


# ============================================================================
# 6. huanxiang — 朱红 / 米白 大型字体海报（唯一带文字的封面）
# ============================================================================

def build_huanxiang(seed=131):
    SS2 = 2
    cw, ch = W * SS2, H * SS2
    PAPER = (233, 225, 208)
    VERM = (198, 46, 30)
    INK = (31, 26, 22)
    MUT = (140, 124, 104)

    # ---- 纸面（米白 + 轻微纸纹；先按 1x 生成再放大，省内存）
    tex = fbm(w=W, h=H, scale=0.0105, octaves=4, seed=seed)
    tex = (tex - 0.5) * 0.055
    gx = (np.arange(W) + 0.5) / W
    gy = (np.arange(H) + 0.5) / H
    ed = np.clip((np.abs(gx[None, :] - 0.5) * 1.9) ** 2.2 +
                 (np.abs(gy[:, None] - 0.5) * 1.9) ** 2.2, 0, 1)
    shade = (1.0 - 0.055 * ed) * 255.0
    paper = np.empty((H, W, 3), np.uint8)
    for i, c in enumerate(PAPER):
        v = c + tex * 255.0 * (1.0 if i < 2 else 0.82)
        paper[..., i] = np.clip(v * shade / 255.0, 0, 255).astype(np.uint8)
    im = Image.fromarray(paper, "RGB").resize((cw, ch), Image.BICUBIC)
    d = ImageDraw.Draw(im)

    def P(x, y):
        return (x * SS2, y * SS2)

    def t(x, y, s, path, size, fill, tracking=0.0, anchor="la"):
        f = font(path, size * SS2)
        xx = x * SS2
        yy = y * SS2
        for c in s:
            d.text((xx, yy), c, font=f, fill=fill, anchor=anchor)
            xx += f.getlength(c) + tracking * SS2

    def t_center(cx, cy, s, path, size, fill, tracking=0.0):
        f = font(path, size * SS2)
        tot = sum(f.getlength(c) for c in s) + tracking * SS2 * (len(s) - 1)
        xx = (cx - tot / SS2 / 2.0) * SS2
        for c in s:
            d.text((xx, cy * SS2), c, font=f, fill=fill, anchor="lm")
            xx += f.getlength(c) + tracking * SS2

    def tw(s, path, size, tracking=0.0):
        f = font(path, size * SS2)
        return (sum(f.getlength(c) for c in s) + tracking * SS2 * (len(s) - 1)) / SS2

    def fit(s, path, maxw, start, ratio=0.02):
        size = start
        while size > 10:
            if tw(s, path, size, ratio * size) <= maxw:
                return size
            size -= 2
        return size

    # ---- 顶部信息栏
    d.rectangle([P(96, 92), P(1404, 94)], fill=VERM)
    t(96, 112, "ARCHIVE  № 09", FONT_DENG, 15, INK, 2.6)
    t(96, 112 + 24, "视觉传达 · 品牌与字体", FONT_SIMSUN, 15, MUT, 1.0)
    t_center(1170, 124, "2026", FONT_DENG, 15, INK, 2.0)
    t_center(1330, 124, "SPECIMEN", FONT_DENG, 15, MUT, 2.6)

    # ---- 四枚大字（宋体，错位排布）
    CH = 300
    chars = [("幻", 255, 470), ("象", 425, 792), ("标", 738, 662), ("本", 905, 988)]
    for (c, gx_, gy_) in chars:
        t_center(gx_, gy_, c, FONT_SIMSUN, CH, VERM)

    # ---- 右上：标本圆环
    ring_c = (1235, 320)
    ring_r = 116
    d.ellipse([P(ring_c[0] - ring_r, ring_c[1] - ring_r),
               P(ring_c[0] + ring_r, ring_c[1] + ring_r)],
              outline=INK, width=max(1, int(1.4 * SS2)))
    for ang in range(0, 360, 15):
        a = math.radians(ang)
        r0 = ring_r + (10 if ang % 45 == 0 else 5)
        r1 = ring_r + 20
        d.line([P(ring_c[0] + r0 * math.cos(a), ring_c[1] + r0 * math.sin(a)),
                P(ring_c[0] + r1 * math.cos(a), ring_c[1] + r1 * math.sin(a))],
               fill=INK, width=max(1, int(1.0 * SS2)))
    d.ellipse([P(ring_c[0] - 5, ring_c[1] - 5), P(ring_c[0] + 5, ring_c[1] + 5)], fill=VERM)
    d.line([P(ring_c[0] - ring_r - 34, ring_c[1]), P(ring_c[0] - ring_r - 16, ring_c[1])],
           fill=VERM, width=max(1, int(1.2 * SS2)))
    d.line([P(ring_c[0] + ring_r + 16, ring_c[1]), P(ring_c[0] + ring_r + 34, ring_c[1])],
           fill=VERM, width=max(1, int(1.2 * SS2)))
    t_center(ring_c[0], ring_c[1] + ring_r + 44, "FIG. 01 / 标本", FONT_SIMSUN, 14, MUT, 1.0)

    # ---- 竖排拉丁装饰（右缘）
    for i, c in enumerate("PHANTASM"):
        d.text(P(1440, 560 + i * 34), c, font=font(FONT_DENG, 20 * SS2), fill=INK, anchor="lt")
    d.rectangle([P(1436, 810), P(1438, 860)], fill=VERM)

    # ---- 中部信息
    d.rectangle([P(96, 1180), P(1404, 1181)], fill=(INK[0], INK[1], INK[2], 255))
    t(96, 1204, "SPECIMEN  OF  PHANTASM  /  No. 09", FONT_DENG, 17, INK, 2.2)
    t(96, 1234, "幻象标本 · 一个关于「图像残存」的字体研究", FONT_SIMSUN, 17, MUT, 0.6)
    t_center(1330, 1218, "顾南枝 / 数媒 2102", FONT_SIMSUN, 13, MUT, 0.3)

    # ---- 巨型 SPECIMEN
    spec_w = 1280
    size = fit("SPECIMEN", FONT_MSYHBD, spec_w, 200, ratio=0.055)
    t_center(750, 1392, "SPECIMEN", FONT_MSYHBD, size, VERM, tracking=0.055 * size)
    # 字下细线
    half = tw("SPECIMEN", FONT_MSYHBD, size, 0.055 * size) / 2.0
    d.rectangle([P(750 - half, 1408), P(750 + half, 1410)], fill=INK)

    # ---- 下半：左小字 / 右网点半球
    t(96, 1452, "A STUDY OF THE IMAGE", FONT_DENG, 14, INK, 2.4)
    t(96, 1476, "THAT REMAINS", FONT_DENG, 14, MUT, 2.4)
    d.rectangle([P(96, 1512), P(430, 1513)], fill=(150, 138, 120))
    t(96, 1528, "数字印刷 / 朱红 + 米白", FONT_SIMSUN, 13, MUT, 0.6)
    t(96, 1550, "300 × 420 mm", FONT_DENG, 13, MUT, 1.2)

    # 网点半球（halftone）
    hx, hy, hr = 1150, 1560, 128
    step = 9
    yy = hy - hr
    while yy < hy + hr:
        xx = hx - hr
        while xx < hx + hr:
            dist = math.hypot(xx - hx, yy - hy)
            if dist <= hr:
                rad = (step * 0.62) * (1.0 - (dist / hr) ** 2) ** 0.62 + 0.35
                d.ellipse([P(xx - rad, yy - rad), P(xx + rad, yy + rad)], fill=VERM)
            xx += step
        yy += step
    d.ellipse([P(hx - hr, hy - hr), P(hx + hr, hy + hr)],
              outline=INK, width=max(1, int(1.0 * SS2)))

    # ---- 底部朱红色带
    d.rectangle([P(96, 1706), P(1404, 1770)], fill=VERM)
    t(120, 1738, "MEDIA FIELD", FONT_DENG, 17, PAPER, 3.4, anchor="lm")
    t_center(700, 1738, "视觉传达 / VISUAL COMMUNICATION", FONT_SIMSUN, 14, PAPER, 0.8)
    t_center(1310, 1738, "09 / 12", FONT_DENG, 16, PAPER, 2.0)

    # ---- 裁切标记
    for (mx, my) in ((60, 60), (1440, 60), (60, 1815), (1440, 1815)):
        d.line([P(mx - 18, my), P(mx + 18, my)], fill=INK, width=max(1, int(0.9 * SS2)))
        d.line([P(mx, my - 18), P(mx, my + 18)], fill=INK, width=max(1, int(0.9 * SS2)))

    # ---- 降采样
    small = from_img(im.resize((W, H), Image.LANCZOS))
    # 颜色/质感收尾：轻微暗角 + 颗粒 + 极轻色差
    dx = (X - 0.5) / 0.5
    dy = (Y - 0.5) / 0.5
    r = np.sqrt(dx * dx * 0.80 + dy * dy)
    v = np.clip((r - 0.20) / 1.30, 0.0, 1.0)
    small *= (1.0 - 0.10 * v ** 1.8)[..., None]
    rng = np.random.default_rng(seed + 1)
    n = rng.normal(0.0, 5.5 / 255.0, (H, W)).astype(np.float32)
    small = small + n[..., None] + rng.normal(0, 1.8 / 255.0, (H, W, 3)).astype(np.float32)
    small = np.clip(small, 0.0, 1.0)
    small = chroma_aberration(small, 0.0007)
    return np.clip(small, 0.0, 1.0)


# ============================================================================
# 7. 全站资源：og / hero / grain
# ============================================================================

def build_og(seed=201):
    """1200x630 社交分享图：暗底 + 流场主视觉 + 站名"""
    set_size(1200, 630)
    base = vgrad([(0.0, (0.016, 0.018, 0.022)), (0.5, (0.024, 0.027, 0.031)),
                  (1.0, (0.010, 0.011, 0.013))])
    emit = np.zeros((H, W, 3), np.float32)
    vorts = [(0.82, 0.42, 260.0, 0.020), (0.55, 0.80, 200.0, -0.012)]
    em, _ = particle_flow(
        seed=seed, n=22000, steps=40, vorts=vorts,
        x0=0.64, y0=0.46, sx=0.24, sy=0.26, inflow=0.10,
        drift=(2.6, -1.1),
        color_stops=[(0.0, (0.95, 1.0, 0.55)), (0.30, LIME), (0.65, (0.30, 0.62, 0.06)),
                     (1.0, (0.05, 0.16, 0.02))],
        streamlines=34, streamline_steps=110)
    emit += em
    del em
    emit += g2(0.78, 0.46, 0.30, 0.30)[..., None] * np.array([0.18, 0.24, 0.02], np.float32) * 0.55
    f = base
    f += emit
    del emit
    f = finish(f, dict(bloom=1.2, br=26, grain=5.0, vig=0.50,
                       ca=0.0012, contrast=0.22, sat=0.95, seed=seed,
                       thr=0.26, bloom_b=0.6))
    # 左侧压暗，给文字让位
    xx = (np.arange(W) + 0.5) / W
    dark = np.clip(1.0 - (0.50 - xx) / 0.42, 0.0, 1.0)[None, :]
    f *= (1.0 - 0.66 * dark)[..., None]
    im = Image.fromarray(to_u8(f), "RGB")
    d = ImageDraw.Draw(im, "RGBA")

    f_big = font(FONT_MSYHBD, 116)
    d.text((74, 300), "媒介场", font=f_big, fill=(237, 233, 224, 255), anchor="ls")
    d.text((76, 336), "MEDIA FIELD", font=font(FONT_DENG, 27),
           fill=(216, 255, 62, 255), anchor="ls")
    # 逐字跟踪效果
    d.rectangle([74, 356, 250, 358], fill=(216, 255, 62, 210))
    d.text((76, 398), "数字媒体艺术专业 · 2026 课程作品展",
           font=font(FONT_SIMSUN, 21), fill=(158, 154, 146, 255), anchor="ls")
    d.text((76, 432), "12 作品 / 6 方向 / 1 次排练",
           font=font(FONT_SIMSUN, 15), fill=(120, 118, 112, 255), anchor="ls")
    d.text((1124, 336), "MEDIA FIELD", font=font(FONT_DENG, 14),
           fill=(120, 118, 112, 255), anchor="rs")
    d.text((1124, 360), "2026 / 12 WORKS", font=font(FONT_DENG, 12),
           fill=(96, 94, 90, 255), anchor="rs")
    d.rectangle([74, 470, 1126, 471], fill=(237, 233, 224, 40))
    d.text((74, 500), "COURSE  EXHIBITION", font=font(FONT_DENG, 12),
           fill=(110, 108, 102, 255), anchor="ls")
    d.text((1126, 500), "DIGITAL  MEDIA  ART", font=font(FONT_DENG, 12),
           fill=(110, 108, 102, 255), anchor="rs")
    # 叠加颗粒
    arr = from_img(im)
    rng = np.random.default_rng(seed + 3)
    arr += rng.normal(0.0, 3.2 / 255.0, (H, W, 1)).astype(np.float32)
    arr = np.clip(arr, 0, 1)
    Image.fromarray(to_u8(arr), "RGB").save(
        os.path.join(IMG_DIR, "og.jpg"), quality=92, subsampling=1)
    return arr


def build_hero(seed=211):
    """1920x1080 HERO 静态回退：抽象流场，冷黑 + 荧光黄绿细线"""
    set_size(1920, 1080)
    base = vgrad([(0.0, (0.010, 0.012, 0.015)), (0.45, (0.018, 0.021, 0.025)),
                  (1.0, (0.008, 0.009, 0.011))])
    emit = np.zeros((H, W, 3), np.float32)
    vorts = [(0.34, 0.38, 300.0, 0.010), (0.70, 0.62, 360.0, -0.008),
             (0.50, 0.52, 520.0, 0.004)]
    em, _ = particle_flow(
        seed=seed, n=26000, steps=46, vorts=vorts,
        x0=0.50, y0=0.50, sx=0.30, sy=0.26, inflow=0.06,
        drift=(2.2, -0.35),
        color_stops=[(0.0, (0.90, 1.0, 0.45)), (0.35, LIME),
                     (0.70, (0.24, 0.50, 0.05)), (1.0, (0.04, 0.10, 0.02))],
        streamlines=46, streamline_steps=150)
    emit += em
    del em
    emit += g2(0.50, 0.52, 0.55, 0.40)[..., None] * np.array([0.020, 0.035, 0.004], np.float32) * 0.8
    # 水平细线（扫描感）
    lines = ((0.5 + 0.5 * np.cos(YI * H * 2 * np.pi / 4.0)) ** 24)[:, None]
    emit += (lines * g2(0.5, 0.5, 0.7, 0.6) * 0.012)[..., None] * np.array(LIME, np.float32)
    f = base
    f += emit
    del emit
    f = finish(f, dict(bloom=1.25, br=30, grain=5.5, vig=0.55,
                       ca=0.0014, contrast=0.18, sat=0.96, seed=seed,
                       thr=0.24, bloom_b=0.65))
    Image.fromarray(to_u8(f), "RGB").save(
        os.path.join(IMG_DIR, "hero-poster.jpg"), quality=93, subsampling=1)
    return f


def build_grain(seed=221):
    """200x200 可平铺半透明噪点（RGBA，alpha 很低）"""
    rng = np.random.default_rng(seed)
    n = rng.normal(0.0, 1.0, (200, 200))
    alpha = np.clip(np.abs(n) * 8.5, 0, 20).astype(np.uint8)
    val = np.where(n > 0, 255, 0).astype(np.uint8)
    rgba = np.dstack([val, val, val, alpha])
    Image.fromarray(rgba, "RGBA").save(os.path.join(IMG_DIR, "grain.png"))


# ============================================================================
# 8. 联系表 & 构建入口
# ============================================================================

MOTIFS = {
    "wuxiang": m_wuxiang,
    "kongjian": m_kongjian,
    "yeye": m_yeye,
    "danse": m_danse,
    "chao-xi": m_chao_xi,
    "shengwuyu": m_shengwuyu,
    "nishizhen": m_nishizhen,
    "xitong": m_xitong,
    "jing-xiang": m_jing_xiang,
    "guji": m_guji,
    "mian": m_mian,
}


def render_work(slug):
    set_size(1500, 1875)
    if slug == "huanxiang":
        return build_huanxiang()
    base, emit, params = MOTIFS[slug]()
    base += emit
    del emit
    return finish(base, params)


def build_work(slug):
    t0 = time.time()
    set_size(1500, 1875)
    f = render_work(slug)
    im = Image.fromarray(to_u8(f), "RGB")
    del f
    im.save(os.path.join(WORKS_DIR, slug + ".webp"), "WEBP", quality=90, method=4)
    im.resize((600, 750), Image.LANCZOS).save(
        os.path.join(THUMB_DIR, slug + ".webp"), "WEBP", quality=82, method=4)
    del im
    gc.collect()
    print("  %-10s %.1fs" % (slug, time.time() - t0))


def build_contact():
    cols, rows = 4, 3
    cw, chh = 356, 445
    pad, lab = 14, 24
    sw = cols * cw + (cols + 1) * pad
    sh = rows * (chh + lab) + (rows + 1) * pad
    sheet = Image.new("RGB", (sw, sh), (10, 10, 11))
    d = ImageDraw.Draw(sheet)
    for i, slug in enumerate(SLUGS):
        r, c = divmod(i, cols)
        x = pad + c * (cw + pad)
        y = pad + r * (chh + lab + pad)
        p = os.path.join(WORKS_DIR, slug + ".webp")
        im = Image.open(p).convert("RGB").resize((cw, chh), Image.LANCZOS)
        sheet.paste(im, (x, y))
        d.text((x + 2, y + chh + 5), "%02d  %s" % (i + 1, slug),
               font=font(FONT_DENG, 15), fill=(196, 192, 182))
    sheet.save(os.path.join(GEN_DIR, "contact.jpg"), quality=91)
    print("  contact sheet %dx%d" % (sw, sh))


def verify():
    ok = True
    for slug in SLUGS:
        for path, size in ((os.path.join(WORKS_DIR, slug + ".webp"), (1500, 1875)),
                           (os.path.join(THUMB_DIR, slug + ".webp"), (600, 750))):
            if not os.path.exists(path):
                print("MISSING", path)
                ok = False
                continue
            im = Image.open(path)
            if im.size != size:
                print("SIZE", path, im.size)
                ok = False
            if im.format != "WEBP":
                print("FORMAT", path, im.format)
                ok = False
    for name, size in (("og.jpg", (1200, 630)), ("hero-poster.jpg", (1920, 1080)),
                       ("grain.png", (200, 200))):
        path = os.path.join(IMG_DIR, name)
        if not os.path.exists(path):
            print("MISSING", path)
            ok = False
            continue
        im = Image.open(path)
        if im.size != size:
            print("SIZE", path, im.size)
            ok = False
    cp = os.path.join(GEN_DIR, "contact.jpg")
    print("VERIFY", "OK" if ok else "FAILED", "| contact:", os.path.exists(cp))
    return ok


def main(argv):
    os.makedirs(WORKS_DIR, exist_ok=True)
    os.makedirs(THUMB_DIR, exist_ok=True)
    os.makedirs(GEN_DIR, exist_ok=True)
    args = argv[1:]
    if not args:
        args = ["all"]
    if args[0] == "verify":
        return 0 if verify() else 1

    t0 = time.time()
    do_all = "all" in args
    want_poster = do_all or "poster" in args
    want_contact = do_all or "poster" in args or "contact" in args
    if do_all or "works" in args:
        for slug in SLUGS:
            build_work(slug)
    if want_poster:
        print("  building og / hero / grain ...")
        build_og()
        build_hero()
        build_grain()
    for slug in args:
        if slug in SLUGS:
            build_work(slug)
    if want_contact:
        build_contact()
    print("done in %.1fs" % (time.time() - t0))
    if do_all:
        verify()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))



