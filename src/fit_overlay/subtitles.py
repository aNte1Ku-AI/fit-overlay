"""语音识别字幕模块（faster-whisper，GPU 加速）。

准确性与「不漂移」的关键点：
  1. 默认用 large-v3 / distil-large-v3（比 medium 明显更准），GPU float16；
  2. 关闭 condition_on_previous_text —— 避免上一句被重复续写造成的「长时间同一句」；
  3. 打开 word_timestamps，按词级时间把超长句切成多条，并避免出现 >10s 的静止字幕；
  4. condition/VAD/温度回退参数全部可调；
  5. 时间轴严格按视频自身时间轴（audio_delay 用于补偿音画不同步），
     末尾裁剪到视频时长、去掉重叠。
输出 SRT（默认只出这一种；可选带 BOM，剪映专业版导入不乱码）
+ 仅在要磨录时才额外生成样式化 ASS。
"""
from __future__ import annotations

import math
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from .ffutil import FFmpeg

MODELS = ["tiny", "base", "small", "medium", "large-v3", "distil-large-v3"]
MODEL_HINT = {
    "tiny": "最快，准确率低",
    "base": "快，准确率一般",
    "small": "较快，准确率尚可",
    "medium": "均衡（旧默认）",
    "large-v3": "最准（推荐，约 3GB）",
    "distil-large-v3": "接近 large-v3，速度快 2 倍",
}

_PUNCT = "。！？!?；;，,、…"
_CJK = re.compile(r"[\u4e00-\u9fff]")


@dataclass
class Segment:
    start: float
    end: float
    text: str
    words: list = field(default_factory=list)   # SimpleNamespace(start,end,word)


