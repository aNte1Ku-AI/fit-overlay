"""离屏检查：不同屏幕分辨率 / 缩放比下窗口是否自动适配、文字是否重叠。

模拟常见设备的「逻辑可用区」（已扣任务栏）：
  1920x1080@100% → 1920x1040   @125% → 1536x816   @150% → 1280x656
  1366x768@100%  → 1366x728            @125% → 1092x588
  2560x1440@150% → 1707x946     Mac 14" 逻辑 → 1512x910
只在 tests/ 下写截图与临时 QSettings，不碰用户真实设置与 layout.json。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, QSettings                # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase             # noqa: E402
from PySide6.QtWidgets import QApplication                 # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
sys.path.insert(0, str(PROJECT / "tests"))

from fit_overlay.qtui import MainWindow                    # noqa: E402
from fit_overlay.themes import build_qss, set_current      # noqa: E402
from _resize_check import overlaps                         # noqa: E402

DEVICES = [
    ("fhd100", 1920, 1040),
    ("fhd125", 1536, 816),
    ("fhd150", 1280, 656),
    ("hd1366", 1366, 728),
    ("hd1366_125", 1092, 588),
    ("qhd150", 1707, 946),
    ("mac14", 1512, 910),
    ("uhd200", 1920, 1040),
]


def main():
    tmp = tempfile.mkdtemp(prefix="fit_adapt_")
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, tmp)
    app = QApplication([])
    for fp in (r"C:/Windows/Fonts/msyh.ttc", r"C:/Windows/Fonts/msyhbd.ttc"):
        if Path(fp).exists():
            QFontDatabase.addApplicationFont(fp)
    app.setFont(QFont("Microsoft YaHei UI", 9))
    set_current("graphite")
    app.setStyleSheet(build_qss("graphite"))

    orig_avail = MainWindow._screen_avail
    bad = 0
    for name, aw, ah in DEVICES:
        MainWindow._screen_avail = lambda self, _r=QRect(0, 0, aw, ah): _r
        w = MainWindow(PROJECT)
        w._save_layout = lambda: None
        w._scan_files = lambda: None
        w._refresh_model_state = lambda: None
        w.show()
        for _ in range(4):
            app.processEvents()
        sz, cols = w.size(), w._split.sizes()
        canvas = (w.canvas.width(), w.canvas.height())
        overflow = sz.width() > aw or sz.height() > ah
        cols_ok = (len(cols) == 3 and cols[0] >= w.left.minimumWidth()
                   and cols[1] >= w.center.minimumWidth()
                   and cols[2] >= w.right.minimumWidth())
        print(f"[{name}] 可用区 {aw}x{ah} → 窗口 {sz.width()}x{sz.height()} "
              f"min={w.minimumWidth()}x{w.minimumHeight()} 三栏={cols} "
              f"画布={canvas[0]}x{canvas[1]} 溢出={overflow} 三栏达标={cols_ok}")
        n = overlaps(w, name)
        if overflow or not cols_ok or n:
            bad += 1
        if name in ("fhd150", "hd1366_125"):
            w.grab().save(str(PROJECT / "tests" / f"resize_adapt_{name}.png"))
        w.close()
        app.processEvents()

    # 旧几何越界（上次在 2560 屏保存）：应被夹回当前屏内
    MainWindow._screen_avail = lambda self: QRect(0, 0, 1092, 588)
    w = MainWindow(PROJECT)
    w._save_layout = lambda: None
    w._scan_files = lambda: None
    w._refresh_model_state = lambda: None
    w.show()
    for _ in range(4):
        app.processEvents()
    ok = w.width() <= 1092 and w.height() <= 588
    print(f"[clamp] 窗口 {w.width()}x{w.height()} ≤ 1092x588: {ok}")
    if not ok:
        bad += 1
    w.close()
    MainWindow._screen_avail = orig_avail
    print(f"\n适配失败项：{bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
