"""无边框窗口外壳：标题栏拖动 / 双击最大化 / 四边缩放 / 自绘窗口按钮。

- 拖动与缩放优先用 Qt 的系统级 API（``QWindow.startSystemMove`` /
  ``startSystemResize``），在 Windows 上由系统接管鼠标手感与贴边分屏；
  平台不支持时退回 Qt 内手动移动 / 缩放（离屏测试同样覆盖）。
- 最大化时按「显示器工作区」计算（:func:`apply_workarea_maximize`，经
  ``MainWindow.nativeEvent`` 调用），避免无边框窗口盖住任务栏。
- Windows 11 通过 DWM 给无边框窗口保留系统圆角（Win10 自动忽略）。
"""
from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QWidget

from .themes import colors


class WinButton(QAbstractButton):
    """标题栏窗口按钮：最小化 / 最大化(还原) / 关闭，矢量绘制并随皮肤取色。"""

    def __init__(self, kind: str = "min", parent: QWidget | None = None):
        super().__init__(parent)
        self._kind = kind
        self._hover = False
        self._down = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedSize(38, 28)
        self.setAttribute(Qt.WA_Hover, True)
        self._sync_tip()

    # ------------------------------------------------------------ 状态
    def kind(self) -> str:
        return self._kind

    def set_kind(self, kind: str):
        if kind != self._kind:
            self._kind = kind
            self._sync_tip()
            self.update()

    def _sync_tip(self):
        tip = {"min": "最小化", "max": "最大化", "restore": "还原",
               "close": "关闭"}.get(self._kind, "")
        self.setToolTip(tip)
        self.setAccessibleName(tip)

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self._down = False
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._down = True
            self.update()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._down = False
        self.update()
        super().mouseReleaseEvent(e)

    def changeEvent(self, e):
        # 应用换肤（app.setStyleSheet）时重绘以取新皮肤颜色
        if e.type() in (QEvent.StyleChange, QEvent.PaletteChange):
            self.update()
        super().changeEvent(e)

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, _):
        c = colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        active = self.isEnabled()
        hover = self._hover and active
        down = self._down and active
        is_close = self._kind == "close"
        if hover:
            if is_close:
                bg = QColor("#E5484D")
                if down:
                    bg = bg.darker(115)
                p.setPen(Qt.NoPen)
                p.setBrush(bg)
                p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 8, 8)
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(c["sel"] if down else c["hover"]))
                p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 8, 8)
        if hover:
            fg = QColor("#FFFFFF") if is_close else QColor(c["fg"])
        else:
            fg = QColor(c["fg_dim"])
        pen = QPen(fg, 1.4)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        cx = r.center().x() + 0.5
        cy = r.center().y() + 0.5
        if self._kind == "min":
            p.drawLine(QPointF(cx - 5.0, cy + 4.0), QPointF(cx + 5.0, cy + 4.0))
        elif self._kind == "max":
            p.drawRoundedRect(QRectF(cx - 4.5, cy - 4.5, 9.0, 9.0), 2.0, 2.0)
        elif self._kind == "restore":
            # 两个错位方框：后面的只露出上边和右边
            path = QPainterPath()
            path.moveTo(cx - 2.2, cy - 1.4)
            path.lineTo(cx - 2.2, cy - 4.5)
            path.lineTo(cx + 4.5, cy - 4.5)
            path.lineTo(cx + 4.5, cy + 2.2)
            path.lineTo(cx + 1.4, cy + 2.2)
            p.drawPath(path)
            p.drawRoundedRect(QRectF(cx - 4.5, cy - 2.0, 6.5, 6.5), 1.6, 1.6)
        else:  # close
            p.drawLine(QPointF(cx - 4.2, cy - 4.2), QPointF(cx + 4.2, cy + 4.2))
            p.drawLine(QPointF(cx + 4.2, cy - 4.2), QPointF(cx - 4.2, cy + 4.2))


