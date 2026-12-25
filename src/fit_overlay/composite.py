"""ffmpeg 合成流水线：视频 + 多层透明图层（+ 可选字幕烧录）。"""
from __future__ import annotations

import shlex
from pathlib import Path

from .encoders import FALLBACK, pick_encoder, video_args
from .ffutil import FFmpeg

__all__ = ["composite", "pick_encoder"]


def _esc_sub_path(p: str) -> str:
    """ffmpeg subtitles 过滤器路径转义（Windows 冒号/反斜杠）。"""
    return str(p).replace("\\", "/").replace(":", "\\:")


def _no_rotate_args(ff: FFmpeg) -> list[str]:
    """禁止 ffmpeg 自动转正输入，并且不把源 displaymatrix 带进成品。

    旋转视频的转正由 filter_complex 里的显式 transpose 完成；
    -display_rotation 0 把输入的旋转角清零，否则成片会继承源旋转标记，
    被剪映/播放器/ffmpeg 探测再转一次。旧版 ffmpeg 没有此选项时退回
    -noautorotate（只能防自动转正，旋转标记仍可能残留）。
    """
    sup = getattr(ff, "_has_disp_rot", None)
    if sup is None:
        try:
            r = ff.run(["-hide_banner", "-h", "full"])
            sup = "-display_rotation" in ((r.stdout or "") + (r.stderr or ""))
        except Exception:  # noqa: BLE001
            sup = False
        ff._has_disp_rot = sup
    return ["-display_rotation", "0"] if sup else ["-noautorotate"]


def composite(video: str | Path, layers: list[str | Path], out: str | Path,
              burn_ass: str | Path | None = None, encoder: str = "auto",
              cq: int = 23, preset: str = "p5", ff: FFmpeg | None = None,
              duration: float | None = None, log=None) -> Path:
    """把若干透明图层依次叠加到视频上。layers 为 alpha 视频或 PNG 序列模式串。

    encoder="auto" 时先实测本机可用的硬件编码器（NVIDIA NVENC / AMD AMF /
    Intel QSV），都没有就用 libx264。选中的编码器执行失败时（驱动异常、
    显存不足等）自动降级 libx264 重试一次，不会让整次合成直接失败。
    duration 非 None 时只合成开头若干秒（用于快速出校对预览片）。
    """
    ff = ff or FFmpeg()
    video = str(video)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    enc = pick_encoder(ff, encoder)

    # 手机竖拍 / 运动相机的显示矩阵旋转：filter_complex 不会自动转正，
    # 必须显式转置，否则横竖屏视频叠上按显示尺寸生成的图层会错位/被裁。
    try:
        rot = int(getattr(ff.probe(video), "rotation", 0) or 0) % 360
    except Exception:  # noqa: BLE001
        rot = 0
    rot_f = {90: "transpose=2", 180: "hflip,vflip", 270: "transpose=1"}.get(rot, "")

    base = ["-y", "-hide_banner", "-loglevel", "error"]
    if rot_f:   # 只有带旋转的素材才需要显式控制方向，普通视频保持原样
        base += _no_rotate_args(ff)
    base += ["-i", video]
    for layer in layers:
        base += ["-i", str(layer)]
    if duration:
        base += ["-t", f"{float(duration):g}"]

    fc: list[str] = []
    if rot_f:
        fc.append(f"[0:v]{rot_f}[base0]")
        cur = "base0"
    else:
        cur = "0:v"
    for i in range(1, len(layers) + 1):
        nxt = f"ov{i}"
        fc.append(f"[{cur}][{i}:v]overlay=0:0:format=auto:shortest=0[{nxt}]")
        cur = nxt
    if burn_ass and ff.has_filter("subtitles"):
        fc.append(f"[{cur}]subtitles={shlex.quote(_esc_sub_path(str(burn_ass)))}[v]")
    elif burn_ass:
        print("[合成] 警告：当前 ffmpeg 不支持 subtitles 滤镜，跳过字幕烧录"
              "（SRT/ASS 文件仍可导入剪映）")
        fc.append(f"[{cur}]null[v]")
    else:
        fc.append(f"[{cur}]null[v]")

    base += ["-filter_complex", ";".join(fc), "-map", "[v]", "-map", "0:a?"]
    tail = ["-pix_fmt", "yuv420p", "-c:a", "copy",
            "-movflags", "+faststart", str(out)]

    candidates = [enc] + ([FALLBACK] if enc != FALLBACK else [])
    last_err = ""
    for i, cand in enumerate(candidates):
        if i > 0:
            out.unlink(missing_ok=True)
            msg = f"[合成] {enc} 编码失败，自动改用 {cand} 重试"
            print(msg)
            if log:
                log(msg)
        args = base + video_args(cand, cq, preset) + tail
        r = ff.run(args)
        if r.returncode == 0 and out.exists():
            return out
        last_err = (r.stderr or "")[-3000:]
    raise RuntimeError(f"合成失败:\n{last_err}")
