"""离屏自检：无边框标题栏 / 自绘窗口按钮 / 拖动、双击、四边缩放 / 新皮肤。

用法（Git Bash）：
  QT_QPA_PLATFORM=offscreen PYTHONPATH=".../site-packages;.../src" python tests/_chrome_check.py
只在临时目录里写 QSettings，不碰用户设置与 layout.json。
离屏平台不支持系统拖动/缩放（startSystemMove 返回 False），正好覆盖手动兜底路径。
"""
from __future__ import annotations

import ctypes
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSettings, Qt
from PySide6.QtGui import QFont, QFontDatabase, QMouseEvent
from PySide6.QtWidgets import QApplication

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay import qtui                                   # noqa: E402
from fit_overlay.themes import THEME_ORDER, build_qss, set_current  # noqa: E402
from fit_overlay.winchrome import WinButton, apply_workarea_maximize  # noqa: E402

FAILS: list[str] = []


def ok(cond, msg):
    print(("  OK  " if cond else "  FAIL") + "  " + msg)
    if not cond:
        FAILS.append(msg)


def _send(widget, etype, local: QPoint, button=Qt.LeftButton,
          buttons=Qt.LeftButton):
    g = widget.mapToGlobal(local)
    ev = QMouseEvent(etype, QPointF(local), QPointF(g), button, buttons,
                     Qt.NoModifier)
    QApplication.sendEvent(widget, ev)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="fit_chrome_"))
    ini = tmp / "_settings"
    ini.mkdir()
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(ini))
    app = QApplication([])
    for fp in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"):
        if Path(fp).exists():
            QFontDatabase.addApplicationFont(fp)
    app.setFont(QFont("Microsoft YaHei UI", 9))
    set_current("graphite")
    app.setStyleSheet(build_qss("graphite"))

    orig_avail = qtui.MainWindow._screen_avail
    qtui.MainWindow._screen_avail = lambda self: QRect(0, 0, 1920, 1040)
    w = qtui.MainWindow(PROJECT)
    w._save_layout = lambda: None
    w._scan_files = lambda: None
    w._refresh_model_state = lambda: None
    w.resize(1460, 920)
    w.show()
    for _ in range(6):
        app.processEvents()

    # ---------------------------------------------------------- A 无边框与标题栏
    print("A. 无边框窗口与标题栏结构")
    ok(w._chrome.is_frameless(), "窗口带 FramelessWindowHint（无系统标题栏）")
    ok(not (w.windowFlags() & Qt.WindowTitleHint)
       or bool(w.windowFlags() & Qt.FramelessWindowHint),
       "窗口走无边框路径（系统标题栏不绘制）")
    ok(w.topbar.objectName() == "topbar" and w.topbar.height() == 46,
       "自绘标题栏 topbar 高 46px")
    kinds = [w.btn_min.kind(), w.btn_max.kind(), w.btn_close.kind()]
    ok(kinds == ["min", "max", "close"], f"三个窗口按钮齐备：{kinds}")
    ok(all(isinstance(b, WinButton) for b in (w.btn_min, w.btn_max, w.btn_close)),
       "窗口按钮为自绘 WinButton（非 emoji 文本）")
    ok(all(b.toolTip() in ("最小化", "最大化", "关闭")
           for b in (w.btn_min, w.btn_max, w.btn_close)), "窗口按钮带中文 tooltip")
    ok(all(b.testAttribute(Qt.WA_TransparentForMouseEvents)
           for b in w.topbar.findChildren(qtui.QLabel)),
       "标题栏装饰文字不拦截鼠标（可在标题文字上直接拖动）")
    ok(w.topbar.mapTo(w, QPoint(0, 0)).y() == 0 and w.topbar.width() >= w.width() - 2,
       "标题栏贴住窗口顶部并横贯整宽")
    ok(w._body is not None and w._body.geometry().top() == w.topbar.height(),
       "主体内容位于标题栏下方，无系统边框留白")

    # ---------------------------------------------------------- B 双击最大化 / 还原
    print("B. 双击标题栏最大化 / 还原 + 按钮图标同步")
    emitted: list[bool] = []
    w._chrome.maximizedChanged.connect(emitted.append)
    tb_pt = QPoint(500, 23)
    _send(w.topbar, QEvent.MouseButtonDblClick, tb_pt)
    app.processEvents()
    ok(w.isMaximized(), "双击空白标题栏 → 最大化")
    ok(w.btn_max.kind() == "restore", "最大化后按钮图标切为「还原」")
    ok(emitted == [True], f"maximizedChanged 发出 True：{emitted}")
    _send(w.topbar, QEvent.MouseButtonDblClick, QPoint(300, 23))
    app.processEvents()
    ok(not w.isMaximized(), "再次双击 → 还原为普通窗口")
    ok(w.btn_max.kind() == "max" and emitted == [True, False],
       "还原后按钮切回「最大化」且信号同步")

    # ---------------------------------------------------------- C 按钮点击
    print("C. 最小化 / 最大化 / 关闭按钮")
    w.btn_max.click()
    app.processEvents()
    ok(w.isMaximized() and w.btn_max.kind() == "restore", "点击最大化按钮 → 最大化")
    w.btn_max.click()
    app.processEvents()
    ok(not w.isMaximized() and w.btn_max.kind() == "max", "再点 → 还原")
    w.btn_min.click()
    app.processEvents()
    ok(w.isMinimized(), "点击最小化按钮 → 最小化")
    w.showNormal()
    for _ in range(3):
        app.processEvents()
    ok(not w.isMinimized() and not w.isMaximized(), "showNormal 后恢复正常")

    # ---------------------------------------------------------- D 拖动标题栏
    print("D. 拖动标题栏移动窗口（离屏走手动兜底）")
    w.resize(1460, 920)
    for _ in range(3):
        app.processEvents()
    # 先让窗口不贴左上角，拖动后位置才能看出来
    w.move(100, 80)
    for _ in range(3):
        app.processEvents()
    before = w.pos()
    _send(w.topbar, QEvent.MouseButtonPress, tb_pt)
    _send(w.topbar, QEvent.MouseMove, tb_pt + QPoint(60, 30))
    _send(w.topbar, QEvent.MouseButtonRelease, tb_pt + QPoint(60, 30),
          buttons=Qt.NoButton)
    app.processEvents()
    ok(w.pos() == before + QPoint(60, 30),
       f"标题栏拖动 (60,30)：{before} → {w.pos()}")
    # 释放后再移动鼠标不再带动窗口
    _send(w.topbar, QEvent.MouseMove, tb_pt + QPoint(200, 100),
          buttons=Qt.NoButton)
    ok(w.pos() == before + QPoint(60, 30), "释放后移动鼠标窗口不再跟随")

    # ---------------------------------------------------------- E 从最大化拖动还原
    print("E. 最大化状态下拖动标题栏 → 自动还原并跟随")
    w.showMaximized()
    for _ in range(3):
        app.processEvents()
    ok(w.isMaximized(), "前置：已最大化")
    _send(w.topbar, QEvent.MouseButtonPress, QPoint(400, 23))
    app.processEvents()
    ok(not w.isMaximized() and w.btn_max.kind() == "max",
       "在最大化标题栏按下拖动 → 还原为普通窗口")
    geo = w.geometry()
    ok(geo.top() <= 400 and geo.top() >= 0 and geo.left() <= 400 <= geo.right() + 1,
       f"还原后窗口跟手落在光标附近：{geo}")
    _send(w.topbar, QEvent.MouseButtonRelease, QPoint(400, 23),
          buttons=Qt.NoButton)
    for _ in range(3):
        app.processEvents()

    # ---------------------------------------------------------- F 四边缩放与光标
    print("F. 四边缩放（手动兜底）与边缘光标")
    w.setGeometry(150, 100, 1400, 800)
    for _ in range(4):
        app.processEvents()
    body = w._body
    # 左边缘按下 → 向右拖 40px（变窄）
    gp = body.mapToGlobal(QPoint(2, body.height() // 2))
    ok(w._chrome._edges_at(gp) & Qt.LeftEdge, "左边缘 2px 处命中 LeftEdge")
    g0 = w.geometry()
    for et, pos, buttons in (
            (QEvent.MouseButtonPress, QPoint(2, body.height() // 2), Qt.LeftButton),
            (QEvent.MouseMove, QPoint(42, body.height() // 2), Qt.LeftButton),
            (QEvent.MouseButtonRelease, QPoint(42, body.height() // 2), Qt.NoButton)):
        ev = QMouseEvent(et, QPointF(pos), QPointF(body.mapToGlobal(pos)),
                         Qt.LeftButton,
                         Qt.LeftButton if et != QEvent.MouseButtonRelease else Qt.NoButton,
                         Qt.NoModifier)
        QApplication.sendEvent(body, ev)
    app.processEvents()
    g1 = w.geometry()
    ok(g1.left() == g0.left() + 40 and g1.right() == g0.right()
       and abs(g1.width() - (g0.width() - 40)) <= 1,
       f"左边缘右拖 40px → 左边右移、右边不动：{g0} → {g1}")
    # 底边向上拖 30px
    g0 = w.geometry()
    yb = body.height() - 2
    for et, pos in ((QEvent.MouseButtonPress, QPoint(body.width() // 2, yb)),
                    (QEvent.MouseMove, QPoint(body.width() // 2, yb - 30)),
                    (QEvent.MouseButtonRelease, QPoint(body.width() // 2, yb - 30))):
        ev = QMouseEvent(et, QPointF(pos), QPointF(body.mapToGlobal(pos)),
                         Qt.LeftButton,
                         Qt.NoButton if et == QEvent.MouseButtonRelease else Qt.LeftButton,
                         Qt.NoModifier)
        QApplication.sendEvent(body, ev)
    app.processEvents()
    g1 = w.geometry()
    ok(g1.top() == g0.top() and abs(g1.height() - (g0.height() - 30)) <= 1,
       f"底边上拖 30px → 顶边不动、高度 -30：{g0} → {g1}")
    # 缩放不小于最小尺寸
    g0 = w.geometry()
    for et, pos in ((QEvent.MouseButtonPress, QPoint(2, body.height() // 2)),
                    (QEvent.MouseMove, QPoint(900, body.height() // 2)),
                    (QEvent.MouseButtonRelease, QPoint(900, body.height() // 2))):
        ev = QMouseEvent(et, QPointF(pos), QPointF(body.mapToGlobal(pos)),
                         Qt.LeftButton,
                         Qt.NoButton if et == QEvent.MouseButtonRelease else Qt.LeftButton,
                         Qt.NoModifier)
        QApplication.sendEvent(body, ev)
    app.processEvents()
    ok(w.width() >= w.minimumWidth(), f"暴力拖窄仍受最小宽度约束：{w.width()} ≥ {w.minimumWidth()}")

    # 光标：悬停左边缘 ↔ 中央
    mid = QPoint(body.width() // 2, body.height() // 2)
    ev = QMouseEvent(QEvent.MouseMove, QPointF(QPoint(2, mid.y())),
                     QPointF(body.mapToGlobal(QPoint(2, mid.y()))),
                     Qt.NoButton, Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(body, ev)
    ok(body.cursor().shape() == Qt.SizeHorCursor, "悬停左边缘光标变为水平缩放")
    ev = QMouseEvent(QEvent.MouseMove, QPointF(mid), QPointF(body.mapToGlobal(mid)),
                     Qt.NoButton, Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(body, ev)
    ok(body.cursor().shape() == Qt.ArrowCursor, "移回内容区光标恢复箭头")

    cw, ch = w.width(), w.height()
    base = w.mapToGlobal(QPoint(0, 0))
    E = Qt.Edge
    combos = [
        (QPoint(2, 2), E.LeftEdge | E.TopEdge, Qt.SizeFDiagCursor),
        (QPoint(cw - 3, 2), E.RightEdge | E.TopEdge, Qt.SizeBDiagCursor),
        (QPoint(cw - 3, ch - 3), E.RightEdge | E.BottomEdge, Qt.SizeFDiagCursor),
        (QPoint(2, ch - 3), E.LeftEdge | E.BottomEdge, Qt.SizeBDiagCursor),
        (QPoint(cw // 2, 2), E.TopEdge, Qt.SizeVerCursor),
        (QPoint(cw - 3, ch // 2), E.RightEdge, Qt.SizeHorCursor),
        (QPoint(cw // 2, ch // 2), E(0), Qt.ArrowCursor),
    ]
    good = True
    for rel, want_e, want_c in combos:
        gp = base + rel
        got_e = w._chrome._edges_at(gp)
        got_c = w._chrome._cursor_for(got_e)
        if got_e != want_e or got_c != want_c:
            good = False
            print(f"    {rel}: edges={got_e} cursor={got_c} 期望 {want_e}/{want_c}")
    ok(good, "四角 / 四边 / 中央 的感应边与光标形状全部正确")

    # 最大化时边缘不再感应缩放
    w.showMaximized()
    for _ in range(3):
        app.processEvents()
    ok(w._chrome._edges_at(base + QPoint(1, 1)) == E(0),
       "最大化状态下不触发边缘缩放")
    w.showNormal()
    for _ in range(3):
        app.processEvents()

    # ---------------------------------------------------------- G 换肤 / 原生细节
    print("G. 换肤与 Windows 原生辅助函数")
    css_ok = True
    pixels: dict[str, bytes] = {}
    for k in THEME_ORDER:
        q = build_qss(k)
        if "${" in q or "QFrame#topbar" not in q or "QTabBar::tab:selected" not in q:
            css_ok = False
        w._set_ui_theme(k)
        app.processEvents()
        pms = [b.grab() for b in (w.btn_min, w.btn_max, w.btn_close)]
        if any(pm.isNull() or pm.width() != b.width() for pm, b in
               zip(pms, (w.btn_min, w.btn_max, w.btn_close))):
            css_ok = False
        pixels[k] = bytes(pms[2].toImage().constBits())
    ok(css_ok, f"4 套皮肤 QSS 均生成完整，窗口按钮重绘尺寸正确（{', '.join(THEME_ORDER)}）")
    ok(pixels["graphite"] != pixels["light"] and pixels["ocean"] != pixels["graphite"],
       "窗口按钮随皮肤重新取色（石墨 ≠ 云白，深海 ≠ 石墨）")
    w._set_ui_theme("graphite")
    app.processEvents()

    # apply_workarea_maximize 非 WM_GETMINMAXINFO 时返回 False
    if sys.platform == "win32":
        from ctypes import wintypes
        msg = wintypes.MSG()
        msg.message = 0x0100   # WM_KEYDOWN
        r = apply_workarea_maximize(ctypes.addressof(msg))
        ok(r is False, "非 WM_GETMINMAXINFO 消息不处理")
        r2 = apply_workarea_maximize(0)
        ok(r2 is False, "空消息指针安全返回 False")
    else:
        ok(apply_workarea_maximize(0) is False, "非 Windows 平台直接忽略")

    # ---------------------------------------------------------- H 关闭按钮
    print("H. 关闭按钮")
    w.btn_close.click()
    app.processEvents()
    ok(not w.isVisible(), "点击关闭按钮 → 窗口关闭")

    qtui.MainWindow._screen_avail = orig_avail
    print(f"\n失败项：{len(FAILS)}")
    for f in FAILS:
        print("  -", f)
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