class FramelessHelper(QObject):
    """给主窗口挂上无边框外壳：标题栏拖动/双击、四边缩放、最大化按钮同步。"""

    MARGIN = 7          # 四边可拖动缩放的感应宽度（px）
    maximizedChanged = Signal(bool)

    def __init__(self, window: QWidget, titlebar: QWidget | None = None,
                 edge_hosts=(), max_button: WinButton | None = None):
        super().__init__(window)
        self._window = window
        self._titlebar = titlebar
        self._max_button = max_button
        self._move_offset: QPoint | None = None     # 手动拖动（系统拖动不可用时）
        self._resize_edges = Qt.Edge(0)             # 手动缩放
        self._resize_geom = QRect()
        self._resize_press = QPoint()
        self._cursor_host: QWidget | None = None
        self._cursor_shape = Qt.CursorShape.ArrowCursor
        self._native_done = False
        self._last_maxed = False
        window.setWindowFlags(window.windowFlags() | Qt.FramelessWindowHint)
        window.installEventFilter(self)
        if titlebar is not None:
            titlebar.installEventFilter(self)
            titlebar.setMouseTracking(True)
        for host in edge_hosts:
            host.installEventFilter(self)
            host.setMouseTracking(True)
        self._sync_max_button()

    # ------------------------------------------------------------ 对外
    def toggle_maximize(self):
        win = self._window
        if win.isMaximized() or win.isFullScreen():
            win.showNormal()
        else:
            win.showMaximized()
        self._sync_max_button()

    def is_frameless(self) -> bool:
        return bool(self._window.windowFlags() & Qt.FramelessWindowHint)

    # ------------------------------------------------------------ 事件
    def eventFilter(self, obj, event):
        t = event.type()
        if obj is self._window:
            if t == QEvent.WindowStateChange:
                self._sync_max_button()
            elif t == QEvent.Show and not self._native_done:
                self._native_done = True
                enable_round_corners(int(self._window.winId()))
            return False

        gp = None
        if t in (QEvent.MouseMove, QEvent.MouseButtonPress,
                 QEvent.MouseButtonDblClick):
            try:
                gp = event.globalPosition().toPoint()
            except Exception:  # noqa: BLE001
                gp = None

        if obj is self._titlebar:
            if t == QEvent.Leave:
                if self._move_offset is None:
                    self._set_cursor(None, Qt.CursorShape.ArrowCursor)
                return False
            if t == QEvent.MouseButtonRelease:
                # 释放事件没有 globalPosition 以外的依赖，必须先于 gp 判定处理，
                # 否则手动拖动状态清不掉
                if self._move_offset is not None:
                    self._move_offset = None
                    return True
                return False
            if gp is None:
                return False
            edges = self._edges_at(gp)
            if t == QEvent.MouseMove:
                if self._move_offset is not None:
                    self._window.move(gp - self._move_offset)
                    return True
                self._set_cursor(obj, self._cursor_for(edges))
                return False
            if t == QEvent.MouseButtonDblClick:
                if event.button() == Qt.LeftButton and not edges:
                    self.toggle_maximize()
                    return True
                return False
            if t == QEvent.MouseButtonPress:
                if event.button() != Qt.LeftButton:
                    return False
                if edges and self._start_resize(edges, gp):
                    return True
                self._start_move(gp)
                return True
            return False

        # 边缘感应区（窗口自身边距所在的宿主控件）
        if t == QEvent.MouseButtonRelease:
            if self._resize_edges:
                self._resize_edges = Qt.Edge(0)
                return True
            return False
        if t == QEvent.Leave:
            if not self._resize_edges:
                self._set_cursor(None, Qt.CursorShape.ArrowCursor)
            return False
        if gp is None:
            return False
        if t == QEvent.MouseMove:
            if self._resize_edges:
                self._do_manual_resize(gp)
                return True
            self._set_cursor(obj, self._cursor_for(self._edges_at(gp)))
            return False
        if t == QEvent.MouseButtonPress:
            if event.button() == Qt.LeftButton:
                edges = self._edges_at(gp)
                if edges and self._start_resize(edges, gp):
                    return True
            return False
        return False

    # ------------------------------------------------------------ 缩放
    def _edges_at(self, gp: QPoint) -> Qt.Edge:
        win = self._window
        if win.isMaximized() or win.isFullScreen():
            return Qt.Edge(0)
        pos = win.mapFromGlobal(gp)
        w, h, m = win.width(), win.height(), self.MARGIN
        if pos.x() < 0 or pos.y() < 0 or pos.x() >= w or pos.y() >= h:
            return Qt.Edge(0)
        e = Qt.Edge(0)
        if pos.x() < m:
            e |= Qt.LeftEdge
        elif pos.x() >= w - m:
            e |= Qt.RightEdge
        if pos.y() < m:
            e |= Qt.TopEdge
        elif pos.y() >= h - m:
            e |= Qt.BottomEdge
        return e

    @staticmethod
    def _cursor_for(edges) -> Qt.CursorShape:
        left = bool(edges & Qt.LeftEdge)
        right = bool(edges & Qt.RightEdge)
        top = bool(edges & Qt.TopEdge)
        bottom = bool(edges & Qt.BottomEdge)
        if (left and top) or (right and bottom):
            return Qt.CursorShape.SizeFDiagCursor
        if (right and top) or (left and bottom):
            return Qt.CursorShape.SizeBDiagCursor
        if left or right:
            return Qt.CursorShape.SizeHorCursor
        if top or bottom:
            return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.ArrowCursor

    def _set_cursor(self, host: QWidget | None, shape):
        if shape == Qt.CursorShape.ArrowCursor:
            host = None
        if host is self._cursor_host and shape == self._cursor_shape:
            return
        if self._cursor_host is not None:
            try:
                self._cursor_host.unsetCursor()
            except Exception:  # noqa: BLE001
                pass
        self._cursor_host = host
        self._cursor_shape = shape
        if host is not None:
            host.setCursor(shape)

    def _start_resize(self, edges, gp: QPoint) -> bool:
        win = self._window
        if not edges or win.isMaximized() or win.isFullScreen():
            return False
        handle = win.windowHandle()
        if handle is not None:
            try:
                if handle.startSystemResize(edges):
                    return True
            except Exception:  # noqa: BLE001
                pass
        # 手动缩放兜底（系统 API 不可用：离屏平台等）
        self._resize_edges = edges
        self._resize_geom = QRect(win.geometry())
        self._resize_press = QPoint(gp)
        return True

    def _do_manual_resize(self, gp: QPoint):
        g = QRect(self._resize_geom)
        dx = gp.x() - self._resize_press.x()
        dy = gp.y() - self._resize_press.y()
        left, top, right, bottom = g.left(), g.top(), g.right(), g.bottom()
        e = self._resize_edges
        if e & Qt.LeftEdge:
            left += dx
        if e & Qt.RightEdge:
            right += dx
        if e & Qt.TopEdge:
            top += dy
        if e & Qt.BottomEdge:
            bottom += dy
        win = self._window
        minw = max(1, win.minimumWidth())
        minh = max(1, win.minimumHeight())
        if right - left + 1 < minw:
            if e & Qt.LeftEdge:
                left = right - minw + 1
            else:
                right = left + minw - 1
        if bottom - top + 1 < minh:
            if e & Qt.TopEdge:
                top = bottom - minh + 1
            else:
                bottom = top + minh - 1
        win.setGeometry(left, top, right - left + 1, bottom - top + 1)

    # ------------------------------------------------------------ 拖动
    def _start_move(self, gp: QPoint) -> bool:
        win = self._window
        if win.isMaximized() or win.isFullScreen():
            # 从最大化状态拖动：按光标在标题栏的水平比例还原成普通窗口并跟手
            ratio = (gp.x() - win.frameGeometry().left()) / max(1, win.width())
            tb_h = self._titlebar.height() if self._titlebar is not None else 32
            win.showNormal()
            g = QRect(win.geometry())
            g.moveLeft(gp.x() - int(ratio * max(1, g.width())))
            g.moveTop(gp.y() - tb_h // 2)
            win.move(g.topLeft())
            self._sync_max_button()
        handle = win.windowHandle()
        if handle is not None:
            try:
                if handle.startSystemMove():
                    self._move_offset = None
                    return True
            except Exception:  # noqa: BLE001
                pass
        self._move_offset = gp - win.frameGeometry().topLeft()
        return True

    # ------------------------------------------------------------ 状态
    def _sync_max_button(self):
        win = self._window
        maxed = bool(win.isMaximized() or win.isFullScreen())
        if self._max_button is not None:
            self._max_button.set_kind("restore" if maxed else "max")
        if maxed != self._last_maxed:
            self._last_maxed = maxed
            self.maximizedChanged.emit(maxed)


# ------------------------------------------------------------------ Windows 原生细节
if sys.platform == "win32":
    from ctypes import wintypes as _wt

    class _MINMAXINFO(ctypes.Structure):
        _fields_ = [("ptReserved", _wt.POINT), ("ptMaxSize", _wt.POINT),
                    ("ptMaxPosition", _wt.POINT), ("ptMinTrackSize", _wt.POINT),
                    ("ptMaxTrackSize", _wt.POINT)]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", _wt.DWORD), ("rcMonitor", _wt.RECT),
                    ("rcWork", _wt.RECT), ("dwFlags", _wt.DWORD)]


