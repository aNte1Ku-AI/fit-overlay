"""透明数据图层渲染器 v2 —— 挂件化。

每个数据项（时间 / 数值 / 曲线 / 轨迹 / 进度条 / 区段名）都是一个独立挂件，
拥有自己的位置（画布比例）、缩放、配色与选项，互不绑定，可任意增删与拖动。

几何约定：
  * 挂件尺寸以 1080p 参考像素定义，渲染时乘 k = scale × (画布高/1080)
  * 位置 x/y 为 0~1 的画布比例（挂件左上角），720p/1080p/4K 自动适配
"""
from __future__ import annotations

import math
from bisect import bisect_right
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .fit_reader import RunData
from .layout_model import (PALETTE, REF_H, chart_label, default_layout,
                           metric_info, resolve_unit, sport_profile)
from .progressbar import draw_bar
from .style import FontBook, glow_dot, gradient_area, hex_rgba, text
from .weather import event_values

#: 卡片（挂件背景）到挂件边缘的留白，1080p 参考像素；投影画在这圈留白里
CARD_MARGIN = 12.0

#: 数值卡里「总量 ↔ 本组」成对的指标（总距离下面可以像时间卡一样挂本组距离）
VALUE_LAP_PAIR = {
    "distance": ("distance", "lap_distance"),
    "lap_distance": ("distance", "lap_distance"),
    "elapsed": ("elapsed", "lap_time"),
    "lap_time": ("elapsed", "lap_time"),
}
_LAP_KEYS = ("lap_distance", "lap_time")


def _make_panel_layer(W: int, H: int, M: float, bg: tuple, border: tuple,
                      radius: float, border_w: int, shadow: bool,
                      gradient: bool, mode: str, line_color: tuple):
    """构建挂件背景层（只画底，不画内容）。

    mode:
      none / glow  → 返回 None，完全透明（文字可读性由 _ink_effect 负责）
      glass / pill → 极淡半透明圆角底，无阴影、无渐变
      line         → 全透明，只有一条细分隔线
      solid        → 旧版深色卡片（投影 + 渐变 + 发丝边）

    背景与内容无关、同一挂件每帧都一样 → 构建一次后被 OverlayRenderer 缓存。
    """
    if mode in ("none", "glow"):
        return None
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    box = [M, M, W - M, H - M]
    d = ImageDraw.Draw(img)

    if mode == "line":
        y = H - M - max(1.0, 2.0 * M / 12.0)
        d.line([(M, y), (W - M, y)], fill=line_color,
               width=max(1, border_w))
        d.line([(M, M + 4), (M, H - M - 4)], fill=line_color,
               width=max(1, border_w))
        return img

    r = min(radius, max(1.0, (H - 2 * M) / 2)) if mode == "pill" else radius

    # 旧版 solid 才画投影与渐变（默认风格不用）
    if mode == "solid" and shadow and M > 1:
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        off = max(1.0, M * 0.22)
        ImageDraw.Draw(sh).rounded_rectangle(
            [M, M + off, W - M, H - M + off],
            radius=r, fill=(0, 0, 0, 105))
        sh = sh.filter(ImageFilter.GaussianBlur(max(2.0, M * 0.72)))
        img.alpha_composite(sh)

    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=r, fill=bg)
    img.alpha_composite(layer)

    if mode == "solid" and gradient:
        mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mask).rounded_rectangle(box, radius=r, fill=255)
        arr = np.asarray(mask, dtype=np.float32)
        g = np.linspace(30.0, 0.0, max(1, H), dtype=np.float32)[:, None]
        tint = (arr * g / 255.0).astype("uint8")
        img.paste((255, 255, 255), (0, 0), Image.fromarray(tint, "L"))

    if border[3] > 0:
        ImageDraw.Draw(img).rounded_rectangle(
            box, radius=r, outline=border, width=max(1, border_w))
    return img


# ------------------------------------------------------------------ 指标
class Metrics:
    """指标查询与格式化（含派生量：步幅、爬升、单圈、功率、平均速度）。"""

    def __init__(self, run: RunData):
        self.run = run
        self.sport = str(getattr(run, "sport", "running") or "running") \
            if run is not None else "running"

    def raw(self, key: str, t: float):
        run = self.run
        if key == "elapsed":
            return max(0.0, t)
        if key == "lap_time":
            lp = run.lap_at(t)
            return max(0.0, t - lp.start_t)
        if key == "lap_index":
            return float(run.lap_at(t).index + 1)
        if key == "distance":
            return run.dist_at(t)
        if key == "lap_distance":
            return run.lap_distance(t)
        if key == "avg_pace":
            return run.avg_speed
        if key == "avg_speed":
            return run.avg_speed * 3.6
        if key == "avg_power":
            return getattr(run, "avg_power", 0.0) or 0.0
        if key == "ascent":
            return run.ascent_at(t)
        s = run.sample_at(t)
        if key == "pace":
            return s.speed
        if key == "speed":
            return (s.speed or 0.0) * 3.6
        if key == "hr":
            return s.hr
        if key == "cadence":
            return s.cadence
        if key == "power":
            return s.power
        if key == "stride":
            if self.sport == "cycling":     # 骑行没有步幅
                return None
            sp, cad = s.speed, s.cadence
            if not cad or cad < 1 or not sp or sp < 0.3:
                return None
            return sp * 60.0 / cad
        if key == "alt":
            return s.alt
        return None

    def sample_str(self, key: str, unit: str | None = None, dec: int = -1) -> str:
        """用于测量宽度的代表性字符串（保证不同帧宽度稳定、不抖动）。"""
        m = metric_info(key, self.sport)
        f = m["fmt"]
        if f == "time":
            return "00:00:00"
        if f == "pace":
            return "5'30\""
        if f == "dist":
            u = resolve_unit(key, unit, self.sport)
            return "0000" if u == "m" else "00.00"
        d = m["dec"] if dec is None or dec < 0 else dec
        return f"{'0' * 3}.{'0' * d}" if d else "000"

    def fmt(self, key: str, t: float, unit: str | None = None, dec: int = -1) -> str:
        v = self.raw(key, t)
        m = metric_info(key, self.sport)
        if v is None:
            return "--"
        f = m["fmt"]
        if f == "time":
            return RunData.fmt_time(v)
        if f == "pace":
            return RunData.fmt_pace(v)
        if f == "dist":
            u = resolve_unit(key, unit, self.sport)
            if u == "m":
                return f"{v:.0f}"
            dd = m["dec"] if dec is None or dec < 0 else dec
            return f"{v / 1000:.{dd}f}"
        d = m["dec"] if dec is None or dec < 0 else dec
        return f"{v:.{d}f}" if d else f"{v:.0f}"


