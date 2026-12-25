"""ffmpeg 封装：优先用系统 ffmpeg，其次 imageio-ffmpeg 自带二进制。

提供视频探测（时长/分辨率/帧率/creation_time）、抽音频、抽帧、
alpha 视频编码等常用操作。
"""
from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

try:
    import imageio_ffmpeg
except ImportError:  # pragma: no cover
    imageio_ffmpeg = None

from .isobmff import read_video_meta as _read_isobmff


#: concat demuxer 读取图片序列时使用的时基（image2 默认 25 fps）
_CONCAT_TICK = 1.0 / 25.0


def _no_window() -> dict:
    """Windows 下启动 ffmpeg/ffprobe 时不弹命令行黑窗（GUI 由 pythonw 运行）。"""
    if os.name != "nt":
        return {}
    try:
        flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    except Exception:  # noqa: BLE001
        flags = 0x08000000
    si = subprocess.STARTUPINFO() if hasattr(subprocess, "STARTUPINFO") else None
    kw = {"creationflags": flags}
    if si is not None:
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kw["startupinfo"] = si
    return kw


#: 常见拍摄设备导出的视频后缀：运动相机(DJI/影石/GoPro)、相机、手机、录屏/剪辑导出
#: 统一用 ffmpeg 解码，不限定品牌。.insv/.lrv 等原始分段格式请先导出为 mp4。
VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".mkv", ".avi", ".mts", ".m2ts", ".ts",
              ".3gp", ".3g2", ".wmv", ".flv", ".webm", ".mpg", ".mpeg",
              ".vob", ".mod", ".tod")
#: 文件选择框过滤器（与 VIDEO_EXTS 保持一致）
VIDEO_FILTER = "视频 (" + " ".join("*" + e for e in VIDEO_EXTS) + ")"
_DATA_EXTS = (".fit", ".gpx")


@dataclass
class VideoMeta:
    path: str
    duration: float = 0.0
    width: int = 0          # 显示宽高：已按 rotation 把竖拍视频换算成真实朝向
    height: int = 0
    fps: float = 0.0
    creation_time: datetime | None = None
    has_audio: bool = False
    rotation: int = 0       # 显示矩阵旋转角度（0/90/180/270）
    creation_source: str = ""   # metadata / filename / ""（拍摄时间来自哪里）


# 文件名里的日期时间（相机/手机常见命名）：DJI_20261112200009、VID_20261112_200009、
# IMG_20261112_200009、PXL_20261112_200009123、2026-11-12-20-00-09 等
_NAME_TS_RES = (
    re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})[_-]?(\d{2})(\d{2})(\d{2})"
               r"(?:[._-]?\d{1,3})?(?!\d)"),
    re.compile(r"(?<!\d)(20\d{2})[-_.](\d{2})[-_.](\d{2})[ _T-](\d{2})"
               r"[-_.:]?(\d{2})[-_.:]?(\d{2})(?:[._-]?\d{1,3})?(?!\d)"),
)


def _local_tz():
    """本机当前时区（用当前时刻取，保留夏令时/时区设置）。"""
    return datetime.now().astimezone().tzinfo


def filename_time(path: str | Path) -> datetime | None:
    """从文件名提取拍摄时刻（按本地时区理解，带时区信息）。

    覆盖 DJI `DJI_YYYYMMDDHHMMSS_xxx`、影石/安卓 `VID_YYYYMMDD_HHMMSS_xxx`、
    小米/华为 `IMG_YYYYMMDD_HHMMSS` / `VID_...`、Pixel `PXL_...` 等。
    读不出或数值非法 → None。
    """
    name = Path(path).name
    for rx in _NAME_TS_RES:
        m = rx.search(name)
        if not m:
            continue
        try:
            y, mo, d, hh, mm, ss = (int(x) for x in m.groups()[:6])
            dt = datetime(y, mo, d, hh, mm, ss)
        except ValueError:
            continue
        if 2000 <= y <= 2099:
            return dt.replace(tzinfo=_local_tz())
    return None


def _parse_time_text(text: str) -> tuple[datetime | None, bool]:
    """解析 ffmpeg/元数据里的时间串 → (datetime, 原串是否自带时区)。"""
    s = (text or "").strip().strip('"').strip("'")
    if not s:
        return None, False
    has_tz = bool(re.search(r"(?:Z|[+-]\d{2}:?\d{2})$", s))
    s2 = s.replace("Z", "+00:00") if s.endswith("Z") else s
    s2 = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", s2)
    try:
        dt = datetime.fromisoformat(s2)
    except ValueError:
        return None, False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt, has_tz


