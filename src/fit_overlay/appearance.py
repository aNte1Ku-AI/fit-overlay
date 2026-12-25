"""数据图层外观预设（渲染风格）。

设计原则：**轻、透、无阴影**。所有预设都去掉了旧版那种「傻大黑粗」的深色
卡片和投影，只保留必要的信息层级；文字用极细的深色描边保证亮画面下可读，
不靠一块黑底板。

  pure   纯净 · 全透明    完全无底板，只有文字 + 细描边
  glass  雾面 · 半透明    极淡磨砂底（约 15%），无阴影无渐变（默认）
  line   极简 · 细线      全透明底，只有一条分隔细线
  pill   胶囊 · 轻标签    小圆角半透明胶囊，轻盈不压画面
  glow   微光 · 发光字    无底板，文字带柔和光晕，适合夜跑
  solid  深色卡片（旧版） 保留原样式，给需要强对比的画面用
"""
from __future__ import annotations

import copy
from pathlib import Path

from PIL import Image, ImageDraw

#: 由主题接管的 style 字段（切换时先清掉，避免上一套残留）
STYLE_FIELDS = ("panel_mode", "panel_bg", "panel_border", "panel_radius",
                "panel_shadow", "panel_gradient", "text_outline", "text_glow",
                "accent_bar", "line_color", "theme")

LAYER_THEMES = {
    "pure": {
        "label": "纯净 · 全透明",
        "desc": "完全无底板，只有文字和一圈极细描边，画面最干净",
        "style": {
            "panel_mode": "none", "panel_bg": "#00000000",
            "panel_border": "#00000000", "panel_radius": 16,
            "panel_shadow": False, "panel_gradient": False,
            "text_outline": 0.66, "text_glow": 0.0, "accent_bar": False,
            "text": "#FFFFFF", "text_dim": "#FFFFFFD9",
            "grid": "#FFFFFF2E", "route": "#FFFFFF8C",
        },
    },
    "glass": {
        "label": "雾面 · 半透明",
        "desc": "约 20% 的极淡磨砂底，无阴影、无渐变、无粗边框",
        "style": {
            "panel_mode": "glass", "panel_bg": "#0A0E1438",
            "panel_border": "#FFFFFF12", "panel_radius": 16,
            "panel_shadow": False, "panel_gradient": False,
            "text_outline": 0.0, "text_glow": 0.0, "accent_bar": True,
            "text": "#FFFFFF", "text_dim": "#FFFFFFC7",
            "grid": "#FFFFFF24", "route": "#FFFFFF7A",
        },
    },
    "line": {
        "label": "极简 · 细线",
        "desc": "全透明底，只留一根极细分隔线，杂志排版感",
        "style": {
            "panel_mode": "line", "panel_bg": "#00000000",
            "panel_border": "#FFFFFF4D", "panel_radius": 2,
            "panel_shadow": False, "panel_gradient": False,
            "text_outline": 0.62, "text_glow": 0.0, "accent_bar": False,
            "line_color": "#FFFFFF4D",
            "text": "#FFFFFF", "text_dim": "#FFFFFFD1",
            "grid": "#FFFFFF2E", "route": "#FFFFFF8C",
        },
    },
    "pill": {
        "label": "胶囊 · 轻标签",
        "desc": "淡半透明胶囊，圆角到极限，像 HUD 上的小标签",
        "style": {
            "panel_mode": "pill", "panel_bg": "#0A0E144D",
            "panel_border": "#FFFFFF14", "panel_radius": 999,
            "panel_shadow": False, "panel_gradient": False,
            "text_outline": 0.0, "text_glow": 0.0, "accent_bar": True,
            "text": "#FFFFFF", "text_dim": "#FFFFFFC7",
            "grid": "#FFFFFF24", "route": "#FFFFFF7A",
        },
    },
    "glow": {
        "label": "微光 · 发光字",
        "desc": "无底板，文字带柔和白色光晕，夜跑/逆光画面很搭",
        "style": {
            "panel_mode": "glow", "panel_bg": "#00000000",
            "panel_border": "#00000000", "panel_radius": 16,
            "panel_shadow": False, "panel_gradient": False,
            "text_outline": 0.34, "text_glow": 0.55, "accent_bar": True,
            "text": "#FFFFFF", "text_dim": "#FFFFFFE6",
            "grid": "#FFFFFF38", "route": "#FFFFFFA6",
        },
    },
    "solid": {
        "label": "深色卡片（旧版）",
        "desc": "原来的深色玻璃卡片 + 投影，强对比画面可用",
        "style": {
            "panel_mode": "solid", "panel_bg": "#0B0E14B8",
            "panel_border": "#FFFFFF14", "panel_radius": 18,
            "panel_shadow": True, "panel_gradient": True,
            "text_outline": 0.0, "text_glow": 0.0, "accent_bar": True,
            "text": "#FFFFFF", "text_dim": "#FFFFFFB3",
            "grid": "#FFFFFF26", "route": "#FFFFFF59",
        },
    },
}