def apply_workarea_maximize(message_ptr) -> bool:
    """消息为 WM_GETMINMAXINFO 时，把最大化矩形改为显示器工作区（不盖任务栏）。

    返回 True 表示已改写；调用方随后仍交回 Qt 默认处理（最小/最大跟踪尺寸等）。
    非 Windows / 非该消息返回 False。
    """
    if sys.platform != "win32":
        return False
    try:
        addr = int(message_ptr or 0)
        if addr < 4096:                      # 空指针读 .message 会直接崩进程
            return False
        msg = _wt.MSG.from_address(addr)
        if msg.message != 0x0024 or not msg.hWnd or not msg.lParam:
            return False
        user32 = ctypes.windll.user32
        user32.MonitorFromWindow.argtypes = [_wt.HWND, _wt.DWORD]
        user32.MonitorFromWindow.restype = _wt.HMONITOR
        user32.GetMonitorInfoW.argtypes = [_wt.HMONITOR, ctypes.c_void_p]
        user32.GetMonitorInfoW.restype = _wt.BOOL
        hmon = user32.MonitorFromWindow(msg.hWnd, 2)   # MONITOR_DEFAULTTONEAREST
        if not hmon:
            return False
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return False
        mmi = ctypes.cast(ctypes.c_void_p(msg.lParam),
                          ctypes.POINTER(_MINMAXINFO)).contents
        work, mon = mi.rcWork, mi.rcMonitor
        mmi.ptMaxPosition.x = work.left - mon.left
        mmi.ptMaxPosition.y = work.top - mon.top
        mmi.ptMaxSize.x = work.right - work.left
        mmi.ptMaxSize.y = work.bottom - work.top
        return True
    except Exception:  # noqa: BLE001
        return False


def enable_round_corners(hwnd: int) -> bool:
    """Windows 11：让无边框窗口保留系统圆角（Win10 / 其他平台静默跳过）。"""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        fn = ctypes.windll.dwmapi.DwmSetWindowAttribute
        fn.argtypes = [ctypes.c_void_p, _wt.DWORD, ctypes.c_void_p, _wt.DWORD]
        fn.restype = ctypes.c_long
        pref = ctypes.c_int(2)              # DWMWCP_ROUND
        return fn(ctypes.c_void_p(int(hwnd)), 33,       # DWMWA_WINDOW_CORNER_PREFERENCE
                  ctypes.byref(pref), ctypes.sizeof(pref)) == 0
    except Exception:  # noqa: BLE001
        return False
