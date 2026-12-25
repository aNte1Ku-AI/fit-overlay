"""视频与 FIT 数据的时间轴对齐。

offset 定义：offset = FIT 起点 - 视频拍摄起点（fs - vc，秒）
  换算公式：run_time = video_time - offset（video_time = run_time + offset）
  offset > 0：视频开头有一段录像早于跑步开始（先开机后开表）
  offset < 0：视频开头时手表已经开始记录（先开表后开机，分段录像常见）
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .fit_reader import RunData
from .ffutil import FFmpeg, VideoMeta


@dataclass
class Alignment:
    offset: float
    source: str            # manual / metadata / zero
    video_creation: datetime | None = None
    fit_start: datetime | None = None

    def describe(self) -> str:
        if self.source == "manual":
            return f"offset={self.offset:+.1f}s（手动指定）"
        if self.source == "metadata":
            return (f"offset={self.offset:+.1f}s（元数据自动: "
                    f"视频创建 {self.video_creation} vs FIT 开始 {self.fit_start}）")
        return "offset=0.0s（缺少元数据，按同步起点处理，可用 --offset 修正）"


def align(video_path: str, run: RunData, offset: float | None = None,
          meta: VideoMeta | None = None) -> Alignment:
    """计算 video_time → run_time 的偏移（run_time = video_time - offset）。"""
    if offset is not None:
        return Alignment(offset=float(offset), source="manual")

    vc = meta.creation_time if meta is not None else None
    fs = run.start_time
    if vc is not None and fs is not None:
        off = (fs - vc).total_seconds()
        return Alignment(offset=off, source="metadata", video_creation=vc, fit_start=fs)
    return Alignment(offset=0.0, source="zero")


def verify_preview(video_path: str, run: RunData, offset: float, t_video: float,
                   out_png: str, renderer=None) -> Path:
    """在视频 t_video 秒处抽帧，叠上该时刻的数据图层，输出校验图。"""
    from PIL import Image

    from .overlay_renderer import OverlayRenderer

    ff = FFmpeg()
    tmp = Path(out_png).with_suffix(".base.png")
    ff.extract_frame(video_path, t_video, tmp)
    base = Image.open(tmp).convert("RGBA")
    if renderer is None:
        renderer = OverlayRenderer(run, layout={}, canvas=base.size)
    layer = renderer.render_frame(t_video - offset)
    base.alpha_composite(layer)
    base.convert("RGB").save(out_png)
    tmp.unlink(missing_ok=True)
    return Path(out_png)
