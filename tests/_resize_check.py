"""离屏检查：窗口缩放 / 分栏拖动后各面板文字是否重叠。

用法（Git Bash）：
  QT_QPA_PLATFORM=offscreen PYTHONPATH=".../site-packages;.../src" python tests/_resize_check.py
只在 tests/ 下写截图，不碰用户 QSettings / layout.json。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont, QFontDatabase      # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QLabel,  # noqa: E402
                               QPushButton, QScrollArea)

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay.qtui import MainWindow            # noqa: E402
from fit_overlay.themes import build_qss, set_current  # noqa: E402


def overlaps(win, tag):
    """找同窗口内互相覆盖的文字控件（QSS 挤压时会成片出现）。"""
    win.ensurePolished()
    scrolls = win.findChildren(QScrollArea)
    items = []
    for cls in (QLabel, QCheckBox, QPushButton):
        for w in win.findChildren(cls):
            if not w.isVisible() or w.width() <= 2 or w.height() <= 2:
                continue
            if not w.text().strip():
                continue
            r = w.rect()
            r.moveTo(w.mapTo(win, r.topLeft()))
            # 滚动区里没滚到的内容会被裁剪，不能算成「盖在别的控件上」
            for sa in scrolls:
                if sa.isAncestorOf(w):
                    vp = sa.viewport()
                    vr = vp.rect()
                    vr.moveTo(vp.mapTo(win, vr.topLeft()))
                    r = r.intersected(vr)
            if r.width() > 2 and r.height() > 2:
                items.append((type(w).__name__, w.text()[:22], r))
    bad = []
    for i, (t1, s1, r1) in enumerate(items):
        for t2, s2, r2 in items[i + 1:]:
            inter = r1.intersected(r2)
            # 5px 以上的交叠才算，排除 1~2px 的抗锯齿/边距误差
            if inter.width() > 5 and inter.height() > 5:
                bad.append(f"    {t1}「{s1}」 x {t2}「{s2}」"
                           f"  交叠 {inter.width()}x{inter.height()}")
    print(f"  [{tag}] 文字控件 {len(items)} 个，重叠对 {len(bad)}")
    for line in bad[:14]:
        print(line)
    return len(bad)


def main():
    app = QApplication([])
    # offscreen 平台字体库是空的，中文会渲染成方块；手动注册雅黑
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
    w.show()
    app.processEvents()

    cases = [
        (1460, 920, None, "wide_output", 3),
        (1180, 760, None, "min_output", 3),
        (1180, 760, None, "min_widgets", 0),
        (1180, 760, None, "min_subs", 2),
        (1460, 920, None, "wide_event", 4),
        (1180, 760, None, "min_event", 4),
        (1180, 620, None, "short_event", 4),
        (1180, 620, None, "short_output", 3),
        (1180, 760, [280, 420, 320], "narrow_right", 3),
        (1000, 700, [280, 420, 260], "tiny_right", 3),
    ]
    total = 0       # 用户可达尺寸（≥ 程序 minimumSize 1180x760）
    extreme = 0     # 强制突破最小尺寸的极端压测，仅作参考
    for width, height, sizes, name, tab in cases:
        # minimumSize 会挡住更小的窗口；离屏下临时放开以复现极端情况
        w.setMinimumSize(100, 100)
        w.resize(width, height)
        if sizes:
            w._split.setSizes(sizes)
        w.tabs.setCurrentIndex(tab)
        app.processEvents()
        app.processEvents()
        p = PROJECT / "tests" / f"resize_{name}.png"
        w.grab().save(str(p))
        print(f"[截图] {p.name}  {width}x{height}  split={w._split.sizes()}")
        if os.environ.get("GEOM_DEBUG"):
            for ck in (w.ck_overlay, w.ck_progress, w.ck_subs):
                print(f"    {ck.text()[:12]:<14} geo={ck.geometry().getRect()} "
                      f"minHint={ck.minimumSizeHint().height()} "
                      f"hint={ck.sizeHint().height()}")
            print(f"    left={w.left.geometry().getRect()} "
                  f"leftMin={w.left.minimumSizeHint().height()} "
                  f"right={w.right.geometry().getRect()}")
        n = overlaps(w, name)
        if width >= 1180 and height >= 760:
            total += n
        else:
            extreme += n
    w.close()
    print(f"\n可达尺寸（≥1180x760）重叠对：{total}")
    print(f"低于程序最小尺寸的极端压测：{extreme} 对（实际使用中达不到）")
    return 1 if total else 0


if __name__ == "__main__":
    raise SystemExit(main())
