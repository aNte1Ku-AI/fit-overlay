# -*- coding: utf-8 -*-
"""生成「只出进度条图层」的效果图（offscreen，不写用户设置）。

验证两件事的视觉结果：
  1) 只出进度条、甚至没配 FIT 时，预览里也能看到进度条（以前一片空白）；
  2) 进度条产物落在 图层/进度条/ 子目录，不再顶替数据图层。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer                    # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase      # noqa: E402
from PySide6.QtWidgets import QApplication          # noqa: E402
from fit_overlay import qtui, themes                 # noqa: E402

cfg = json.loads((ROOT / "layout.json").read_text(encoding="utf-8"))
p = cfg["paths"]
video = Path(p["root"]) / p["video"] / "DJI_20261115075733_0003_D.MP4"
OUT = ROOT / "素材" / "界面_只出进度条.png"

app = QApplication.instance() or QApplication([])
for fp in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"):
    if Path(fp).exists():
        QFontDatabase.addApplicationFont(fp)
app.setFont(QFont("Microsoft YaHei UI", 9))
app.setStyleSheet(themes.build_qss("graphite"))

w = qtui.MainWindow()
w._persist = False
w._save_layout = lambda: None
w.resize(1460, 920)
w.show()


def step1():
    w._add_videos([str(video)])          # 只加视频，故意不配 FIT
    # 快捷模式：只要进度条图层（自动把勾选切成 数据关 / 进度条开）
    idx = next(i for i, (name, _) in enumerate(qtui.GEN_MODES) if "只要进度条" in name)
    w.gen_mode.setCurrentIndex(idx)
    w._update_gen_hint()
    QTimer.singleShot(2500, step2)


def step2():
    w.preview_t = 8.0
    w._update_preview()
    QTimer.singleShot(2500, finish)


def finish():
    items = [it["id"] for it in w._pv_items]
    print("预览图元:", items)
    print("产物提示:", w.gen_hint.text())
    w.grab().save(str(OUT))
    print("已生成", OUT)
    app.quit()


QTimer.singleShot(200, step1)
QTimer.singleShot(20000, app.quit)
sys.exit(app.exec())
