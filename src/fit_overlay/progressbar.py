"""视频进度条图层 v2：可命名区段 + 位置/形式可调。

区段（segments）：用户在界面里填写「起止时间 + 名称」，进度条会按区段切分、
在条上标出分界并显示/高亮当前区段名称。区段也可从 FIT 的圈数据一键导入。

形式（style）：
  solid      连续一条，区段之间只有细分隔线
  segmented  每个区段是独立小块，块间留缝
  minimal    无底槽，只有一条细线 + 当前点
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

from .fit_reader import RunData
from .layout_model import REF_H, REF_W, fmt_time
from .style import FontBook, hex_rgba, text

_DEFAULT_CFG = {
    "enabled": True,
    "x": 40 / REF_W, "y": 1042 / REF_H,
    "width": 1840, "height": 12,
    "radius": 6,
    "bg_color": "#FFFFFF26",
    "fill_color": "#FF7A45",
    "mode": "distance",
    "label": "distance",
    "label_position": "above-left",
    "km_ticks": True,
    "tick_color": "#FFFFFF59",
    "style": "solid",
    "show_segments": True,
    "segment_gap": 6,
    "segment_names": True,
    "segment_font": 20,
}


def normalize_segments(segs, duration: float) -> list[dict]:
    """清洗区段：排序、裁剪到视频时长、去重。"""
    out = []
    for s in (segs or []):
        try:
            a = float(s.get("start", 0))
            b = float(s.get("end", 0))
        except (TypeError, ValueError):
            continue
        if b <= a:
            continue
        a = max(0.0, min(a, duration))
        b = max(0.0, min(b, duration))
        if b - a < 0.05:
            continue
        out.append({"start": a, "end": b, "name": str(s.get("name", "") or "")})
    out.sort(key=lambda s: s["start"])
    return out


def current_segment(segs: list[dict], t: float) -> int:
    for i, s in enumerate(segs):
        if t < s["end"]:
            return i
    return len(segs) - 1 if segs else -1


def progress_of(mode: str, t: float, duration: float, run=None, offset: float = 0.0) -> float:
    """t 为视频时间轴秒数；跑步数据时刻 = t - offset（offset = FIT起点-视频拍摄起点）。"""
    if mode == "distance" and run is not None and getattr(run, "total_distance", 0):
        d = run.dist_at(t - offset)
        return max(0.0, min(1.0, d / run.total_distance))
    return max(0.0, min(1.0, t / max(0.001, duration)))


def label_text(kind: str, t: float, duration: float, prog: float, run=None,
               offset: float = 0.0) -> str:
    if kind == "none":
        return ""
    if kind == "percent":
        return f"{prog * 100:.0f}%"
    if kind == "time":
        return f"{fmt_time(t)} / {fmt_time(duration)}"
    if kind == "pace" and run is not None:
        return f"配速 {RunData.fmt_pace(run.speed_at(t - offset))} /km"
    if kind == "speed" and run is not None:
        return f"速度 {run.speed_at(t - offset) * 3.6:.1f} km/h"
    if kind == "distance":
        if run is not None and getattr(run, "total_distance", 0):
            d = run.dist_at(t - offset)
            return f"{d / 1000:.2f} / {run.total_distance / 1000:.2f} km"
        return f"{prog * 100:.0f}%"
    return fmt_time(t)


def draw_bar(img: Image.Image, box: tuple, cfg: dict, k: float,
             t: float, duration: float, run=None, offset: float = 0.0,
             fonts: FontBook | None = None, segments: list | None = None,
             style: dict | None = None) -> None:
    """在 img 上按 box=(x0,y0,x1,y1) 画进度条（box 为「条」本身的矩形）。

    k 为缩放系数（= 挂件 scale × 画布比例）。标签/区段名称画在条的外侧，
    调用方需保证图片有足够空间。
    """
    from .style import card as _card  # 局部导入避免顶层循环
    del _card
    fonts = fonts or FontBook(style)
    c = dict(_DEFAULT_CFG)
    c.update(cfg or {})
    x0, y0, x1, y1 = box
    d = ImageDraw.Draw(img)
    W = x1 - x0
    h = y1 - y0
    mode = c.get("mode", "time")
    prog = progress_of(mode, t, duration, run, offset)
    segs = normalize_segments(segments, duration) if c.get("show_segments", True) else []
    st = c.get("style", "solid")
    radius = max(0.0, float(c.get("radius", 6)) * k)

    fill_c = hex_rgba(c.get("fill_color", "#FF7A45"))
    bg_c = hex_rgba(c.get("bg_color", "#FFFFFF26"))
    tick_c = hex_rgba(c.get("tick_color", "#FFFFFF59"))

    def seg_box(s):
        a = x0 + W * (s["start"] / max(0.001, duration))
        b = x0 + W * (s["end"] / max(0.001, duration))
        return a, b

    if st == "segmented" and segs:
        gap = max(1.0, float(c.get("segment_gap", 6)) * k)
        for s in segs:
            a, b = seg_box(s)
            if b - a <= gap * 1.2:
                continue
            a2, b2 = a, b - gap
            if c.get("bg_color"):
                d.rounded_rectangle([a2, y0, b2, y1], radius=radius, fill=bg_c)
            if t >= s["start"]:
                if t >= s["end"]:
                    fw = b2
                else:
                    lp = (t - s["start"]) / max(0.001, s["end"] - s["start"])
                    fw = a2 + (b2 - a2) * lp
                d.rounded_rectangle([a2, y0, max(a2 + radius, fw), y1],
                                    radius=radius, fill=fill_c)
                if fw < b2 - 2:
                    d.rectangle([fw - 2 * k, y0, fw, y1], fill=(255, 255, 255, 220))
    elif st == "minimal":
        cy = (y0 + y1) / 2
        lw = max(1.0, h * 0.5)
        d.line([(x0, cy), (x1, cy)], fill=bg_c, width=int(lw))
        fx = x0 + W * prog
        if fx > x0:
            d.line([(x0, cy), (fx, cy)], fill=fill_c, width=int(lw))
        r = max(2.0, h * 0.9)
        d.ellipse([fx - r, cy - r, fx + r, cy + r], fill=fill_c)
        d.ellipse([fx - r * 0.45, cy - r * 0.45, fx + r * 0.45, cy + r * 0.45],
                  fill=(255, 255, 255, 235))
    else:
        d.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=bg_c)
        fw = x0 + W * prog
        if fw > x0 + 0.5:
            d.rounded_rectangle([x0, y0, max(x0 + radius, fw), y1],
                                radius=radius, fill=fill_c)
            if fw < x1 - 2:
                d.rectangle([fw - 2 * k, y0, fw, y1], fill=(255, 255, 255, 220))
        # 区段分隔
        for s in segs[1:]:
            sx = x0 + W * (s["start"] / max(0.001, duration))
            d.line([(sx, y0 - 2 * k), (sx, y1 + 2 * k)],
                   fill=(255, 255, 255, 120), width=max(1, int(1.5 * k)))

    # 公里刻度
    if c.get("km_ticks") and run is not None and getattr(run, "total_distance", 0):
        if mode == "distance":
            total_km = run.total_distance / 1000.0
            n = int(total_km)
            fracs = [(i + 1) / total_km for i in range(n)]
        else:
            fracs = []
            for kt, _, _ in run.km_points():
                tv = kt + offset
                fracs.append(max(0.0, tv / max(0.001, duration)))
        for f in fracs:
            if not (0.02 < f < 0.985):
                continue
            tx = x0 + W * f
            d.line([(tx, y0 - 3 * k), (tx, y1 + 3 * k)], fill=tick_c,
                   width=max(1, int(1.2 * k)))

    # 主标签
    kind = c.get("label", "distance")
    if kind != "none":
        f = fonts.font(max(8, 20 * k), bold=True)
        txt = label_text(kind, t, duration, prog, run, offset)
        pos = c.get("label_position", "above-left")
        above = pos.startswith("above")
        ly = (y0 - 6 * k) if above else (y1 + 6 * k)
        if pos.endswith("center"):
            lx, anc = (x0 + x1) / 2, ("ma" if above else "md")
        elif pos.endswith("right"):
            lx, anc = x1, ("ra" if above else "rd")
        else:
            lx, anc = x0, ("la" if above else "ld")
        text(d, (lx, ly), txt, f, (255, 255, 255, 240), anchor=anc)

    # 区段名称
    if segs and c.get("segment_names", True):
        fs = max(8, float(c.get("segment_font", 20)) * k)
        f = fonts.font(fs)
        fb = fonts.font(fs, bold=True)
        cur = current_segment(segs, t)
        ny = y1 + 8 * k
        for i, s in enumerate(segs):
            if not s["name"]:
                continue
            a, b = seg_box(s)
            cx = (a + b) / 2
            if b - a < 40 * k:
                continue
            col = (255, 255, 255, 245) if i == cur else (255, 255, 255, 120)
            text(d, (cx, ny), s["name"], fb if i == cur else f, col, anchor="ma")


class ProgressBarRenderer:
    """整画布进度条图层（独立 mov）。"""

    def __init__(self, duration: float, layout: dict | None = None,
                 canvas: tuple = (1920, 1080), run: RunData | None = None,
                 offset: float = 0.0):
        self.duration = max(0.001, float(duration))
        layout = layout or {}
        cfg = dict(_DEFAULT_CFG)
        raw = dict(layout.get("progress") or {})
        # 兼容旧版 position/margin/side_margin
        if "position" in raw and "y" not in raw:
            W, H = canvas
            hh = float(raw.get("height", 12)) * (H / REF_H)
            yy = (28 * (H / REF_H) if raw.get("position") == "top"
                  else H - hh - 28 * (H / REF_H))
            raw = dict(raw)
            raw["y"] = yy / H
            raw["x"] = float(raw.get("side_margin", 40)) / W
            raw["width"] = (W - 2 * float(raw.get("side_margin", 40))) / (H / REF_H)
        cfg.update(raw)
        self.cfg = cfg
        self.canvas = tuple(canvas)
        self.cs = self.canvas[1] / REF_H
        self.run = run
        self.offset = offset
        style = layout.get("style") or {}
        self.style = style
        self.fonts = FontBook(style)
        self.segments = layout.get("segments") or []

    def bar_box(self) -> tuple:
        W, H = self.canvas
        k = self.cs
        w = float(self.cfg.get("width", 1840)) * k
        h = max(2.0, float(self.cfg.get("height", 12)) * k)
        x = float(self.cfg.get("x", 0.02)) * W
        y = float(self.cfg.get("y", 0.96)) * H
        return (x, y, x + w, y + h)

    def render_frame(self, t: float) -> Image.Image:
        img = Image.new("RGBA", self.canvas, (0, 0, 0, 0))
        self.draw_into(img, t)
        return img

    def draw_into(self, img: Image.Image, t: float) -> None:
        """把进度条画进已有帧（单图层模式：合并进数据图层，不额外出 mov）。"""
        draw_bar(img, self.bar_box(), self.cfg, self.cs, t, self.duration,
                 self.run, self.offset, self.fonts, self.segments, self.style)

    def render_sequence(self, fps: float, frames_dir: str | Path,
                        progress_cb=None) -> int:
        frames_dir = Path(frames_dir)
        frames_dir.mkdir(parents=True, exist_ok=True)
        n = max(1, int(math.ceil(self.duration * fps)))
        for i in range(n):
            t = min(i / fps, self.duration)
            self.render_frame(t).save(frames_dir / f"{i:06d}.png")
            if progress_cb and (i % 30 == 0 or i == n - 1):
                progress_cb(i + 1, n)
        return n
