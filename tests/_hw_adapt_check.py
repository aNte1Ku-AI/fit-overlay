"""硬件适配自检：编码器实测/回退、并行进程内存上限、字幕加速检测、
磁盘空间拦截、界面入口。

不依赖具体显卡型号（NVIDIA / AMD / Intel / 纯 CPU 都能跑通）：
  - 真机跑一次 composite（auto 选出的编码器真实可用；显式选不可用编码器也能回退）；
  - 用桩对象模拟「编码器失败 → libx264 重试」；
  - 用假的内存/磁盘数值验证进程数与磁盘拦截。

用法（Git Bash）：
  QT_QPA_PLATFORM=offscreen PYTHONPATH=".../site-packages;.../src" python tests/_hw_adapt_check.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, QSettings                  # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase               # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox     # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay import composite as composite_mod           # noqa: E402
from fit_overlay import encoders                             # noqa: E402
from fit_overlay import mp_render                            # noqa: E402
from fit_overlay import pipeline                             # noqa: E402
from fit_overlay import qtui                                  # noqa: E402
from fit_overlay import subtitles                             # noqa: E402
from fit_overlay.ffutil import FFmpeg                         # noqa: E402
from fit_overlay.layout_model import (default_layout, save_layout,  # noqa: E402
                                      set_paths_root)
from fit_overlay.themes import build_qss, set_current         # noqa: E402

FAILS: list[str] = []


def ok(cond, msg):
    print(("  OK  " if cond else "  FAIL") + "  " + msg)
    if not cond:
        FAILS.append(msg)


class _StubFF:
    """假 ffmpeg：只有 libx264 能成功；h264_nvenc/h264_amf 编译列表里有但执行失败。"""

    def __init__(self, ok_encoders=("libx264",), listed=("h264_nvenc", "h264_amf",
                                                         "h264_qsv", "libx264")):
        self.exe = "stub-ffmpeg"
        self.ok_encoders = tuple(ok_encoders)
        self.listed = tuple(listed)
        self.calls = []

    def has_encoder(self, name):
        return name in self.listed

    def has_filter(self, name):
        return False

    def run(self, args, **kw):
        args = [str(a) for a in args]
        self.calls.append(args)
        enc = args[args.index("-c:v") + 1] if "-c:v" in args else ""
        if enc in self.ok_encoders:
            out = args[-1]
            if out not in ("-", "null"):
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                Path(out).write_bytes(b"fake-video")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="",
                               stderr=f"stub: {enc} open failed")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="fit_hw_"))
    try:
        ff = FFmpeg()
        print("A. 编码器实测与参数")
        encoders.clear_cache()
        for name in ("h264_nvenc", "h264_amf", "h264_qsv", "libx264"):
            args = encoders.video_args(name, 23)
            ok("-c:v" in args and args[args.index("-c:v") + 1] == name,
               f"video_args({name}) 带正确 -c:v")
        amf = encoders.video_args("h264_amf", 23)
        ok("-rc" in amf and "cqp" in amf and "-qp_i" in amf, "AMF 使用 cqp 恒定质量参数")
        qsv = encoders.video_args("h264_qsv", 23)
        ok("-global_quality" in qsv, "QSV 使用 global_quality")
        nv = encoders.video_args("h264_nvenc", 23)
        ok("-cq" in nv and "-b:v" in nv and "-preset" in nv, "NVENC 使用 cq + vbr")
        x264 = encoders.video_args("libx264", 23)
        ok("-crf" in x264, "libx264 使用 crf")

        enc = encoders.pick_encoder(ff, "auto")
        ok(enc in encoders.AUTO_ORDER, f"auto 选出的编码器在候选表内：{enc}")
        ok(encoders.can_encode(ff, enc), f"选中的 {enc} 实测确实可编码")
        ok(encoders.pick_encoder(ff, "auto") == enc, "二次调用结果一致（命中缓存）")
        ok(encoders.pick_encoder(ff, "h264_amf") == "h264_amf",
           "显式指定编码器时原样返回")
        summary = encoders.probe_summary(ff)
        ok(set(summary) == {"h264_nvenc", "h264_amf", "h264_qsv", "libx264"},
           "probe_summary 返回 4 个候选编码器状态")
        ok(summary["libx264"] is True, "libx264 在任意机器上可用")

        print("B. 编码失败自动回退 libx264（桩对象）")
        stub = _StubFF(ok_encoders=("libx264",))
        encoders.clear_cache()
        ok(encoders.pick_encoder(stub, "auto") == "libx264",
           "只有 libx264 能编时 auto 直接选 libx264（不选列表里的 nvenc/amf）")
        out = tmp / "stub_auto.mp4"
        composite_mod.composite("in.mp4", [], out, encoder="auto", ff=stub)
        ok(out.exists(), "auto 路径合成成功")
        enc_calls = [c for c in stub.calls if "-filter_complex" in c]
        ok(len(enc_calls) == 1 and "libx264" in enc_calls[0],
           "auto 只调用一次 libx264 完成合成")

        stub2 = _StubFF(ok_encoders=("libx264",))
        encoders.clear_cache()
        out2 = tmp / "stub_fallback.mp4"
        logs: list[str] = []
        composite_mod.composite("in.mp4", [], out2, encoder="h264_amf",
                                ff=stub2, log=logs.append)
        enc_calls = [c[c.index("-c:v") + 1]
                     for c in stub2.calls if "-filter_complex" in c]
        ok(out2.exists() and enc_calls == ["h264_amf", "libx264"],
           f"显式 h264_amf 失败后自动改用 libx264 重试：{enc_calls}")
        ok(any("自动改用 libx264" in m for m in logs), "回退时写入日志")

        print("C. 真机合成冒烟（auto / 不可用编码器回退）")
        src = tmp / "src.mp4"
        r = ff.run(["-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                    "-i", "testsrc=size=320x180:rate=10:duration=1",
                    "-pix_fmt", "yuv420p", str(src)])
        ok(r.returncode == 0 and src.exists(), "生成 1 秒测试视频")
        real_out = tmp / "real_auto.mp4"
        composite_mod.composite(src, [], real_out, encoder="auto", ff=ff)
        ok(real_out.exists() and real_out.stat().st_size > 1000,
           f"真机 auto 合成成功（{encoders.pick_encoder(ff, 'auto')}）")
        amf_ok = encoders.can_encode(ff, "h264_amf")
        amf_out = tmp / "real_amf.mp4"
        composite_mod.composite(src, [], amf_out, encoder="h264_amf", ff=ff)
        ok(amf_out.exists() and amf_out.stat().st_size > 1000,
           f"显式 h264_amf 合成成功（本机 AMF 可用={amf_ok}，不可用时应已回退）")

        print("D. 并行渲染进程数按内存收缩")
        orig_mem = mp_render.available_memory_bytes
        orig_env = os.environ.pop("FIT_OVERLAY_WORKERS", None)
        try:
            mp_render.available_memory_bytes = lambda: 16 * 2**30
            w16 = mp_render.plan_workers((1920, 1080), 3000)
            mp_render.available_memory_bytes = lambda: 4 * 2**30
            w4 = mp_render.plan_workers((1920, 1080), 3000)
            mp_render.available_memory_bytes = lambda: 1200 * 2**20
            w_low = mp_render.plan_workers((1920, 1080), 3000)
            mp_render.available_memory_bytes = lambda: 0
            w_unknown = mp_render.plan_workers((1920, 1080), 3000)
            mp_render.available_memory_bytes = lambda: 4 * 2**30
            w_4k = mp_render.plan_workers((3840, 2160), 3000)
            w_1080 = mp_render.plan_workers((1920, 1080), 3000)
            ok(1 <= w4 <= w16 <= 12, f"4GB 可用内存 → {w4} 个进程，16GB → {w16} 个")
            ok(w4 < w16, "内存越少并行进程越少")
            ok(w_low == 1, f"可用内存仅 1.2GB → 单进程（{w_low}）")
            ok(w_unknown >= 1, "取不到内存信息时仍能工作（按 CPU 核数）")
            ok(w_4k <= w_1080, f"4K 画布单进程占用更大：4K={w_4k} ≤ 1080p={w_1080}")
            ok(mp_render.plan_workers((1920, 1080), 30) == 1, "帧数 <60 → 单进程")
            ok(mp_render.plan_workers((1920, 1080), 3000, workers=3) == 3,
               "显式 workers 参数优先")
            os.environ["FIT_OVERLAY_WORKERS"] = "2"
            ok(mp_render.plan_workers((1920, 1080), 3000) == 2,
               "环境变量 FIT_OVERLAY_WORKERS 可压低并行数")
            os.environ.pop("FIT_OVERLAY_WORKERS", None)
        finally:
            mp_render.available_memory_bytes = orig_mem
            if orig_env is not None:
                os.environ["FIT_OVERLAY_WORKERS"] = orig_env
        ok(orig_mem() >= 0, "真实 available_memory_bytes 可调用")

        print("E. 字幕加速设备检测")
        subtitles._ACCEL_CACHE = None
        acc = subtitles.detect_accel()
        ok(acc.get("device") in ("cuda", "cpu"), f"device={acc.get('device')}")
        try:
            import ctranslate2
            real_cuda = ctranslate2.get_cuda_device_count() > 0
            ok(bool(acc.get("cuda")) == real_cuda,
               f"检测结果与 ctranslate2 一致（cuda={real_cuda}）")
        except Exception:  # noqa: BLE001
            ok(acc.get("cuda") is False, "无 ctranslate2 时判定为 CPU")
        ok(isinstance(acc.get("reason"), str), "带原因说明（用于界面提示）")

        print("F. 磁盘空间估算与拦截")
        b1 = pipeline.estimate_frame_bytes((1920, 1080), 100)
        b4 = pipeline.estimate_frame_bytes((3840, 2160), 100)
        ok(b1 > 0 and b4 > b1, f"4K 估算大于 1080p（{b1 / 2**20:.1f}MB vs {b4 / 2**20:.1f}MB）")
        ok(pipeline.estimate_frame_bytes((1920, 1080), 0) == 0, "0 帧 → 0 字节")

        proj = tmp / "proj_disk"
        proj.mkdir()
        root = tmp / "素材根"
        lay = default_layout()
        set_paths_root(lay, root)
        save_layout(proj / "layout.json", lay)
        for sub in ("图层", "字幕", "素材"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        video = tmp / "clip.mp4"
        shutil.copyfile(src, video)
        orig_shutil = pipeline.shutil
        logs: list[str] = []
        try:
            pipeline.shutil = SimpleNamespace(disk_usage=lambda p: SimpleNamespace(
                total=10**12, used=10**12 - 1000, free=1000))
            err_txt = ""
            try:
                pipeline.run_pipeline(
                    proj, video, None, lay,
                    {"fps": 5.0, "do_overlay": True, "do_progress": False,
                     "do_subs": False, "do_composite": False, "preview_clip": False,
                     "clean_frames": True},
                    log=logs.append, prog=lambda f, t: None,
                    should_stop=lambda: False)
            except RuntimeError as e:
                err_txt = str(e)
            ok("磁盘空间" in err_txt and "1 fps" in err_txt,
               f"磁盘不足时明确报错并给出 1 fps 建议：{err_txt.splitlines()[0][:40]}…")
            # 空间充足时应通过检查，继续往下走（真渲染 1 秒 5 帧即可走完）
            pipeline.shutil = SimpleNamespace(disk_usage=lambda p: SimpleNamespace(
                total=10**12, used=0, free=10**12))
            logs.clear()
            out = pipeline.run_pipeline(
                proj, video, None, lay,
                {"fps": 1.0, "do_overlay": True, "do_progress": False,
                 "do_subs": False, "do_composite": False, "preview_clip": False,
                 "clean_frames": True},
                log=logs.append, prog=lambda f, t: None,
                should_stop=lambda: False)
            ok(out.get("overlay") is not None and Path(out["overlay"]).exists(),
               "空间充足时正常出图层")
            # 渲染日志告知实际并行进程数（全透明挂件布局 + run=None 可离线跑）
            lay_quiet = default_layout()
            for wd in lay_quiet.get("widgets", []):
                wd["enabled"] = False
            rlogs: list[str] = []
            nfr = mp_render.render_overlay_parallel(
                None, lay_quiet, (160, 90), 0.0, 1.0, 2.0, tmp / "frames",
                log=rlogs.append)
            ok(nfr == 2 and any("进程" in m for m in rlogs),
               f"渲染日志打印并行进程数：{rlogs[:1]}")
        finally:
            pipeline.shutil = orig_shutil

        print("G. 界面入口（离屏，临时 QSettings）")
        ini = tmp / "_settings"
        ini.mkdir()
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(ini))
        app = QApplication.instance() or QApplication([])
        for fp in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"):
            if Path(fp).exists():
                QFontDatabase.addApplicationFont(fp)
        app.setFont(QFont("Microsoft YaHei UI", 9))
        set_current("graphite")
        app.setStyleSheet(build_qss("graphite"))
        orig_avail = qtui.MainWindow._screen_avail
        qtui.MainWindow._screen_avail = lambda self: QRect(0, 0, 1600, 900)
        try:
            proj2 = tmp / "proj_gui"
            proj2.mkdir()
            root2 = tmp / "gui素材"
            lay2 = default_layout()
            set_paths_root(lay2, root2)
            save_layout(proj2 / "layout.json", lay2)
            w = qtui.MainWindow(proj2)
            w._save_layout = lambda: None
            w._refresh_model_state()
            data = [w.out_encoder.itemData(i) for i in range(w.out_encoder.count())]
            ok("auto" in data and "h264_amf" in data and "h264_nvenc" in data
               and "h264_qsv" in data and "libx264" in data,
               f"输出页编码器下拉含全部候选：{data}")
            ok(w.out_encoder.currentData() == "auto", "默认选中 auto")
            ok("加速设备" in w.sub_accel.text() or "CUDA" in w.sub_accel.text()
               or "CPU" in w.sub_accel.text(),
               f"字幕页显示加速设备：{w.sub_accel.text()[:24]}…")
            # 默认 1 fps 不弹确认
            ok(w._confirm_heavy_render() is True, "1 fps 不弹高帧率确认")
            # 选 5 fps + 1 小时长视频 → 应弹确认；模拟用户点「否」/「是」
            idx5 = w.out_fps.findData(5.0)
            w.out_fps.setCurrentIndex(idx5)
            fake = tmp / "long.mp4"
            w.task_list.append({"video": fake, "fit": None, "offset": None})
            w._pair_probe_cache[str(fake.resolve())] = (0.0, None, 3600.0)
            asked = {"n": 0}
            orig_q = qtui.QMessageBox.question

            def _q(*a, **k):
                asked["n"] += 1
                return QMessageBox.No
            qtui.QMessageBox.question = staticmethod(_q)
            try:
                ok(w._confirm_heavy_render() is False and asked["n"] == 1,
                   "5 fps 长视频触发确认，选「否」时放弃生成")

                def _q2(*a, **k):
                    asked["n"] += 1
                    return QMessageBox.Yes
                qtui.QMessageBox.question = staticmethod(_q2)
                ok(w._confirm_heavy_render() is True and asked["n"] == 2,
                   "选「是」时继续生成")
            finally:
                qtui.QMessageBox.question = orig_q
                w.close()
                app.processEvents()
        finally:
            qtui.MainWindow._screen_avail = orig_avail

        print(f"\n失败项：{len(FAILS)}")
        for f in FAILS:
            print("  -", f)
        return 1 if FAILS else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