def _srt_time(t: float) -> str:
    t = max(0.0, t)
    ms = int(round(t * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ass_time(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _clean_text(s: str) -> str:
    s = _CJK.sub(lambda m: m.group(0), s)
    return re.sub(r"\s+", " ", s).strip()


def write_srt(segments: list[Segment], path: str | Path, shift: float = 0.0,
              bom: bool = True) -> Path:
    """写 SRT。剪映专业版导入建议带 BOM（默认开启），否则中文易乱码。"""
    path = Path(path)
    lines = []
    for i, seg in enumerate(segments, 1):
        lines.append(str(i))
        lines.append(f"{_srt_time(seg.start + shift)} --> {_srt_time(seg.end + shift)}")
        lines.append(seg.text)
        lines.append("")
    data = "\n".join(lines)
    path.write_text(data, encoding="utf-8-sig" if bom else "utf-8")
    return path


def write_ass(segments: list[Segment], path: str | Path, shift: float = 0.0,
              video_height: int = 1080, style: dict | None = None,
              video_width: int = 1920) -> Path:
    style = style or {}
    path = Path(path)
    vw = int(video_width or 1920)
    vh = int(video_height or 1080)
    # 字号按短边缩放：横屏 1080p 与竖屏 1080×1920 的字幕大小观感一致
    base = max(240, min(vw, vh))
    fs = style.get("fontsize") or max(28, round(base / 22))
    fontname = style.get("font") or "Microsoft YaHei"
    margin_v = style.get("margin_v") or max(30, round(base / 18))
    margin_h = max(24, round(base / 27))
    outline = style.get("outline", 2)
    header = f"""[Script Info]
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
PlayResX: {vw}
PlayResY: {vh}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{fontname},{fs},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,{outline},0,2,{margin_h},{margin_h},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header.rstrip("\n")]
    for seg in segments:
        txt = seg.text.replace("\n", "\\N")
        lines.append(f"Dialogue: 0,{_ass_time(seg.start + shift)},{_ass_time(seg.end + shift)},"
                     f"Default,,0,0,0,,{txt}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ------------------------------------------------------------------ 后处理
def _join(words) -> str:
    if not words:
        return ""
    raw = "".join(w.word for w in words)
    if re.search(r"[A-Za-z0-9]", raw):
        return " ".join(w.word.strip() for w in words).strip()
    return re.sub(r"\s+", "", raw).strip()


def split_by_word_gaps(segments: list[Segment], max_gap: float = 1.0) -> list[Segment]:
    """按词间静音把「跨越大段静音的合并 segment」拆回各自独立的句子。

    faster-whisper 的 VAD 拼接偶尔会把相隔几分钟的多个语音段并进同一个
    segment：segment.start=第一段的开头、segment.end=最后一段的结尾（中间
    是十几分钟静音），但它的**词级时间戳是准的**（各词落在各自真实的语音
    段里）。不拆的话 refine 会把这句字幕拉成横跨十几分钟——剪映里就是
    「十几分钟一直挂着同一条字幕」。
    """
    out: list[Segment] = []
    for seg in segments:
        ws = list(getattr(seg, "words", None) or [])
        if len(ws) < 2:
            if ws:
                # 单个词也以词时间为准（seg 的起止可能被后面的静音拉长）
                txt = _clean_text(seg.text or ws[0].word or "")
                if txt:
                    s0, e0 = float(ws[0].start), float(ws[0].end)
                    out.append(Segment(s0, max(e0, s0 + 0.2), txt, ws))
            else:
                out.append(seg)
            continue
        groups: list[list] = []
        cur = [ws[0]]
        for w in ws[1:]:
            if float(w.start) - float(cur[-1].end) > max_gap:
                groups.append(cur)
                cur = [w]
            else:
                cur.append(w)
        groups.append(cur)
        for g in groups:
            txt = _clean_text(_join(g))
            if not txt:
                continue
            s0, e0 = float(g[0].start), float(g[-1].end)
            out.append(Segment(s0, max(e0, s0 + 0.2), txt, g))
    return out


def _is_repeat_noise(txt: str) -> bool:
    """几乎整条都在重复同一短单元（「一一一一一」「一个 一个 一个」
    「远处远处远处…」）→ 噪声上的重复幻觉，丢弃。

    单字重复要 ≥5 次（「好好好」这类真实口语不误删）；2-4 字单元重复 ≥3 次
    且覆盖全文 ≥70% 才算。
    """
    s = re.sub(r"[\s,，.。!！?？、;；]+", "", txt or "")
    n = len(s)
    if n < 3:
        return False
    for u in range(1, min(4, n) + 1):
        for st in range(0, min(u, n - u + 1)):
            unit = s[st:st + u]
            if not unit:
                continue
            j = st
            cnt = 0
            while j + u <= n and s[j:j + u] == unit:
                cnt += 1
                j += u
            cov = cnt * u
            if cov < 0.7 * n:
                continue
            if u == 1 and cnt >= 5:
                return True
            if u >= 2 and cnt >= 3:
                return True
    return False


def resegment_by_gap(segments: list[Segment],
                     max_span: float = 10.0,
                     max_gap: float = 1.0) -> list[Segment]:
    """把识别结果整理成「时间可信的字幕片段」。

    - 正常句（跨度 ≤ max_span）：保留 segment 自身的起止，丢掉词级时间。
      faster-whisper 的词时间在中文跑步录音里经常错位（句中某词被标到
      几秒之后），沿用词时间去切句会把一句话切成「跑」「5」「组吧」这类
      碎条；交给 refine 按字数/时间比例切更稳。
    - 跨大段静音的长段（如 606s→1224s，十几分钟一条）：按词间静音拆回
      各自真实的语音段（词时间在这类段里是准的）。
    """
    out: list[Segment] = []
    for seg in segments:
        if seg.end - seg.start <= max_span:
            out.append(Segment(seg.start, seg.end, seg.text))
            continue
        for p in split_by_word_gaps([seg], max_gap=max_gap):
            out.append(Segment(p.start, p.end, p.text))
    return out


def _split_segment(seg, max_dur: float, max_chars: int) -> list[Segment]:
    """把一条过长/过长的识别结果切成多条。优先用词级时间，失败则按时间均分。"""
    words = list(getattr(seg, "words", None) or [])
    out: list[Segment] = []

    if len(words) >= 2:
        cur: list = []
        for w in words:
            cur.append(w)
            txt = _join(cur)
            dur = cur[-1].end - cur[0].start
            over_time = dur >= max_dur
            over_chars = len(txt) >= max_chars
            if over_time or over_chars:
                # 尽量在标点处断开
                cut = len(cur)
                for j in range(len(cur) - 1, max(0, len(cur) // 2) - 1, -1):
                    t = _join(cur[:j + 1])
                    if t and t[-1] in _PUNCT:
                        cut = j + 1
                        break
                if cut <= 1:
                    cut = len(cur)
                piece, cur = cur[:cut], cur[cut:]
                s = _join(piece)
                if s:
                    out.append(Segment(piece[0].start, piece[-1].end, s))
        if cur:
            s = _join(cur)
            if s:
                out.append(Segment(cur[0].start, cur[-1].end, s))
        return out

    # 无词级时间：按时间均分
    dur = seg.end - seg.start
    if dur <= max_dur * 1.2:
        return [seg]
    n = max(2, int(math.ceil(dur / max_dur)))
    txt = seg.text
    per = max(1, int(math.ceil(len(txt) / n)))
    chunks = [txt[i:i + per] for i in range(0, len(txt), per)] or [txt]
    step = dur / len(chunks)
    return [Segment(seg.start + i * step, seg.start + (i + 1) * step, c)
            for i, c in enumerate(chunks)]


def refine(segments: list[Segment], max_dur: float = 6.0, max_chars: int = 18,
           merge_short: float = 0.8, duration: float = 0.0,
           hard_max: float | None = None) -> list[Segment]:
    """切长句 → 合并过短 → 裁剪到视频时长 → 去重叠 → 单条时长硬上限。"""
    if hard_max is None:
        hard_max = max(max_dur * 2.0, 8.0)
    out: list[Segment] = []
    for seg in segments:
        txt = (seg.text or "").strip()
        if not txt:
            continue
        d = seg.end - seg.start
        if d > max_dur or len(txt) > max_chars * 1.6:
            out.extend(_split_segment(seg, max_dur, max_chars))
        else:
            out.append(Segment(seg.start, seg.end, txt))

    # 合并过短
    merged: list[Segment] = []
    for s in out:
        if merged and (s.start - merged[-1].end) < 0.25 and \
                (s.end - merged[-1].start) < merge_short:
            prev = merged[-1]
            merged[-1] = Segment(prev.start, s.end, (prev.text + s.text).strip())
        else:
            merged.append(s)

    # 裁剪 + 去重叠 + 时长硬上限（任何一条都不允许跨分钟挂着）
    final: list[Segment] = []
    for s in merged:
        a = max(0.0, s.start)
        b = max(a + 0.2, s.end)
        if duration and a >= duration:
            continue
        if duration:
            b = min(b, duration)
        if b - a > hard_max:
            b = a + hard_max
        if final and a < final[-1].end:
            a = final[-1].end
            if b - a < 0.2:
                continue
        if b <= a:
            continue
        final.append(Segment(a, b, s.text))
    return final


# ------------------------------------------------------------------ CUDA
def _ensure_cuda_dlls():
    """把 nvidia-* pip 包里的 CUDA 运行库（cublas/cudnn…）加入 DLL 搜索路径。

    只改 PATH 不够：Windows 的 LoadLibrary 对「延迟加载」的 cublas 还会按
    add_dll_directory 的目录找；缺 cublas64_12.dll 时模型能加载成功，但在
    第一次 encode 时才抛 RuntimeError。
    """
    import glob
    import site
    import sys
    bases: list[str] = []
    try:
        bases += list(site.getsitepackages())
    except AttributeError:
        bases.append(site.getusersitepackages())
    # 通过 PYTHONPATH 挂进来的虚拟环境 site-packages 不在 getsitepackages() 里
    bases += [p for p in sys.path if p and os.path.isdir(p)]
    for base in dict.fromkeys(bases):
        for dll_dir in sorted(glob.glob(os.path.join(base, "nvidia", "*", "bin"))):
            if not os.path.isdir(dll_dir):
                continue
            paths = os.environ.get("PATH", "").split(os.pathsep)
            if dll_dir not in paths:
                os.environ["PATH"] = dll_dir + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                try:
                    os.add_dll_directory(dll_dir)
                except OSError:
                    pass


_ACCEL_CACHE: dict | None = None


def _gpu_name() -> str:
    """尽力获取 NVIDIA 显卡型号与显存（仅用于界面提示；失败返回空串）。"""
    try:
        kw = {}
        if os.name == "nt":
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW",
                                          0x08000000)
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2, **kw)
        if r.returncode == 0 and (r.stdout or "").strip():
            parts = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
            name = parts[0]
            if len(parts) > 1:
                try:
                    name += f" · {int(float(parts[1])) // 1024} GB"
                except ValueError:
                    pass
            return name
    except Exception:  # noqa: BLE001
        pass
    return ""


def detect_accel(force: bool = False) -> dict:
    """检测字幕（faster-whisper / CTranslate2）实际可用的加速设备。

    faster-whisper 在 Windows / Linux 上只有 NVIDIA CUDA 能加速：
    AMD / Intel 显卡或纯 CPU 机器都会走 CPU int8（功能正常，但 large-v3
    在 CPU 上很慢），界面据此提示换 small / medium，转写时也不再白试两次
    CUDA 加载。结果在进程内缓存。

    返回 {"device": "cuda"|"cpu", "cuda": bool, "cuda_devices": int,
          "gpu": str, "reason": str}。
    """
    global _ACCEL_CACHE
    if _ACCEL_CACHE is not None and not force:
        return _ACCEL_CACHE
    n = 0
    reason = ""
    try:
        import ctranslate2
        n = int(ctranslate2.get_cuda_device_count())
        if n <= 0:
            reason = "未检测到 NVIDIA CUDA 显卡"
    except Exception as e:  # noqa: BLE001
        reason = f"无法检测 CUDA 设备（{e}）"
    gpu = _gpu_name() if n > 0 else ""
    _ACCEL_CACHE = {
        "device": "cuda" if n > 0 else "cpu",
        "cuda": n > 0,
        "cuda_devices": n,
        "gpu": gpu,
        "reason": reason,
    }
    return _ACCEL_CACHE


def default_models_dir() -> Path:
    """模型缓存目录（与 WhisperModel(download_root=...) 的布局一致）。"""
    p = os.environ.get("FIT_OVERLAY_MODELS") or str(
        Path(__file__).resolve().parents[2] / "models")
    return Path(p)


def model_cache_dir(name: str, models_dir: str | Path | None = None) -> Path:
    """模型在缓存中的目录，例如 models/models--Systran--faster-whisper-large-v3。"""
    base = Path(models_dir) if models_dir else default_models_dir()
    repo = name if "/" in name else f"Systran/faster-whisper-{name}"
    return base / ("models--" + repo.replace("/", "--"))


def is_model_downloaded(name: str, models_dir: str | Path | None = None) -> bool:
    """是否已下载好（快照里有 model.bin 即视为可用）。"""
    d = model_cache_dir(name, models_dir)
    if not d.is_dir():
        return False
    for p in d.rglob("model.bin"):
        if p.stat().st_size > 1024 * 1024:      # 跳过未完成的占位/空文件
            return True
    return False


def fetch_model(name: str, models_dir: str | Path | None = None,
                progress_cb=None) -> Path:
    """预下载模型（不加载），返回快照目录；供 GUI「预下载」与命令行使用。"""
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    base = Path(models_dir) if models_dir else default_models_dir()
    base.mkdir(parents=True, exist_ok=True)
    if progress_cb:
        progress_cb(f"下载 {name} …（{os.environ['HF_ENDPOINT']}）")
    from huggingface_hub import snapshot_download
    repo = name if "/" in name else f"Systran/faster-whisper-{name}"
    path = snapshot_download(
        repo, cache_dir=str(base),
        allow_patterns=["config.json", "preprocessor_config.json", "model.bin",
                        "tokenizer.json", "vocabulary.*"])
    if progress_cb:
        size = sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file())
        progress_cb(f"{name} 下载完成（{size / 2**30:.2f} GB）")
    return Path(path)


def transcribe(video: str | Path, out_prefix: str | Path, model: str = "large-v3",
               language: str = "zh", shift: float = 0.0, ff: FFmpeg | None = None,
               device: str = "auto", beam_size: int = 5,
               initial_prompt: str | None = None,
               models_dir: str | Path | None = None,
               progress_cb=None, max_duration: float = 6.0, max_line: int = 18,
               merge_short: float = 0.8, use_vad: bool = True,
               bom: bool = True, denoise: bool = False,
               vad_threshold: float = 0.35,
               need_ass: bool = False) -> tuple[Path | None, Path | None, list[Segment]]:
    """转写视频语音 → (srt, ass 或 None, segments)。

    默认只写一个 SRT（剪映「文本→导入字幕」用它，带 BOM 不乱码），
    不再额外产 ASS。need_ass=True 才写 ASS，仅用于合成时烧录字幕。
    若一段都没识别出来，返回 (None, None, [])，**不生成空字幕文件**。

    降噪默认关闭：实测对跑步机位风噪录音，afftdn 降噪反而降低识别率
    （avg_logprob 变差、文字更易糊），直接送原始 16k 单声道准确率最高。
    denoise=True 时才做高通 + FFT 降噪。
    """
    ff = ff or FFmpeg()
    video = str(video)
    out_prefix = Path(out_prefix)
    out_prefix.parent.mkdir(parents=True, exist_ok=True)

    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

    if models_dir is None:
        models_dir = os.environ.get("FIT_OVERLAY_MODELS") or str(
            Path(__file__).resolve().parents[2] / "models")
    Path(models_dir).mkdir(parents=True, exist_ok=True)

    # 1) 抽音频（严格按视频时间轴，不裁剪 → 时间轴天然对齐）。
    #    风噪集中在低频，高通 + FFT 降噪后再送 Whisper。
    if progress_cb:
        progress_cb("抽取音频 …")
    wav = out_prefix.with_name(out_prefix.name + ".16k.wav")
    if not ff.probe(video).has_audio:
        raise RuntimeError(f"视频中没有音频流: {video}")
    af = "highpass=f=80,afftdn=nf=-25" if denoise else None
    ff.extract_audio(video, wav, sr=16000, af=af)
    meta = ff.probe(video)
    duration = float(meta.duration or 0.0)

    # 2) 加载模型
    if progress_cb:
        progress_cb(f"加载 Whisper {model} 模型 …")
    _ensure_cuda_dlls()
    from faster_whisper import WhisperModel

    def _load(dev, ct):
        return WhisperModel(model, device=dev, compute_type=ct,
                            download_root=str(models_dir))

    # 没有 NVIDIA 显卡（AMD / Intel / 纯 CPU）时直接 CPU int8，不再白试两次
    # CUDA 加载（每次都要等驱动报错）；显式 device="cuda" 时仍按请求尝试。
    accel = detect_accel()
    if device in ("auto", "", None) and not accel.get("cuda"):
        if progress_cb:
            progress_cb(f"{accel.get('reason') or '未检测到 NVIDIA 显卡'} → "
                        f"CPU 识别（{model} 较慢，建议改用 medium / small）")
        m = _load("cpu", "int8")
        dev_used = "cpu/int8"
    else:
        try:
            m = _load("cuda", "float16")
            dev_used = "cuda/float16"
        except Exception as e:
            msg = str(e).lower()
            if any(k in msg for k in ("proxy", "connection", "network", "gateway",
                                      "timeout", "resolve", "download", "http")):
                raise RuntimeError(
                    f"Whisper 模型下载失败（{e}）。\n"
                    "国内网络可设置 HF_ENDPOINT=https://hf-mirror.com，"
                    "或先手动下载模型到 models/ 目录。")
            try:
                m = _load("cuda", "int8")
                dev_used = "cuda/int8"
            except Exception:
                if progress_cb:
                    progress_cb("显卡不可用 → 回退 CPU 识别 …")
                m = _load("cpu", "int8")
                dev_used = "cpu/int8"

    # 3) 解码音频
    if progress_cb:
        progress_cb(f"转写中（{dev_used}）…")
    import numpy as np
    r = ff.run_raw(["-hide_banner", "-loglevel", "error", "-i", str(wav),
                    "-f", "f32le", "-ac", "1", "-ar", "16000", "-"])
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError(f"音频解码失败:\n{r.stderr[-1000:]}")
    audio = np.frombuffer(r.stdout, dtype=np.float32).copy()
    audio_len = len(audio) / 16000.0

    kwargs = dict(
        language=None if language in ("auto", "", None) else language,
        beam_size=beam_size,
        word_timestamps=True,
        condition_on_previous_text=False,   # 防止重复续写导致长时间同一句
        no_speech_threshold=0.55,
        # 不用高温回退：temperature>0 是随机采样，同一视频两次识别结果会不一样，
        # 噪声段还容易采样出「闲杂词」；temperature=0 + beam search 确定性且更准，
        # 真出来重复循环的幻觉由 _keep(compression_ratio) 与 _is_repeat_noise 过滤。
        temperature=[0.0],
        vad_filter=bool(use_vad),
    )
    if use_vad:
        kwargs["vad_parameters"] = dict(
            min_silence_duration_ms=350, speech_pad_ms=120,
            threshold=float(vad_threshold))
    if initial_prompt:
        kwargs["initial_prompt"] = initial_prompt

    def _keep(seg) -> bool:
        """置信度过滤：把风噪/呼吸声上的幻觉条目直接丢掉。

        faster-whisper 的Segment带有 no_speech_prob / avg_logprob /
        compression_ratio；同时命中「很可能没语音」与「识别质量差」
        的段落几乎都是噪声幻觉，宁可丢掉也不让字幕乱飘。
        """
        nsp = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
        lp = float(getattr(seg, "avg_logprob", 0.0) or 0.0)
        cr = float(getattr(seg, "compression_ratio", 1.0) or 1.0)
        if nsp > 0.5 and lp < -0.5:
            return False
        if lp < -1.1:
            return False
        if cr > 2.6:
            return False
        return True

    raw: list[Segment] = []
    n_drop = 0

    def _collect(model_obj):
        seg_iter, info = model_obj.transcribe(audio, **kwargs)
        return list(seg_iter), info

    try:
        all_segs, info = _collect(m)
    except Exception as exc:  # noqa: BLE001
        msg = str(exc).lower()
        # 模型能加载（cudnn 自带了）但 cublas64_12.dll 等运行库缺失时，
        # 第一次 encode 才抛错 —— 回退 CPU int8，别让整次转写崩掉。
        if dev_used.startswith("cuda") and any(
                k in msg for k in ("cublas", "cudnn", "cuda", "library", "dll",
                                   "out of memory", "no kernel image")):
            if progress_cb:
                progress_cb(f"显卡推理不可用（{exc}）→ 回退 CPU 识别 …")
            m = _load("cpu", "int8")
            dev_used = "cpu/int8"
            all_segs, info = _collect(m)
        else:
            raise

    for seg in all_segs:
        if not _keep(seg):
            n_drop += 1
            continue
        txt = _clean_text(seg.text)
        if not txt:
            continue
        if _is_repeat_noise(txt):       # 噪声上重复出来的无意义幻觉
            n_drop += 1
            continue
        ws = [SimpleNamespace(start=float(w.start), end=float(w.end), word=w.word)
              for w in (getattr(seg, "words", None) or [])]
        raw.append(Segment(float(seg.start), float(seg.end), txt, ws))

    # 3.5) 按词间静音拆开「被 VAD 拼接合并的长段」（否则会横跨十几分钟），
    #      并把正常句的词时间丢掉，避免坏词时间把整句切碎
    raw = resegment_by_gap(raw, max_span=max(max_duration * 2.0, 10.0))

    # 4) 后处理：切长句 / 合并 / 裁剪
    segs = refine(raw, max_dur=max_duration, max_chars=max_line,
                  merge_short=merge_short,
                  duration=max(duration, audio_len))
    if progress_cb:
        extra = f"，过滤噪声幻觉 {n_drop} 条" if n_drop else ""
        if segs:
            progress_cb(f"识别完成：{len(raw)} 条 → 整理为 {len(segs)} 条{extra}")
        else:
            progress_cb(f"未识别到语音（0 条{extra}），不生成字幕文件")

    # 一段字幕都没识别出来（纯脚步声/风噪/无人声）：不写任何空字幕文件。
    # 同时删掉同名的旧 .srt/.ass，避免剪映误导入上次运行留下的过期字幕。
    if not segs:
        for ext in (".srt", ".ass"):
            try:
                out_prefix.with_suffix(ext).unlink(missing_ok=True)
            except Exception:
                pass
        try:
            wav.unlink(missing_ok=True)
        except Exception:
            pass
        return None, None, []

    srt = write_srt(segs, out_prefix.with_suffix(".srt"), shift=shift, bom=bom)
    ass = None
    if need_ass:            # 只有要烧录进视频时才需要 ASS
        ass = write_ass(segs, out_prefix.with_suffix(".ass"), shift=shift,
                        video_height=meta.height or 1080,
                        video_width=meta.width or 1920)
    try:
        wav.unlink(missing_ok=True)
    except Exception:
        pass
    return srt, ass, segs
