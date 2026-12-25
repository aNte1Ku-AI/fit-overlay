"""布局模型 v2：独立挂件 + 进度条区段 + 字幕/输出配置。

与旧版（groups 分组）的区别：
  旧版把「时间/数值/曲线/地图」绑在一个面板里，只能整体移动；
  v2 每个数据项都是一个独立挂件，拥有自己的位置、缩放、配色与选项，
  可任意增删、单独拖动，互不绑定。

坐标约定：所有位置以「画布比例」存储（x/y ∈ 0~1，指挂件左上角），
尺寸以 1080p 参考像素定义，渲染时按画布高度等比缩放 —— 720p / 1080p / 4K 通用。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .weather import DEFAULT_WEATHER


REF_W = 1920
REF_H = 1080

# ------------------------------------------------------------------ 配色
PALETTE = {
    "time": "#FFFFFF",
    "distance": "#4EA8FF",
    "lap_distance": "#4EA8FF",
    "pace": "#FF7A45",
    "avg_pace": "#FF7A45",
    "speed": "#FFC53D",
    "hr": "#FF4D6D",
    "cadence": "#36CFC9",
    "stride": "#7BE0A6",
    "alt": "#9B8CFF",
    "ascent": "#9B8CFF",
    "lap_index": "#FFFFFF",
    "elapsed": "#FFFFFF",
    "lap_time": "#FFFFFF",
    "map": "#FF7A45",
}

# ------------------------------------------------------------------ 指标表
# fmt: time=时分秒 / pace=分'秒" / dist=按 unit 换算 / num=小数
METRICS = {
    "elapsed":      {"label": "总用时",   "unit": "",     "fmt": "time", "dec": 0},
    "lap_time":     {"label": "本组用时", "unit": "",     "fmt": "time", "dec": 0},
    "distance":     {"label": "距离",     "unit": "km",   "fmt": "dist", "dec": 2},
    "lap_distance": {"label": "本组距离", "unit": "km",   "fmt": "dist", "dec": 2},
    "pace":         {"label": "配速",     "unit": "/km",  "fmt": "pace", "dec": 0},
    "avg_pace":     {"label": "平均配速", "unit": "/km",  "fmt": "pace", "dec": 0},
    "speed":        {"label": "速度",     "unit": "km/h", "fmt": "num",  "dec": 1},
    "hr":           {"label": "心率",     "unit": "bpm",  "fmt": "num",  "dec": 0},
    "cadence":      {"label": "步频",     "unit": "spm",  "fmt": "num",  "dec": 0},
    "stride":       {"label": "步幅",     "unit": "m",    "fmt": "num",  "dec": 2},
    "alt":          {"label": "海拔",     "unit": "m",    "fmt": "num",  "dec": 0},
    "ascent":       {"label": "爬升",     "unit": "m",    "fmt": "num",  "dec": 0},
    "lap_index":    {"label": "组数",     "unit": "",     "fmt": "num",  "dec": 0},
}

CHART_FIELDS = ["alt", "hr", "pace", "speed", "cadence"]
CHART_LABELS = {"alt": "海拔", "hr": "心率", "pace": "配速", "speed": "速度", "cadence": "步频"}

WIDGET_TYPES = ["time", "value", "chart", "elevation", "map", "progress",
                "segment", "datetime", "event"]
WIDGET_LABELS = {
    "time": "时间卡",
    "value": "数值卡",
    "chart": "数据曲线图",
    "elevation": "海拔变化剖面",
    "map": "轨迹图",
    "progress": "进度条（图层内）",
    "segment": "区段名称",
    "datetime": "日期时间",
    "event": "事件日期 · 天气",
}

DEFAULT_STYLE = {
    # 外观预设见 appearance.py；默认「纯净 · 全透明」——无底板、无阴影、无边框
    "theme": "pure",
    "panel_mode": "none",          # none/glass/line/pill/glow/solid
    "panel_bg": "#00000000",
    "panel_border": "#00000000",
    "panel_radius": 16,
    "panel_padding": 16,
    "panel_alpha": 1.0,
    "panel_shadow": False,
    "panel_gradient": False,
    "text_outline": 0.66,          # 无底板风格靠极细描边保证可读性
    "text_glow": 0.0,
    "accent_bar": False,
    "line_color": "#FFFFFF4D",
    "text": "#FFFFFF",
    "text_dim": "#FFFFFFD9",
    "grid": "#FFFFFF2E",
    "route": "#FFFFFF8C",
    "route_done": "#FF7A45",
    "map_dot": "#FFFFFF",
    "accent": "#FF7A45",
    "font": {"regular": None, "bold": None},
}


def _wid(n: str) -> str:
    import uuid
    return f"{n}_{uuid.uuid4().hex[:6]}"


def new_widget(wtype: str, x: float = 0.03, y: float = 0.03, **opts) -> dict:
    """创建一个挂件定义（含该类型的默认选项）。"""
    base = {"id": _wid(wtype), "type": wtype, "enabled": True,
            "x": round(x, 4), "y": round(y, 4), "scale": 1.0, "opts": {}}
    if wtype == "time":
        base["opts"] = {"show": "both", "label": "用时", "total_label": "总",
                        "show_lap": True, "color": PALETTE["time"]}
    elif wtype == "value":
        # unit=None → 渲染/界面都按当前指标的默认单位（换指标不会残留旧的 km）
        base["opts"] = {"metric": "distance", "label": "", "unit": None,
                        "color": PALETTE["distance"], "dec": -1,
                        "accent_bar": True, "label_above": True,
                        # 主显 auto=按指标（总距离显总量、本组距离显本组）；
                        # show_lap 在主值下方加一行本组/另一项（像时间卡的第二行）
                        "primary": "auto", "show_lap": True, "sub_unit": None}
    elif wtype == "chart":
        # 标题/颜色跟着字段走：新建心率曲线不该还叫「海拔」、用海拔的配色
        fld = opts.get("field", "alt")
        base["opts"] = {"field": fld,
                        "title": CHART_LABELS.get(fld, "曲线"),
                        "window": 0,
                        "color": PALETTE.get(fld, PALETTE["alt"]),
                        "width": 520, "height": 120,
                        "show_value": True, "fill": True}
    elif wtype == "elevation":
        # 全程海拔剖面：已跑段高亮 + 未跑段淡线 + 当前点/海拔/累计爬升
        base["opts"] = {
            "title": "海拔变化",
            "width": 700, "height": 150,
            "color": PALETTE["alt"],
            "todo_color": "#FFFFFF8C",
            "x_axis": "distance",      # distance（公里） / time（分钟）
            "smooth": 7,               # 平滑强度 ≈ 全程的 N%，0 = 原始台阶数据
            "fill": True, "grid": True,
            "show_value": True, "show_ascent": True, "show_range": True,
        }
    elif wtype == "map":
        base["opts"] = {"size": 360, "km_ticks": True, "show_title": True,
                        "route_color": "#FFFFFF5C", "done_color": "#FF7A45"}
    elif wtype == "progress":
        base["opts"] = {"width": 1200, "height": 12, "mode": "distance",
                        "label": "percent", "label_position": "above-right",
                        "fill_color": "#FF7A45", "bg_color": "#FFFFFF26",
                        "km_ticks": True, "show_segments": True}
    elif wtype == "segment":
        base["opts"] = {"color": "#FFFFFF", "show_remain": True}
    elif wtype == "datetime":
        base["opts"] = {"fmt": "both", "show_weekday": True, "label": "",
                        "color": PALETTE.get("time", "#4ECDC4")}
    elif wtype == "event":
        # 真实事件日期（FIT GPS 授时 / 视频 creation_time）+ 当时当地天气
        base["opts"] = {
            "width": 330,
            "color": "#FFFFFF",
            "icon_color": "#FFD79A",
            "show_date": True, "show_weekday": True, "show_clock": True,
            "show_time": True, "show_temp": True,
            "show_wind": True, "show_humidity": True,
            "show_place": False,
            "live_weather": True,      # 跨小时长跑，天气随帧取对应小时
        }
    base["opts"].update(opts)
    return base


def _default_widgets() -> list:
    """出厂默认排布（1080p 参考坐标 → 归一化）。"""
    W, H = REF_W, REF_H
    ws = []
    m = new_widget("map", x=1450 / W, y=54 / H, size=420)
    ws.append(m)
    ws.append(new_widget("time", x=60 / W, y=648 / H, show="both", show_lap=True))
    row = ["distance", "pace", "hr", "cadence", "stride", "alt"]
    for i, metric in enumerate(row):
        ws.append(new_widget("value", x=(60 + i * 178) / W, y=792 / H,
                             metric=metric,
                             unit=("km" if metric.endswith("distance") else
                                   METRICS[metric]["unit"]),
                             color=PALETTE[metric]))
    # 出厂默认用专门的海拔剖面（比通用 chart 多了已跑高亮 / 爬升 / 极值）
    ws.append(new_widget("elevation", x=60 / W, y=902 / H,
                         width=1150, height=104))
    ws.append(new_widget("event", x=1584 / W, y=36 / H, width=330))
    return ws


def default_layout() -> dict:
    return {
        "version": 2,
        "fps": 1,
        "style": copy.deepcopy(DEFAULT_STYLE),
        "widgets": _default_widgets(),
        "progress": {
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
            "style": "solid",           # solid / segmented / minimal
            "show_segments": True,
            "segment_gap": 6,
            "segment_names": True,
            "segment_font": 20,
        },
        "segments": [],
        # 真实事件日期 + 历史天气（详见 weather.py）。
        # 注意：layout["event"] 是运行时解析结果，不写进 layout.json。
        "weather": copy.deepcopy(DEFAULT_WEATHER),
        "subtitles": {
            "enabled": False,
            "model": "large-v3",
            "language": "zh",
            "initial_prompt": "这是一段中文跑步视频。马拉松、配速、公里、心率、步频、跑姿、补给。",
            "max_line": 18,
            "max_duration": 6.0,
            "merge_short": 0.8,
            "vad": True,
            "audio_delay": 0.0,
            "bom": True,
            "burn": True,
        },
        # 素材根目录：空 = 项目目录；指向某个素材根目录时，输入/输出落到它的子目录
        # 视频 / 数据 / 图层 / 字幕 文件夹。assets = 预览片/导入说明/成品所在目录。
        "paths": {
            "root": "",
            "video": "视频",
            "data": "数据",
            "layers": "图层",
            "subs": "字幕",
            "assets": "素材",
        },
        "output": {
            "encoder": "auto",
            "cq": 23,
            "codec": "qtrle",
            # 0 = 与渲染帧率一致；>0 = 图层输出帧率（剪映导入更稳可填视频帧率）
            "out_fps": 0,
            # 交付精简：编码完自动删中间帧；默认只留一个透明图层 mov
            "clean_frames": True,
            "single_layer": True,       # 进度条合并进数据图层，只出一个 mov
            # 上次用的「生成内容」组合，下次启动保持（GUI 快捷模式写回）
            "generate": {
                "do_overlay": True,
                "do_progress": True,
                "do_subs": False,
            },
            "write_notes": False,       # 不生成说明.txt / 编号对应.txt
            "export_srt": True,
            "export_ass": True,
            "export_layers": True,
            # 最终合成交给剪映，这里默认只交付图层；预览片按需开启
            "composite": False,
            "preview_clip": False,
            "preview_seconds": 20,
            # 严格模式：视频里没有 FIT 数据的片段 → 整段输出全透明
            "strict_data": True,
            # 数据两端允许的宽限秒数（避免边界抖动）
            "grace": 1.0,
            # 批量时每个片段的校对预览片默认关闭（批量主要看剪映）
            "batch_preview": False,
        },
    }


def _deep_merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def migrate(layout: dict) -> dict:
    """把任意旧版/残缺布局补齐成 v2 结构（缺失项用默认值填充）。"""
    layout = copy.deepcopy(layout or {})
    # 旧版「字幕透明图层」配置已下线，读进来直接丢掉，避免残留孤儿键
    if isinstance(layout.get("subtitles"), dict):
        layout["subtitles"].pop("layer", None)
    out_cfg = layout.get("output")
    if isinstance(out_cfg, dict) and isinstance(out_cfg.get("generate"), dict):
        out_cfg["generate"].pop("subs_layer", None)
    d = default_layout()
    if not layout:
        return d
    if layout.get("version") == 2 or "widgets" in layout:
        out = _deep_merge(d, {k: v for k, v in layout.items() if k != "widgets"})
        ws = layout.get("widgets")
        if isinstance(ws, list):
            out["widgets"] = []
            for w in ws:
                if not isinstance(w, dict) or not w.get("type"):
                    continue
                nw = new_widget(w["type"], w.get("x", 0.03), w.get("y", 0.03))
                nw.update({k: v for k, v in w.items()
                           if k in ("id", "enabled", "x", "y", "scale", "alpha")})
                if isinstance(w.get("opts"), dict):
                    nw["opts"] = _deep_merge(nw["opts"], w["opts"])
                out["widgets"].append(nw)
        return out
    # v1（groups）：无法一一映射，直接用默认挂件，保留 style/progress 部分字段
    out = copy.deepcopy(d)
    for k in ("style", "subtitles", "output", "paths"):
        if isinstance(layout.get(k), dict):
            out[k] = _deep_merge(out[k], layout[k])
    old_p = layout.get("progress")
    if isinstance(old_p, dict):
        keep = {k: v for k, v in old_p.items()
                if k in ("mode", "label", "fill_color", "bg_color", "height", "km_ticks")}
        out["progress"].update(keep)
    return out


def load_layout(path: str | Path) -> dict:
    p = Path(path)
    if p.exists():
        try:
            return migrate(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            pass
    return default_layout()


def save_layout(path: str | Path, layout: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = copy.deepcopy(layout)
    data["version"] = 2
    # event 是每次渲染前解析的运行时结果（含整天逐小时天气），
    # 不该固化进配置文件，否则下次启动会用旧日期/旧天气。
    data.pop("event", None)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def resolve_paths(project: str | Path, layout: dict) -> dict[str, Path]:
    """根据 layout["paths"] 解析输入/输出目录。

    - paths.root 为空 → 落在项目目录（旧行为：项目/视频、项目/数据 …）
    - paths.root 指向素材根目录 → 各子目录落到根目录下
    - 每个子目录项也可以写绝对路径，单独覆盖
    """
    p = (layout or {}).get("paths") or {}
    root = Path(p.get("root") or project).expanduser()

    def _sub(key: str, default: str) -> Path:
        v = Path(p.get(key) or default).expanduser()
        return v if v.is_absolute() else root / v

    return {
        "root": root,
        "video": _sub("video", "视频"),
        "data": _sub("data", "数据"),
        "layers": _sub("layers", "图层"),
        "subs": _sub("subs", "字幕"),
        "assets": _sub("assets", "素材"),
    }


#: 素材根目录下默认的子文件夹（键 → 默认名）
PATH_SUBDIRS = (("video", "视频"), ("data", "数据"), ("layers", "图层"),
                ("subs", "字幕"), ("assets", "素材"))


def path_setup_required(layout: dict) -> bool:
    """是否还没设置素材默认位置（首次启动 / 旧配置 root 为空）。"""
    p = (layout or {}).get("paths") or {}
    return not str(p.get("root") or "").strip()


def set_paths_root(layout: dict, root: str | Path) -> None:
    """写入素材根目录（绝对路径），并补齐缺失的子文件夹键。"""
    paths = layout.setdefault("paths", {})
    for key, default in PATH_SUBDIRS:
        if not str(paths.get(key) or "").strip():
            paths[key] = default
    paths["root"] = str(Path(root).expanduser().resolve())


def ensure_path_dirs(paths: dict) -> None:
    """创建素材根目录及其下各子文件夹（已存在则跳过）。"""
    Path(paths["root"]).mkdir(parents=True, exist_ok=True)
    for key, _ in PATH_SUBDIRS:
        if key in paths:
            Path(paths[key]).mkdir(parents=True, exist_ok=True)


def fmt_time(sec: float) -> str:
    sec = int(max(0, sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_pace(speed_mps: float) -> str:
    if not speed_mps or speed_mps < 0.15:
        return "--'--\""
    p = 1000.0 / speed_mps
    return f"{int(p // 60)}'{int(p % 60):02d}\""
