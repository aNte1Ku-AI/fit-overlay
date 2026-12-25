"""自检：片段无字幕生成时不产出空字幕文件；有语音时正常写 SRT/ASS。

用假的 faster_whisper.WhisperModel 注入，不下载模型、不跑真实推理；
视频用 ffmpeg lavfi 现造（黑屏 + 静音 AAC 音轨），验证 transcribe 全链路
（抽音频 → 过滤/整理 → 空结果分支/写文件分支）。
运行：QT_QPA_PLATFORM=offscreen PYTHONPATH=... python tests/_subs_empty_check.py
"""
from __future__ import annotations

import shutil
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TMP = ROOT / "_tmp_subs_empty"
FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
    print(f"  {'OK  ' if cond else 'FAIL'} {msg}")


class _Word:
    def __init__(self, s, e, w):
        self.start, self.end, self.word = s, e, w


class _Seg:
    def __init__(self, s, e, text, words=None):
        self.start, self.end, self.text = s, e, text
        self.words = words or []
        self.no_speech_prob = 0.05
        self.avg_logprob = -0.25
        self.compression_ratio = 1.1


_SCRIPT: dict[str, list] = {"segs": []}


class _FakeModel:
    def __init__(self, *a, **kw):
        pass

    def transcribe(self, audio, **kw):
        return iter(list(_SCRIPT["segs"])), types.SimpleNamespace()


def main() -> int:
    from fit_overlay import subtitles as S
    from fit_overlay.ffutil import FFmpeg

    if TMP.exists():
        shutil.rmtree(TMP)
    TMP.mkdir(parents=True)
    try:
        ff = FFmpeg()
        video = TMP / "clip.mp4"
        r = ff.run([
            "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=black:s=160x90:r=10:d=1",
            "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-shortest", str(video)])
        check(r.returncode == 0 and video.exists(), "生成测试视频（含音轨）")

        fake_mod = types.ModuleType("faster_whisper")
        fake_mod.WhisperModel = _FakeModel
        sys.modules["faster_whisper"] = fake_mod
        S._ensure_cuda_dlls = lambda: None
        S.detect_accel = lambda: {"cuda": False, "reason": "自检假环境"}

        # ---- A. 无语音：0 条有效字幕，不写文件，并清掉旧同名文件 ----
        prefix = TMP / "字幕" / "空片段"
        prefix.parent.mkdir(parents=True)
        old_srt = prefix.with_suffix(".srt")
        old_ass = prefix.with_suffix(".ass")
        old_srt.write_text("旧字幕", encoding="utf-8-sig")
        old_ass.write_text("旧 ASS", encoding="utf-8")
        _SCRIPT["segs"] = []
        msgs: list[str] = []
        srt, ass, segs = S.transcribe(
            video, prefix, model="tiny", device="cpu", use_vad=False,
            need_ass=True, progress_cb=msgs.append)
        check(srt is None and ass is None and segs == [],
              "空结果返回 (None, None, [])")
        check(not prefix.with_suffix(".srt").exists(),
              "不生成 .srt（旧同名 .srt 已清除）")
        check(not prefix.with_suffix(".ass").exists(),
              "不生成 .ass（旧同名 .ass 已清除）")
        check(not any(TMP.rglob("*.16k.wav")), "临时抽音频 wav 已清理")
        check(any("不生成字幕文件" in m for m in msgs),
              "进度提示含「不生成字幕文件」")
        check(not list(prefix.parent.glob("空片段*")),
              "字幕目录下没有任何该片段的空文件")

        # ---- B. 只有噪声幻觉段：全部过滤后同样不写文件 ----
        noise = _Seg(0.0, 0.9, "谢谢观看")
        noise.no_speech_prob = 0.95
        noise.avg_logprob = -0.9
        _SCRIPT["segs"] = [noise]
        prefix2 = TMP / "字幕" / "噪声片段"
        prefix2.parent.mkdir(parents=True, exist_ok=True)
        srt2, ass2, segs2 = S.transcribe(
            video, prefix2, model="tiny", device="cpu", use_vad=False,
            need_ass=True)
        check(srt2 is None and ass2 is None and segs2 == [],
              "幻觉段被过滤后按空结果处理，不写文件")
        check(not prefix2.with_suffix(".srt").exists()
              and not prefix2.with_suffix(".ass").exists(),
              "噪声片段没有 .srt/.ass")

        # ---- C. 有语音：正常写 SRT（带 BOM）与 ASS ----
        good = _Seg(0.1, 0.9, "今天跑了十公里",
                    [_Word(0.1, 0.3, "今天"), _Word(0.3, 0.5, "跑了"),
                     _Word(0.5, 0.7, "十公里")])
        _SCRIPT["segs"] = [good]
        prefix3 = TMP / "字幕" / "有语音"
        prefix3.parent.mkdir(parents=True, exist_ok=True)
        srt3, ass3, segs3 = S.transcribe(
            video, prefix3, model="tiny", device="cpu", use_vad=False,
            need_ass=True)
        check(srt3 is not None and srt3.exists() and len(segs3) >= 1,
              "有语音时正常生成 SRT")
        check(srt3.read_bytes().startswith(b"\xef\xbb\xbf"),
              "SRT 带 UTF-8 BOM")
        check(ass3 is not None and ass3.exists(), "need_ass=True 时生成 ASS")
        txt = srt3.read_text(encoding="utf-8-sig")
        check("今天跑了十公里" in txt, "SRT 内容含识别文本")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)

    print(f"\n{'全部通过' if not FAILS else '失败 ' + str(len(FAILS)) + ' 项'}")
    for f in FAILS:
        print("  -", f)
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