# ------------------------------------------------------------------ 轨迹图
class _MapWidget:
    """GPS 路线图：暗色全程路线 + 亮色已行进 + 公里点 + 当前位置光点。

    已行进部分采用「增量绘制 + 缓存」：序列渲染时每帧只画新增的一小段，
    避免每帧重画上千个点（4K 长视频下可快一个数量级）。
    """

    def __init__(self, run: RunData):
        self.ok = False
        self.unit: list[tuple] = []
        pts = [(s.lat, s.lon) for s in run.samples
               if s.lat is not None and s.lon is not None]
        if len(pts) < 2:
            return
        lats = [p[0] for p in pts]
        lons = [p[1] for p in pts]
        self.mean_lat = sum(lats) / len(lats)
        minlon = min(lons)
        xs = [(lo - minlon) * math.cos(math.radians(self.mean_lat)) for lo in lons]
        x0, x1, y0, y1 = min(xs), max(xs), min(lats), max(lats)
        span = max(x1 - x0, y1 - y0, 1e-9)
        self.unit = [((x - x0) / span, (y1 - y) / span) for x, y in zip(xs, lats)]
        self._lat0, self._lon0 = y1, minlon
        self._span = span
        self._cos = math.cos(math.radians(self.mean_lat))
        self.km = [(kp[0], kp[1], kp[2]) for kp in run.km_points()]
        self._travel: Image.Image | None = None
        self._tbox: tuple | None = None
        self._tidx = -1
        self.ok = True

    def _u(self, lat, lon):
        x = (lon - self._lon0) * self._cos
        return ((x) / self._span, (self._lat0 - lat) / self._span)

    def draw(self, img: Image.Image, box: tuple, t_run: float, k: float,
             o: dict, style: dict, run: RunData):
        x0, y0, x1, y1 = box
        d = ImageDraw.Draw(img)
        size = min(x1 - x0, y1 - y0)
        if not self.ok or size < 8:
            f = FontBook(style).font(max(8, 18 * k))
            text(d, ((x0 + x1) / 2, (y0 + y1) / 2), "无 GPS 数据", f,
                 hex_rgba(style.get("text_dim", "#FFFFFFA6")), anchor="mm")
            return
        pad = 10 * k
        inner = size - 2 * pad
        pts = [(x0 + pad + ux * inner, y0 + pad + uy * inner)
               for ux, uy in self.unit]

        route_c = hex_rgba(o.get("route_color") or style.get("route", "#FFFFFF5C"))
        done_c = hex_rgba(o.get("done_color") or style.get("route_done", "#FF7A45"))

        # 全程路线（静态）
        d.line(pts, fill=route_c, width=max(2, int(3.4 * k)), joint="curve")

        # 已行进（增量缓存）
        idx = bisect_right([s.t for s in run.samples], t_run) - 1
        idx = max(0, min(idx, len(pts) - 1))
        tbox = (int(x0), int(y0), int(x1), int(y1))
        if self._travel is None or self._tbox != tbox:
            self._travel = Image.new("RGBA", (max(1, tbox[2] - tbox[0]),
                                              max(1, tbox[3] - tbox[1])), (0, 0, 0, 0))
            self._tbox = tbox
            self._tidx = -1
        if idx < self._tidx:
            self._travel = Image.new("RGBA", self._travel.size, (0, 0, 0, 0))
            self._tidx = -1
        if idx > self._tidx and t_run >= 0:
            seg = pts[max(0, self._tidx): idx + 1]
            if len(seg) >= 2:
                ox, oy = tbox[0], tbox[1]
                loc = [(px - ox, py - oy) for px, py in seg]
                ImageDraw.Draw(self._travel).line(
                    loc, fill=done_c, width=max(2, int(4.2 * k)), joint="curve")
            self._tidx = idx
        img.alpha_composite(self._travel, dest=(int(x0), int(y0)))

        # 公里点
        if o.get("km_ticks", True):
            for kt, lat, lon in self.km:
                if lat is None or kt > t_run:
                    continue
                ux, uy = self._u(lat, lon)
                cx, cy = x0 + pad + ux * inner, y0 + pad + uy * inner
                r = max(2, int(3.2 * k))
                d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255, 205))

        # 起点
        if pts:
            sx, sy = pts[0]
            r = max(3, int(5.5 * k))
            d.ellipse([sx - r, sy - r, sx + r, sy + r],
                      outline=(255, 255, 255, 235), width=max(2, int(2 * k)))

        # 当前位置
        if t_run >= 0:
            cur = run.sample_at(t_run)
            if cur.lat is not None:
                ux, uy = self._u(cur.lat, cur.lon)
                cx, cy = x0 + pad + ux * inner, y0 + pad + uy * inner
                glow_dot(img, cx, cy, max(3, int(4.6 * k)), hex_rgba(o.get(
                    "dot_color") or style.get("map_dot", "#FFFFFF")))
                r = max(3, int(5 * k))
                d.ellipse([cx - r, cy - r, cx + r, cy + r],
                          outline=done_c, width=max(2, int(2.2 * k)))


