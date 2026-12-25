"""诊断：真实跑步视频的字幕识别（原始 segment / word 时间戳 + VAD 语音区间）。

用法: python tests/_subs_diag.py [video]
输出: tests/_subs_diag_out.json
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fit_overlay.ffutil import FFmpeg  # noqa: E402
from fit_overlay.subtitles import _ensure_cuda_dlls  # noqa: E402

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

v = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
    r"D:\video\DJI_20261217192025_0002_D.MP4")
out = ROOT / "tests" / "_subs_diag_out.json"
wav = ROOT / "tests" / "_subs_diag.16k.wav"

ff = FFmpeg()
t0 = time.time()
meta = ff.probe(v)
print(f"video dur={meta.duration:.1f}s audio={meta.has_audio}")
if not wav.exists() or wav.stat().st_size < 1000:
    ff.extract_audio(v, wav, sr=16000, af="highpass=f=80,afftdn=nf=-25")
print(f"audio extracted {time.time()-t0:.1f}s, size={wav.stat().st_size}")

import numpy as np  # noqa: E402

r = ff.run_raw(["-hide_banner", "-loglevel", "error", "-i", str(wav),
                "-f", "f32le", "-ac", "1", "-ar", "16000", "-"])
audio = np.frombuffer(r.stdout, dtype=np.float32).copy()
dur = len(audio) / 16000.0
print(f"audio len={dur:.1f}s")

from faster_whisper.vad import VadOptions, get_speech_timestamps  # noqa: E402

t0 = time.time()
vad = get_speech_timestamps(
    audio, VadOptions(threshold=0.35, min_silence_duration_ms=350,
                      speech_pad_ms=120, max_speech_duration_s=30))
print(f"VAD {time.time()-t0:.1f}s -> {len(vad)} speech regions")
vad_sec = [(x["start"] / 16000, x["end"] / 16000) for x in vad]
for a, b in vad_sec[:40]:
    print(f"  vad {a:7.2f} -> {b:7.2f}  ({b-a:.1f}s)")

_ensure_cuda_dlls()
from faster_whisper import WhisperModel  # noqa: E402

t0 = time.time()
m = WhisperModel("large-v3", device="cuda", compute_type="float16",
                 download_root=str(ROOT / "models"))
print(f"model loaded {time.time()-t0:.1f}s")

t0 = time.time()
seg_iter, info = m.transcribe(
    audio, language="zh", beam_size=5, word_timestamps=True,
    condition_on_previous_text=False, no_speech_threshold=0.55,
    temperature=[0.0, 0.2, 0.4, 0.6, 0.8, 1.0], vad_filter=True,
    vad_parameters=dict(min_silence_duration_ms=350, speech_pad_ms=120,
                        threshold=0.35))
segs = []
for s in seg_iter:
    ws = [dict(start=float(w.start), end=float(w.end), word=w.word,
               prob=float(getattr(w, "probability", -1)))
          for w in (s.words or [])]
    segs.append(dict(
        start=float(s.start), end=float(s.end), text=s.text,
        nsp=float(getattr(s, "no_speech_prob", -1)),
        lp=float(getattr(s, "avg_logprob", -99)),
        cr=float(getattr(s, "compression_ratio", -1)),
        words=ws))
    print(f"SEG {s.start:8.2f} -> {s.end:8.2f}  ({s.end-s.start:6.1f}s) "
          f"nsp={getattr(s,'no_speech_prob',-1):.2f} "
          f"lp={getattr(s,'avg_logprob',-99):.2f} "
          f"cr={getattr(s,'compression_ratio',-1):.2f}  {s.text!r} "
          f"[{len(ws)} words]")
print(f"transcribe {time.time()-t0:.1f}s, {len(segs)} raw segments")
out.write_text(json.dumps(dict(dur=dur, vad=vad_sec, segs=segs),
                          ensure_ascii=False, indent=1), encoding="utf-8")
print("saved", out)
