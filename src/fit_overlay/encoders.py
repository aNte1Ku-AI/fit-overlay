"""视频编码器选择与回退：优先用显卡硬件编码，不可用时自动回退 CPU。

为什么不能只看 `ffmpeg -encoders`：imageio-ffmpeg 自带的 ffmpeg 永远把
h264_nvenc / h264_amf / h264_qsv 列在编译列表里，但机器上有没有对应显卡、
驱动是否装好是另一回事（实测：NVIDIA 机器上 `has_encoder("h264_amf")`
同样是 True，真正跑起来才报 `amfrt64.dll failed to open`）。
这里用「实际试编码 0.3 秒纯色小图」来验证：

  - NVIDIA 显卡 → h264_nvenc
  - AMD 显卡 / 核显 → h264_amf
  - Intel 核显 → h264_qsv
  - 都没有 → libx264（纯 CPU，任何机器都能用）

探测结果按 (ffmpeg 路径, 编码器) 缓存在进程内，一次运行每种编码器只测一次。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .ffutil import FFmpeg

#: 自动选择的尝试顺序（先硬件后软件）
AUTO_ORDER: tuple[str, ...] = ("h264_nvenc", "h264_amf", "h264_qsv", "libx264")
#: 兜底编码器：只有 CPU 也能跑
FALLBACK = "libx264"

#: 界面下拉框选项：编码器名 → 文案（顺序即显示顺序）
ENCODER_CHOICES: tuple[tuple[str, str], ...] = (
    ("auto", "auto（自动：优先显卡，不可用回退 CPU）"),
    ("h264_nvenc", "h264_nvenc（NVIDIA 显卡）"),
    ("h264_amf", "h264_amf（AMD 显卡）"),
    ("h264_qsv", "h264_qsv（Intel 核显）"),
    ("libx264", "libx264（CPU，最兼容）"),
    ("av1_nvenc", "av1_nvenc（NVIDIA 新卡，兼容性较差）"),
)

#: 试编码输入：256x144 是 nvenc 支持的最小尺寸，0.3s 足够打开编码器并编码
_PROBE_INPUT = "color=c=black:s=256x144:r=30:d=0.3,format=yuv420p"

_CACHE: dict[tuple[str, str], bool] = {}


def video_args(encoder: str, cq: int, preset: str = "p5") -> list[str]:
    """各编码器的输出参数（cq 越小画质越高，默认 23）。"""
    cq = int(cq)
    enc = encoder or FALLBACK
    if enc.endswith("_nvenc"):
        return ["-c:v", enc, "-preset", preset, "-rc", "vbr",
                "-cq", str(cq), "-b:v", "0"]
    if enc.endswith("_amf"):
        # AMD AMF：恒定 QP 模式，参数在 ffmpeg 7.x h264_amf/hevc_amf 上均有效
        return ["-c:v", enc, "-quality", "balanced", "-rc", "cqp",
                "-qp_i", str(cq), "-qp_p", str(cq), "-qp_b", str(cq)]
    if enc.endswith("_qsv"):
        return ["-c:v", enc, "-preset", "medium", "-global_quality", str(cq)]
    if enc.endswith("_vaapi"):
        return ["-c:v", enc, "-qp", str(cq)]
    return ["-c:v", enc, "-preset", "medium", "-crf", str(cq)]


def can_encode(ff: "FFmpeg", encoder: str) -> bool:
    """实测该编码器在本机能否真的编码成功（按 ffmpeg 路径缓存）。

    `ffmpeg -encoders` 只说明编译时带了这个编码器，不代表本机有对应显卡 /
    驱动。这里真的启动一次编码器试编码 0.3s 到 null 输出。
    """
    key = (str(ff.exe), encoder)
    if key in _CACHE:
        return _CACHE[key]
    ok = False
    try:
        if ff.has_encoder(encoder):
            r = ff.run(["-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-i", _PROBE_INPUT,
                        *video_args(encoder, 23), "-pix_fmt", "yuv420p",
                        "-f", "null", "-"])
            ok = (r.returncode == 0)
    except Exception:  # noqa: BLE001
        ok = False
    _CACHE[key] = ok
    return ok


def pick_encoder(ff: "FFmpeg", prefer: str = "auto") -> str:
    """选出实际可用的编码器。

    prefer 为具体编码器名时原样返回（不可用由 composite 执行时回退 libx264）；
    prefer 为 auto / 空时按 AUTO_ORDER 逐个实测，返回第一个真正可用的。
    """
    if prefer and prefer != "auto":
        return prefer
    for enc in AUTO_ORDER:
        if can_encode(ff, enc):
            return enc
    return FALLBACK


def probe_summary(ff: "FFmpeg") -> dict[str, bool]:
    """探测常见编码器可用性（给界面/日志显示用），返回 {编码器: 是否可用}。"""
    names = ("h264_nvenc", "h264_amf", "h264_qsv", "libx264")
    return {n: can_encode(ff, n) for n in names}


def clear_cache() -> None:
    """清空探测缓存（测试用）。"""
    _CACHE.clear()