def _weather_icon(img: Image.Image, cx: float, cy: float, r: float,
                  name: str, col: tuple, lw: int) -> None:
    """线性天气小图标（纯色填充，无底板无阴影，跟随图层外观）。"""
    d = ImageDraw.Draw(img)

    def _cloud(ox=0.0, oy=0.0, s=1.0):
        """平底 + 三段圆弧凸起的云，避免叠成一枚水滴/气球。"""
        rr, x, y = r * s, cx + ox * r, cy + oy * r
        d.rounded_rectangle([x - rr * .95, y + rr * .02,
                             x + rr * .95, y + rr * .70],
                            radius=rr * .14, fill=col)
        d.ellipse([x - rr * .95, y - rr * .48, x - rr * .05, y + rr * .42], fill=col)
        d.ellipse([x - rr * .46, y - rr * .90, x + rr * .54, y + rr * .22], fill=col)
        d.ellipse([x + rr * .18, y - rr * .38, x + rr * .95, y + rr * .40], fill=col)

    def _sun(ox=0.0, oy=0.0, s=.62, rays=True):
        rr, x, y = r * s, cx + ox * r, cy + oy * r
        d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=col)
        if rays:
            for a in range(0, 360, 45):
                rad = math.radians(a)
                d.line([x + math.cos(rad) * rr * 1.35, y + math.sin(rad) * rr * 1.35,
                        x + math.cos(rad) * rr * 1.85, y + math.sin(rad) * rr * 1.85],
                       fill=col, width=max(1, int(rr * .24)))

    def _drops(n=3, slant=.28, length=.55, dots=False):
        for i in range(n):
            x = cx + (i - (n - 1) / 2) * r * .52
            y0 = cy + r * .72
            if dots:
                d.ellipse([x - lw * .8, y0 - lw * .8, x + lw * .8, y0 + lw * .8],
                          fill=col)
            else:
                d.line([x, y0, x - r * slant, y0 + r * length],
                       fill=col, width=lw)

    kind = (name or "cloud").lower()
    if kind == "sun":
        _sun()
    elif kind == "partly":
        _sun(ox=-.48, oy=-.42, s=.42, rays=False)
        _cloud(ox=.12, oy=.16, s=.80)
    elif kind == "fog":
        for i, off in enumerate((-.55, -.15, .25, .65)):
            w = r * (.95 if i % 2 == 0 else .72)
            yy = cy + off * r
            d.rounded_rectangle([cx - w, yy - lw / 2, cx + w, yy + lw / 2],
                                radius=lw / 2, fill=col)
    elif kind in ("rain", "shower", "drizzle", "snow", "thunder"):
        _cloud(oy=-.16, s=.86)
        if kind == "drizzle":
            _drops(3, dots=True)
        elif kind == "snow":
            _drops(3, dots=True)
            for i in range(3):
                x = cx + (i - 1) * r * .52
                y = cy + r * 1.28
                d.line([x - r * .10, y, x + r * .10, y], fill=col, width=max(1, lw // 2))
                d.line([x, y - r * .10, x, y + r * .10], fill=col, width=max(1, lw // 2))
        elif kind == "thunder":
            pts = [(cx + r * .06, cy + r * .92), (cx - r * .26, cy + r * 1.38),
                   (cx - r * .02, cy + r * 1.38), (cx - r * .18, cy + r * 1.82),
                   (cx + r * .34, cy + r * 1.22), (cx + r * .06, cy + r * 1.22),
                   (cx + r * .30, cy + r * .92)]
            d.polygon(pts, fill=col)
        else:
            _drops(2 if kind == "shower" else 3,
                   slant=.34 if kind == "shower" else .20,
                   length=.60 if kind == "shower" else .48)
    else:
        _cloud()


# ------------------------------------------------------------------ 渲染器
class OverlayRenderer:
    def __init__(self, run: RunData, layout: dict | None = None,
                 canvas: tuple = (1920, 1080), offset: float = 0.0,
                 duration: float = 0.0, strict: bool = False,
                 grace: float = 1.0, video_time=None):
        self.run = run
        #: 视频拍摄开始时刻（tz-aware datetime），日期时间挂件的优先数据源
        self.video_time = video_time
        lay = layout if isinstance(layout, dict) and layout.get("widgets") \
            else default_layout()
        self.layout = lay
        self.canvas = tuple(canvas)
        self.cs = self.canvas[1] / REF_H
        st = dict(default_layout()["style"])
        st.update(lay.get("style") or {})
        self.style = st
        self.fonts = FontBook(st)
        # 外观预设（无阴影 / 全透明 / 半透明 …）
        self.panel_mode = str(st.get("panel_mode") or "glass")
        self.text_outline = float(st.get("text_outline") or 0.0)
        self.text_glow = float(st.get("text_glow") or 0.0)
        self.offset = float(offset)
        self.duration = float(
            duration or (run.total_time if run is not None else 0.0) or 1.0)
        self.metrics = Metrics(run)
        self.sport = self.metrics.sport
        self.prof = sport_profile(self.sport)
        self.lap_noun = str(self.prof.get("lap_noun") or "组")
        self.widgets = [w for w in (lay.get("widgets") or [])
                        if isinstance(w, dict) and w.get("enabled", True)]
        self.segments = lay.get("segments") or []
        self._prep_series()
        #: 严格模式：低于 +(grace) 秒的数据窗口之外，整帧输出为全透明，
        #: 保证「没有 FIT 数据的片段」在成片里完全不影响画面。
        self.strict = bool(strict)
        self.grace = float(grace)
        self.map = _MapWidget(run) if (run is not None and any(
            w.get("type") == "map" for w in self.widgets)) else None
        self._bg_cache: dict = {}          # 挂件背景层缓存（同尺寸同样式只建一次）
        # 「只出一个透明图层」时把整画布进度条直接画进数据图层帧
        self._inline_bar = None
        _out = lay.get("output") or {}
        if (_out.get("single_layer", True)
                and (lay.get("progress") or {}).get("enabled", True)
                and run is not None):
            from .progressbar import ProgressBarRenderer
            self._inline_bar = ProgressBarRenderer(
                self.duration, lay, canvas=canvas, run=run, offset=self.offset)

    # ------------------------------------------------------------ 数据窗口
    def has_data(self, t_run: float) -> bool:
        """该时刻是否落在 FIT 记录覆盖范围内（含两端宽限）。"""
        if self.run is None or self.T.size == 0:
            return False
        t0, t1 = float(self.T[0]), float(self.T[-1])
        if getattr(self.run, "total_time", 0):
            t1 = max(t1, float(self.run.total_time))
        return (t0 - self.grace) <= t_run <= (t1 + self.grace)

    # ------------------------------------------------------------ 数据序列
    def _prep_series(self):
        run = self.run
        if run is None:
            # 没有 FIT 数据：序列全空，数据挂件在 render_frame 里统一跳过，
            # 只渲染日期时间 / 事件这类只依赖视频时间的挂件。
            empty = np.array([], dtype=np.float64)
            self.T = empty
            self.S = {k: empty for k in ("hr", "speed", "cadence", "alt",
                                         "dist", "power")}
            return
        self.T = np.array([s.t for s in run.samples], dtype=np.float64)
        self.S = {
            "hr": np.array([s.hr if s.hr is not None else np.nan for s in run.samples]),
            "speed": np.array([s.speed if s.speed is not None else np.nan for s in run.samples]),
            "cadence": np.array([s.cadence if s.cadence is not None else np.nan for s in run.samples]),
            "alt": np.array([s.alt if s.alt is not None else np.nan for s in run.samples]),
            "dist": np.array([s.dist if s.dist is not None else np.nan for s in run.samples]),
            "power": np.array([s.power if s.power is not None else np.nan for s in run.samples]),
        }

    def series(self, field: str, t0: float, t1: float, n: int = 160):
        """取 [t0,t1] 区间内的曲线采样点（自动剔除缺失值）。"""
        if self.T.size < 2:
            return [], []
        t0 = max(t0, float(self.T[0]))
        t1 = min(t1, float(self.T[-1]))
        if t1 <= t0:
            return [], []
        xs = np.linspace(t0, t1, n)
        if field == "pace":
            ys = np.interp(xs, self.T, self.S["speed"])
            ys = np.where(ys > 0.2, 1000.0 / np.maximum(ys, 1e-6), np.nan)
        elif field == "speed":
            ys = np.interp(xs, self.T, self.S["speed"]) * 3.6
        else:
            ys = np.interp(xs, self.T, self.S[field])
        ok = ~np.isnan(ys)
        if not ok.any():
            return [], []
        # 去掉前导/尾随缺失，避免曲线头尾断裂
        idx = np.where(ok)[0]
        a, b = idx[0], idx[-1]
        return xs[a:b + 1].tolist(), ys[a:b + 1].tolist()

    # ------------------------------------------------------------ 尺寸测量
    def _k(self, spec: dict) -> float:
        return float(spec.get("scale", 1.0))

    @staticmethod
    def _value_plan(o: dict, noun: str = "组") -> tuple[str, str | None, str]:
        """数值卡的主/副指标：主显总量或本组，副行显示另一项。

        noun：圈/段/组的量词（跑步=组，徒步=段，骑行=圈）。
        """
        key = o.get("metric", "distance")
        grp = VALUE_LAP_PAIR.get(key)
        primary = o.get("primary")
        if primary not in ("total", "lap"):
            primary = "lap" if key in _LAP_KEYS else "total"
        if not grp:
            return key, None, ""
        total_k, lap_k = grp
        if primary == "total":
            return total_k, lap_k, f"本{noun}"
        return lap_k, total_k, "总"

    @staticmethod
    def _value_show_lap(o: dict, sub: str | None) -> bool:
        return bool(sub) and bool(o.get("show_lap", True))

    @staticmethod
    def _value_sub_unit(o: dict, sub: str, unit: str | None) -> str | None:
        if sub not in ("lap_distance", "distance"):
            return None
        su = o.get("sub_unit")
        if isinstance(su, str) and su.strip():
            return su.strip()
        return unit

    def ref_size(self, spec: dict) -> tuple:
        """挂件在 1080p 参考系下的尺寸（含自身 scale 与卡片投影留白）。"""
        w, h = self._ref_size_inner(spec)
        if spec.get("type") != "progress":
            m = CARD_MARGIN * self._k(spec)
            w += 2 * m
            h += 2 * m
        return (w, h)

    def _ref_size_inner(self, spec: dict) -> tuple:
        o = spec.get("opts") or {}
        sc = self._k(spec)
        t = spec.get("type")
        if t == "value":
            main_k, sub_k, _pre = self._value_plan(o, self.lap_noun)
            show_lap = self._value_show_lap(o, sub_k)
            m = metric_info(main_k, self.sport)
            lab = o.get("label") or m["label"]
            unit = resolve_unit(main_k, o.get("unit", None), self.sport)
            dec = int(o.get("dec", -1))
            vs = self.metrics.sample_str(main_k, unit, dec)
            fl = self.fonts.font(17 * sc)
            fv = self.fonts.font(42 * sc, True)
            fu = self.fonts.font(17 * sc)
            w_lab = fl.getbbox(lab)[2] + 12 * sc
            w_val = fv.getbbox(vs)[2] + (fu.getbbox(unit)[2] + 7 * sc if unit else 0)
            h = 104 * sc
            if show_lap:
                fs = self.fonts.font(20 * sc)
                ms = metric_info(sub_k, self.sport)
                su = self._value_sub_unit(o, sub_k, unit)
                svs = self.metrics.sample_str(sub_k, su, dec)
                if ms["fmt"] == "dist" and su:
                    svs = f"{svs} {su}"
                # 副行示例：本组 400 m · 第 3 组（量词随运动：圈 / 段 / 组）
                line = f"{_pre} {svs}" + (f" · 第 3 {self.lap_noun}" if svs else "")
                w_val = max(w_val, fs.getbbox(line)[2])
                h += 27 * sc
            return (max(112 * sc, max(w_lab, w_val) + 32 * sc), h)
        if t == "time":
            fv = self.fonts.font(46 * sc, True)
            fs = self.fonts.font(20 * sc)
            fl = self.fonts.font(17 * sc)
            main = fv.getbbox("00:00:00")[2]
            sec = fs.getbbox(f"总 00:00:00 · 第0{self.lap_noun} 00:00")[2] if (
                o.get("show", "both") != "elapsed" or o.get("show_lap", True)) else 0
            w = max(main, sec, fl.getbbox(o.get("label") or "用时")[2]) + 34 * sc
            h = 34 * sc + 52 * sc
            if o.get("show", "both") != "elapsed" or o.get("show_lap", True):
                h += 28 * sc
            return (max(190 * sc, w), h)
        if t == "chart":
            w = float(o.get("width", 520)) * sc
            h = float(o.get("height", 120)) * sc
            if o.get("show_value", True) or o.get("title"):
                h += 28 * sc
            return (w, h)
        if t == "elevation":
            w = float(o.get("width", 700)) * sc
            h = float(o.get("height", 150)) * sc + 34 * sc   # 顶部标题/当前值
            if o.get("show_range", True):
                h += 22 * sc                                  # 底部区间/爬升
            return (w, h)
        if t == "map":
            s = float(o.get("size", 360)) * sc
            return (s, s + (30 * sc if o.get("show_title", True) else 0))
        if t == "progress":
            w = float(o.get("width", 1200)) * sc
            h = float(o.get("height", 12)) * sc
            if o.get("label", "percent") != "none":
                h += 30 * sc
            if o.get("show_segments", True) and self.segments:
                h += 30 * sc
            return (w, h)
        if t == "segment":
            fn = self.fonts.font(34 * sc, True)
            fr = self.fonts.font(20 * sc)
            name = self._seg_name(0) or "区段"
            w = max(fn.getbbox(name)[2], fr.getbbox("剩余 00:00")[2]) + 44 * sc
            h = 34 * sc + 28 * sc + (28 * sc if o.get("show_remain", True) else 0)
            return (w, h)
        if t == "datetime":
            fm = o.get("fmt", "both")
            fD = self.fonts.font(26 * sc)
            fT = self.fonts.font(44 * sc, True)
            fL = self.fonts.font(17 * sc)
            wd = "  周五" if o.get("show_weekday", True) else ""
            w = 0
            if fm in ("both", "date"):
                w = max(w, fD.getbbox("0000年00月00日" + wd)[2])
            if fm in ("both", "time"):
                w = max(w, fT.getbbox("00:00")[2] + 13 * sc)
            if o.get("label"):
                w = max(w, fL.getbbox(o["label"])[2])
            h = 14 * sc
            if o.get("label"):
                h += 22 * sc
            if fm in ("both", "date"):
                h += 30 * sc
            if fm in ("both", "time"):
                h += 48 * sc
            return (max(150 * sc, w + 32 * sc), h + 12 * sc)
        if t == "event":
            h = 26.0 * sc                       # 日期行
            h += 46.0 * sc                      # 主行：天气 / 时刻
            h += 24.0 * sc                      # 次行：出发时刻 / 风 / 湿度
            return (max(250 * sc, float(o.get("width", 330)) * sc),
                    h + 26.0 * sc)
        return (200 * sc, 90 * sc)

    def px_box(self, spec: dict) -> tuple:
        """挂件在画布像素坐标下的矩形（用于命中测试 / 预览）。"""
        w, h = self.ref_size(spec)
        W, H = self.canvas
        k = self.cs
        x = float(spec.get("x", 0.0)) * W
        y = float(spec.get("y", 0.0)) * H
        return (x, y, x + w * k, y + h * k)

    def rects(self) -> dict:
        return {w["id"]: self.px_box(w) for w in self.widgets}

    def _seg_name(self, t: float) -> str:
        from .progressbar import current_segment, normalize_segments
        segs = normalize_segments(self.segments, self.duration)
        i = current_segment(segs, t)
        return segs[i]["name"] if 0 <= i < len(segs) else ""

    # ------------------------------------------------------------ 单挂件
    def render_widget(self, spec: dict, t_run: float, t_video: float) -> Image.Image | None:
        t = spec.get("type")
        sc = self._k(spec)
        k = sc * self.cs
        w, h = self.ref_size(spec)
        img = Image.new("RGBA", (max(1, int(round(w * self.cs))),
                                 max(1, int(round(h * self.cs)))), (0, 0, 0, 0))
        o = spec.get("opts") or {}
        if t == "value":
            self._draw_value(img, o, k, t_run)
        elif t == "time":
            self._draw_time(img, o, k, t_run)
        elif t == "chart":
            self._draw_chart(img, o, k, t_run)
        elif t == "elevation":
            self._draw_elevation(img, o, k, t_run)
        elif t == "map":
            self._draw_map(img, o, k, t_run)
        elif t == "progress":
            self._draw_progress(img, o, k, t_video)
        elif t == "segment":
            self._draw_segment(img, o, k, t_video)
        elif t == "datetime":
            self._draw_datetime(img, o, k, t_video, t_run)
        elif t == "event":
            self._draw_event(img, o, k, t_video, t_run)
        else:
            return None
        a = float(spec.get("alpha", 1.0))
        if a < 0.999:
            r, g, b, al = img.split()
            al = al.point(lambda v: int(v * a))
            img = Image.merge("RGBA", (r, g, b, al))
        if self.text_outline > 0 or self.text_glow > 0:
            img = self._ink_effect(img, k)
        return img

    def _ink_effect(self, img: Image.Image, k: float) -> Image.Image:
        """无底板风格的可读性处理：文字外描一圈深色细边 / 垫一层柔光。

        不是「投影」——不偏移、不模糊成一团黑，只是贴着字形的一像素轮廓，
        亮背景（天空、白墙）下也能看清，且完全不遮挡画面。
        """
        alpha = img.getchannel("A")
        if alpha.getbbox() is None:
            return img
        base = Image.new("RGBA", img.size, (0, 0, 0, 0))
        if self.text_glow > 0:
            blur = alpha.filter(ImageFilter.GaussianBlur(max(1.5, 3.2 * k)))
            gl = Image.new("RGBA", img.size, (226, 240, 255, 0))
            gl.putalpha(blur.point(lambda v: int(v * self.text_glow)))
            base.alpha_composite(gl)
        if self.text_outline > 0:
            size = 3 if k < 1.2 else 5
            grown = alpha.filter(ImageFilter.MaxFilter(size))
            dark = Image.new("RGBA", img.size, (6, 10, 16, 0))
            dark.putalpha(grown.point(lambda v: int(v * self.text_outline)))
            base.alpha_composite(dark)
        base.alpha_composite(img)
        return base

    # ------------------------------------------------------------ 卡片背景
    def _bg(self, img: Image.Image, k: float, o: dict | None = None):
        """按外观预设绘制挂件底（带缓存；none/glow 模式完全不画）。"""
        o = o or {}
        mode = str(o.get("panel_mode") or self.panel_mode)
        if mode in ("none", "glow"):
            return
        W, H = img.size
        M = CARD_MARGIN * k
        bg = hex_rgba(o.get("bg_color") or self.style.get("panel_bg", "#0A0E1626"))
        bc = o.get("border_color", None)
        if bc is None:
            bc = self.style.get("panel_border", "#FFFFFF12")
        border = hex_rgba(bc)
        radius = float(self.style.get("panel_radius", 16)) * k
        shadow = bool(o.get("shadow", self.style.get("panel_shadow", False)))
        gradient = bool(self.style.get("panel_gradient", False))
        line = hex_rgba(o.get("line_color") or self.style.get("line_color", "#FFFFFF4D"))
        key = (W, H, round(M, 2), bg, border, round(radius, 1),
               shadow, gradient, mode, line)
        cached = self._bg_cache.get(key)
        if cached is None:
            cached = _make_panel_layer(
                W, H, M, bg, border, radius, max(1, int(round(1.0 * k))),
                shadow, gradient, mode, line)
            self._bg_cache[key] = cached
        if cached is not None:
            img.alpha_composite(cached)

    # ------------------------------------------------------------ 数值卡
    def _draw_value(self, img, o, k, t):
        key, sub, pre = self._value_plan(o, self.lap_noun)
        m = metric_info(key, self.sport)
        col = hex_rgba(o.get("color") or PALETTE.get(key, "#FFFFFF"))
        p = (CARD_MARGIN + 16) * k
        self._bg(img, k, o)
        d = ImageDraw.Draw(img)
        lab = o.get("label") or m["label"]
        unit = resolve_unit(key, o.get("unit", None), self.sport)
        dec = int(o.get("dec", -1))

        fl = self.fonts.font(17 * k)
        y = p
        # 标签前的小色点
        if lab:
            rr = max(2.0, 3.4 * k)
            cy = y + 8 * k
            d.ellipse([p - 1 * k, cy - rr, p - 1 * k + 2 * rr, cy + rr], fill=col)
            text(d, (p + 9 * k, y), lab, fl, hex_rgba(self.style["text_dim"]),
                 anchor="la")
            y += 24 * k

        val = self.metrics.fmt(key, t, unit, dec)
        fv = self.fonts.font(42 * k, True)
        text(d, (p, y + 44 * k), val, fv, hex_rgba(self.style["text"]), anchor="ls")
        vw = fv.getbbox(val)[2]
        if unit:
            fu = self.fonts.font(17 * k)
            text(d, (p + vw + 7 * k, y + 42 * k), unit, fu,
                 (col[0], col[1], col[2], 235), anchor="ls")

        # 副行：本组距离 / 本组用时（量词随运动：本圈 / 本段 / 本组）
        if self._value_show_lap(o, sub):
            su = self._value_sub_unit(o, sub, unit)
            ms = metric_info(sub, self.sport)
            sv = self.metrics.fmt(sub, t, su, dec)
            u_txt = su if ms["fmt"] == "dist" else ms["unit"]
            parts = [f"{pre} {sv}" + (f" {u_txt}" if u_txt else "")]
            if len(self.run.laps) > 1:
                parts.append(f"第 {self.run.lap_at(t).index + 1} {self.lap_noun}")
            fs = self.fonts.font(20 * k)
            text(d, (p, y + 71 * k), " · ".join(parts), fs,
                 (col[0], col[1], col[2], 210), anchor="ls")

        # 底部强调条（贴卡片内底边）
        if self.style.get("accent_bar", True) and o.get("accent_bar", True):
            w, h = img.size
            bw = min(w - 2 * p, 34 * k)
            yb = h - (CARD_MARGIN + 8) * k
            d.rounded_rectangle([p, yb, p + bw, yb + 3.5 * k],
                                radius=max(1, 2 * k), fill=col)

    # ------------------------------------------------------------ 时间卡
    def _draw_time(self, img, o, k, t):
        self._bg(img, k, o)
        d = ImageDraw.Draw(img)
        p = (CARD_MARGIN + 16) * k
        col = hex_rgba(o.get("color") or "#FFFFFF")
        show = o.get("show", "both")
        primary = o.get("primary", "total")
        run = self.run
        lap = run.lap_at(t)
        lap_t = max(0.0, t - lap.start_t)
        elapsed = max(0.0, t)
        main_v = lap_t if primary == "lap" else elapsed
        sec_v = elapsed if primary == "lap" else lap_t

        fl = self.fonts.font(17 * k)
        text(d, (p, p), o.get("label") or "用时", fl,
             hex_rgba(self.style["text_dim"]), anchor="la")
        y = p + 24 * k

        fv = self.fonts.font(46 * k, True)
        text(d, (p, y + 46 * k), RunData.fmt_time(main_v), fv,
             hex_rgba(self.style["text"]), anchor="ls")
        y += 52 * k

        parts = []
        if show in ("both", "secondary"):
            pre = "总" if primary == "lap" else f"本{self.lap_noun}"
            parts.append(f"{pre} {RunData.fmt_time(sec_v)}")
        if o.get("show_lap", True) and len(run.laps) > 1:
            parts.append(f"第 {lap.index + 1} {self.lap_noun}")
        if parts:
            fs = self.fonts.font(20 * k)
            text(d, (p, y + 20 * k), "  ·  ".join(parts), fs,
                 (col[0], col[1], col[2], 210), anchor="ls")

    # ------------------------------------------------------------ 日期时间
    _WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

    def _wall_time(self, t_video: float, t_run: float):
        """当前帧的真实墙钟时间 = 视频拍摄时刻 + 帧在视频里的秒数。

        offset = FIT 起点 - 视频拍摄起点，所以该帧相对跑步的秒数是
        t_video - offset，墙钟 = FIT 起点 + (t_video - offset)
        = creation_time + t_video，与视频来源分支完全一致。
        开表前拍的片段（t_run < 0）也会显示真实时刻，不再钳到跑步起点。
        FIT 的 start_time 由 GPS 授时，比相机 MP4 的 creation_time 可靠
        （相机时钟常有几十秒到几分钟偏差），所以默认优先 FIT；用户可在
        「事件·天气」页把来源改成视频元数据。
        """
        from datetime import timedelta, timezone
        pref = str((self.layout.get("weather") or {}).get("time_source") or "fit")
        fit = getattr(self.run, "start_time", None) if self.run is not None else None
        if fit is not None and fit.tzinfo is None:
            fit = fit.replace(tzinfo=timezone.utc)
        if pref != "video" and fit is not None:
            return fit + timedelta(seconds=float(t_video) - float(self.offset))
        base = self.video_time
        if base is not None:
            if base.tzinfo is None:
                base = base.replace(tzinfo=timezone.utc)
            return base + timedelta(seconds=max(0.0, float(t_video)))
        if fit is not None:      # 用户选了视频来源但视频没有 creation_time
            return fit + timedelta(seconds=float(t_video) - float(self.offset))
        return None

    def _draw_datetime(self, img, o, k, t_video, t_run):
        self._bg(img, k, o)
        d = ImageDraw.Draw(img)
        p = (CARD_MARGIN + 16) * k
        col = hex_rgba(o.get("color") or "#FFFFFF")
        wall = self._wall_time(t_video, t_run)
        if wall is None:
            f = self.fonts.font(24 * k)
            text(d, (p, p), "--", f, hex_rgba(self.style["text_dim"]),
                 anchor="la")
            return
        try:
            wall = wall.astimezone()          # 转本地时区显示
        except (ValueError, OSError, TypeError):
            pass
        fm = o.get("fmt", "both")
        y = p
        if o.get("label"):
            fL = self.fonts.font(17 * k)
            text(d, (p, y), o["label"], fL,
                 hex_rgba(self.style["text_dim"]), anchor="la")
            y += 22 * k
        if fm in ("both", "date"):
            ds = f"{wall.year}年{wall.month}月{wall.day}日"
            if o.get("show_weekday", True):
                ds += "  " + self._WEEKDAYS[wall.weekday()]
            fD = self.fonts.font(26 * k)
            text(d, (p, y + 26 * k), ds, fD,
                 hex_rgba(self.style["text_dim"]), anchor="ls")
            y += 30 * k
        if fm in ("both", "time"):
            ts = f"{wall.hour:02d}:{wall.minute:02d}"
            fT = self.fonts.font(44 * k, True)
            tx = p
            if fm == "time":                 # 单行时间：左侧强调竖条
                d.rounded_rectangle([p, y + 12 * k, p + 3.5 * k, y + 40 * k],
                                    radius=max(1, 1.5 * k), fill=col)
                tx = p + 13 * k
            text(d, (tx, y + 44 * k), ts, fT,
                 hex_rgba(self.style["text"]), anchor="ls")

    # ------------------------------------------------------------ 事件日期·天气
    def _draw_event(self, img, o, k, t_video, t_run):
        """真实事件日期（固定）+ 当前帧实时时刻 + 当时当地天气（按帧对应小时）。

        数据源是 layout["event"]（pipeline / GUI 渲染前解析一次后注入）。
        当前时刻来自 _wall_time（FIT 起点 + 帧相对跑步秒数），随视频逐帧走动。
        没有解析结果时自动退化为「FIT 起点日期 + 时刻」，绝不联网、不编造天气。
        """
        from datetime import datetime as _dt
        self._bg(img, k, o)
        d = ImageDraw.Draw(img)
        W = img.size[0]
        p = (CARD_MARGIN + 14) * k
        ev = self.layout.get("event") or {}
        manual = (self.layout.get("weather") or {}).get("manual") or {}
        wall = self._wall_time(t_video, t_run)

        base = None
        for key in ("event_local", "event_time"):
            s = ev.get(key)
            if not s:
                continue
            try:
                cand = _dt.fromisoformat(s)
                base = cand.astimezone() if cand.tzinfo else cand
                break
            except (ValueError, TypeError, OSError):
                pass
        if base is None and self.run is not None:
            st = getattr(self.run, "start_time", None)
            if st is not None:
                try:
                    base = st.astimezone() if st.tzinfo else st
                except (ValueError, OSError, TypeError):
                    base = st
        if base is None and wall is not None:
            try:
                base = wall.astimezone()
            except (ValueError, OSError, TypeError):
                base = wall
        if base is None:
            text(d, (p, p), "--", self.fonts.font(24 * k),
                 hex_rgba(self.style.get("text_dim", "#FFFFFFD9")), anchor="la")
            return

        hour = wall if (o.get("live_weather", True) and wall is not None) else base
        v = event_values(ev, hour, manual)
        col = hex_rgba(o.get("color") or "#FFFFFF")
        icon_col = hex_rgba(o.get("icon_color") or "#FFD79A")
        dim = hex_rgba(self.style.get("text_dim", "#FFFFFFD9"))

        # 当前帧对应的真实时刻（随视频走动）：日期行右端，与固定日期同一行
        wall_s = None
        if o.get("show_clock", True) and wall is not None:
            try:
                lw = wall.astimezone()          # 转本地时区显示
            except (ValueError, OSError, TypeError):
                lw = wall
            wall_s = f"{lw.hour:02d}:{lw.minute:02d}"

        y = p
        if o.get("show_date", True):
            ds = f"{base.year}年{base.month}月{base.day}日"
            if o.get("show_weekday", True):
                ds += "  " + self._WEEKDAYS[base.weekday()]
            text(d, (p, y + 11 * k), ds, self.fonts.font(19 * k), dim,
                 anchor="lm")
        if wall_s:
            text(d, (W - p, y + 11 * k), wall_s, self.fonts.font(22 * k, True),
                 col, anchor="rm")
        y += 26 * k

        has_w = bool(v.get("desc") or v.get("temp") is not None)
        if has_w:
            main = str(v.get("desc") or "天气")
            if o.get("show_temp", True) and v.get("temp") is not None:
                main += f"  {float(v['temp']):.0f}°C"
            rr = 18 * k
            _weather_icon(img, p + rr, y + 23 * k, rr,
                          v.get("icon") or "cloud", icon_col,
                          max(1, int(2.4 * k)))
            tx = p + 2 * rr + 12 * k
        else:
            # 无天气兜底：主行直接显示当前时刻（出发时刻在下面小字里）
            main = wall_s or f"{base.hour:02d}:{base.minute:02d}"
            d.rounded_rectangle([p, y + 10 * k, p + 3.2 * k, y + 38 * k],
                                radius=max(1, 1.5 * k), fill=col)
            tx = p + 12 * k
        text(d, (tx, y + 25 * k), main, self.fonts.font(32 * k, True),
             col, anchor="lm")
        y += 46 * k

        parts = []
        if o.get("show_time", True):
            parts.append(f"{base.hour:02d}:{base.minute:02d} 出发")
        if o.get("show_wind", True) and v.get("wind") is not None:
            parts.append(f"风 {float(v['wind']):.0f} km/h")
        if o.get("show_humidity", True) and v.get("humidity") is not None:
            parts.append(f"湿度 {float(v['humidity']):.0f}%")
        if o.get("show_place"):
            place = v.get("place") or ev.get("place")
            if place:
                parts.append(str(place))
        if not has_w:
            parts.append("天气未获取")
        text(d, (p, y), " · ".join(parts) or "—", self.fonts.font(16 * k),
             dim, anchor="la")

    # ------------------------------------------------------------ 曲线图
    def _draw_chart(self, img, o, k, t):
        self._bg(img, k, o)
        d = ImageDraw.Draw(img)
        W, H = img.size
        p = (CARD_MARGIN + 14) * k
        field = o.get("field", "alt")
        col = hex_rgba(o.get("color") or PALETTE.get(field, "#FFFFFF"))
        title = o.get("title") or chart_label(field, self.sport)
        window = float(o.get("window", 0) or 0)

        top = p
        if o.get("title") or o.get("show_value", True):
            ft = self.fonts.font(16 * k)
            text(d, (p, top), title, ft, hex_rgba(self.style["text_dim"]), anchor="la")
            if o.get("show_value", True):
                cur = self.metrics.raw(field, t)
                if field == "pace":
                    vs = f"{RunData.fmt_pace(cur)}" if cur else "--"
                elif field == "speed":
                    vs = f"{(cur or 0):.1f} km/h"
                elif field == "alt":
                    vs = f"{(cur or 0):.0f} m"
                elif field == "hr":
                    vs = f"{(cur or 0):.0f} bpm"
                elif field == "cadence":
                    u = metric_info("cadence", self.sport)["unit"]
                    vs = f"{(cur or 0):.0f} {u}"
                elif field == "power":
                    vs = f"{(cur or 0):.0f} W"
                else:
                    vs = f"{(cur or 0):.1f}"
                fv = self.fonts.font(20 * k, True)
                text(d, (W - p, top), vs, fv, col, anchor="ra")
            top += 28 * k

        px0, py0 = p, top
        px1, py1 = W - p, H - p
        if window > 0:
            t0, t1 = max(0.0, t - window), t
        else:
            t0, t1 = 0.0, self.run.total_time
        xs, ys = self.series(field, t0, t1, 180)
        if len(xs) < 2:
            return
        vmax, vmin = max(ys), min(ys)
        span = (vmax - vmin) or 1.0
        vmax += span * 0.12
        vmin -= span * 0.12
        if field == "alt":
            vmin = min(vmin, vmax - 1)
        span = (vmax - vmin) or 1.0

        def X(v):
            return px0 + (v - t0) / max(1e-6, t1 - t0) * (px1 - px0)

        def Y(v):
            return py1 - (v - vmin) / span * (py1 - py0)

        pts = [(X(x), Y(y)) for x, y in zip(xs, ys)]

        # 网格
        grid = hex_rgba(self.style.get("grid", "#FFFFFF1A"))
        for g in range(1, 3):
            gy = py0 + (py1 - py0) * g / 3
            d.line([(px0, gy), (px1, gy)], fill=grid, width=1)

        if o.get("fill", True):
            gradient_area(img, pts + [(pts[-1][0], py1), (pts[0][0], py1)],
                          col, top_alpha=0.55)
        d.line(pts, fill=(col[0], col[1], col[2], 110),
               width=max(2, int(4.2 * k)), joint="curve")
        d.line(pts, fill=col, width=max(1, int(2.2 * k)), joint="curve")

        # 当前点 / 全程进度点
        if window > 0:
            cx, cy = pts[-1]
            glow_dot(img, cx, cy, max(2, int(3.2 * k)), col)
        else:
            cx = X(min(max(t, t0), t1))
            cy = Y(ys[-1] if t >= t1 else np.interp(t, xs, ys))
            glow_dot(img, cx, cy, max(2, int(3.4 * k)), col)
            d.line([(cx, py0), (cx, py1)], fill=(255, 255, 255, 60),
                   width=max(1, int(1.2 * k)))

    # ------------------------------------------------------------ 海拔剖面
    def _draw_elevation(self, img, o, k, t):
        """全程海拔变化剖面。

        与通用 chart 的区别：横轴默认按「距离」而不是时间，全程曲线常驻，
        已跑过的部分用主色高亮 + 渐变填充，未跑部分只留一条淡线；当前位置
        有标线与光点，并显示当前海拔 / 累计爬升 / 全程最高最低。
        """
        self._bg(img, k, o)
        d = ImageDraw.Draw(img)
        W, H = img.size
        p = (CARD_MARGIN + 16) * k
        col = hex_rgba(o.get("color") or PALETTE.get("alt", "#9B8CFF"))
        # GUI 取色器返回 6 位 hex，默认补 90/255 透明度，未跑段才不会过亮
        todo = hex_rgba(str(o.get("todo_color") or "#FFFFFF8C"),
                        default_alpha=140)
        # 剖面小字直接走亮色（不减透明度）：亮跑道/天空背景下才看得清
        dim = hex_rgba(self.style.get("text", "#FFFFFF"))
        grid_col = hex_rgba(self.style.get("grid", "#FFFFFF2E"))
        title = o.get("title") or "海拔变化"
        f_dim = self.fonts.font(18 * k)

        # 顶部：标题 + 当前海拔
        text(d, (p, p), title, f_dim, dim, anchor="la")
        cur_alt = self.metrics.raw("alt", t) if self.run is not None else None
        if o.get("show_value", True):
            vs = f"{cur_alt:.0f} m" if cur_alt is not None else "-- m"
            text(d, (W - p, p - 2 * k), vs, self.fonts.font(26 * k, True),
                 col, anchor="ra")
        top = p + 34 * k

        foot = 22 * k if o.get("show_range", True) else 0
        px0, py0 = p, top
        px1, py1 = W - p, H - p - foot
        if py1 - py0 < 12 * k:
            return

        T = np.asarray(getattr(self, "T", []), dtype=np.float64)
        raw_a = self.S.get("alt") if isinstance(self.S, dict) else None
        A = np.asarray(raw_a, dtype=np.float64) if raw_a is not None \
            else np.array([], dtype=np.float64)
        ok = np.isfinite(A) if A.size else np.array([], dtype=bool)
        if T.size < 2 or A.size != T.size or int(ok.sum()) < 2:
            text(d, ((px0 + px1) / 2, (py0 + py1) / 2), "无海拔数据",
                 self.fonts.font(18 * k), dim, anchor="mm")
            return

        # 横轴：默认按累计距离（km），没有距离记录时自动回退到时间（min）
        axis = str(o.get("x_axis") or "distance")
        raw_d = self.S.get("dist") if isinstance(self.S, dict) else None
        D = np.asarray(raw_d, dtype=np.float64) if raw_d is not None \
            else np.array([], dtype=np.float64)
        if axis == "distance" and D.size == T.size \
                and np.isfinite(D).any() and float(np.nanmax(D)) > 1.0:
            xv = np.array(D, dtype=np.float64)
            for i in range(1, xv.size):        # 前向填充 + 强制单调不减
                if not np.isfinite(xv[i]):
                    xv[i] = xv[i - 1] if np.isfinite(xv[i - 1]) else 0.0
            xv[~np.isfinite(xv)] = 0.0
            xv = np.maximum.accumulate(xv)
        else:
            axis = "time"
            xv = np.array(T, dtype=np.float64)
        xs, ys = xv[ok], np.array(A[ok], dtype=np.float64)
        if xs.size < 2 or float(xs[-1]) <= float(xs[0]):
            axis = "time"                       # 距离全相等（室内跑）→ 用时间
            xs = np.array(T[ok], dtype=np.float64)
        if xs.size < 2 or float(xs[-1]) <= float(xs[0]):
            text(d, ((px0 + px1) / 2, (py0 + py1) / 2), "无海拔数据",
                 self.fonts.font(18 * k), dim, anchor="mm")
            return

        x0, x1 = float(xs[0]), float(xs[-1])
        raw_lo, raw_hi = float(np.min(ys)), float(np.max(ys))
        # 等距重采样到固定点数：很多 Garmin 记录的海拔是离散台阶（只在
        # 变化超过阈值时写新值），按「全程比例」滑动平均把台阶化成缓坡，
        # 既保留走势又不会画成一条锯齿/直角折线。smooth=0 可看原始值。
        n_grid = 220
        gx = np.linspace(x0, x1, n_grid)
        gy = np.interp(gx, xs, ys)
        sm = int(o.get("smooth", 7) or 0)
        if sm > 0:
            win = max(3, int(n_grid * min(0.20, sm / 100.0)))
            if win % 2 == 0:
                win += 1
            pad = win // 2
            gy = np.convolve(np.pad(gy, (pad, pad), mode="edge"),
                             np.ones(win, dtype=np.float64) / win,
                             mode="valid")[:n_grid]
        xs, ys = gx, gy

        vmin, vmax = float(np.min(ys)), float(np.max(ys))
        span = max(vmax - vmin, 8.0)           # 至少 8m，避免平路放大抖动
        mid_v = (vmax + vmin) * 0.5
        vmin, vmax = mid_v - span * 0.62, mid_v + span * 0.62

        cur_x = (float(self.metrics.raw("distance", t) or 0.0)
                 if axis == "distance" else float(t))
        cur_x = min(max(cur_x, x0), x1)
        cur_y = float(np.interp(cur_x, xs, ys))

        def X(v):
            return px0 + (v - x0) / (x1 - x0) * (px1 - px0)

        def Y(v):
            return py1 - (v - vmin) / (vmax - vmin) * (py1 - py0)

        pts = [(X(x), Y(y)) for x, y in zip(xs, ys)]
        if o.get("grid", True):
            for g in range(1, 4):
                gy = py0 + (py1 - py0) * g / 4
                d.line([(px0, gy), (px1, gy)], fill=grid_col, width=1)
        # 全程轮廓（未跑部分保持淡色）
        d.line(pts, fill=todo, width=max(1, int(1.6 * k)), joint="curve")

        # 已跑段：截取 + 补一个插值端点，保证线连到当前点
        cx = X(cur_x)
        done = [pt for pt in pts if pt[0] <= cx + 0.01]
        if done and done[-1][0] < cx - 0.5:
            done.append((cx, Y(cur_y)))
        if len(done) < 2:
            done = [(px0, Y(float(np.interp(x0, xs, ys)))),
                    (max(cx, px0 + 1), Y(cur_y))]
        if o.get("fill", True):
            gradient_area(img, done + [(done[-1][0], py1), (done[0][0], py1)],
                          col, top_alpha=0.34, bottom_alpha=0.02,
                          y0=py0, y1=py1)
        d.line(done, fill=(col[0], col[1], col[2], 120),
               width=max(2, int(4.6 * k)), joint="curve")
        d.line(done, fill=col, width=max(1, int(2.2 * k)), joint="curve")
        d.line([(cx, py0), (cx, py1)], fill=(255, 255, 255, 72),
               width=max(1, int(1.2 * k)))
        glow_dot(img, cx, Y(cur_y), max(2, int(3.6 * k)), col)

        # 底部：横轴端点 + 全程海拔区间 + 累计爬升
        if o.get("show_range", True):
            fb = self.fonts.font(16 * k)
            unit = "km" if axis == "distance" else "min"
            total = (x1 - x0) / (1000.0 if axis == "distance" else 60.0)
            base_y = H - p - 2 * k
            text(d, (px0, base_y), f"0 {unit}", fb, dim, anchor="lb")
            text(d, (px1, base_y), f"{total:.1f} {unit}", fb, dim, anchor="rb")
            info = f"{raw_lo:.0f} ~ {raw_hi:.0f} m"
            if o.get("show_ascent", True):
                asc = self.run.ascent_at(t) if self.run is not None else 0.0
                info += f"   ·   累计爬升 {asc:.0f} m"
            text(d, ((px0 + px1) / 2, base_y), info, fb, dim, anchor="mb")

    # ------------------------------------------------------------ 轨迹图
    def _draw_map(self, img, o, k, t):
        self._bg(img, k, o)
        d = ImageDraw.Draw(img)
        W, H = img.size
        M = CARD_MARGIN * k
        top = M
        if o.get("show_title", True):
            ft = self.fonts.font(16 * k)
            text(d, (M + 14 * k, M + 10 * k), o.get("title") or "路线", ft,
                 hex_rgba(self.style["text_dim"]), anchor="la")
            top = M + 28 * k
        if self.map is None:
            return
        self.map.draw(img, (M, top, W - M, H - M), t, k, o, self.style, self.run)

    # ------------------------------------------------------------ 进度条
    def _draw_progress(self, img, o, k, t):
        W, H = img.size
        bh = float(o.get("height", 12)) * k
        by = 30 * k if o.get("label", "percent") != "none" else 4 * k
        cfg = dict(o)
        cfg["height"] = float(o.get("height", 12))
        draw_bar(img, (2 * k, by, W - 2 * k, by + bh), cfg, k, t, self.duration,
                 self.run, self.offset, self.fonts, self.segments, self.style)

    # ------------------------------------------------------------ 区段名
    def _draw_segment(self, img, o, k, t):
        from .progressbar import current_segment, normalize_segments
        segs = normalize_segments(self.segments, self.duration)
        i = current_segment(segs, t)
        name = segs[i]["name"] if 0 <= i < len(segs) else ""
        if not name:
            return
        self._bg(img, k, o)
        d = ImageDraw.Draw(img)
        W, _ = img.size
        p = (CARD_MARGIN + 20) * k
        fn = self.fonts.font(34 * k, True)
        col = hex_rgba(o.get("color") or "#FFFFFF")
        text(d, (W / 2, p + 34 * k), name, fn, col, anchor="ma")
        if o.get("show_remain", True) and i >= 0:
            rem = max(0.0, segs[i]["end"] - t)
            fr = self.fonts.font(20 * k)
            text(d, (W / 2, p + 34 * k + 28 * k), f"剩余 {RunData.fmt_time(rem)}",
                 fr, hex_rgba(self.style["text_dim"]), anchor="ma")

    # ------------------------------------------------------------ 帧/序列
    def render_frame(self, t_run: float, t_video: float | None = None) -> Image.Image:
        W, H = self.canvas
        if t_video is None:
            t_video = t_run + self.offset
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        # 严格模式 / 无 FIT：数据挂件（时间卡/数值/曲线/地图/进度条…）不画，
        # 但「日期时间 / 事件」只依赖视频拍摄时刻的挂件仍然保留——
        # 即使没有 FIT 数据，视频对应的真实时间图层也能生成。
        blank = self.run is None or (self.strict and not self.has_data(t_run))
        if blank and self._wall_time(t_video, t_run) is None:
            return img                 # 连视频拍摄时刻都没有 → 只能全透明
        for spec in self.widgets:
            if blank and spec.get("type") not in ("datetime", "event"):
                continue
            wimg = self.render_widget(spec, t_run, t_video)
            if wimg is None:
                continue
            x = int(round(float(spec.get("x", 0.0)) * W))
            y = int(round(float(spec.get("y", 0.0)) * H))
            # 防裁切：靠边或换了更宽的风格预设时，把挂件收回画布内，
            # 避免 PIL 静默截掉挂件右/下边缘（日期、地图最常中招）。
            x = max(0, min(x, W - wimg.width))
            y = max(0, min(y, H - wimg.height))
            img.alpha_composite(wimg, dest=(x, y))
        # 单图层模式：整画布进度条直接画进同一帧，不再单独产出一个 mov；
        # 严格模式/无 FIT 的空窗帧（只留时间挂件）不画进度条，保持该段干净
        if self._inline_bar is not None and not blank:
            self._inline_bar.draw_into(img, t_video)
        return img

    def render_sequence(self, t_start: float, t_end: float, fps: float,
                        frames_dir: str | Path, progress_cb=None,
                        t_offset: float = 0.0) -> int:
        """按 fps 渲染 [t_start,t_end]（视频时间轴）的 PNG 序列。"""
        self.offset = float(t_offset)
        frames_dir = Path(frames_dir)
        frames_dir.mkdir(parents=True, exist_ok=True)
        n = max(1, int(math.ceil((t_end - t_start) * fps)))
        for i in range(n):
            t_video = t_start + i / fps
            if t_video > t_end:
                break
            self.render_frame(t_video - t_offset, t_video).save(
                frames_dir / f"{i:06d}.png")
            if progress_cb and (i % 30 == 0 or i == n - 1):
                progress_cb(i + 1, n)
        return n
