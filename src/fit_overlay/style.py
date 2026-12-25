"""绘图基础：颜色解析、字体簿、圆角卡片、渐变面积图。

抽出为独立模块，供 overlay_renderer / progressbar / widgets 共用，避免循环导入。
"""
from __future__ import annotations

import os

from PIL import Image, ImageDraw, ImageFont

_FONT_CANDIDATES = {
    "regular": [
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\simhei.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "DejaVuSans.ttf",
    ],
    "bold": [
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\simhei.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "DejaVuSans-Bold.ttf",
    ],
}


def hex_rgba(s: str, default_alpha: int = 255) -> tuple:
    s = str(s).lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) == 6:
        s += f"{default_alpha:02X}"
    if len(s) != 8:
        raise ValueError(f"无法解析颜色: {s}")
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4, 6))


class FontBook:
    """字体解析与缓存（按像素字号缓存）。"""

    def __init__(self, style: dict | None = None):
        style = style or {}
        f = style.get("font") or {}
        self.paths = {"regular": f.get("regular"), "bold": f.get("bold")}
        self._cache: dict = {}

    def _resolve(self, weight: str) -> str | None:
        p = self.paths.get(weight)
        if p and os.path.exists(p):
            return p
        for cand in _FONT_CANDIDATES[weight]:
            if os.path.exists(cand):
                return cand
        return None

    def font(self, size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
        size = max(1, int(round(size)))
        key = (size, bold)
        if key in self._cache:
            return self._cache[key]
        path = self._resolve("bold" if bold else "regular")
        try:
            f = ImageFont.truetype(path, size) if path else ImageFont.load_default(size)
        except Exception:
            f = ImageFont.load_default()
        self._cache[key] = f
        return f

    def width(self, s: str, size: int, bold: bool = False) -> int:
        if not s:
            return 0
        f = self.font(size, bold)
        b = f.getbbox(s)
        return int(b[2] - b[0])


def text(draw: ImageDraw.ImageDraw, xy, s: str, font, fill, anchor="la"):
    if s:
        draw.text(xy, s, font=font, fill=fill, anchor=anchor)


def card(img: Image.Image, radius: float, fill=(0, 0, 0, 0),
         outline=None, width: int = 1) -> None:
    """在 img 上叠一个圆角卡片（含描边）。"""
    w, h = img.size
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=max(0, int(radius)),
                        fill=fill, outline=outline, width=max(0, int(width)))
    img.alpha_composite(layer)


def gradient_area(img: Image.Image, pts: list, color: tuple, top_alpha: float = 0.55,
                  bottom_alpha: float = 0.0, y0: float | None = None,
                  y1: float | None = None) -> None:
    """带竖直渐变透明度的面积填充（比纯色填充更有层次）。

    y0/y1 可把渐变范围限定在图表绘图区，否则按整幅图高度渐变 ——
    挂件顶部有标题行时，用整图渐变会让曲线区域的填充淡到看不见。
    """
    import numpy as np
    w, h = img.size
    if len(pts) < 3:
        return
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).polygon(pts, fill=255)
    m = np.array(mask, dtype=np.float32) / 255.0
    ya = 0.0 if y0 is None else float(y0)
    yb = float(h - 1) if y1 is None else float(y1)
    f = np.clip((np.arange(h, dtype=np.float32) - ya) / max(1.0, yb - ya),
                0.0, 1.0)[:, None]
    grad = (top_alpha + (bottom_alpha - top_alpha) * f).astype(np.float32)
    m = np.clip(m * grad * 255.0, 0, 255).astype("uint8")
    col = Image.new("RGBA", (w, h), (color[0], color[1], color[2], 255))
    img.paste(col, (0, 0), Image.fromarray(m, "L"))


def glow_dot(img: Image.Image, cx: float, cy: float, r: float, color: tuple) -> None:
    """带光晕的圆点（当前值指示）。"""
    d = ImageDraw.Draw(img)
    for rr, aa in ((r * 3.4, 40), (r * 2.2, 78), (r * 1.4, 150)):
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                  fill=(color[0], color[1], color[2], aa))
    d.ellipse([cx - r, cy - r, cx + r, cy + r],
              fill=(color[0], color[1], color[2], 255))
