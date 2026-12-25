# -*- coding: utf-8 -*-
"""临时验证脚本：任务列表子窗口 + 异步加载/预览是否生效（offscreen 截图）。"""
import os
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(r"E:\跑步素材\匹配工具\fit-overlay")
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from fit_overlay import qtui, themes  # noqa: E402

TMP = Path(os.environ.get("TEMP", ".")) / "fo_perf"
TMP.mkdir(parents=True, exist_ok=True)
LONG1 = TMP / ("2026-10-30-虎溪校区环路晨跑第一段超长文件名测试素材-"
               "DJI Osmo Nano FPV 4K60-用于验证表格文字裁剪.mp4")
LONG2 = TMP / ("2026-10-30-大学城北路夜跑第二段再加一个非常非常长的中文文件名-"
               "segment-two-long-name-check.mp4")
import imageio_ffmpeg  # noqa: E402
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
for p in (LONG1, LONG2):
    if not p.exists():
        subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30:duration=2",
                        "-pix_fmt", "yuv420p", str(p)], check=True)

FIT = ROOT / "数据" / "test_run.fit"
OUT_DLG = ROOT / "tests" / "_shot_dialog.png"
OUT_MAIN = ROOT / "tests" / "_shot_main.png"

t0 = time.perf_counter()
app = QApplication(sys.argv)
app.setStyleSheet(themes.build_qss("graphite"))
w = qtui.MainWindow()
t1 = time.perf_counter()
w.resize(1460, 920)
w.show()
print("MainWindow build: %.3fs" % (t1 - t0))


def step1():
    t = time.perf_counter()
    w._add_videos([str(LONG1), str(LONG2)])
    print("add videos (UI thread): %.3fs" % (time.perf_counter() - t))
    w._open_task_dialog()
    QTimer.singleShot(1200, step2)


def step2():
    w._add_data([str(FIT)])
    print("dialog rows:", w._task_dlg.tbl.rowCount(),
          "| selected:", w._task_dlg.selected_rows())
    QTimer.singleShot(2000, step3)


def step3():
    t = time.perf_counter()
    for v in range(0, 20, 2):
        w.preview_t = v / 10.0
        w._update_preview()
    print("20 次时间轴变更（含抽帧派发）: %.3fs" % (time.perf_counter() - t))
    QTimer.singleShot(2200, finish)


def finish():
    print("meta probed:", w.meta is not None,
          "| run parsed:", w.run is not None,
          "| base cached:", len(w._base_cache),
          "| preview items:", len(w._pv_items))
    print("summary:", w.task_summary.text())
    w._task_dlg.grab().save(str(OUT_DLG))
    w.grab().save(str(OUT_MAIN))
    print("shots saved")
    app.quit()


QTimer.singleShot(200, step1)
QTimer.singleShot(15000, app.quit)      # 兜底退出
sys.exit(app.exec())