def _pick_creation_time(meta_time: datetime | None,
                        fn_time: datetime | None) -> tuple[datetime | None, str]:
    """统一拍摄时刻：优先元数据，容器把本地钟面时间误当 UTC 存时用文件名纠正。"""
    if meta_time is None:
        if fn_time is not None:
            return fn_time, "filename"
        return None, ""
    if meta_time.year < 2000 or meta_time.year > datetime.now().year + 1:
        return (fn_time, "filename") if fn_time is not None else (None, "")
    if fn_time is not None:
        try:
            cts, fts = meta_time.timestamp(), fn_time.timestamp()
            off = fn_time.utcoffset().total_seconds() if fn_time.utcoffset() else 0.0
            if abs(cts - fts) <= 300:
                pass                       # 元数据就是 UTC，与文件名本地时刻一致
            elif off and abs(cts - (fts + off)) <= 300:
                # 部分相机/手机把本地钟面时间直接写进 mvhd（当成 UTC 存）：
                # 以文件名本地时刻为准，否则会整体差一个时区。
                return fn_time, "filename"
        except (ValueError, OSError, OverflowError):
            pass
    return meta_time, "metadata"


class FFmpeg:
    def __init__(self, exe: str | None = None):
        if exe:
            self.exe = str(exe)
        elif os.environ.get("FIT_OVERLAY_FFMPEG"):
            self.exe = os.environ["FIT_OVERLAY_FFMPEG"]
        elif shutil.which("ffmpeg"):
            self.exe = shutil.which("ffmpeg")
        elif imageio_ffmpeg is not None:
            self.exe = imageio_ffmpeg.get_ffmpeg_exe()
        else:
            raise RuntimeError("未找到 ffmpeg：请安装系统 ffmpeg，或 pip install imageio-ffmpeg")

    # ---------------------------------------------------------------- 基础
    def run(self, args: list, **kwargs) -> subprocess.CompletedProcess:
        cmd = [self.exe] + [str(a) for a in args]
        kw = _no_window()
        kw.update(kwargs)
        return subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", **kw)

    def run_raw(self, args: list) -> subprocess.CompletedProcess:
        """捕获二进制 stdout（用于管道输出 PCM 等）。"""
        cmd = [self.exe] + [str(a) for a in args]
        return subprocess.run(cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, **_no_window())

    def encoder_list_text(self) -> str:
        """`ffmpeg -encoders` 输出（缓存；编译列表不代表本机真能编）。"""
        text = getattr(self, "_enc_text", None)
        if text is None:
            r = self.run(["-hide_banner", "-encoders"])
            text = r.stdout or ""
            self._enc_text = text
        return text

    def has_encoder(self, name: str) -> bool:
        return name in self.encoder_list_text()

    def has_filter(self, name: str) -> bool:
        r = self.run(["-hide_banner", "-filters"])
        return re.search(rf"(?m)^\s*\S+\s+{re.escape(name)}\b", r.stdout or "") is not None

    # ---------------------------------------------------------------- 探测
    def probe(self, path: str | Path) -> VideoMeta:
        path = str(path)
        meta = VideoMeta(path=path)
        iso = _read_isobmff(path)
        meta_time = iso.get("creation_time")
        if iso.get("duration"):
            meta.duration = float(iso["duration"])

        r = self.run(["-hide_banner", "-i", path])
        err = r.stderr or ""
        if not meta.duration:
            m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
            if m:
                meta.duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        # 主视频流：跳过 mjpeg/png 封面等 attached pic（DJI 文件里常带一张缩略图）
        vline = ""
        for line in err.splitlines():
            if "Stream #" not in line or "Video:" not in line:
                continue
            if "(attached pic)" in line:
                continue
            vline = line
            break
        if not vline:
            vline = next((ln for ln in err.splitlines()
                          if "Stream #" in ln and "Video:" in ln), "")
        m = re.search(r"(\d{2,5})x(\d{2,5})", vline)
        if m:
            meta.width, meta.height = int(m.group(1)), int(m.group(2))
        m = re.search(r"(\d+(?:\.\d+)?)\s+fps", vline) or \
            re.search(r"(\d+(?:\.\d+)?)\s+tbr", vline)
        if m:
            meta.fps = float(m.group(1))
        meta.has_audio = any("Stream #" in ln and "Audio:" in ln
                             for ln in err.splitlines())

        # 旋转（手机竖拍 / 运动相机方向）：ffmpeg 解码时会自动转正，
        # 画布尺寸与图层必须按转正后的显示宽高来，否则竖屏视频会横着渲染。
        rot = 0.0
        mr = re.search(r"rotation of\s+(-?\d+(?:\.\d+)?)\s+degrees", err) or \
            re.search(r"(?m)^\s*rotate\s*:\s*(-?\d+(?:\.\d+)?)\s*$", err)
        if mr:
            try:
                rot = float(mr.group(1))
            except ValueError:
                rot = 0.0
        rot_i = int(round(rot / 90.0)) * 90 % 360
        meta.rotation = rot_i
        if rot_i in (90, 270) and meta.width and meta.height:
            meta.width, meta.height = meta.height, meta.width
        if not meta.width or not meta.height:
            # 容器解析异常时再用整体 stderr 兜底（老正则行为）
            mv = re.search(r"Stream #\d+:\d+[^:]*: Video:.*?(\d{2,5})x(\d{2,5})", err)
            if mv:
                meta.width, meta.height = int(mv.group(1)), int(mv.group(2))
                if rot_i in (90, 270):
                    meta.width, meta.height = meta.height, meta.width

        # 拍摄时间：QuickTime/苹果的 creationdate 带时区偏移最准；其次 mvhd；
        # 再其次 ffmpeg 打印的 creation_time；最后用文件名里的本地时间兜底。
        explicit = None
        mq = re.search(r"(?im)^\s*(?:com\.apple\.quicktime\.)?creationdate\s*:\s*([^\r\n]+)", err)
        if mq:
            dt, tz = _parse_time_text(mq.group(1))
            if dt is not None and tz:
                explicit = dt
        ff_t = None
        m = re.search(r"creation_time\s*:\s*(\S+)", err)
        if m:
            ff_t, _ = _parse_time_text(m.group(1))
        if explicit is not None:
            meta_time = explicit
        elif meta_time is None:
            meta_time = ff_t
        meta.creation_time, meta.creation_source = _pick_creation_time(
            meta_time, filename_time(path))
        return meta

    # ---------------------------------------------------------------- 操作
    def extract_audio(self, video: str | Path, out_wav: str | Path, sr: int = 16000,
                      af: str | None = None) -> Path:
        """抽取音频为 mono wav。af 传入 ffmpeg 滤镜链（如降噪/高通）。"""
        out_wav = Path(out_wav)
        args = ["-y", "-hide_banner", "-loglevel", "error", "-i", str(video)]
        if af:
            args += ["-af", af]
        args += ["-vn", "-ac", "1", "-ar", str(sr), "-c:a", "pcm_s16le", str(out_wav)]
        r = self.run(args)
        if r.returncode != 0 or not out_wav.exists():
            raise RuntimeError(f"抽取音频失败:\n{r.stderr[-2000:]}")
        return out_wav

    def extract_frame(self, video: str | Path, t: float, out_png: str | Path,
                      width: int = 0) -> Path:
        """抽一帧。width>0 时让 ffmpeg 直接缩放输出（4K 素材能省掉大半时间）。

        `.ts/.m2ts`（相机/录机）等 MPEG-TS 的开放 GOP 用输入前 `-ss` 快速定位
        可能解不出关键帧（退出码 0 但不写文件）；此时自动退回「先 -i 再 -ss」
        的解码定位，兼容相机 / 手机录制的 TS 片段。
        """
        out_png = Path(out_png)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        vf = ["-vf", f"scale={int(width)}:-2:flags=fast_bilinear"] if width and width > 0 else []
        fast = ["-y", "-hide_banner", "-loglevel", "error",
                "-ss", f"{t:.3f}", "-i", str(video)] + vf + \
               ["-frames:v", "1", "-q:v", "3", str(out_png)]
        slow = ["-y", "-hide_banner", "-loglevel", "error",
                "-i", str(video), "-ss", f"{t:.3f}"] + vf + \
               ["-frames:v", "1", "-q:v", "3", str(out_png)]
        last = None
        for cmd, slow_try in ((fast, False), (slow, True)):
            if slow_try:
                out_png.unlink(missing_ok=True)
            r = self.run(cmd)
            if r.returncode == 0 and out_png.exists():
                return out_png
            last = r
        raise RuntimeError(f"抽取帧失败 (t={t}):\n{(last.stderr or '')[-2000:]}")

    #: 带 alpha 的编码预设。剪映专业版官方支持 ProRes 4444 与 RLE(qtrle)。
    ALPHA_CODECS = {
        "qtrle": (["-c:v", "qtrle"], "rgba"),
        "png": (["-c:v", "png"], "rgba"),
        "prores4444": (["-c:v", "prores_ks", "-profile:v", "4444",
                        "-alpha_bits", "8"], "yuva444p10le"),
    }

    def encode_alpha(self, frames_dir: str | Path, frame_count: int,
                     out: str | Path, fps: float, codec: str = "qtrle",
                     out_fps: float = 0, total_duration: float = 0) -> Path:
        """把 PNG 帧目录编码为带 alpha 的视频（qtrle / png / prores4444）。

        用 concat 列表显式列出本次渲染的帧，避免目录中残留的旧帧被误读入。
        concat 列表内的路径必须写成绝对路径：ffmpeg 会按「列表文件所在目录」
        解析相对路径，若此处传入相对路径会被再次拼接导致找不到文件。

        out_fps > 0 时按该帧率输出（自动复制帧），用于让图层帧率与成片一致，
        避免部分剪辑软件对超低帧率素材的兼容问题。

        total_duration > 0 时，最后一帧的时长会被裁剪为「总时长 - 前面各帧」，
        使图层总时长与原视频严格相等（否则会多出最多 1/fps 秒）。
        """
        frames_dir = Path(frames_dir).resolve()
        out = Path(out).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        fps_interval = 1.0 / max(fps, 1e-6)
        tail = fps_interval
        if total_duration and total_duration > 0 and frame_count > 0:
            # concat + image2 的输入时基是 1/25 s：所有时长会被量化到这个 tick，
            # 且末尾那次重复会自动多 1 个 tick。按 tick 反推末帧时长，
            # 才能把总时长贴到最接近 total_duration 的可表示值（误差 ≤ 1/50 s）。
            target = int(round(total_duration / _CONCAT_TICK))
            lead = int(round(fps_interval / _CONCAT_TICK)) * (frame_count - 1)
            ticks = target - lead - 1
            tail = max(ticks, 1) * _CONCAT_TICK
        list_file = frames_dir / "_concat_list.txt"
        with open(list_file, "w", encoding="utf-8") as f:
            for i in range(frame_count):
                f.write(f"file '{frames_dir / f'{i:06d}.png'}'\n")
                d = tail if i == frame_count - 1 else fps_interval
                f.write(f"duration {d:.6f}\n")
            if frame_count > 0:
                f.write(f"file '{frames_dir / f'{frame_count - 1:06d}.png'}'\n")
        cargs, pix_fmt = self.ALPHA_CODECS.get(
            codec, (["-c:v", codec], "rgba"))
        cmd = ["-y", "-hide_banner", "-loglevel", "error",
               "-f", "concat", "-safe", "0", "-i", str(list_file)]
        cmd += cargs + ["-pix_fmt", pix_fmt]
        if out_fps and out_fps > 0:
            cmd += ["-r", f"{out_fps:g}", "-vsync", "cfr"]
        cmd += ["-an", str(out)]
        r = self.run(cmd)
        list_file.unlink(missing_ok=True)
        if r.returncode != 0 or not out.exists():
            raise RuntimeError(f"alpha 视频编码失败:\n{r.stderr[-2000:]}")
        self._trim_exact(out, total_duration)
        return out

    def encode_alpha_timed(self, items, out: str | Path, codec: str = "qtrle",
                           out_fps: float = 0, total_duration: float = 0) -> Path:
        """变时长帧序列编码：items = [(png_path, 显示秒数), ...]。

        原为字幕透明图层准备：一段内容只画一帧、空隙复用全透明帧，
        帧数远小于「视频时长 × 帧率」。时长按 1/25s 的 concat tick
        累计量化，末尾仍用 -c copy -t 精确裁到原片时长。
        注：字幕透明图层已下线（字幕只出 SRT），主流水线不再调用本方法，
        保留作变时长 alpha 图层的通用能力。
        """
        out = Path(out).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        items = [(Path(p), max(0.04, float(d))) for p, d in (items or [])]
        if not items:
            raise ValueError("没有可编码的字幕帧")
        list_file = out.parent / f"_concat_{out.stem}.txt"
        tick = _CONCAT_TICK
        acc_ticks = 0
        with open(list_file, "w", encoding="utf-8") as f:
            for p, secs in items:
                end_tick = max(acc_ticks + 1, int(round((acc_ticks * tick + secs) / tick)))
                shown = (end_tick - acc_ticks) * tick
                acc_ticks = end_tick
                f.write(f"file '{p.resolve()}'\n")
                f.write(f"duration {shown:.6f}\n")
            f.write(f"file '{items[-1][0].resolve()}'\n")
        cargs, pix_fmt = self.ALPHA_CODECS.get(
            codec, (["-c:v", codec], "rgba"))
        cmd = ["-y", "-hide_banner", "-loglevel", "error",
               "-f", "concat", "-safe", "0", "-i", str(list_file)]
        cmd += cargs + ["-pix_fmt", pix_fmt]
        if out_fps and out_fps > 0:
            cmd += ["-r", f"{out_fps:g}", "-vsync", "cfr"]
        cmd += ["-an", str(out)]
        r = self.run(cmd)
        list_file.unlink(missing_ok=True)
        if r.returncode != 0 or not out.exists():
            raise RuntimeError(f"变时长 alpha 图层编码失败:\n{r.stderr[-2000:]}")
        self._trim_exact(out, total_duration)
        return out

    def _trim_exact(self, out: Path, total_duration: float) -> Path:
        """把成品时长精确裁到 total_duration。

        concat demuxer 会给最后一项追加一个默认 tick（约 1/25s），导致图层
        比原片略长、在剪映里末端多出一帧。用 -c copy -t 重新封装即可对齐，
        这一步只改容器、不重新编码（几乎零耗时）。
        """
        if not total_duration or total_duration <= 0:
            return out
        tmp = out.with_name(out.stem + "_trim" + out.suffix)
        r = self.run(["-y", "-hide_banner", "-loglevel", "error",
                      "-i", str(out), "-map", "0", "-c", "copy",
                      "-t", f"{total_duration:.6f}", str(tmp)])
        if r.returncode == 0 and tmp.exists():
            out.unlink(missing_ok=True)
            tmp.replace(out)
        elif tmp.exists():
            tmp.unlink(missing_ok=True)
        return out

    def make_empty_alpha(self, out: str | Path, width: int, height: int,
                         duration: float, fps: float = 1.0,
                         codec: str = "qtrle", out_fps: float = 0) -> Path:
        """生成一段「与原视频等长、完全透明」的图层（无需逐帧渲染）。

        用于：某些片段没有对应的 FIT 数据，但仍要输出同编号的透明图层，
        这样在剪映里编号与轨道保持一一对应、不会错位。

        做法与 encode_alpha 完全一致：同一张全透明 PNG 复制/硬链接成 n 个帧文件，
        因此时长、帧数、时长误差表现和普通图层完全相同（误差 ≤ 1/50 秒）。
        相比 lavfi 直出，这种方式的末帧时长也能被精确对齐。
        """
        from PIL import Image  # 延迟导入：只有需要空图层时才用

        out = Path(out).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        frames_dir = out.parent / f"_empty_{out.stem}"
        frames_dir.mkdir(parents=True, exist_ok=True)
        try:
            n = max(1, int(math.ceil(duration * fps)))
            blank = frames_dir / "000000.png"
            blank_new = not blank.exists()
            if blank_new:
                Image.new("RGBA", (max(1, int(width)), max(1, int(height))),
                          (0, 0, 0, 0)).save(blank)
            for i in range(1, n):
                dst = frames_dir / f"{i:06d}.png"
                if dst.exists():
                    continue
                try:
                    os.link(blank, dst)          # 硬链接：瞬时、不额外占空间
                except OSError:
                    shutil.copyfile(blank, dst)
            self.encode_alpha(frames_dir, n, out, fps=fps, codec=codec,
                              out_fps=out_fps, total_duration=duration)
        finally:
            for p in frames_dir.glob("*.png"):
                p.unlink(missing_ok=True)
            if frames_dir.exists() and not any(frames_dir.iterdir()):
                frames_dir.rmdir()
        return out
