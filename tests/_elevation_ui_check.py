"""离屏自检：海拔变化挂件能在 GUI 里添加 / 编辑 / 删除且不污染用户设置。

  QT_QPA_PLATFORM=offscreen PYTHONPATH=... python tests/_elevation_ui_check.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from PySide6.QtGui import QFont, QFontDatabase          # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox,  # noqa: E402
                               QComboBox, QGroupBox, QSpinBox)

from fit_overlay.qtui import MainWindow                # noqa: E402
from fit_overlay.themes import build_qss, set_current   # noqa: E402


def main():
    app = QApplication([])
    for fp in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"):
        if Path(fp).exists():
            QFontDatabase.addApplicationFont(fp)
    app.setFont(QFont("Microsoft YaHei UI", 9))
    set_current("graphite")
    app.setStyleSheet(build_qss("graphite"))
    w = MainWindow(PROJECT)
    w._save_layout = lambda: None
    w._scan_files = lambda: None
    w._refresh_model_state = lambda: None
    w._schedule_preview = lambda: None       # 没有 FIT，别触发预览渲染
    w.show()
    app.processEvents()

    fails = []
    n0 = len(w.layout["widgets"])
    w._add_widget("elevation")
    app.processEvents()
    if len(w.layout["widgets"]) != n0 + 1:
        fails.append("添加挂件失败")
    spec = w.layout["widgets"][-1]
    print(f"新增挂件：{spec['type']}  opts={spec['opts']}")
    if spec["type"] != "elevation" or spec["opts"].get("x_axis") != "distance":
        fails.append("默认选项不是海拔剖面（按距离）")

    w._build_widget_options(spec["id"])
    app.processEvents()
    groups = [g.title() for g in w.findChildren(QGroupBox)]
    print(f"选项分组：{groups}")
    if "海拔变化剖面" not in groups:
        fails.append("没有专属属性分组")
    spins = w.findChildren(QSpinBox)
    combos = [c for c in w.findChildren(QComboBox)]
    checks = w.findChildren(QCheckBox)
    if not any(s.value() == 700 for s in spins):
        fails.append("宽度控件没显示默认 700")
    if not any({"distance", "time"} <= {c.itemData(i) for i in range(c.count())}
               for c in combos):
        fails.append("横轴下拉缺少 按距离/按时间")
    print(f"控件数：SpinBox={len(spins)} ComboBox={len(combos)} "
          f"QCheckBox={len(checks)}")
    if len(checks) < 5:
        fails.append("开关数量不足")

    # 删除后回到原状态
    w._del_widget()
    app.processEvents()
    if len(w.layout["widgets"]) != n0:
        fails.append("删除挂件失败")
    w.close()
    print("\n失败项：" + ("、".join(fails) if fails else "无"))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