THEME_ORDER = ["pure", "glass", "line", "pill", "glow", "solid"]
#: 默认「纯净 · 全透明」：完全无底板，最贴合轻透、不压画面的诉求
DEFAULT_THEME = "pure"


def apply_layer_theme(layout: dict, key: str) -> dict:
    """把风格预设写进 layout["style"]（保留用户自定义字体与其它字段）。"""
    t = LAYER_THEMES.get(key) or LAYER_THEMES[DEFAULT_THEME]
    st = layout.setdefault("style", {})
    for f in STYLE_FIELDS:
        st.pop(f, None)
    st.update(copy.deepcopy(t["style"]))
    st["theme"] = key if key in LAYER_THEMES else DEFAULT_THEME
    return layout


def current_theme(layout: dict) -> str:
    return (layout.get("style") or {}).get("theme", DEFAULT_THEME)


def render_theme_sheet(video: str | Path, fit: str | Path | None,
                       layout: dict, out_path: str | Path,
                       t: float = 300.0, keys: list | None = None,
                       panel: tuple = (960, 540), cols: int = 2,
                       log=None) -> Path:
    """把同一帧用多套风格渲染并拼成对比图，方便挑选。

    video/fit 为真实素材；t 是视频时间轴秒数。返回生成的 PNG 路径。
    """
    from .aligner import align
    from .ffutil import FFmpeg
    from .fit_reader import read_run
    from .overlay_renderer import OverlayRenderer
    from .style import FontBook

    ff = FFmpeg()
    run = read_run(fit) if fit and Path(fit).exists() else None
    meta = ff.probe(video)
    al = align(str(video), run, offset=None, meta=meta) if run else None
    off = al.offset if al else 0.0
    t = max(0.0, min(float(t), max(0.0, meta.duration - 1.0)))

    tmp = Path(out_path).parent / "_theme_base.png"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    ff.extract_frame(video, t, tmp, width=panel[0])
    base = Image.open(tmp).convert("RGBA").resize(panel, Image.LANCZOS)
    try:
        tmp.unlink()
    except OSError:
        pass

    keys = keys or THEME_ORDER
    fonts = FontBook((layout.get("style") or {}))
    head_h = 62
    rows = (len(keys) + cols - 1) // cols
    sheet = Image.new("RGB", (panel[0] * cols, (panel[1] + head_h) * rows),
                      (18, 21, 28))
    sd = ImageDraw.Draw(sheet)
    f_t = fonts.font(23, True)
    f_d = fonts.font(16)

    for i, key in enumerate(keys):
        tinfo = LAYER_THEMES[key]
        lay = copy.deepcopy(layout)
        apply_layer_theme(lay, key)
        r = OverlayRenderer(run, lay, canvas=panel, offset=off,
                            duration=meta.duration,
                            video_time=meta.creation_time)
        frame = base.copy()
        frame.alpha_composite(r.render_frame(t - off, t))
        cx, cy = (i % cols) * panel[0], (i // cols) * (panel[1] + head_h)
        sheet.paste(frame.convert("RGB"), (cx, cy + head_h))
        mark = "● " if key == current_theme(layout) else "○ "
        sd.text((cx + 16, cy + 7), mark + tinfo["label"], font=f_t,
                fill=(255, 255, 255))
        sd.text((cx + 16, cy + 36), tinfo["desc"], font=f_d,
                fill=(158, 168, 184))
        sd.line([(cx, cy + head_h), (cx + panel[0], cy + head_h)],
                fill=(52, 60, 74), width=1)
        if log:
            log(f"[风格] 已渲染 {tinfo['label']}")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out
