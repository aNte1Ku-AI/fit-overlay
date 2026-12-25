"""自检：跨设备视频兼容（DJI / 影石 Insta360 / 相机 / 手机 通用）。

覆盖：
  A. 视频后缀白名单与文件对话框过滤器
  B. 文件名拍摄时间识别 + 时区纠正（含标签容器说不清本地/UTC 的设备）
  C. 旋转元数据（手机竖拍）→ 显示宽高换算 + 抽帧转正
  D. 常见容器/编码探测（mp4/mov/m4v/mkv/ts/m2ts/avi/webm/3gp 等，缺编码器自动跳过）
  E. 竖屏 ASS 字幕坐标系与字号（不再被拉伸变形）
  F. 竖屏手机视频端到端：透明图层尺寸正确 + 合成成品不横过来

用法（Git Bash）：
  QT_QPA_PLATFORM=offscreen PYTHONPATH=".../site-packages;.../src" python tests/_device_compat_check.py
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay.ffutil import (FFmpeg, VIDEO_EXTS, VIDEO_FILTER,  # noqa: E402
                                filename_time)
from fit_overlay.layout_model import default_layout, new_widget  # noqa: E402
from fit_overlay.subtitles import Segment, write_ass  # noqa: E402

FAIL = []
TMP = PROJECT / "tests" / "_tmp_device_compat"


def ok(cond: bool, msg: str):
    print(("  OK    " if cond else "  FAIL  ") + msg)
    if not cond:
        FAIL.append(msg)


def run(exe: str, args: list) -> subprocess.CompletedProcess:
    return subprocess.run([exe, "-y", "-hide_banner", "-loglevel", "error"] + args,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def gen_base(ff: FFmpeg, path: Path, *, w: int = 320, h: int = 180,
             dur: float = 1.0, meta: str | None = "2026-11-12T12:00:10Z") -> bool:
    args = ["-f", "lavfi", "-i", f"testsrc=size={w}x{h}:rate=25:duration={dur}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"]
    if meta:
        args += ["-metadata", f"creation_time={meta}"]
    r = run(ff.exe, args + [str(path)])
    return r.returncode == 0 and path.exists()


def main() -> int:
    print("A. 视频格式清单与界面过滤器")
    for ext in (".mp4", ".mov", ".m4v", ".mkv", ".avi", ".mts", ".m2ts", ".ts",
                ".3gp", ".webm", ".wmv", ".flv", ".mpg", ".mpeg"):
        ok(ext in VIDEO_EXTS, f"VIDEO_EXTS 含 {ext}")
    ok(all(("*" + e) in VIDEO_FILTER for e in VIDEO_EXTS), "对话框过滤器覆盖全部后缀")
    from fit_overlay.qtui import _VIDEO_EXTS
    ok(tuple(_VIDEO_EXTS) == tuple(VIDEO_EXTS), "GUI 与 ffutil 共用同一份 VIDEO_EXTS")

    print("B. 文件名时间识别（本地时区理解）")
    local_off = datetime.now().astimezone().utcoffset()
    cases = [
        ("DJI_20261112200009_0011_D.MP4", (2026, 11, 12, 20, 0, 9)),
        ("VID_20261112_200009_00_001.mp4", (2026, 11, 12, 20, 0, 9)),   # 影石/安卓
        ("VID_20261112_200009.mp4", (2026, 11, 12, 20, 0, 9)),
        ("IMG_20261112_200009.mp4", (2026, 11, 12, 20, 0, 9)),
        ("IMG20261112200009.mp4", (2026, 11, 12, 20, 0, 9)),
        ("PXL_20261112200009123.mp4", (2026, 11, 12, 20, 0, 9)),        # Pixel 毫秒
        ("2026-11-12 20-00-09.mp4", (2026, 11, 12, 20, 0, 9)),           # 相机/导出命名
    ]
    for name, ymd in cases:
        dt = filename_time(name)
        good = dt is not None and dt.replace(tzinfo=None) == datetime(*ymd) \
            and dt.utcoffset() == local_off
        ok(good, f"识别 {name} → {dt}")
    ok(filename_time("DJI_20261399250000_0001_D.MP4") is None, "非法月/日/时不误识别")
    ok(filename_time("GH010123.MP4") is None, "无日期编号（GoPro 旧命名）返回 None")
    ok(filename_time("MVI_1234.MOV") is None, "无日期相机命名返回 None")

    TMP.mkdir(parents=True, exist_ok=True)
    ff = FFmpeg()
    src = TMP / "base.mp4"
    made = gen_base(ff, src)
    ok(made, "合成基准测试视频（h264 + aac + creation_time）")
    if not made:
        print(f"\n失败项：{len(FAIL)}")
        return 1

    print("C. 容器时间：DJI 一致 / 本地钟面被当 UTC 时用文件名纠正")
    dji = TMP / "DJI_20261112200009_0011_D.MP4"
    shutil.copyfile(src, dji)
    m = ff.probe(dji)
    ok(m.creation_source == "metadata", f"DJI 元数据与文件名一致时保留元数据（{m.creation_source}）")
    ok(m.creation_time is not None
       and abs((m.creation_time - datetime(2026, 11, 12, 12, 0, 10, tzinfo=timezone.utc))
               .total_seconds()) <= 2,
       f"DJI 拍摄时刻 = UTC 12:00:10（{m.creation_time}）")
    ok(m.has_audio and m.width == 320 and m.height == 180 and abs(m.fps - 25) < 0.1,
       f"音频/宽高/帧率解析：{m.width}x{m.height} {m.fps}fps audio={m.has_audio}")

    if local_off and local_off != timedelta(0):
        # 容器把本地 20:00:10 直接当 UTC 存（很多安卓/相机），文件名是本地 20:00:09
        wrong = TMP / "VID_20261112200010.mp4"
        r = run(ff.exe, ["-i", str(src), "-c", "copy",
                         "-metadata", "creation_time=2026-11-12T20:00:10Z", str(wrong)])
        ok(r.returncode == 0, "合成「本地时间误写为 UTC」样本")
        mw = ff.probe(wrong)
        want = filename_time(wrong)
        ok(mw.creation_source == "filename"
           and mw.creation_time is not None and want is not None
           and abs(mw.creation_time.timestamp() - want.timestamp()) <= 2,
           f"按文件名纠正时区：{mw.creation_time}（来源 {mw.creation_source}）")
    else:
        print("  SKIP  当前时区为 UTC，时区纠正场景不适用")

    # 无容器拍摄时间：avi + 带日期文件名 → 文件名兜底
    avi = TMP / "VID_20261112_200009.avi"
    r = run(ff.exe, ["-i", str(src), "-c:v", "mpeg4", "-q:v", "4", "-an",
                     "-map_metadata", "-1", str(avi)])
    if r.returncode == 0 and avi.exists():
        ma = ff.probe(avi)
        ok(ma.creation_source == "filename"
           and ma.creation_time is not None
           and ma.creation_time.replace(tzinfo=None) == datetime(2026, 11, 12, 20, 0, 9),
           f"无元数据容器按文件名兜底：{ma.creation_time} / {ma.creation_source}")
        ok(ma.duration > 0.5 and ma.width == 320 and ma.height == 180,
           f"AVI 探测：{ma.width}x{ma.height} {ma.duration:.2f}s")
    else:
        print("  SKIP  ffmpeg 无法编码 AVI 测试样本")

    print("D. 旋转元数据（手机竖拍）与抽帧转正")
    rot_results = {}
    for deg, want_wh in ((90, (180, 320)), (270, (180, 320)), (180, (320, 180))):
        p = TMP / f"rot{deg}.mp4"
        r = run(ff.exe, ["-display_rotation", str(deg), "-i", str(src),
                         "-c", "copy", str(p)])
        if r.returncode != 0 or not p.exists():
            print(f"  SKIP  ffmpeg 版本不支持 -display_rotation {deg}")
            continue
        mr = ff.probe(p)
        ok(mr.rotation == deg, f"读取旋转角 {deg}°（实际 {mr.rotation}）")
        ok((mr.width, mr.height) == want_wh,
           f"旋转 {deg}° 显示宽高 = {want_wh}（实际 {mr.width}x{mr.height}）")
        fp = TMP / f"rot{deg}_frame.png"
        try:
            ff.extract_frame(p, 0.2, fp, width=mr.width)
            from PIL import Image
            with Image.open(fp) as im:
                fw, fh = im.size
            ok((fw, fh) == want_wh, f"抽帧输出按转正方向 {want_wh}（实际 {fw}x{fh}）")
            rot_results[deg] = p
        except Exception as e:  # noqa: BLE001
            ok(False, f"旋转 {deg}° 抽帧失败：{e}")

    print("E. 常见容器探测（缺编码器自动跳过）")
    containers = [
        ("c.mov", ["-i", str(src), "-c", "copy"]),
        ("c.m4v", ["-i", str(src), "-c", "copy"]),
        ("c.mkv", ["-i", str(src), "-c", "copy"]),
        ("c.ts", ["-i", str(src), "-c", "copy", "-f", "mpegts"]),
        ("c.m2ts", ["-i", str(src), "-c", "copy", "-f", "mpegts"]),
        ("c.webm", ["-i", str(src), "-c:v", "libvpx-vp9", "-b:v", "200k",
                    "-c:a", "libopus", "-shortest"]),
        ("c.3gp", ["-i", str(src), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-ar", "8000", "-ac", "1", "-s", "176x144"]),
    ]
    for name, args in containers:
        out = TMP / name
        r = run(ff.exe, args + [str(out)])
        if r.returncode != 0 or not out.exists():
            print(f"  SKIP  {name}：当前 ffmpeg 编码/封装不可用")
            continue
        try:
            mc = ff.probe(out)
            good = mc.width > 0 and mc.height > 0 and 0.5 < mc.duration < 3.0
            ok(good, f"{name}: {mc.width}x{mc.height} {mc.duration:.2f}s {mc.fps:.0f}fps")
            fp = TMP / f"frame_{name}.png"
            ff.extract_frame(out, 0.2, fp)
            ok(fp.exists() and fp.stat().st_size > 1000, f"{name} 抽帧成功")
        except Exception as e:  # noqa: BLE001
            ok(False, f"{name} 探测/抽帧失败：{e}")

    print("F. 字幕 ASS 坐标系（横屏 / 竖屏手机）")
    for w, h in ((1920, 1080), (1080, 1920), (3840, 2160)):
        ap = TMP / f"sub_{w}x{h}.ass"
        write_ass([Segment(0.0, 1.0, "中文字幕测试")], ap,
                  video_width=w, video_height=h)
        txt = ap.read_text(encoding="utf-8")
        base = min(w, h)
        fs = max(28, round(base / 22))
        good = f"PlayResX: {w}" in txt and f"PlayResY: {h}" in txt \
            and f"Style: Default,Microsoft YaHei,{fs}," in txt
        ok(good, f"{w}x{h}：PlayResX {w} / 字号 {fs}（不再拉伸）")

    print("G. 竖屏手机视频端到端（旋转 90° 的 320x180 源 → 180x320 图层/成片）")
    portrait = rot_results.get(90)
    if portrait is None:
        print("  SKIP  无旋转测试样本")
    else:
        proj = TMP / "proj"
        shutil.rmtree(proj, ignore_errors=True)
        proj.mkdir(parents=True)
        layout = default_layout()
        layout["widgets"] = [new_widget("datetime", 0.06, 0.06)]
        layout["progress"]["enabled"] = False
        layout["output"]["single_layer"] = True
        layout["output"]["preview_clip"] = False
        opts = {"do_overlay": True, "do_progress": False, "do_subs": False,
                "do_composite": False, "single_layer": True, "fps": 1.0,
                "codec": "qtrle", "clean_frames": True, "write_notes": False}
        logs: list[str] = []
        try:
            res = run_pipeline_local(proj, portrait, layout, opts, logs)
            mov = res.get("overlay")
            ok(mov is not None and Path(mov).exists(), "竖屏图层 .mov 已生成")
            if mov:
                lm = ff.probe(str(mov))
                ok((lm.width, lm.height) == (180, 320),
                   f"图层画布按竖屏显示尺寸 {lm.width}x{lm.height}（应 180x320）")
            from fit_overlay.composite import composite
            outmp4 = proj / "out" / "merged.mp4"
            composite(portrait, [mov], outmp4, encoder="libx264", duration=1.0)
            cm = ff.probe(str(outmp4))
            ok((cm.width, cm.height) == (180, 320),
               f"合成成品未横过来：{cm.width}x{cm.height}（应 180x320）")
            # 方向也要转对：对比原片自动转正帧与合成帧的右下角（避开左上角验证用挂件）
            fp_in, fp_out = TMP / "cmp_in.png", TMP / "cmp_out.png"
            ff.extract_frame(portrait, 0.0, fp_in)
            ff.extract_frame(outmp4, 0.0, fp_out)
            from PIL import Image
            import numpy as np
            a = np.asarray(Image.open(fp_in).convert("RGB")).astype(int)
            b = np.asarray(Image.open(fp_out).convert("RGB")).astype(int)
            diff = float(np.abs(a[-80:, -60:] - b[-80:, -60:]).mean()) \
                if a.shape == b.shape else 999.0
            ok(diff < 35.0, f"合成后画面方向与原片自动转正一致（右下角像素差 {diff:.1f}）")
        except Exception as e:  # noqa: BLE001
            ok(False, f"竖屏端到端失败：{e}")

    shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n失败项：{len(FAIL)}")
    for line in FAIL:
        print("  -", line)
    return 1 if FAIL else 0


def run_pipeline_local(proj: Path, video: Path, layout: dict, opts: dict, logs: list):
    """延迟导入，避免与 offscreen 环境初始化纠缠。"""
    from fit_overlay.pipeline import run_pipeline
    return run_pipeline(proj, video, None, layout, opts,
                        log=logs.append,
                        prog=lambda *_a: None,
                        should_stop=lambda: False)


if __name__ == "__main__":
    raise SystemExit(main())
