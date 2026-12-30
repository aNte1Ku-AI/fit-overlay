"""fit-overlay 图形界面（PySide6 / Qt）。

特点：
  * 现代化深色主题；
  * 数据项挂件化：每个挂件独立可选、可在预览上直接拖动、滚轮缩放；
  * 实时预览（原帧 + 数据图层 + 进度条），时间轴任意拖动 / 播放；
  * 区段进度条：填写起止时间 + 命名，可视化显示；
  * 更准的字幕模型（large-v3 / distil-large-v3）与精确时间轴；
  * 后台流水线 + 日志 + 进度，可随时停止。
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import shutil
import sys
import threading
from pathlib import Path

from PIL import Image
from PySide6.QtCore import (QEvent, QPointF, QRect, QRectF, QSettings, QSize,
                            Qt, QThread, QUrl,
                            QTimer, Signal,
                            QObject, QThreadPool, QRunnable)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QIcon, QImage,
                           QLinearGradient, QPainter, QPen, QPalette, QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox,
                               QColorDialog, QComboBox, QDialog, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QFrame, QGridLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
                               QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QScrollArea, QSizePolicy, QSlider,
                               QSpinBox, QSplitter, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QTabWidget, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from . import __version__
from . import garmin_sync
from .aligner import align
from .encoders import ENCODER_CHOICES
from .ffutil import FFmpeg, VIDEO_EXTS as _VIDEO_EXTS, VIDEO_FILTER
from .fit_reader import RunData, read_run
from .layout_model import (CHART_FIELDS, METRICS, PALETTE,
                           SPORT_ORDER, WIDGET_LABELS, WIDGET_TYPES, _wid,
                           chart_label, ensure_path_dirs, fmt_time,
                           is_default_widgets, load_layout, metric_info,
                           metric_keys, new_widget, path_setup_required,
                           preset_widgets, resolve_paths, resolve_unit,
                           save_layout, set_paths_root, sport_label,
                           sport_profile)
from .overlay_renderer import OverlayRenderer
from .pipeline import estimate_frame_bytes, run_batch, run_pipeline
from .progressbar import ProgressBarRenderer
from .weather import (DEFAULT_WEATHER, ICON_CHOICES, clear_cache, describe,
                      resolve_event)
from .subtitles import detect_accel, fetch_model, is_model_downloaded
from .themes import (THEMES, THEME_ORDER, build_qss, colors, set_current,
                     current as current_ui_theme)
from .winchrome import (FramelessHelper, WinButton,
                        apply_workarea_maximize)
from .appearance import (LAYER_THEMES, THEME_ORDER as LAYER_THEME_ORDER,
                         apply_layer_theme, current_theme, render_theme_sheet)

# 未显式传 project 时的兜底：包所在仓库根目录（源码运行/可编辑安装都能定位）
_PROJECT = Path(__file__).resolve().parents[2]
_DATA_EXTS = (".fit", ".gpx")

# ------------------------------------------------------------------ 主题
# 多套界面皮肤在 themes.py；下面这份是旧版默认 QSS，仅作回退保留。
ACCENT = "#FF7A45"
QSS_LEGACY = f"""
* {{ font-family: "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", "Source Han Sans SC", "Segoe UI", sans-serif;
    font-size: 13px; color: #E8ECF2; outline: none; }}
QMainWindow, QWidget {{ background: #12151C; }}
QToolTip {{ background: #1E2430; color: #E8ECF2; border: 1px solid #333C4E; padding: 4px; }}

QGroupBox {{ background: #181D27; border: 1px solid #262D3B; border-radius: 10px;
    margin-top: 14px; padding: 10px 10px 10px 10px; font-weight: 600; color: #C7D0DC; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; top: -2px; padding: 0 6px;
    color: {ACCENT}; background: #12151C; }}

QPushButton {{ background: #232B3A; border: 1px solid #333C4E; border-radius: 7px;
    padding: 7px 14px; color: #E8ECF2; }}
QPushButton:hover {{ background: #2C3648; border-color: #43506A; }}
QPushButton:pressed {{ background: #1C2330; }}
QPushButton:disabled {{ background: #1A1F2A; color: #5A6474; border-color: #262D3B; }}
QPushButton#primary {{ background: {ACCENT}; border: none; color: #14171D;
    font-weight: 700; }}
QPushButton#primary:hover {{ background: #FF8A5C; }}
QPushButton#primary:pressed {{ background: #E96E33; }}
QPushButton#danger {{ background: #3A2426; border: 1px solid #6E3B3E; color: #FF8A80; }}
QPushButton#danger:hover {{ background: #4A2C2F; }}
QPushButton#ghost {{ background: transparent; border: 1px solid #333C4E; color: #9AA4B2; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ background: #1A2029;
    border: 1px solid #2E3646; border-radius: 6px; padding: 5px 8px;
    selection-background-color: {ACCENT}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {ACCENT}; background: #1D2430; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    color: #5A6474; background: #171C25; }}
QLineEdit[placeholderText] {{ color: #E8ECF2; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ width: 0; height: 0; border-left: 4px solid transparent;
    border-right: 4px solid transparent; border-top: 5px solid #9AA4B2; }}
QComboBox QAbstractItemView {{ background: #1E2430; border: 1px solid #333C4E;
    selection-background-color: {ACCENT}; selection-color: #14171D; }}

QTabWidget::pane {{ border: 1px solid #262D3B; border-radius: 8px; background: #181D27;
    top: -1px; }}
QTabBar::tab {{ background: transparent; color: #9AA4B2; padding: 9px 16px;
    border-top-left-radius: 8px; border-top-right-radius: 8px; margin-right: 2px; }}
QTabBar::tab:selected {{ background: #181D27; color: {ACCENT};
    border: 1px solid #262D3B; border-bottom-color: #181D27; }}
QTabBar::tab:hover {{ color: #E8ECF2; }}

QSlider::groove:horizontal {{ height: 6px; background: #262D3B; border-radius: 3px; }}
QSlider::handle:horizontal {{ width: 16px; height: 16px; margin: -5px 0;
    border-radius: 8px; background: {ACCENT}; }}
QSlider::handle:horizontal:hover {{ background: #FF8A5C; width: 18px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 3px; }}
QSlider::handle:horizontal:disabled {{ background: #4A5468; }}

QProgressBar {{ background: #1A2029; border: 1px solid #2E3646; border-radius: 6px;
    text-align: center; color: #C7D0DC; height: 18px; }}
QProgressBar::chunk {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
    stop:0 #FF7A45, stop:1 #FFB25C); border-radius: 5px; }}

QPlainTextEdit, QListWidget, QTableWidget {{ background: #151A23;
    border: 1px solid #262D3B; border-radius: 8px; color: #C7D0DC; }}
QPlainTextEdit {{ padding: 4px; }}
QListWidget::item {{ padding: 6px 8px; border-radius: 5px; }}
QListWidget::item:selected {{ background: #2C3648; color: #FFFFFF;
    border: 1px solid #43506A; }}
QListWidget::item:hover {{ background: #222A38; }}
QTableWidget {{ gridline-color: #262D3B; alternate-background-color: #171C26; }}
QTableWidget::item:selected {{ background: #2C3648; color: #FFFFFF; }}
QTableCornerButton::section {{ background: #1E2430; border: none; }}
QHeaderView::section {{ background: #1E2430; color: #9AA4B2; border: none;
    border-bottom: 1px solid #2E3646; padding: 6px; font-weight: 600; }}
QHeaderView::section:hover {{ color: #C7D0DC; }}

QCheckBox {{ spacing: 8px; }}
QCheckBox:hover {{ color: #FFFFFF; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid #43506A; background: #1A2029; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT};
    image: none; }}
QCheckBox::indicator:disabled {{ border-color: #2A3140; background: #171C25; }}

QMenu {{ background: #1E2430; border: 1px solid #333C4E; border-radius: 8px;
    padding: 5px; }}
QMenu::item {{ padding: 7px 22px 7px 12px; border-radius: 5px; color: #E8ECF2; }}
QMenu::item:selected {{ background: {ACCENT}; color: #14171D; }}
QMenu::separator {{ height: 1px; background: #2E3646; margin: 4px 6px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #333C4E; border-radius: 5px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #43506A; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #333C4E; border-radius: 5px; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QSplitter::handle {{ background: #1A1F2A; }}
QSplitter::handle:horizontal {{ width: 2px; }}
QFrame#card {{ background: #181D27; border: 1px solid #262D3B; border-radius: 10px; }}
QLabel#dim {{ color: #9AA4B2; }}
QLabel#title {{ font-size: 18px; font-weight: 700; color: #FFFFFF; }}
QLabel#sub {{ color: #8A93A1; font-size: 12px; }}
"""


def _form_layout(parent=None) -> QFormLayout:
    """统一表单布局：给足行距，窗口被压小时也不会 label/控件挤成一团。"""
    f = QFormLayout(parent)
    f.setVerticalSpacing(9)
    f.setHorizontalSpacing(12)
    f.setContentsMargins(12, 14, 12, 12)
    f.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    f.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    f.setRowWrapPolicy(QFormLayout.DontWrapRows)
    return f


#: 生成内容快捷模式：(数据挂件, 进度条, 字幕 SRT)
#: 字幕只交付 SRT 文件，不生成字幕透明图层 mov（2026-11-14 用户明确不要）
#: None = 自定义（用户手动勾出来的组合，不再自动改勾选状态）
GEN_MODES = [
    ("默认 · 数据 + 进度条（一个透明 mov）", (True, True, False)),
    ("只要数据挂件", (True, False, False)),
    ("只要进度条图层", (False, True, False)),
    ("只要字幕 SRT", (False, False, True)),
    ("全部 · 数据 + 进度条 + 字幕", (True, True, True)),
    ("自定义（手动勾选）", None),
]


class _PageScroll(QScrollArea):
    """纵向只滚动、绝不压缩内容的滚动页。

    QScrollArea 开 widgetResizable 时会把内容 widget 拉成 viewport 大小：窗口
    一缩小，QVBoxLayout 就强行压缩每个 QGroupBox，QFormLayout 的行高被压到
    十几像素，控件高 22px 却只给 15px —— 用户看到的「缩放窗口文字全叠在一起」
    就是这么来的。这里改成：宽度跟随 viewport（不小于 minimumWidth，太窄就出
    横向滚动条），高度永远取内容自身的 sizeHint，多出来的部分用滚动条解决。
    """

    def __init__(self, page: QWidget, min_width: int = 340, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(False)
        self.setFrameShape(QFrame.NoFrame)
        self.setWidget(page)
        page.setMinimumWidth(min_width)
        self._syncing = False
        self._pending_sync = False
        # 动态长文本（任务摘要 / 对齐说明 / 事件解析结果）变多行时，
        # 页面高度必须跟着长，否则布局会把分组压扁 -> 控件叠在一起
        page.installEventFilter(self)
        QTimer.singleShot(0, self._sync_size)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._sync_size()

    def showEvent(self, e):
        # 切到未激活过的 Tab 时宽度才第一次确定，需要重新量一次
        super().showEvent(e)
        self._queue_sync()

    def eventFilter(self, obj, ev):
        if obj is self.widget() and ev.type() == QEvent.LayoutRequest:
            self._queue_sync()
        return super().eventFilter(obj, ev)

    def _queue_sync(self):
        if self._pending_sync or self._syncing:
            return
        self._pending_sync = True

        def run():
            self._pending_sync = False
            self._sync_size()

        QTimer.singleShot(0, run)

    def _sync_size(self):
        if self._syncing:
            return
        page = self.widget()
        if page is None:
            return
        self._syncing = True
        try:
            before = page.size()
            w = max(self.viewport().width(), page.minimumSizeHint().width())
            page.resize(w, 10)              # 先定宽，让 wordWrap 标签重算高度
            lay = page.layout()
            need = page.minimumSizeHint().height()
            if lay is not None:
                lay.activate()
                need = max(need, lay.sizeHint().height(),
                           lay.minimumSize().height())
                # 带 wordWrap 标签的页：实际所需高度随宽度变化，heightForWidth
                # 才是真值（sizeHint 常偏小，窗口一压行与行就糊在一起）
                if lay.hasHeightForWidth():
                    hfw = lay.totalHeightForWidth(w)
                    if hfw > 0:
                        need = max(need, hfw)
            h = max(need, self.viewport().height())
            page.resize(w, h)
            # 滚动条出现/消失会改变 viewport 宽度，再校一次即收敛
            if before != QSize(w, h):
                self._queue_sync()
        finally:
            self._syncing = False


def _open_path(path) -> bool:
    """用系统文件管理器 / 默认程序打开文件或目录（跨平台，替代 os.startfile）。"""
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _send_to_trash(paths: list) -> tuple[bool, str]:
    """把文件/目录移到 Windows 回收站（可恢复），不直接抹掉。"""
    if os.name != "nt" or not paths:
        return False, "仅支持 Windows"
    import ctypes
    from ctypes import wintypes

    class _SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_uint16),
                    ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR)]

    buf = ctypes.create_unicode_buffer(
        "\0".join(str(p) for p in paths) + "\0")
    op = _SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = 3                      # FO_DELETE
    op.pFrom = ctypes.cast(buf, wintypes.LPCWSTR)
    op.pTo = None
    op.fFlags = 0x40 | 0x10 | 0x04 | 0x400   # ALLOWUNDO|NOCONFIRM|SILENT|NOERRORUI
    try:
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    if rc == 0 and not op.fAnyOperationsAborted:
        return True, ""
    # 含上千个文件的中间帧目录会被展开成逐文件移动，删除目录本身时
    # Shell 可能回报 FILE_NOT_FOUND(2)；只要目标确实都不在原处、且已进
    # 回收站，就按成功处理，避免 GUI 误报「清理失败」。
    if all(not Path(p).exists() for p in paths):
        return True, ""
    return False, f"SHFileOperation 返回 {rc}"


def pil_to_qimage(img: Image.Image) -> QImage:
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    w, h = img.size
    data = img.tobytes("raw", "RGBA")
    q = QImage(data, w, h, w * 4, QImage.Format_RGBA8888)
    return q.copy()


# ------------------------------------------------- 表格/列表：长文本裁剪省略
class ElideDelegate(QStyledItemDelegate):
    """单元格文字超出列宽时裁剪并加省略号，防止长文件名溢出遮挡相邻列与控件。"""

    def __init__(self, parent=None, mode=Qt.ElideMiddle, pad: int = 8):
        super().__init__(parent)
        self.mode = mode
        self.pad = pad

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        text = opt.text
        # 文本按样式给出的子区域绘制：给勾选框/图标留出位置，避免文字压住勾选框
        rect = style.subElementRect(QStyle.SE_ItemViewItemText, opt, widget)
        if rect.isEmpty() or not rect.intersects(opt.rect) or rect.width() > opt.rect.width():
            rect = opt.rect.adjusted(self.pad // 2, 0, -self.pad // 2, 0)
        else:
            rect = rect.intersected(opt.rect).adjusted(1, 0, -2, 0)
        opt.text = ""                       # 背景/选中态/勾选框交给样式画，文本自己画
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, widget)
        if not text:
            return
        fm = opt.fontMetrics
        elided = fm.elidedText(text, self.mode, max(8, rect.width()))
        painter.save()
        painter.setClipRect(opt.rect)       # 关键：绝不画到相邻单元格
        painter.setFont(opt.font)
        painter.setPen(opt.palette.color(QPalette.Text))
        painter.drawText(rect, int(opt.displayAlignment) | int(Qt.TextSingleLine),
                         elided)
        painter.restore()


class ElidedLabel(QLabel):
    """单行标签：超宽自动加省略号（完整文字放 tooltip），并随宽度变化重算。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full = ""
        self.setText(text)

    def setText(self, text: str):
        self._full = text or ""
        self.setToolTip(self._full)
        self._apply_elide()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_elide()

    def _apply_elide(self):
        w = max(0, self.width() - 2)
        fm = self.fontMetrics()
        shown = self._full if w <= 0 else fm.elidedText(self._full, Qt.ElideRight, w)
        super().setText(shown)


# ------------------------------------------------------------ 后台任务（防卡顿）
class _JobSignals(QObject):
    preview = Signal(int, int, object, object, str)   # token, key, base, items, err
    loaded = Signal(int, object, object, str)         # token, meta, run, err
    paired = Signal(int, object, list, str, bool, object)  # + 每行对齐信息
    event = Signal(object, str)                       # 真实事件信息, 一行摘要


class _EventJob(QRunnable):
    """后台解析真实事件日期 + 历史天气，避免联网拖慢界面。"""

    def __init__(self, sig: _JobSignals, project: Path, cfg: dict,
                 run, video_time, offset: float, force: bool = False):
        super().__init__()
        self.setAutoDelete(True)
        self.sig, self.project, self.cfg = sig, project, cfg
        self._rundata, self.video_time = run, video_time
        self.offset, self.force = offset, force

    def run(self):  # noqa: D102
        try:
            ev = resolve_event(self.project, {"weather": self.cfg},
                               self._rundata, self.video_time,
                               offset=self.offset, force=self.force)
            self.sig.event.emit(ev, describe(ev, self.cfg.get("manual")))
        except Exception as e:  # noqa: BLE001
            self.sig.event.emit({}, f"事件解析失败：{e}")


def preview_items(run, layout: dict, canvas: tuple, offset: float,
                  duration: float, t: float, overlay_on: bool, prog_on: bool,
                  video_time=None) -> list[dict]:
    """构造预览要贴的图元：数据挂件图 + 进度条图 + 进度条拖拽框。

    进度条不依赖 FIT——时间/百分比模式即使这一条任务没配数据，也必须能预览
    （以前整块被「有 FIT 才画」的 guard 挡住，只出进度条时预览一片空白）。
    """
    items: list[dict] = []
    # 没有 FIT 也能预览日期时间/事件挂件（只依赖视频拍摄时刻），
    # 其余数据挂件仍要求有 FIT。
    if overlay_on:
        ovr = OverlayRenderer(run, layout, canvas=canvas, offset=offset,
                              duration=duration, video_time=video_time)
        t_run = t - offset
        for spec in ovr.widgets:
            if run is None and spec.get("type") not in ("datetime", "event"):
                continue
            img = ovr.render_widget(spec, t_run, t)
            if img is None:
                continue
            x0, y0, x1, y1 = ovr.px_box(spec)
            items.append({"id": spec["id"], "img": img,
                          "rect": (x0, y0, x1 - x0, y1 - y0),
                          "draggable": True, "kind": spec.get("type")})
    if prog_on:
        pr = ProgressBarRenderer(duration, layout, canvas=canvas,
                                 run=run, offset=offset)
        img = pr.render_frame(t)
        x0, y0, x1, y1 = pr.bar_box()
        items.append({"id": "__progress__", "img": img,
                      "rect": (0, 0, canvas[0], canvas[1]),
                      "draggable": False, "kind": "progress_img"})
        items.append({"id": "__progress_bar__", "img": None,
                      "rect": (x0, y0, x1 - x0, y1 - y0),
                      "draggable": True, "kind": "progress_bar"})
    return items


def laps_to_segments(laps, offset: float, duration: float = 0.0,
                     noun: str = "组") -> list[dict]:
    """FIT 的 laps → 进度条 segments（视频时间轴上的起止秒）。

    视频轴与跑步轴的关系是 run_time = video_time - offset，
    即 video_time = run_time + offset（先开机后开表时 offset 为正）。
    duration > 0 时把尾端裁到视频时长内。
    """
    segs: list[dict] = []
    for lp in laps or []:
        a = max(0.0, float(lp.start_t) + float(offset))
        b = float(lp.end_t) + float(offset)
        if duration and duration > 0:
            b = min(b, float(duration))
        if b - a < 0.2:
            continue
        segs.append({"start": round(a, 1), "end": round(b, 1),
                     "name": f"第{lp.index + 1}{noun}"})
    return segs


class _PreviewJob(QRunnable):
    """后台抽帧 + 渲染挂件；主线程只负责贴图，拖动时间轴不再卡界面。"""

    def __init__(self, sig: _JobSignals, token: int, key: int, ff: FFmpeg,
                 video, t: float, run, layout: dict, canvas: tuple,
                 offset: float, duration: float, overlay_on: bool, prog_on: bool,
                 need_base: bool, tmpdir: Path, video_time=None):
        super().__init__()
        self.setAutoDelete(True)
        self.sig, self.token, self.key = sig, token, key
        self.ff, self.video, self.t = ff, video, t
        # 注意：不要叫 self.run —— 会和 QRunnable.run() 这个虚函数重名
        self._rundata, self.layout, self.canvas = run, layout, canvas
        self.offset, self.duration = offset, duration
        self.overlay_on, self.prog_on, self.need_base = overlay_on, prog_on, need_base
        self.tmpdir = tmpdir
        self.video_time = video_time

    def run(self):  # noqa: D102
        base = None
        if self.need_base and self.video:
            tmp = self.tmpdir / f"_prev_{os.getpid()}_{self.token}.png"
            try:
                self.ff.extract_frame(self.video, self.t, tmp,
                                      width=self.canvas[0])
                im = Image.open(tmp).convert("RGBA")
                if im.size != tuple(self.canvas):
                    im = im.resize(tuple(self.canvas), Image.BILINEAR)
                base = im
            except Exception:  # noqa: BLE001
                base = None
            finally:
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass
        items: list[dict] = []
        err = ""
        try:
            items = preview_items(
                self._rundata, self.layout, tuple(self.canvas), self.offset,
                self.duration, self.t, self.overlay_on, self.prog_on,
                video_time=self.video_time)
        except Exception as e:  # noqa: BLE001
            err = str(e)
        _job_emit(lambda: self.sig.preview.emit(
            self.token, self.key, base, items, err))


class _LoadJob(QRunnable):
    """后台探测视频 + 解析 FIT/GPX，切换任务/添加文件不再卡界面。"""

    def __init__(self, sig: _JobSignals, token: int, ff_exe: str, video, fit,
                 meta_cache: dict, run_cache: dict):
        super().__init__()
        self.setAutoDelete(True)
        self.sig, self.token = sig, token
        self.ff_exe, self.video, self.fit = ff_exe, video, fit
        self.meta_cache, self.run_cache = meta_cache, run_cache

    def run(self):  # noqa: D102
        meta = None
        run = None
        err = ""
        try:
            vk = str(Path(self.video).resolve())
            meta = self.meta_cache.get(vk)
            if meta is None:
                meta = FFmpeg(self.ff_exe).probe(self.video)
                self.meta_cache[vk] = meta
        except Exception as e:  # noqa: BLE001
            err = f"视频读取失败: {e}"
        if self.fit:
            try:
                fk = str(Path(self.fit).resolve())
                run = self.run_cache.get(fk)
                if run is None:
                    run = read_run(self.fit)
                    self.run_cache[fk] = run
            except Exception as e:  # noqa: BLE001
                err = (err + " / " if err else "") + f"数据读取失败: {e}"
        _job_emit(lambda: self.sig.loaded.emit(self.token, meta, run, err))


class _PairJob(QRunnable):
    """后台按时间区段对齐：探测视频（慢）+ 解析 FIT + 分配，主线程不冻结。

    所有决策都在 pairing.plan_tasks（纯函数）里做：视频拍摄区段
    [creation, creation + duration] 与 FIT 记录区段 [start, start + total_time]
    是否有重合，重合才配，并算出每行的自动 offset。绝不比较「FIT 起点」与
    「视频起点」相差多少。tasks 是当前任务表快照（video/fit 都是 resolve 后的
    绝对路径字符串），selected 为用户选中的行，new_datas 为本次新添加的数据
    （限定候选，避免把已有数据重新乱配）。merge=True 只把结果写回现有任务表；
    False 为「自动配对」整体重建。
    """

    def __init__(self, sig: _JobSignals, token: int, ff_exe: str,
                 vids: list, datas: list, cache: dict, merge: bool = False,
                 tasks: list | None = None, selected=None, new_datas=None,
                 run_cache: dict | None = None):
        super().__init__()
        self.setAutoDelete(True)
        self.sig, self.token = sig, token
        self.ff_exe, self.vids, self.datas = ff_exe, vids, datas
        self.cache = cache
        self.run_cache = run_cache if run_cache is not None else {}
        self.merge = merge
        self.tasks = tasks or []
        self.selected = {int(i) for i in (selected or [])}
        self.new_datas = {str(Path(p).resolve()) for p in (new_datas or [])}

    def run(self):  # noqa: D102
        from .fit_reader import read_run
        from .ffutil import FFmpeg
        from .pairing import TOL, plan_tasks
        logs: list[str] = []
        pairs = [(v, None) for v in self.vids]
        align_info: list = []
        err = ""
        try:
            runs = []
            ff = FFmpeg(self.ff_exe)
            for d in self.datas:
                key = str(Path(d).resolve())
                try:
                    r = self.run_cache.get(key)   # 与预览共用解析结果，避免重复读盘
                    if r is None:
                        r = read_run(d)
                        self.run_cache[key] = r
                    if r.start_time is not None:
                        runs.append((key, r.start_time.timestamp(),
                                     r.start_time.timestamp() + r.total_time))
                    else:
                        runs.append((key, None, None))
                        logs.append(f"[配对] {Path(d).name} 无起止时间，无法组成记录区段")
                except Exception as e:  # noqa: BLE001
                    logs.append(f"[配对] 数据读取失败 {Path(d).name}: {e}")
                    runs.append((key, None, None))

            spans = []
            for v in self.vids:
                key = str(Path(v).resolve())
                ent = self.cache.get(key)
                try:
                    mtime = Path(v).stat().st_mtime
                except OSError:
                    mtime = 0.0
                if ent and ent[0] == mtime:
                    vst = ent[1].timestamp() if ent[1] else None
                    spans.append((key, vst, ent[2]))
                    continue
                try:
                    m = ff.probe(v)
                    vc = m.creation_time
                    vst = vc.timestamp() if vc else None
                    spans.append((key, vst, m.duration))
                    if vc is not None and getattr(m, "creation_source", "") == "filename":
                        logs.append(
                            f"[配对] {Path(v).name} 无可用容器拍摄时间，"
                            f"按文件名识别为 {m.creation_time.astimezone():%m-%d %H:%M:%S}")
                    # 只有探测到有效信息才写缓存：探测失败若也缓存住
                    # (mtime, None, 0.0)，之后每次对齐都会复用「无拍摄时间」，
                    # 永远配不上（大文件读元数据失败后曾出现）。
                    if vst is not None or m.duration:
                        self.cache[key] = (mtime, vc, m.duration)
                except Exception as e:  # noqa: BLE001
                    spans.append((key, None, 0.0))
                    logs.append(f"[配对] 视频探测失败 {Path(v).name}: {e}")

            tasks = self.tasks or [
                {"video": k, "fit": None, "manual": False}
                for k, _, _ in spans]
            rows, plan_logs = plan_tasks(
                spans, runs, tasks,
                selected=self.selected or None,
                new_datas=self.new_datas or None,
                tol=TOL)
            logs.extend(plan_logs)
            align_info = rows
            pairs = [(Path(r["video"]), Path(r["fit"]) if r["fit"] else None)
                     for r in rows]
        except Exception as e:  # noqa: BLE001
            err = str(e)
        _job_emit(lambda: self.sig.paired.emit(
            self.token, pairs, logs, err, self.merge, align_info))


def _job_emit(fn):
    """窗口已关闭时 Qt 信号源会失效，静默忽略即可。"""
    try:
        fn()
    except RuntimeError:
        pass


# ------------------------------------------------------------ 批量任务子窗口
class TaskListDialog(QDialog):
    """批量任务管理子窗口：表格够宽，长文件名一目了然，不再挤在左栏里。"""

    COL_W = (40, 306, 262, 96, 96, 268)  # 编号/视频/数据/偏移/状态/时间区段

    def __init__(self, mw):
        super().__init__(mw)
        self.mw = mw
        self.setWindowTitle("批量任务列表 — fit-overlay")
        self.setWindowFlag(Qt.Window, True)          # 独立窗口，可最小化/最大化
        # 初始大小不超过所在屏幕的可用区（小屏/高缩放下 1120 宽会溢出）
        scr = (mw.screen() if mw is not None and hasattr(mw, "screen")
               else QApplication.primaryScreen())
        av = scr.availableGeometry() if scr is not None else QRect(0, 0, 1920, 1080)
        self.resize(max(640, min(1120, av.width() - 48)),
                    max(300, min(540, av.height() - 80)))
        self.setMinimumSize(max(600, min(820, av.width() - 40)),
                            max(260, min(380, av.height() - 60)))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        hint = QLabel("配对只看两个时间区段是否重合：FIT「起点→终点」与视频"
                      "「拍摄开始→结束」，有重合就配（与两个起点相差多少无关）。"
                      "「偏移」列是自动算出的秒数，留空或写「自动」= 各自按元数据对齐，"
                      "手填则覆盖；双击「数据」列可手动指定，手动指定的行不会被自动对齐覆盖。")
        hint.setObjectName("dim")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        tbl = self.tbl = QTableWidget(0, 6)
        tbl.setHorizontalHeaderLabels(["编号", "视频", "数据", "偏移(s)", "状态",
                                       "事件日期 · 时间区段（FIT / 视频）"])
        tbl.verticalHeader().setVisible(False)
        tbl.verticalHeader().setDefaultSectionSize(26)
        tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        tbl.setSelectionMode(QAbstractItemView.ExtendedSelection)
        # 只允许双击/按键进入编辑，单击绝不弹编辑器（避免与显示文字叠加）
        tbl.setEditTriggers(QAbstractItemView.DoubleClicked
                            | QAbstractItemView.EditKeyPressed)
        tbl.setAlternatingRowColors(True)
        tbl.setWordWrap(False)
        tbl.setItemDelegate(ElideDelegate(tbl))
        hh = tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.Interactive)
        hh.setSectionResizeMode(2, QHeaderView.Interactive)
        hh.setSectionResizeMode(3, QHeaderView.Fixed)
        hh.setSectionResizeMode(4, QHeaderView.Fixed)
        hh.setSectionResizeMode(5, QHeaderView.Interactive)
        hh.setStretchLastSection(False)
        for i, wpx in enumerate(self.COL_W):
            tbl.setColumnWidth(i, wpx)
        tbl.itemSelectionChanged.connect(self._sel_changed)
        tbl.cellDoubleClicked.connect(self._cell_dbl)
        tbl.itemChanged.connect(self._on_item_changed)
        lay.addWidget(tbl, 1)

        btns = QHBoxLayout()
        btns.setSpacing(6)
        # 注意：clicked 会带一个 bool 参数，必须包一层 lambda，
        # 否则 _add_videos(False) 会被当成「已给路径列表」而根本不弹选择框
        for txt, fn in (("＋视频", lambda: mw._add_videos()),
                        ("＋数据", lambda: mw._add_data()),
                        ("按时间对齐", lambda: mw._auto_pair()),
                        ("上移", lambda: self.move(-1)),
                        ("下移", lambda: self.move(1)),
                        ("移除", self.remove_selected),
                        ("清空", self.clear_all)):
            b = QPushButton(txt)
            b.setObjectName("ghost")
            if txt == "＋数据":
                b.setToolTip("添加 FIT/GPX，按两个时间区段是否重合自动对齐整张任务表；"
                             "要给某一行单独指定，双击该行的「数据」列")
            elif txt == "按时间对齐":
                b.setToolTip("原「自动配对」：按 FIT 记录区段与视频拍摄区段的"
                             "重合重新对齐全部任务（保留手动指定的行）")
            b.clicked.connect(fn)
            btns.addWidget(b)
        btns.addStretch(1)
        bc = QPushButton("关闭")
        bc.clicked.connect(self.hide)
        btns.addWidget(bc)
        lay.addLayout(btns)

        self.reload()

    # ------------------------------------------------------------ 表格数据
    def reload(self):
        tbl = self.tbl
        tasks = self.mw.task_list
        tbl.blockSignals(True)
        tbl.setRowCount(len(tasks))

        def cell(txt, editable=False):
            it = QTableWidgetItem(txt)
            it.setToolTip(txt)
            if not editable:
                it.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
            return it

        for i, t in enumerate(tasks):
            tbl.setItem(i, 0, cell(f"{i + 1:02d}"))
            tbl.setItem(i, 1, cell(t["video"].name))
            tbl.setItem(i, 2, cell(t["fit"].name if t["fit"] else "无（全透明）"))
            tbl.setItem(i, 5, self._event_cell(t))
            off, ao = t.get("offset"), t.get("auto_offset")
            if off is None:
                otxt = "自动" if ao is None else f"自动 {ao:+.0f}s"
            else:
                otxt = f"{off:+.1f}s"
            oit = cell(otxt, editable=True)
            note = str(t.get("align_note") or "")
            if note:
                oit.setToolTip(f"{otxt}\n{note}")
                if note.startswith("⚠") or note.startswith("按文件名"):
                    oit.setForeground(QColor("#FFC978"))
            tbl.setItem(i, 3, oit)
            st = cell(str(t.get("status", "等待")))
            s = str(t.get("status", ""))
            if s.startswith("失败"):
                st.setForeground(QColor("#FF6B6B"))
            elif s == "完成":
                st.setForeground(QColor("#4ADE80"))
            elif s == "处理中":
                st.setForeground(QColor(ACCENT))
            tbl.setItem(i, 4, st)
        tbl.blockSignals(False)

    def _event_cell(self, t: dict) -> QTableWidgetItem:
        """显示 FIT 记录区段 / 视频拍摄区段，按「两区段是否重合」核对配对。

        配对只比较两个时间区段有没有交集，绝不比较「FIT 起点」与「视频拍摄
        时刻」相差多少：分段录像第二段可能比开表晚几十分钟才开始，但整段
        仍落在记录区段里。只有两个区段完全不相交才判为可疑（历史事故是
        10-22 的视频配到别的日期的 FIT）。只读缓存，不触发探测。
        """
        from datetime import datetime, timedelta, timezone
        from .pairing import TOL, overlap_window
        mw = self.mw
        fit_dt = vid_dt = None
        f_dur = v_dur = 0.0
        f, v = t.get("fit"), t.get("video")
        if f:
            run = mw._run_cache.get(str(Path(f).resolve()))
            if run is None and getattr(mw, "run", None) is not None:
                if str(getattr(mw.run, "source", "")) == str(f):
                    run = mw.run
            fit_dt = getattr(run, "start_time", None)
            f_dur = float(getattr(run, "total_time", 0) or 0)
        if v:
            vk = str(Path(v).resolve())
            meta = mw._probe_cache.get(vk)
            if meta is None and getattr(mw, "meta", None) is not None \
                    and getattr(mw, "_video_path", None) == v:
                meta = mw.meta
            vid_dt = getattr(meta, "creation_time", None)
            v_dur = float(getattr(meta, "duration", 0) or 0)
            ent = mw._pair_probe_cache.get(vk)
            if ent and len(ent) >= 3:
                # 配对缓存里有更完整的探测结果：补上缺失的时刻/时长，
                # 否则区段会退化成一个 1 秒的点，看起来像「不重合」
                if vid_dt is None:
                    vid_dt = ent[1]
                if v_dur <= 0:
                    v_dur = float(ent[2] or 0)

        def aware(dt):
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

        def loc(dt):
            if dt is None:
                return "—"
            try:
                return aware(dt).astimezone().strftime("%m-%d %H:%M")
            except (ValueError, OSError, TypeError):
                return "—"

        def seg(dt, dur):
            """时间区段 → '11-15 08:01~09:42'（跨天时末段也带日期）。"""
            if dt is None:
                return "—"
            try:
                a = aware(dt).astimezone()
                b = a + timedelta(seconds=max(float(dur or 0), 1.0))
                s = a.strftime("%m-%d %H:%M")
                e = b.strftime("%m-%d %H:%M") if a.date() != b.date() \
                    else b.strftime("%H:%M")
                return f"{s}~{e}"
            except (ValueError, OSError, TypeError):
                return "—"

        fit_seg, vid_seg = seg(fit_dt, f_dur), seg(vid_dt, v_dur)
        ov = raw = gap = None
        lo = hi = None
        diff = None
        if fit_dt is not None and vid_dt is not None:
            try:
                fts = aware(fit_dt).timestamp()
                vts = aware(vid_dt).timestamp()
                diff = abs(fts - vts)
                ov, raw, lo, hi = overlap_window(
                    vts, max(v_dur, 1.0), fts, fts + max(f_dur, 1.0), tol=TOL)
                gap = -raw if raw <= 0 else 0.0    # 两个区段之间的空隙（秒）
            except (ValueError, TypeError, OSError):
                ov = raw = gap = diff = None

        def hm(ts):
            """时间戳 → 本地 HH:MM。"""
            if ts is None:
                return "—"
            try:
                return datetime.fromtimestamp(float(ts), timezone.utc) \
                    .astimezone().strftime("%H:%M")
            except (ValueError, OSError, OverflowError, TypeError):
                return "—"

        def loc_range(a, b):
            return "—" if a is None or b is None else f"{hm(a)}~{hm(b)}"

        # 左栏永远是 FIT 记录区段、右栏永远是视频拍摄区段；同日省略视频日期
        vshort = vid_seg
        if fit_dt is not None and vid_dt is not None:
            same_day = loc(fit_dt)[:5] == loc(vid_dt)[:5]
            if same_day and "~" in vid_seg:
                vshort = vid_seg[6:]
        if fit_dt is None:
            txt = f"— / {vid_seg}"          # 没配数据，别把视频区段误看成 FIT
        elif ov is not None and ov <= 0:
            # 不重合时两个日期都要露出来，别让时分掩盖跨天错配
            txt = f"⚠ {fit_seg} / {vid_seg}"
        else:
            txt = f"{fit_seg} / {vshort}"

        ao = t.get("auto_offset")
        if fit_dt is None:
            verdict = "未指定数据（该片段输出全透明图层）"
        elif ov is None:
            verdict = "时间信息未读全，无法判断区段重合"
        elif raw > 0:
            verdict = (f"区段重合 {raw / 60:.1f} 分钟 "
                       f"({loc_range(lo, hi)}) → 已按区段配对")
        elif ov > 0:
            verdict = f"两区段未真正相交，仅靠 {TOL:.0f}s 时钟容差相邻 → 已配"
        else:
            verdict = (f"⚠ 两个时间区段不重合（相隔 {gap / 60:.1f} 分钟），"
                       "很可能配错了数据文件！")
        tip = (f"FIT 记录区段：{fit_seg}\n视频拍摄区段：{vid_seg}\n"
               f"配对依据：{verdict}\n"
               + (f"两起点相差 {diff / 60:.1f} 分钟（仅供参考，不是配对依据）\n"
                  if diff is not None else "")
               + (f"自动 offset：{ao:+.0f}s\n" if ao is not None else "")
               + "（载入任务后刷新；配对只看两个时间区段是否重合）")
        it = QTableWidgetItem(txt)
        it.setToolTip(tip)
        it.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
        if ov is not None and ov <= 0:
            it.setForeground(QColor("#FF6B6B") if gap > 3600
                             else QColor("#FFC978"))
        elif raw is not None and raw <= 0:
            it.setForeground(QColor("#FFC978"))
        return it

    def sync_offsets(self):
        """把表格里手填的偏移读回任务列表。"""
        tbl = self.tbl
        for i, t in enumerate(self.mw.task_list):
            it = tbl.item(i, 3)
            if it is None:
                continue
            txt = it.text().strip()
            if txt == "" or txt.startswith("自动"):
                t["offset"] = None
                continue
            try:
                t["offset"] = float(txt.replace("s", ""))
            except ValueError:
                pass

    def set_status(self, idx: int):
        """刷新某一行状态列（task_list 里的 status 已更新）。"""
        if not (0 <= idx < self.tbl.rowCount()):
            return
        s = str(self.mw.task_list[idx].get("status", "等待"))
        self.tbl.blockSignals(True)
        it = QTableWidgetItem(s)
        it.setToolTip(s)
        it.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
        if s.startswith("失败"):
            it.setForeground(QColor("#FF6B6B"))
        elif s == "完成":
            it.setForeground(QColor("#4ADE80"))
        elif s == "处理中":
            it.setForeground(QColor(ACCENT))
        self.tbl.setItem(idx, 4, it)
        self.tbl.blockSignals(False)

    def set_offset_cell(self, idx: int, txt: str):
        """刷新某一行的偏移列（主窗口调 spinner 后同步显示，不再触发 itemChanged）。"""
        if not (0 <= idx < self.tbl.rowCount()):
            return
        it = self.tbl.item(idx, 3)
        if it is None:
            return
        self.tbl.blockSignals(True)
        it.setText(txt)
        it.setToolTip(txt)
        self.tbl.blockSignals(False)

    def _on_item_changed(self, it):
        self.sync_offsets()
        if it is None or it.column() != 3:
            return
        mw = self.mw
        idx = it.row()
        if idx != getattr(mw, "_cur_task_idx", -1) \
                or not (0 <= idx < len(mw.task_list)):
            return
        t = mw.task_list[idx]
        # 表格里手改了当前任务的偏移 → 预览 spinner 跟着变
        off = t.get("offset")
        mw._show_offset(float(off) if off is not None
                        else float(t.get("auto_offset") or 0.0))

    # ------------------------------------------------------------ 行操作
    def selected_rows(self) -> list[int]:
        return sorted({i.row() for i in self.tbl.selectedIndexes()})

    def select_row(self, i: int):
        if 0 <= i < self.tbl.rowCount():
            self.tbl.selectRow(i)

    def move(self, delta: int):
        rows = self.selected_rows()
        if not rows:
            return
        i = rows[0]
        j = i + delta
        tasks = self.mw.task_list
        if 0 <= j < len(tasks):
            tasks[i], tasks[j] = tasks[j], tasks[i]
            self.reload()
            self.mw._refresh_summary_count()
            self.tbl.selectRow(j)

    def remove_selected(self):
        rows = self.selected_rows()
        tasks = self.mw.task_list
        for i in sorted(rows, reverse=True):
            if i < len(tasks):
                tasks.pop(i)
        self.reload()
        self.mw._refresh_summary_count()
        rows2 = self.selected_rows()
        if rows2:
            self.mw._load_task(rows2[0])

    def clear_all(self):
        if not self.mw.task_list:
            return
        if QMessageBox.question(self, "清空任务列表",
                                f"确定清空全部 {len(self.mw.task_list)} 条任务？") \
                != QMessageBox.Yes:
            return
        self.mw.task_list.clear()
        self.reload()
        self.mw._refresh_summary_count()

    # ------------------------------------------------------------ 交互
    def _sel_changed(self):
        rows = self.selected_rows()
        if not rows:
            return
        if rows[0] == getattr(self.mw, "_cur_task_idx", -1):
            return                        # 已经是当前载入的任务，别重复读盘
        self.mw._load_task(rows[0])

    def _cell_dbl(self, row, col):
        mw = self.mw
        if not (0 <= row < len(mw.task_list)):
            return
        t = mw.task_list[row]
        if col == 2:      # 数据列 → 选 FIT/GPX
            p, _ = QFileDialog.getOpenFileName(
                self, "选择 FIT/GPX（取消则该片段输出全透明）",
                str(mw.paths["data"]), "数据 (*.fit *.gpx)")
            if not p:
                return
            t["fit"] = Path(p)
            # 人工指定：之后的自动对齐不覆盖这一行
            t["manual"] = True
            t["offset"] = None      # 手填偏移是针对旧数据算的，换数据后回到自动
            t.pop("auto_offset", None)
            t.pop("align_note", None)
        elif col == 1:    # 视频列 → 换视频（换完按新时间重新对齐）
            p, _ = QFileDialog.getOpenFileName(
                self, "选择视频", str(mw.paths["video"]),
                VIDEO_FILTER)
            if not p:
                return
            t["video"] = Path(p)
            t["manual"] = False
            t["offset"] = None      # 换视频后拍摄起点变了，手填偏移作废
            t.pop("auto_offset", None)
            t.pop("align_note", None)
        else:
            return
        self.reload()
        mw._refresh_summary_count()
        mw._load_task(row)
        if col == 1:
            mw._pair_unassigned()


# ------------------------------------------------------------------ 颜色按钮
class ColorButton(QPushButton):
    changed = Signal(str)

    def __init__(self, color: str = "#FF7A45", parent=None):
        super().__init__(parent)
        self._color = color
        self.setFixedSize(46, 26)
        self._paint()

    def _paint(self):
        self.setStyleSheet(f"background:{self._color[:7]}; border-radius:6px; "
                           f"border:1px solid #333C4E;")

    def color(self) -> str:
        return self._color

    def set_color(self, c: str):
        self._color = c
        self._paint()

    def mouseReleaseEvent(self, e):
        c = QColorDialog.getColor(QColor(self._color[:7]), self, "选择颜色")
        if c.isValid():
            self._color = c.name().upper()
            self._paint()
            self.changed.emit(self._color)
        super().mouseReleaseEvent(e)


# ------------------------------------------------------------------ 预览画布
class PreviewCanvas(QWidget):
    sig_selected = Signal(object)          # widget id or None
    sig_moving = Signal(str, float, float)   # id, x_norm, y_norm
    sig_scaled = Signal(str, float)        # id, scale factor

    def __init__(self, parent=None):
        super().__init__(parent)
        # 不能比中栏最小宽度还宽：以前 520 会把画布右侧伸到右栏底下被盖住
        self.setMinimumSize(360, 240)
        self.setMouseTracking(True)
        self._cw, self._ch = 1920, 1080
        self._base: QImage | None = None
        self._items: list[dict] = []
        self._sel: str | None = None
        self._drag: tuple | None = None
        self._hint = "选择左侧的 视频 与 数据 文件，或直接拖进窗口\n即可在这里实时预览叠加效果\n\n拖动数据卡片可调整位置，滚轮缩放大小"

    def set_canvas(self, w: int, h: int):
        self._cw, self._ch = max(1, w), max(1, h)

    def set_scene(self, base: QImage | None, items: list[dict]):
        self._base = base
        self._items = items
        self.update()

    def set_selected(self, wid):
        if self._sel != wid:
            self._sel = wid
            self.update()

    def _fit(self) -> QRectF:
        w, h = self.width(), self.height()
        s = min(w / self._cw, h / self._ch)
        tw, th = self._cw * s, self._ch * s
        return QRectF((w - tw) / 2, (h - th) / 2, tw, th)

    def _to_canvas(self, pos: QPointF) -> QPointF:
        r = self._fit()
        if r.width() <= 0:
            return QPointF(0, 0)
        return QPointF((pos.x() - r.x()) / r.width() * self._cw,
                       (pos.y() - r.y()) / r.height() * self._ch)

    def _map_rect(self, rect: QRectF) -> QRectF:
        r = self._fit()
        s = r.width() / self._cw
        return QRectF(r.x() + rect.x() * s, r.y() + rect.y() * s,
                      rect.width() * s, rect.height() * s)

    # -------------------------------------------------------- 绘制
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.Antialiasing)
        c = colors()
        grad = QLinearGradient(0, 0, self.width(), self.height())
        grad.setColorAt(0.0, QColor(c["canvas"]))
        grad.setColorAt(1.0, QColor(c.get("canvas_bg", c["canvas"])))
        p.fillRect(self.rect(), grad)
        r = self._fit()
        # 画面底板
        p.setPen(QPen(QColor(c["canvas_frame"]), 1))
        p.setBrush(QColor(c["canvas_bg"]))
        p.drawRoundedRect(r, 10, 10)
        if self._base is not None:
            p.drawImage(r, self._base)
        for it in self._items:
            if it.get("img") is not None:
                p.drawImage(self._map_rect(it["rect"]), it["img"])
        # 选中/悬停框
        for it in self._items:
            if it["id"] == self._sel:
                p.setPen(QPen(QColor(c["accent"]), 2, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawRect(self._map_rect(it["rect"]))
            elif it["id"] == getattr(self, "_hover", None):
                p.setPen(QPen(QColor(180, 190, 205, 120), 1, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawRect(self._map_rect(it["rect"]))
        if self._base is None and not self._items:
            # 空态：居中的提示卡片
            cw = min(440.0, max(240.0, self.width() - 60.0))
            ch = 152.0
            hr = QRectF((self.width() - cw) / 2, (self.height() - ch) / 2, cw, ch)
            p.setPen(QPen(QColor(c["canvas_frame"]), 1))
            p.setBrush(QColor(c.get("panel", c["canvas_bg"])))
            p.drawRoundedRect(hr, 16, 16)
            p.setPen(QColor(c["accent"]))
            ft = QFont()
            ft.setPointSize(14)
            ft.setBold(True)
            p.setFont(ft)
            p.drawText(QRectF(hr.x(), hr.y() + 16, cw, 28), Qt.AlignCenter,
                       "实时预览")
            p.setPen(QColor(c["hint"]))
            fh = QFont()
            fh.setPointSize(10)
            p.setFont(fh)
            p.drawText(QRectF(hr.x() + 18, hr.y() + 46, cw - 36, ch - 58),
                       int(Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap),
                       self._hint)

    # -------------------------------------------------------- 交互
    def _hit(self, c: QPointF):
        for it in reversed(self._items):
            if it.get("draggable", True) and it["rect"].contains(c):
                return it
        return None

    def mousePressEvent(self, e):
        c = self._to_canvas(e.position())
        it = self._hit(c)
        self._sel = it["id"] if it else None
        self.sig_selected.emit(self._sel)
        if it:
            self._drag = (it["id"], c - it["rect"].topLeft())
        self.update()

    def mouseMoveEvent(self, e):
        c = self._to_canvas(e.position())
        if self._drag:
            wid, off = self._drag
            for it in self._items:
                if it["id"] == wid:
                    tl = c - off
                    x = max(0.0, min(tl.x(), self._cw - it["rect"].width()))
                    y = max(0.0, min(tl.y(), self._ch - it["rect"].height()))
                    it["rect"].moveTopLeft(QPointF(x, y))
                    self.sig_moving.emit(wid, x / self._cw, y / self._ch)
                    break
            self.update()
        else:
            it = self._hit(c)
            hv = it["id"] if it else None
            if hv != getattr(self, "_hover", None):
                self._hover = hv
                self.update()
            self.setCursor(Qt.OpenHandCursor if it else Qt.ArrowCursor)

    def mouseReleaseEvent(self, _):
        self._drag = None
        self.setCursor(Qt.ArrowCursor)

    def wheelEvent(self, e):
        if self._sel:
            factor = 1.06 if e.angleDelta().y() > 0 else 1 / 1.06
            self.sig_scaled.emit(self._sel, factor)
            e.accept()
        else:
            super().wheelEvent(e)


# ------------------------------------------------------------------ 流水线线程
class _Pipeline(QObject):
    log = Signal(str)
    prog = Signal(float, str)
    done = Signal(bool, str)

    def __init__(self, project, video, fit, layout, opts):
        super().__init__()
        self._args = (project, video, fit, layout, opts)
        self._stop = threading.Event()
        self.out: dict = {}

    def stop(self):
        self._stop.set()

    def run(self):
        project, video, fit, layout, opts = self._args
        try:
            out = run_pipeline(project, video, fit, layout, opts,
                               log=self.log.emit,
                               prog=lambda f, t: self.prog.emit(f, t),
                               should_stop=self._stop.is_set)
            self.out = out
            v = out.get("video")
            self.done.emit(True, f"全部完成 → {v.name if v else '图层已生成'}")
        except Exception as e:  # noqa: BLE001
            self.done.emit(False, str(e))


class _Batch(QObject):
    """批量流水线：多个「视频 + FIT」片段依次处理。"""
    log = Signal(str)
    prog = Signal(float, str)
    task = Signal(int, object, str)
    done = Signal(bool, str)

    def __init__(self, project, paths_tasks, layout, opts):
        super().__init__()
        self._args = (project, paths_tasks, layout, opts)
        self._stop = threading.Event()
        self.result: dict = {}

    def stop(self):
        self._stop.set()

    def run(self):
        project, tasks, layout, opts = self._args
        try:
            res = run_batch(
                project, tasks, layout, opts,
                log=self.log.emit,
                prog=lambda f, t: self.prog.emit(f, t),
                should_stop=self._stop.is_set,
                on_task=lambda i, ok, m: self.task.emit(i, ok, m))
            self.result = res
            self.done.emit(True, f"批量完成 {res['ok']}/{res['total']}")
        except Exception as e:  # noqa: BLE001
            self.done.emit(False, str(e))


class _FetchModel(QObject):
    """后台预下载 Whisper 模型，避免界面卡住。"""
    log = Signal(str)
    done = Signal(bool, str)

    def __init__(self, name: str, models_dir: Path):
        super().__init__()
        self.name = name
        self.models_dir = models_dir

    def run(self):
        try:
            fetch_model(self.name, self.models_dir, progress_cb=self.log.emit)
            self.done.emit(True, f"{self.name} 下载完成，可以开始转写了")
        except Exception as e:  # noqa: BLE001
            self.done.emit(False, f"{self.name} 下载失败：{e}")


# ------------------------------------------------------------------ 主窗口
# ------------------------------------------------------------ 素材默认位置设置
class PathSetupDialog(QDialog):
    """选择素材根目录（视频 / 数据 / 图层 / 字幕 / 素材 的默认位置）。

    首次启动（layout.json 里 paths.root 为空）时强制弹出，确认前进不了主界面；
    之后可在「输出」页的「素材目录 → 更改目录…」再次打开。
    """

    def __init__(self, layout: dict, project: Path, first_run: bool = False,
                 parent=None):
        super().__init__(parent)
        self._layout = layout
        self._project = Path(project)
        self._first_run = first_run
        self._selected: Path | None = None
        self.setModal(True)
        self.setWindowTitle("首次启动 · 设置素材默认位置" if first_run
                            else "更改素材默认位置")
        self.setMinimumWidth(640)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)

        title = QLabel("选择素材默认位置" if first_run else "更改素材默认位置")
        title.setObjectName("title")
        lay.addWidget(title)
        desc = QLabel(
            "添加的视频、FIT/GPX 数据，以及输出的图层 / 字幕 / 预览片，默认都会放在"
            "这个根目录下的 视频 / 数据 / 图层 / 字幕 / 素材 子文件夹里。\n"
            "以后可在右侧「输出」页 →「素材目录」→「更改目录…」随时修改。")
        desc.setObjectName("dim")
        desc.setWordWrap(True)
        lay.addWidget(desc)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(QLabel("素材根目录"))
        p0 = (layout.get("paths") or {}).get("root") or ""
        initial = str(p0) if str(p0).strip() else str(Path.home() / "跑步素材")
        self.root_edit = QLineEdit(initial)
        self.root_edit.setPlaceholderText("例如 D:\\跑步素材（点「浏览…」选择文件夹）")
        self.root_edit.setClearButtonEnabled(True)
        self.root_edit.textChanged.connect(self._update_preview)
        self.root_edit.returnPressed.connect(self._confirm)
        browse = QPushButton("浏览…")
        browse.setObjectName("ghost")
        browse.clicked.connect(self._browse)
        row.addWidget(self.root_edit, 1)
        row.addWidget(browse)
        lay.addLayout(row)

        box = QGroupBox("将使用以下位置")
        f = _form_layout(box)
        self._preview: dict[str, QLabel] = {}
        for key, caption in (("video", "视频（输入）"),
                             ("data", "FIT/GPX 数据（输入）"),
                             ("layers", "图层输出"), ("subs", "字幕输出"),
                             ("assets", "预览片 / 说明")):
            lab = QLabel("")
            lab.setObjectName("dim")
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            f.addRow(caption, lab)
            self._preview[key] = lab
        lay.addWidget(box)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        if first_run:
            hint = QLabel("尚未设置过默认位置：选定后才能进入主界面。")
            hint.setObjectName("dim")
            hint.setWordWrap(True)
            btns.addWidget(hint, 1)
        else:
            btns.addStretch(1)
        cancel = QPushButton("退出程序" if first_run else "取消")
        cancel.clicked.connect(self.reject)
        self.btn_ok = QPushButton("使用此目录" if first_run else "确定")
        self.btn_ok.setObjectName("primary")
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self._confirm)
        btns.addWidget(cancel)
        btns.addWidget(self.btn_ok)
        lay.addLayout(btns)
        self._update_preview()

    def selected_root(self) -> Path | None:
        return self._selected

    def _preview_layout(self) -> dict:
        """按输入框当前内容生成一份临时 layout（不动用户 layout）。"""
        root = self.root_edit.text().strip().strip('"')
        lay = copy.deepcopy(self._layout)
        lay.setdefault("paths", {})
        if root:
            p = Path(root).expanduser()
            if not p.is_absolute():
                p = self._project / p
            set_paths_root(lay, p)
        else:
            lay["paths"]["root"] = ""
        return lay

    def _update_preview(self):
        lay = self._preview_layout()
        paths = resolve_paths(self._project, lay)
        for key, lab in self._preview.items():
            lab.setText(str(paths[key]))
        self.btn_ok.setEnabled(bool(self.root_edit.text().strip()))

    def _browse(self):
        cur = self.root_edit.text().strip().strip('"')
        start = Path(cur).expanduser() if cur else Path.home()
        if not start.is_dir():
            start = start.parent if start.parent.is_dir() else Path.home()
        d = QFileDialog.getExistingDirectory(self, "选择素材根目录", str(start))
        if d:
            self.root_edit.setText(d)

    def _validated_root(self) -> tuple[Path | None, str]:
        """校验输入框：返回 (绝对路径, 错误信息)；错误信息为空表示通过。"""
        raw = self.root_edit.text().strip().strip('"')
        if not raw:
            return None, "请先选择素材根目录"
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = self._project / p
        try:
            p = p.resolve()
        except OSError as e:
            return None, f"路径无法解析：{e}"
        if p.exists() and not p.is_dir():
            return None, f"这是一个文件，不是文件夹：\n{p}"
        return p, ""

    def _confirm(self):
        root, err = self._validated_root()
        if err or root is None:
            QMessageBox.warning(self, "目录不可用", err or "请先选择素材根目录")
            return
        # 提前试建各子文件夹，不可写（只读盘等）时不放行
        lay = copy.deepcopy(self._layout)
        set_paths_root(lay, root)
        try:
            ensure_path_dirs(resolve_paths(self._project, lay))
        except OSError as e:
            QMessageBox.warning(self, "目录不可用",
                                f"无法在此创建素材子文件夹：\n{root}\n\n{e}")
            return
        self._selected = root
        self.accept()


def ensure_paths_configured(project, parent=None) -> bool:
    """首次启动强制设置素材默认位置；已配置直接返回 True。

    返回 False 表示用户在首次设置对话框里退出/关闭，调用方应结束启动。
    """
    project = Path(project)
    lay_path = project / "layout.json"
    layout = load_layout(lay_path)
    if not path_setup_required(layout):
        return True
    dlg = PathSetupDialog(layout, project, first_run=True, parent=parent)
    if dlg.exec() != QDialog.Accepted:
        return False
    root = dlg.selected_root()
    if root is None:
        return False
    set_paths_root(layout, root)
    try:
        ensure_path_dirs(resolve_paths(project, layout))
    except OSError:
        return False
    save_layout(lay_path, layout)
    return True


# ------------------------------------------------------------------ 佳明账号
class _GarminAuth(QObject):
    """后台登录佳明（换取令牌 / 提交两步验证码），避免界面卡住。"""
    done = Signal(bool, object, str)

    def __init__(self, project, action: str, **kw):
        super().__init__()
        self.project = Path(project)
        self.action = action
        self.kw = kw

    def run(self):
        try:
            if self.action == "login":
                res = garmin_sync.start_login(
                    self.project, self.kw.get("email", ""),
                    self.kw.get("password", ""),
                    is_cn=bool(self.kw.get("is_cn", False)))
            else:
                res = garmin_sync.finish_login(
                    self.project, self.kw.get("state"),
                    self.kw.get("code", ""),
                    email=self.kw.get("email", ""),
                    is_cn=bool(self.kw.get("is_cn", False)))
            self.done.emit(True, res, "")
        except Exception as e:  # noqa: BLE001
            self.done.emit(False, None, str(e))


class _GarminFetch(QObject):
    """后台按视频时间从佳明下载 FIT 到缓存目录。"""
    log = Signal(str)
    done = Signal(bool, list, str)

    def __init__(self, project, videos):
        super().__init__()
        self.project = Path(project)
        self.videos = [Path(v) for v in videos]

    def run(self):
        try:
            spans = []
            ff = FFmpeg()
            for v in self.videos:
                try:
                    m = ff.probe(v)
                except Exception as e:  # noqa: BLE001
                    self.log.emit(f"视频探测失败 {v.name}：{e}")
                    continue
                if m.creation_time is None:
                    self.log.emit(f"{v.name} 没有可用拍摄时间，无法按时间下载")
                    continue
                spans.append({
                    "video": str(v),
                    "start": m.creation_time.timestamp(),
                    "duration": float(m.duration or 0.0),
                })
            recs = garmin_sync.fetch_fits(self.project, spans,
                                          log=self.log.emit)
            self.done.emit(True, recs, "")
        except Exception as e:  # noqa: BLE001
            self.done.emit(False, [], str(e))


class GarminDialog(QDialog):
    """佳明账号绑定 / 解绑 / 自动下载开关。"""

    def __init__(self, mw):
        super().__init__(mw)
        self.mw = mw
        self.setWindowTitle("佳明账号 — 自动下载 FIT")
        self.setMinimumWidth(460)
        self._state = None
        self._thread = None
        self._worker = None
        self._acc = garmin_sync.load_account(mw.project)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(8)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        lay.addWidget(self.status_lbl)

        form = QFormLayout()
        self.ed_email = QLineEdit(self._acc.get("email", ""))
        self.ed_email.setPlaceholderText("佳明账号邮箱")
        self.ed_pwd = QLineEdit()
        self.ed_pwd.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_pwd.setPlaceholderText("只用于换取登录令牌，不会保存")
        self.ed_pwd.returnPressed.connect(self._on_login)
        self.ck_cn = QCheckBox("中国区账号（connect.garmin.cn）")
        self.ck_cn.setChecked(bool(self._acc.get("is_cn", False)))
        form.addRow("邮箱", self.ed_email)
        form.addRow("密码", self.ed_pwd)
        form.addRow("", self.ck_cn)
        lay.addLayout(form)

        self.mfa_wrap = QWidget()
        ml = QHBoxLayout(self.mfa_wrap)
        ml.setContentsMargins(0, 0, 0, 0)
        self.lbl_mfa = QLabel("两步验证码")
        self.ed_mfa = QLineEdit()
        self.ed_mfa.setPlaceholderText("佳明发到手机/邮箱的验证码")
        self.ed_mfa.returnPressed.connect(self._on_mfa)
        ml.addWidget(self.lbl_mfa)
        ml.addWidget(self.ed_mfa, 1)
        self.mfa_wrap.setVisible(False)
        lay.addWidget(self.mfa_wrap)

        self.ck_auto = QCheckBox(
            "自动下载 FIT：按视频拍摄时间从佳明下载，生成图层后自动删除")
        self.ck_auto.setChecked(bool(self._acc.get("auto_download", True)))
        self.ck_auto.toggled.connect(self._on_auto)
        lay.addWidget(self.ck_auto)

        brow = QHBoxLayout()
        self.btn_login = QPushButton("绑定并登录")
        self.btn_login.setObjectName("primary")
        self.btn_login.clicked.connect(self._on_login)
        self.btn_mfa = QPushButton("提交验证码")
        self.btn_mfa.clicked.connect(self._on_mfa)
        self.btn_mfa.setVisible(False)
        self.btn_unbind = QPushButton("解绑")
        self.btn_unbind.setObjectName("danger")
        self.btn_unbind.clicked.connect(self._on_unbind)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.close)
        brow.addWidget(self.btn_login)
        brow.addWidget(self.btn_mfa)
        brow.addStretch(1)
        brow.addWidget(self.btn_unbind)
        brow.addWidget(btn_close)
        lay.addLayout(brow)

        note = QLabel(
            "说明：密码只用于向佳明换取登录令牌，不会保存在本机；登录令牌存在"
            "本项目 runtime/ 目录。下载的 FIT 放在 runtime/garmin_cache/，"
            "图层生成完成（或关闭程序）后自动删除，不会动你「数据」目录里自己的文件。")
        note.setObjectName("dim")
        note.setWordWrap(True)
        lay.addWidget(note)

        self._refresh()

    def _refresh(self):
        self._acc = garmin_sync.load_account(self.mw.project)
        acc = self._acc
        if acc.get("bound"):
            who = acc.get("display_name") or acc.get("email") or "佳明账号"
            region = "中国区" if acc.get("is_cn") else "国际区"
            self.status_lbl.setText(
                f"已绑定：{who}（{acc.get('email', '')} · {region}）")
            self.btn_login.setText("重新登录")
            self.btn_unbind.setEnabled(True)
            self.ed_email.setText(acc.get("email", ""))
        else:
            self.status_lbl.setText(
                "未绑定：填写佳明邮箱和密码后点「绑定并登录」。绑定后添加视频会"
                "自动按拍摄时间下载 FIT，不用再手动导出。")
            self.btn_login.setText("绑定并登录")
            self.btn_unbind.setEnabled(False)
        self.ck_auto.setChecked(bool(acc.get("auto_download", True)))

    def _set_busy(self, busy: bool, text: str = ""):
        for w in (self.ed_email, self.ed_pwd, self.ck_cn, self.ck_auto,
                  self.ed_mfa, self.btn_mfa):
            w.setEnabled(not busy)
        self.btn_login.setEnabled(not busy)
        self.btn_unbind.setEnabled(not busy and bool(self._acc.get("bound")))
        if busy:
            self.btn_login.setText("正在登录…")
        elif text:
            self.btn_login.setText(text)
        else:
            self._refresh()

    def _run_auth(self, action: str, **kw):
        if self._thread is not None and self._thread.isRunning():
            return
        self._set_busy(True)
        self._worker = _GarminAuth(self.mw.project, action, **kw)
        self._thread = QThread(self)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.done.connect(self._on_auth_done)
        self._worker.done.connect(self._thread.quit)
        self._thread.finished.connect(self._on_auth_thread_done)
        self._thread.finished.connect(self._thread.deleteLater)
        self._thread.start()

    def _on_auth_thread_done(self):
        self._thread = None
        self._worker = None

    def _on_login(self):
        if not self.ed_email.text().strip() or not self.ed_pwd.text():
            QMessageBox.warning(self, "提示", "请填写佳明账号的邮箱和密码")
            return
        self.mfa_wrap.setVisible(False)
        self.btn_mfa.setVisible(False)
        self.status_lbl.setText("正在登录佳明…")
        self._run_auth("login", email=self.ed_email.text().strip(),
                       password=self.ed_pwd.text(),
                       is_cn=self.ck_cn.isChecked())

    def _on_mfa(self):
        if not self.ed_mfa.text().strip():
            QMessageBox.warning(self, "提示", "请输入两步验证码")
            return
        self.status_lbl.setText("正在验证…")
        self._run_auth("mfa", state=self._state, code=self.ed_mfa.text(),
                       email=self.ed_email.text().strip(),
                       is_cn=self.ck_cn.isChecked())

    def _on_auth_done(self, ok: bool, res, err: str):
        self._set_busy(False)
        if not ok:
            msg = str(err or "登录失败")
            self.mw.log(f"[佳明] 登录失败：{msg}")
            self.status_lbl.setText(f"登录失败：{msg}")
            QMessageBox.warning(self, "佳明登录失败", msg)
            return
        if isinstance(res, dict) and res.get("status") == "mfa":
            self._state = res.get("state")
            self.mfa_wrap.setVisible(True)
            self.btn_mfa.setVisible(True)
            self.btn_mfa.setEnabled(True)
            self.ed_mfa.setFocus()
            self.status_lbl.setText(
                "需要两步验证：请输入佳明发到手机/邮箱的验证码，再点「提交验证码」")
            self.mw.log("[佳明] 需要两步验证码")
            return
        # 绑定成功
        self._state = None
        self.ed_pwd.clear()
        self.ed_mfa.clear()
        self.mfa_wrap.setVisible(False)
        self.btn_mfa.setVisible(False)
        self._refresh()
        acc = self._acc
        who = acc.get("display_name") or acc.get("email") or "佳明账号"
        self.mw.log(f"[佳明] 已绑定佳明账号：{who}（{acc.get('email', '')}）")
        self.mw.status("佳明账号已绑定")
        self.mw._refresh_garmin_ui()
        QMessageBox.information(
            self, "佳明账号已绑定",
            f"已绑定：{who}（{acc.get('email', '')}）\n\n"
            "以后添加视频会自动按拍摄时间从佳明下载 FIT，生成图层后自动删除下载的 FIT。")
        self.mw._garmin_auto_fetch()

    def _on_unbind(self):
        ans = QMessageBox.question(
            self, "解绑佳明账号",
            "解绑后会删除本机保存的佳明登录令牌和下载缓存（不会影响你自己的 "
            "FIT 文件）。确定解绑吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        try:
            garmin_sync.logout(self.mw.project)
        except Exception as e:  # noqa: BLE001
            self.mw.log(f"[佳明] 解绑失败：{e}")
        self.mw._cleanup_garmin_downloads()
        self.mw.log("[佳明] 已解绑佳明账号")
        self.mw.status("佳明账号已解绑")
        self._refresh()
        self.mw._refresh_garmin_ui()

    def _on_auto(self, on: bool):
        try:
            garmin_sync.set_auto_download(self.mw.project, bool(on))
        except Exception as e:  # noqa: BLE001
            self.mw.log(f"[佳明] 保存自动下载开关失败：{e}")
        self.mw._refresh_garmin_ui()
        if on:
            self.mw._garmin_auto_fetch()

    def closeEvent(self, e):
        if self._thread is not None:
            try:
                running = self._thread.isRunning()
            except RuntimeError:
                running = False
            if running:
                QMessageBox.information(self, "提示", "正在登录，请稍候…")
                e.ignore()
                return
        super().closeEvent(e)


class MainWindow(QMainWindow):
    _WIN_DEFAULT = (1460, 920)
    _WIN_MIN = (1180, 760)
    _SPLIT_DEFAULT = (362, 700, 370)

    def __init__(self, project: Path | None = None):
        super().__init__()
        self.project = Path(project or _PROJECT).resolve()
        self.ff = FFmpeg()
        self.layout = load_layout(self.project / "layout.json")
        self.paths = resolve_paths(self.project, self.layout)
        self.run: RunData | None = None
        self.meta = None
        self.preview_t = 0.0
        self._ovr = None          # 预览渲染器缓存
        self._pr = None
        self._base_cache: dict = {}
        self._sel_widget: str | None = None
        self._last_sport: str | None = None
        self._sport_auto_done = False
        self._worker = None
        self._thread = None
        # 批量任务表：[{video, fit, offset, status}]
        self.task_list: list[dict] = []
        self._dir_videos: list[Path] = []
        self._dir_datas: list[Path] = []
        self._pending_datas: list[Path] = []   # 先加数据、后加视频时的待配对数据
        # 佳明账号自动下载：缓存目录里本次下载的 FIT（参与配对，生成后删除）
        self._garmin_files: list[Path] = []
        self._garmin_thread = None
        self._garmin_worker = None
        self._garmin_cbs: list = []
        self._garmin_dlg = None
        self._pair_then = None
        # —— 性能相关缓存 ——
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(3)
        self._job_sig = _JobSignals()
        self._job_sig.preview.connect(self._on_preview_done)
        self._job_sig.loaded.connect(self._on_task_loaded)
        self._job_sig.paired.connect(self._on_paired)
        self._job_sig.event.connect(self._on_event_ready)
        self._pv_token = 0
        self._pv_running = 0
        self._pv_pending = False
        self._pv_items: list[dict] = []
        self._load_token = 0
        self._pair_token = 0
        self._pair_probe_cache: dict = {}
        self._mode_guard = False          # 快捷模式 ↔ 勾选框联动时防信号回环
        self._probe_cache: dict = {}
        self._run_cache: dict = {}
        self._model_cache: dict = {}
        self._accel: dict | None = None     # 字幕推理设备检测结果（惰性缓存）
        self._snap = None          # 供后台线程使用的 layout 深拷贝
        self._snap_sig = ""
        self._event_key = None    # 当前事件解析对应的 (视频/FIT/配置) 指纹
        self._event_running = False
        self._event_timer = QTimer(self)
        self._event_timer.setSingleShot(True)
        self._event_timer.setInterval(300)
        self._event_timer.timeout.connect(self._ensure_event)

        self.setWindowTitle(f"fit-overlay  运动视频数据叠加  v{__version__}")
        self.setAcceptDrops(True)
        self._set_icon()

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.timeout.connect(self._update_preview)
        self._play_timer = QTimer(self)
        self._play_timer.timeout.connect(self._play_step)

        # 界面皮肤：从设置恢复，先应用再建控件，避免闪烁
        # 离屏渲染 / 自动化测试不碰用户的持久化设置
        self._settings = QSettings("fit-overlay", "qtui")
        self._persist = (QApplication.platformName() != "offscreen")
        _ui = self._settings.value("ui/theme", "graphite")
        if _ui not in THEMES:
            _ui = "graphite"
        set_current(_ui)
        _app = QApplication.instance()
        if _app is not None:
            _app.setStyleSheet(build_qss(_ui))

        self._build_ui()
        self._init_window_geometry()
        # 日志区不接管拖放，否则文件路径会被当文本插入而不是添加任务
        self.log_box.setAcceptDrops(False)
        self.log_box.viewport().setAcceptDrops(False)
        self._refresh_widget_list()
        self._load_layout_to_panels()
        if self.wlist.count():                 # 首次启动默认选中第一个挂件，选项区不再空着
            self.wlist.setCurrentRow(0)
        # 目录扫描/模型探测这类磁盘活挪到首帧之后，窗口立刻就能出来
        QTimer.singleShot(0, self._scan_files)
        QTimer.singleShot(0, self._init_garmin)
        QTimer.singleShot(120, self._refresh_model_state)
        # setSizes 必须在窗口可见之后才会被采纳（否则被 sizeHint 覆盖）。
        # 历史设置可能被离屏测试写成 [0,0,0]，直接恢复会把预览区压没，
        # 所以先校验：三栏都得有合理宽度，否则回退到默认比例。
        saved = self._settings.value("win/split")
        sizes = None
        if saved:
            try:
                cand = [int(s) for s in saved]
                if len(cand) == 3 and min(cand) >= 80 and sum(cand) >= 600:
                    sizes = cand
            except (TypeError, ValueError):
                sizes = None
        # 保存的是上次窗口宽度下的像素值：按比例缩放到当前宽度，
        # 换分辨率 / 缩放比 / 换了显示器后三栏比例不会失真。
        self._split_saved = list(sizes) if sizes else list(self._SPLIT_DEFAULT)
        self._apply_split()
        QTimer.singleShot(0, self._apply_split)
        self._install_shortcuts()
        self.status("就绪")

    # ------------------------------------------------------------ 屏幕适配
    def _screen_avail(self) -> QRect:
        """当前窗口所在屏幕（未显示时取主屏）的可用区（不含任务栏/Dock）。"""
        app = QApplication.instance()
        scr = None
        if app is not None:
            try:
                scr = app.screenAt(self.frameGeometry().center())
            except Exception:  # noqa: BLE001
                scr = None
            scr = scr or app.primaryScreen()
        return scr.availableGeometry() if scr is not None else QRect(0, 0, 1920, 1080)

    def _init_window_geometry(self):
        """初始窗口大小/最小尺寸跟随屏幕：小屏、高缩放比下窗口不溢出屏幕。"""
        av = self._screen_avail()
        # 最小尺寸：优先用设计值 1180x760；屏幕放不下就退到可用区，
        # 但绝不小于布局自身的最小尺寸（低于它中栏按钮/提示会被切掉）。
        hint = self.minimumSizeHint()
        hard_w = max(960, hint.width())
        hard_h = max(540, hint.height())
        self.setMinimumSize(
            max(hard_w, min(self._WIN_MIN[0], av.width() - 32)),
            max(hard_h, min(self._WIN_MIN[1], av.height() - 44)))
        self._clamp_to_screen()
        # 还原上次位置/大小；没有记录或被屏幕拒绝时按可用区取默认大小并居中
        g = self._settings.value("win/geometry")
        restored = False
        if g is not None:
            try:
                restored = bool(self.restoreGeometry(g))
            except Exception:  # noqa: BLE001
                restored = False
        if not restored:
            dw, dh = self._WIN_DEFAULT
            self.resize(max(self.minimumWidth(), min(dw, av.width() - 48)),
                        max(self.minimumHeight(), min(dh, av.height() - 72)))
            fg = self.frameGeometry()
            fg.moveCenter(av.center())
            self.move(fg.topLeft())
        self._clamp_to_screen()

    def _clamp_to_screen(self):
        """把窗口夹回所在屏幕可用区：标题栏不跑到屏幕外，宽高不超出可用区。"""
        app = QApplication.instance()
        if app is None:
            return
        av = self._screen_avail()
        w = max(self.minimumWidth(), min(self.width(), av.width()))
        h = max(self.minimumHeight(), min(self.height(), av.height()))
        if (w, h) != (self.width(), self.height()):
            self.resize(w, h)
        fg = self.frameGeometry()
        x = min(max(fg.left(), av.left()), av.right() + 1 - fg.width())
        y = min(max(fg.top(), av.top()), av.bottom() + 1 - fg.height())
        if (x, y) != (fg.left(), fg.top()):
            self.move(x, y)

    def _apply_split(self):
        """按当前分栏总宽等比设置三栏宽度（各栏最小宽由 Qt 兜底）。"""
        widths = getattr(self, "_split_saved", None) or list(self._SPLIT_DEFAULT)
        total = float(sum(widths)) or 1.0
        sw = self._split.width() - 12          # 减去两条 6px 分隔条
        if sw > 200:
            vals = [max(1, round(w * sw / total)) for w in widths]
        else:
            vals = list(widths)                # 未布局时先给设计比例
        self._split.setSizes(vals)

    # ------------------------------------------------------------ 图标
    def _set_icon(self):
        for p in (self.project / "icon.png", self.project / "素材" / "icon.png"):
            if p.exists():
                self.setWindowIcon(QIcon(str(p)))
                return

    # ------------------------------------------------------------ 基础
    def log(self, msg: str):
        self.log_box.appendPlainText(msg)
        sb = self.log_box.verticalScrollBar()
        sb.setValue(sb.maximum())

    # ------------------------------------------------------------ 快捷键
    def _install_shortcuts(self):
        """空格播放/暂停；Del 删挂件；方向键微调选中挂件位置（Shift=细调）。"""
        from PySide6.QtGui import QKeySequence, QShortcut
        QShortcut(QKeySequence(Qt.Key_Space), self,
                  activated=self._toggle_play)
        QShortcut(QKeySequence(Qt.Key_Delete), self,
                  activated=self._del_widget)
        QShortcut(QKeySequence(Qt.Key_Backspace), self,
                  activated=self._del_widget)
        for key, (dx, dy) in ((Qt.Key_Left, (-1, 0)), (Qt.Key_Right, (1, 0)),
                              (Qt.Key_Up, (0, -1)), (Qt.Key_Down, (0, 1))):
            QShortcut(QKeySequence(key), self,
                      activated=lambda d=dx, e=dy: self._nudge(d, e, 0.005))
            QShortcut(QKeySequence("Shift+" + {Qt.Key_Left: "Left",
                                                Qt.Key_Right: "Right",
                                                Qt.Key_Up: "Up",
                                                Qt.Key_Down: "Down"}[key]),
                      self, activated=lambda d=dx, e=dy: self._nudge(d, e, 0.001))

    def _nudge(self, dx: float, dy: float, step: float):
        spec = self._find_widget(self._sel_widget)
        if spec is None:
            return
        spec["x"] = round(max(0.0, min(1.0, spec.get("x", 0) + dx * step)), 4)
        spec["y"] = round(max(0.0, min(1.0, spec.get("y", 0) + dy * step)), 4)
        self._schedule_preview()

    def status(self, msg: str):
        # 状态文字再长也不能把进度条挤没、更不许换行顶到别的控件上
        self.status_lbl.setText(msg)

    def _save_layout(self):
        try:
            save_layout(self.project / "layout.json", self.layout)
            self.status("布局已保存")
        except Exception as e:  # noqa: BLE001
            self.log(f"[错误] 保存布局失败: {e}")

    # ------------------------------------------------------------ 素材目录
    def _refresh_path_labels(self):
        for key, lab in getattr(self, "_path_labels", {}).items():
            if key in self.paths:
                lab.setText(str(self.paths[key]))

    def _edit_paths(self):
        """「更改目录…」：选新的素材根目录，立即生效并写回 layout.json。"""
        dlg = PathSetupDialog(self.layout, self.project, first_run=False,
                              parent=self)
        if dlg.exec() != QDialog.Accepted:
            return
        root = dlg.selected_root()
        if root is not None:
            self._apply_paths_root(root)

    def _apply_paths_root(self, root) -> bool:
        """切换素材根目录：更新 self.paths、界面标签并保存 layout.json。"""
        old_paths_cfg = copy.deepcopy(self.layout.get("paths") or {})
        set_paths_root(self.layout, root)
        paths = resolve_paths(self.project, self.layout)
        try:
            ensure_path_dirs(paths)
        except OSError as e:
            self.layout["paths"] = old_paths_cfg
            QMessageBox.warning(self, "目录不可用",
                                f"无法创建素材子文件夹：\n{root}\n\n{e}")
            return False
        self.paths = paths
        self._refresh_path_labels()
        self._save_layout()
        self._scan_files()
        self.log(f"[目录] 素材默认位置 → {paths['root']}"
                 "（视频 / 数据 / 图层 / 字幕 / 素材 均在此目录下）")
        return True

    # ------------------------------------------------------------ 外观
    def _appearance_menu(self) -> QMenu:
        """「外观」下拉：界面皮肤 4 套 + 数据图层风格 6 套 + 对比图。"""
        from PySide6.QtGui import QActionGroup

        menu = QMenu(self)
        h = menu.addAction("界面皮肤")
        h.setEnabled(False)
        self._ui_theme_actions = {}
        g1 = QActionGroup(self)
        g1.setExclusive(True)
        for key in THEME_ORDER:
            a = menu.addAction("　" + THEMES[key]["name"])
            a.setCheckable(True)
            a.setChecked(key == current_ui_theme())
            a.triggered.connect(lambda _=False, k=key: self._set_ui_theme(k))
            g1.addAction(a)
            self._ui_theme_actions[key] = a

        menu.addSeparator()
        h = menu.addAction("数据图层风格（无阴影 / 透明系）")
        h.setEnabled(False)
        self._layer_theme_actions = {}
        g2 = QActionGroup(self)
        g2.setExclusive(True)
        cur = current_theme(self.layout)
        for key in LAYER_THEME_ORDER:
            a = menu.addAction("　" + LAYER_THEMES[key]["label"])
            a.setCheckable(True)
            a.setChecked(key == cur)
            a.setToolTip(LAYER_THEMES[key]["desc"])
            a.triggered.connect(lambda _=False, k=key: self._set_layer_theme(k))
            g2.addAction(a)
            self._layer_theme_actions[key] = a

        menu.addSeparator()
        a = menu.addAction("生成风格对比图（用当前视频）")
        a.triggered.connect(lambda: self._make_theme_sheet())
        return menu

    def _set_ui_theme(self, key: str):
        """即时切换界面皮肤，并记住选择。"""
        set_current(key)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_qss(key))
        self._settings.setValue("ui/theme", key)
        for k, a in getattr(self, "_ui_theme_actions", {}).items():
            a.setChecked(k == key)
        self.canvas.update()
        self.status(f"界面皮肤：{THEMES[key]['name']}")

    def _set_layer_theme(self, key: str):
        """切换数据图层风格，立刻刷新预览并保存。"""
        apply_layer_theme(self.layout, key)
        for k, a in getattr(self, "_layer_theme_actions", {}).items():
            a.setChecked(k == key)
        self._ovr = self._pr = None
        self._snap = None
        self._snap_sig = ""
        self._schedule_preview()
        self._save_layout()
        self.status(f"图层风格：{LAYER_THEMES[key]['label']}")

    def _make_theme_sheet(self):
        """把当前视频同一帧用 6 套风格渲染，拼成对比图并打开。"""
        vid = getattr(self, "_video_path", None)
        if not vid or not Path(vid).exists():
            QMessageBox.information(
                self, "提示", "请先在任务列表里选中一条任务（要有视频），"
                              "再生成风格对比图。")
            return
        out = self.paths["assets"] / "风格对比.png"
        self.status("正在渲染 6 套风格对比图…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            render_theme_sheet(
                vid, getattr(self, "_fit_path", None), self.layout, out,
                t=max(1.0, self.preview_t),
                log=lambda m: self.log(m))
        except Exception as e:  # noqa: BLE001
            self.log(f"[风格] 生成对比图失败：{e}")
            QMessageBox.warning(self, "提示", f"生成对比图失败：{e}")
        else:
            self.log(f"[风格] 对比图 → {out}")
            self.status("风格对比图已生成")
            _open_path(out)
        finally:
            QApplication.restoreOverrideCursor()

    def _cleanup_legacy(self):
        """把旧版自动生成的说明 / 编号表 / 中间帧移到回收站（可恢复）。"""
        lay_dir, asset_dir = self.paths["layers"], self.paths["assets"]
        targets: list[Path] = []
        if lay_dir.is_dir():
            targets += [p for p in lay_dir.glob("*_frames") if p.is_dir()]
            pdir = lay_dir / "进度条"          # 进度条中间帧也在自己的子目录里
            if pdir.is_dir():
                targets += [p for p in pdir.glob("*_frames") if p.is_dir()]
        for d in (lay_dir, asset_dir):
            if not d.is_dir():
                continue
            for pat in ("*_说明.txt", "*_剪映导入说明.txt", "编号对应.txt"):
                targets += [p for p in d.glob(pat) if p.is_file()]
        targets = sorted({p.resolve(): p for p in targets}.values(),
                         key=lambda p: str(p))
        if not targets:
            QMessageBox.information(self, "清理历史杂物",
                                    "没有找到旧版说明 / 编号表 / 中间帧，目录已经很干净。")
            return
        listing = "\n".join("· " + str(p) + ("（文件夹）" if p.is_dir() else "")
                            for p in targets[:15])
        if len(targets) > 15:
            listing += f"\n… 还有 {len(targets) - 15} 项（点「显示详细信息」查看全部）"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("清理历史杂物")
        box.setText(
            "<b>注意：此操作会移动文件到回收站，请确认列表里没有要保留的东西！</b><br><br>"
            f"共 {len(targets)} 项，都是旧版自动生成的说明文本与中间 PNG 帧，"
            "不包含任何 .mov / .srt 成品：<br><br>"
            + listing.replace("\n", "<br>"))
        box.setDetailedText("\n".join(str(p) for p in targets))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            return
        ok, err = _send_to_trash(targets)
        if ok:
            self.log(f"[清理] 已把 {len(targets)} 项旧文件移到回收站（可恢复）")
            QMessageBox.information(self, "完成",
                                    f"已清理 {len(targets)} 项，可从回收站恢复。")
        else:
            self.log(f"[清理] 失败：{err}")
            QMessageBox.warning(self, "清理失败",
                                f"移到回收站失败：{err}\n请手动删除这些文件。")

    # ------------------------------------------------------------ 界面
    def _build_ui(self):
        root = QWidget()
        root.setObjectName("winRoot")
        self.setCentralWidget(root)
        shell = QVBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # 自绘标题栏（无系统边框）：空白处拖动 = 移动窗口，双击 = 最大化 / 还原
        top = QFrame()
        top.setObjectName("topbar")
        top.setFixedHeight(46)
        self.topbar = top
        header = QHBoxLayout(top)
        header.setContentsMargins(14, 0, 8, 0)
        header.setSpacing(4)
        icon_file = self.project / "icon.png"
        if icon_file.exists():
            pm = QPixmap(str(icon_file))
            if not pm.isNull():
                ic = QLabel()
                ic.setPixmap(pm.scaled(26, 26, Qt.KeepAspectRatio,
                                       Qt.SmoothTransformation))
                ic.setFixedSize(28, 28)
                ic.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                header.addWidget(ic)
                header.addSpacing(6)
        ttl = QLabel("fit-overlay")
        ttl.setObjectName("brand")
        ttl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        sub = QLabel("运动视频 · 数据叠加 · 字幕 · 进度条")
        sub.setObjectName("sub")
        sub.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        header.addWidget(ttl)
        header.addSpacing(6)
        header.addWidget(sub)
        header.addStretch(1)
        skin = QPushButton("外观")
        skin.setObjectName("titlebtn")
        skin.setToolTip("切换界面皮肤 / 数据图层风格，或生成风格对比图")
        skin.setMenu(self._appearance_menu())
        header.addWidget(skin)
        for txt, fn in (("打开项目", self.on_open_project),
                        ("打开输出", self.on_open_out),
                        ("保存布局", self._save_layout)):
            b = QPushButton(txt)
            b.setObjectName("titlebtn")
            b.clicked.connect(fn)
            header.addWidget(b)
        sep = QFrame()
        sep.setObjectName("tbsep")
        sep.setFixedSize(1, 20)
        header.addSpacing(4)
        header.addWidget(sep)
        header.addSpacing(2)
        self.btn_min = WinButton("min", top)
        self.btn_max = WinButton("max", top)
        self.btn_close = WinButton("close", top)
        for b in (self.btn_min, self.btn_max, self.btn_close):
            header.addWidget(b)
        shell.addWidget(top)

        # 主体：窗口四边的留白同时也是鼠标感应区，用来拖拽缩放窗口
        body = QWidget()
        body.setObjectName("winBody")
        self._body = body
        outer = QVBoxLayout(body)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(9)
        shell.addWidget(body, 1)

        # 三栏
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)   # 任何一栏都不许被压成 0 宽
        outer.addWidget(split, 1)
        self.left = self._build_left()
        self.center = self._build_center()
        self.right = self._build_right()
        # 三栏最小宽按 1366x768@125%（逻辑 1092x588，窗口可缩到 ~1060）仍能完整
        # 放下三栏来取：280 + 380 + 340 + 分隔条 16 + 主体左右留白 24 = 1040。
        self.left.setMinimumWidth(280)
        self.center.setMinimumWidth(380)
        self.right.setMinimumWidth(340)
        split.addWidget(self.left)
        split.addWidget(self.center)
        split.addWidget(self.right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)
        split.setCollapsible(0, False)
        split.setCollapsible(2, False)
        self._split = split

        # 日志头 + 底部日志
        lhead = QHBoxLayout()
        lhead.setContentsMargins(2, 0, 2, 0)
        ltitle = QLabel("运行日志")
        ltitle.setObjectName("section")
        lhead.addWidget(ltitle)
        lhead.addStretch(1)
        bclear = QPushButton("清空")
        bclear.setObjectName("ghost")
        bclear.setFixedHeight(22)
        bclear.setStyleSheet("padding: 1px 10px; font-size: 11px;")
        bclear.clicked.connect(lambda: self.log_box.clear())
        lhead.addWidget(bclear)
        outer.addLayout(lhead)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(3000)
        self.log_box.setFixedHeight(104)
        self.log_box.setStyleSheet(
            "font-family: Consolas, 'Cascadia Mono', Menlo, 'Microsoft YaHei UI', "
            "'PingFang SC', monospace; font-size: 12px;")
        outer.addWidget(self.log_box)

        # 状态行（底部卡片）
        foot = QFrame()
        foot.setObjectName("footer")
        row = QHBoxLayout(foot)
        row.setContentsMargins(10, 5, 10, 5)
        row.setSpacing(10)
        self.prog_bar = QProgressBar()
        self.prog_bar.setRange(0, 100)
        self.prog_bar.setValue(0)
        self.prog_bar.setTextVisible(False)
        self.prog_bar.setFixedHeight(10)
        self.status_lbl = ElidedLabel("就绪")
        self.status_lbl.setObjectName("dim")
        self.status_lbl.setMinimumWidth(170)
        self.status_lbl.setMaximumWidth(380)
        self.status_lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        row.addWidget(self.prog_bar, 1)
        row.addWidget(self.status_lbl)
        outer.addWidget(foot)

        # 无边框外壳：标题栏拖动/双击、四边拖拽缩放、自绘窗口按钮
        self._chrome = FramelessHelper(self, top, (root, body), self.btn_max)
        self.btn_min.clicked.connect(self.showMinimized)
        self.btn_max.clicked.connect(lambda: self._chrome.toggle_maximize())
        self.btn_close.clicked.connect(self.close)

    def _build_left(self) -> QWidget:
        outer = QWidget()
        ol = QVBoxLayout(outer)
        ol.setContentsMargins(0, 0, 0, 0)
        w = QWidget()                    # 内容页：只滚动，不被窗口高度压缩
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        ol.setSpacing(8)

        # 批量任务列表（独立子窗口管理，左栏只放摘要与入口）
        g = QGroupBox("任务列表（视频 / FIT）")
        f = QVBoxLayout(g)
        f.setSpacing(6)
        self.task_summary = QLabel("还没有任务（可把视频 / FIT 直接拖进窗口）")
        self.task_summary.setObjectName("dim")
        self.task_summary.setWordWrap(True)
        f.addWidget(self.task_summary)
        row = QHBoxLayout()
        b1 = QPushButton("管理任务…")
        b1.setObjectName("ghost")
        b1.setToolTip("打开任务列表：手动指定视频 / FIT 配对、改偏移或看完整区段")
        b1.clicked.connect(self._open_task_dialog)
        b2 = QPushButton("按时间对齐")
        b2.setObjectName("ghost")
        b2.setToolTip("按「FIT 记录区段」与「视频拍摄区段」是否重合重新对齐全部任务"
                      "（保留手动指定的行）")
        b2.clicked.connect(lambda: self._auto_pair())
        row.addWidget(b1, 1)
        row.addWidget(b2, 1)
        f.addLayout(row)

        self.fit_summary = QLabel("（在任务列表里选中一行后，在这里调节挂件位置/大小）")
        self.fit_summary.setObjectName("dim")
        self.fit_summary.setWordWrap(True)
        f.addWidget(self.fit_summary)
        lay.addWidget(g)

        # 佳明账号：绑定后按视频拍摄时间自动下载 FIT，生成图层后自动删除
        g = QGroupBox("佳明账号（自动下载 FIT）")
        f = QVBoxLayout(g)
        f.setSpacing(6)
        self.garmin_lbl = QLabel("未绑定（手动放 FIT 文件）")
        self.garmin_lbl.setObjectName("dim")
        self.garmin_lbl.setWordWrap(True)
        f.addWidget(self.garmin_lbl)
        self.btn_garmin = QPushButton("佳明账号…")
        self.btn_garmin.setObjectName("ghost")
        self.btn_garmin.setToolTip(
            "绑定佳明账号：按视频拍摄时间自动下载 FIT 并配对，生成图层后自动删除下载的 FIT")
        self.btn_garmin.clicked.connect(self._open_garmin_dialog)
        f.addWidget(self.btn_garmin)
        lay.addWidget(g)

        # 对齐
        g = QGroupBox("时间轴对齐")
        f = QGridLayout(g)
        f.setSpacing(6)
        self.offset_spin = QDoubleSpinBox()
        self.offset_spin.setRange(-99999, 99999)
        self.offset_spin.setDecimals(1)
        self.offset_spin.setSingleStep(0.5)
        # 宽度不再按 6 位数字的 sizeHint 撑到 150：忽略 sizeHint、由栅格列分配；
        # 最小宽单独调小（全局输入框 min-width 86 加内边距会到 108，窄栏放不下）
        self.offset_spin.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.offset_spin.setStyleSheet("min-width: 56px;")
        self.offset_spin.valueChanged.connect(self._on_offset_edited)
        b = QPushButton("自动对齐")
        b.clicked.connect(self._on_align_clicked)
        f.addWidget(QLabel("偏移(s)"), 0, 0)
        f.addWidget(self.offset_spin, 0, 1)
        f.addWidget(b, 0, 2)
        f.setColumnStretch(1, 1)
        self.align_lbl = QLabel("—")
        self.align_lbl.setObjectName("dim")
        self.align_lbl.setWordWrap(True)
        f.addWidget(self.align_lbl, 1, 0, 1, 3)
        lay.addWidget(g)

        # 功能开关（快捷模式在下面固定条里，选一次就能只出字幕 / 只出进度条）
        g = QGroupBox("生成内容")
        f = QVBoxLayout(g)
        f.setSpacing(6)
        self.ck_overlay = QCheckBox("数据挂件（时间 / 数值 / 地图…）")
        self.ck_overlay.setChecked(True)
        self.ck_progress = QCheckBox("进度条（默认合并进同一个图层）")
        self.ck_progress.setChecked(True)
        self.ck_progress.setToolTip("勾选后预览和输出都带进度条；进度条的细节在右侧"
                                    "「区段」页设置。取消勾选才会隐藏。")
        self.ck_subs = QCheckBox("语音字幕（Whisper，生成 SRT）")
        self.ck_subs.setChecked(False)
        self.ck_preview = QCheckBox("校对预览片（默认不开）")
        self.ck_preview.setToolTip("只输出开头若干秒的校对预览片（在右侧「输出」页设时长）")
        self.ck_preview.setChecked(False)
        self.ck_composite = QCheckBox("另外输出完整成品视频")
        self.ck_composite.setToolTip("另外用 ffmpeg 合成完整成品视频；一般不需要，"
                                     "成品通常在剪映里用透明图层合成")
        self.ck_composite.setChecked(False)
        for ck in (self.ck_overlay, self.ck_progress, self.ck_subs,
                   self.ck_preview, self.ck_composite):
            f.addWidget(ck)
        self.ck_composite.toggled.connect(self._on_composite_toggled)
        self.ck_overlay.toggled.connect(
            lambda _: (self._schedule_preview(), self._sync_gen_mode()))
        self.ck_progress.toggled.connect(self._on_progress_toggled)
        self.ck_subs.toggled.connect(lambda _: self._sync_gen_mode())
        lay.addWidget(g)
        lay.addStretch(1)
        ol.addWidget(_PageScroll(w, min_width=250), 1)

        # 固定底栏：快捷模式 + 本次产物 + 开始/停止，窗口再矮也常驻可见
        bar = QGroupBox("运行")
        bv = QVBoxLayout(bar)
        bv.setSpacing(6)
        mrow = QHBoxLayout()
        mrow.addWidget(QLabel("快捷模式"))
        self.gen_mode = QComboBox()
        for i, (title, _spec) in enumerate(GEN_MODES):
            self.gen_mode.addItem(title)
            self.gen_mode.setItemData(i, title, Qt.ToolTipRole)
        mrow.addWidget(self.gen_mode, 1)
        bv.addLayout(mrow)
        self.gen_hint = QLabel("")
        self.gen_hint.setObjectName("dim")
        self.gen_hint.setWordWrap(True)
        bv.addWidget(self.gen_hint)
        row = QHBoxLayout()
        self.btn_start = QPushButton("开始生成")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self.on_start)
        self.btn_stop = QPushButton("■ 停止")
        self.btn_stop.setObjectName("danger")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.on_stop)
        row.addWidget(self.btn_start, 1)
        row.addWidget(self.btn_stop)
        bv.addLayout(row)
        self.btn_open_layers = QPushButton("打开「图层」目录")
        self.btn_open_layers.clicked.connect(self.on_open_layers)
        bv.addWidget(self.btn_open_layers)
        # Minimum 策略 + 明确最小高度：空间不足时先压上面的滚动区，
        # 绝不把固定条压到控件互相重叠
        bar.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        bar.setMinimumHeight(bar.sizeHint().height() + 4)
        ol.addWidget(bar)
        return outer

    def _on_offset_edited(self, *_):
        """用户手动调偏移：写回当前任务（任务表同步显示）并更新预览。"""
        val = round(float(self.offset_spin.value()), 1)
        self._set_task_offset(val)
        self._schedule_preview()

    def _show_offset(self, val: float):
        """程序设置偏移 spinner（不写回任务、不触发预览重排）。"""
        self.offset_spin.blockSignals(True)
        self.offset_spin.setValue(round(float(val), 1))
        self.offset_spin.blockSignals(False)
        self._schedule_preview()

    def _set_task_offset(self, val):
        """把偏移写回当前任务并同步任务表第 3 列；val=None → 回到自动对齐。"""
        t = getattr(self, "_cur_task", None)
        idx = getattr(self, "_cur_task_idx", -1)
        if t is None or not (0 <= idx < len(self.task_list)) \
                or self.task_list[idx] is not t or not t.get("fit"):
            return
        t["offset"] = val
        if val is None:
            ao = t.get("auto_offset")
            txt = "自动" if ao is None else f"自动 {ao:+.0f}s"
        else:
            txt = f"{val:+.1f}s"
        dlg = getattr(self, "_task_dlg", None)
        if dlg is not None:
            dlg.set_offset_cell(idx, txt)

    def _on_progress_toggled(self, on: bool):
        """勾选即同步 layout 的 enabled：预览不再因 layout 里旧值被隐藏。"""
        if hasattr(self, "layout") and isinstance(self.layout.get("progress"), dict):
            self.layout["progress"]["enabled"] = bool(on)
        self._schedule_preview()
        self._sync_gen_mode()

    def _on_composite_toggled(self, on: bool):
        if hasattr(self, "grp_composite"):
            self.grp_composite.setEnabled(on)
            self.grp_composite.setVisible(on)

    def _build_center(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.canvas = PreviewCanvas()
        self.canvas.setMinimumHeight(200)
        w.setMinimumHeight(300)
        self.canvas.sig_selected.connect(self._on_canvas_select)
        self.canvas.sig_moving.connect(self._on_canvas_move)
        self.canvas.sig_scaled.connect(self._on_canvas_scale)
        lay.addWidget(self.canvas, 1)

        # 传输条
        bar = QHBoxLayout()
        self.btn_play = QPushButton("播放")
        self.btn_play.setFixedWidth(58)
        self.btn_play.clicked.connect(self._toggle_play)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.valueChanged.connect(self._on_seek)
        self.time_lbl = QLabel("00:00 / 00:00")
        self.time_lbl.setObjectName("dim")
        self.time_lbl.setFixedWidth(150)
        bar.addWidget(self.btn_play)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.time_lbl)
        lay.addLayout(bar)

        snaps = QHBoxLayout()
        snaps.addWidget(QLabel("跳转到:"))
        for name, frac in (("起点", 0.0), ("25%", 0.25), ("一半", 0.5),
                           ("75%", 0.75), ("终点", 0.999)):
            b = QPushButton(name)
            b.setObjectName("ghost")
            b.clicked.connect(lambda _, v=frac: self._seek_frac(v))
            snaps.addWidget(b)
        snaps.addStretch(1)
        lay.addLayout(snaps)
        # 提示单独一行：与跳转按钮挤在一行时，窄窗口会把右半句直接裁掉
        hint = QLabel("预览上：拖动=移动 · 滚轮=缩放 · 点击=选中")
        hint.setObjectName("dim")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        return w

    @staticmethod
    def _scroll_page(page: QWidget) -> QScrollArea:
        """设置页内容较多，套一层「只滚动不压缩」的滚动区。

        直接塞进 QTabWidget（或 widgetResizable 的 QScrollArea）时，一旦总高度
        超过面板高度，QVBoxLayout 会把每个 QGroupBox 压到 minimumSizeHint，
        QFormLayout 的行高随之塌到十几像素 —— 控件高 22px 却只给 15px，
        文字就全叠在一起了。
        """
        return _PageScroll(page, min_width=340)

    def _build_right(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs)
        for page, title in ((self._tab_widgets(), "挂件"),
                            (self._tab_segments(), "区段"),
                            (self._tab_subs(), "字幕"),
                            (self._tab_output(), "输出"),
                            (self._tab_event(), "事件·天气")):
            self.tabs.addTab(self._scroll_page(page), title)
        return w

    # ------------------------------------------------------------ 挂件页
    def _tab_widgets(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)

        row = QHBoxLayout()
        badd = QPushButton("＋ 添加")
        menu = QMenu(self)
        for wt in WIDGET_TYPES:
            act = menu.addAction(WIDGET_LABELS[wt])
            act.triggered.connect(lambda _, t=wt: self._add_widget(t))
        badd.setMenu(menu)
        bdel = QPushButton("－ 删除")
        bdel.setObjectName("danger")
        bdel.clicked.connect(self._del_widget)
        bdup = QPushButton("复制")
        bdup.setObjectName("ghost")
        bdup.clicked.connect(self._dup_widget)
        row.addWidget(badd)
        row.addWidget(bdup)
        row.addWidget(bdel)
        lay.addLayout(row)

        # 运动模板：跑步 / 徒步 / 骑行 三套默认挂件（按当前数据自动预选）
        trow = QHBoxLayout()
        trow.addWidget(QLabel("运动模板"))
        self.tpl_sport = QComboBox()
        for sid in SPORT_ORDER:
            self.tpl_sport.addItem(sport_label(sid), sid)
        self.tpl_sport.setToolTip("按数据文件自动识别运动类型（FIT 的 sport 字段 / "
                                  "GPX 的 type；无标注时按速度推断）")
        btn_tpl = QPushButton("套用")
        btn_tpl.setToolTip("用该运动的默认挂件替换当前挂件列表（速度/踏频/功率/"
                           "爬升等指标自动配好；外观、输出、路径不变）")
        btn_tpl.clicked.connect(lambda: self._apply_sport_template())
        trow.addWidget(self.tpl_sport, 1)
        trow.addWidget(btn_tpl)
        lay.addLayout(trow)

        self.wlist = QListWidget()
        # 默认高度能看到全部 6 个默认挂件，不出现半行被切
        self.wlist.setMinimumHeight(220)
        self.wlist.setItemDelegate(ElideDelegate(self.wlist, Qt.ElideRight))
        self.wlist.itemChanged.connect(self._on_widget_item_changed)
        self.wlist.currentItemChanged.connect(
            lambda cur, _p: self._on_widget_list_select(cur))
        lay.addWidget(self.wlist, 1)

        # 选项
        opts_box = QGroupBox("选中挂件设置")
        v = QVBoxLayout(opts_box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.opts_host = QWidget()
        self.opts_lay = QVBoxLayout(self.opts_host)
        self.opts_lay.setContentsMargins(2, 2, 2, 2)
        self.opts_lay.setSpacing(6)
        scroll.setWidget(self.opts_host)
        v.addWidget(scroll)
        lay.addWidget(opts_box, 2)
        return w

    # ------------------------------------------------------------ 区段页
    def _tab_segments(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.addWidget(QLabel("为进度条划分区段并命名（时间：分:秒 或 秒）"))

        self.seg_table = QTableWidget(0, 4)
        self.seg_table.setHorizontalHeaderLabels(["开始", "结束", "名称", ""])
        self.seg_table.horizontalHeader().setStretchLastSection(False)
        self.seg_table.setColumnWidth(0, 90)
        self.seg_table.setColumnWidth(1, 90)
        self.seg_table.setColumnWidth(2, 150)
        self.seg_table.setColumnWidth(3, 30)
        self.seg_table.verticalHeader().setVisible(False)
        self.seg_table.itemChanged.connect(self._on_seg_item_changed)
        lay.addWidget(self.seg_table, 1)

        row = QHBoxLayout()
        for txt, fn in (("＋ 添加区段", self._seg_add),
                        ("从 FIT 组导入", self._seg_import_laps),
                        ("清空", self._seg_clear)):
            b = QPushButton(txt)
            b.clicked.connect(fn)
            row.addWidget(b)
        lay.addLayout(row)

        g = QGroupBox("进度条样式")
        f = _form_layout(g)
        f.setSpacing(6)
        p = self.layout["progress"]
        self.pb_style = QComboBox()
        self.pb_style.addItems(["solid 连续", "segmented 分段", "minimal 极简"])
        self.pb_style.setCurrentIndex({"solid": 0, "segmented": 1, "minimal": 2}.get(
            p.get("style", "solid"), 0))
        self.pb_style.currentIndexChanged.connect(self._on_pb_style)
        self.pb_mode = QComboBox()
        self.pb_mode.addItems(["distance 按距离", "time 按时间", "percent 百分比"])
        self.pb_mode.setCurrentIndex({"distance": 0, "time": 1, "percent": 2}.get(
            p.get("mode", "distance"), 0))
        self.pb_mode.currentIndexChanged.connect(self._on_pb_style)
        self.pb_label = QComboBox()
        self.pb_label.addItems(["distance 距离", "time 时间", "percent 百分比",
                                "pace 配速", "speed 速度", "none 无"])
        self.pb_label.setCurrentIndex({"distance": 0, "time": 1, "percent": 2,
                                       "pace": 3, "speed": 4, "none": 5}.get(
                                           p.get("label", "distance"), 0))
        self.pb_label.currentIndexChanged.connect(self._on_pb_style)
        self.pb_h = QSpinBox()
        self.pb_h.setRange(3, 40)
        self.pb_h.setValue(int(p.get("height", 12)))
        self.pb_h.valueChanged.connect(self._on_pb_style)
        self.pb_w = QSpinBox()
        self.pb_w.setRange(200, 4000)
        self.pb_w.setValue(int(p.get("width", 1840)))
        self.pb_w.valueChanged.connect(self._on_pb_style)
        self.pb_names = QCheckBox("显示区段名称")
        self.pb_names.setChecked(bool(p.get("segment_names", True)))
        self.pb_names.toggled.connect(self._on_pb_style)
        self.pb_ticks = QCheckBox("公里刻度")
        self.pb_ticks.setChecked(bool(p.get("km_ticks", True)))
        self.pb_ticks.toggled.connect(self._on_pb_style)
        self.pb_fill = ColorButton(p.get("fill_color", "#FF7A45"))
        self.pb_fill.changed.connect(self._on_pb_color)
        f.addRow("形式", self.pb_style)
        f.addRow("模式", self.pb_mode)
        f.addRow("标签", self.pb_label)
        f.addRow("高度", self.pb_h)
        f.addRow("宽度(px)", self.pb_w)
        f.addRow("填充色", self.pb_fill)
        f.addRow(self.pb_names)
        f.addRow(self.pb_ticks)
        lay.addWidget(g)
        tip = QLabel("进度条位置：直接在预览上拖动底部的进度条即可")
        tip.setObjectName("dim")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        return w

    # ------------------------------------------------------------ 字幕页
    def _tab_subs(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        s = self.layout["subtitles"]

        g = QGroupBox("识别模型")
        f = _form_layout(g)
        self.sub_model = QComboBox()
        for m in ("medium", "large-v3", "distil-large-v3", "small", "base"):
            hint = {"medium": "均衡（旧默认）", "large-v3": "最准·推荐",
                    "distil-large-v3": "准且快", "small": "较快",
                    "base": "最快"}.get(m, "")
            self.sub_model.addItem(f"{m}  {hint}", m)
        idx = max(0, self.sub_model.findData(s.get("model", "large-v3")))
        self.sub_model.setCurrentIndex(idx)
        self.sub_model.currentIndexChanged.connect(self._on_sub_changed)
        self.sub_lang = QComboBox()
        for c, t in (("zh", "中文"), ("auto", "自动"), ("en", "英文"), ("ja", "日文")):
            self.sub_lang.addItem(t, c)
        self.sub_lang.setCurrentIndex(max(0, self.sub_lang.findData(
            s.get("language", "zh"))))
        self.sub_lang.currentIndexChanged.connect(self._on_sub_changed)
        f.addRow("模型", self.sub_model)
        f.addRow("语言", self.sub_lang)
        self.sub_vad = QCheckBox("VAD 静音过滤（推荐）")
        self.sub_vad.setChecked(bool(s.get("vad", True)))
        self.sub_vad.toggled.connect(self._on_sub_changed)
        f.addRow(self.sub_vad)
        self.sub_accel = QLabel("检测中…")
        self.sub_accel.setObjectName("dim")
        self.sub_accel.setWordWrap(True)
        self.sub_accel.setTextInteractionFlags(Qt.TextSelectableByMouse)
        f.addRow("加速设备", self.sub_accel)
        self.btn_cpu_model = QPushButton("改用 medium（CPU 上快很多）")
        self.btn_cpu_model.setObjectName("ghost")
        self.btn_cpu_model.setVisible(False)
        self.btn_cpu_model.setToolTip(
            "未检测到 NVIDIA 显卡时字幕只能用 CPU 识别，large-v3 会很慢；\n"
            "点这里切换到 medium，速度明显更快")
        self.btn_cpu_model.clicked.connect(self._switch_cpu_model)
        f.addRow(self.btn_cpu_model)
        self.sub_model_state = QLabel("")
        self.sub_model_state.setObjectName("dim")
        self.sub_model_state.setWordWrap(True)
        f.addRow(self.sub_model_state)
        self.btn_fetch_model = QPushButton("预下载该模型")
        self.btn_fetch_model.clicked.connect(self.on_fetch_model)
        f.addRow(self.btn_fetch_model)
        self.sub_model.currentIndexChanged.connect(self._refresh_model_state)
        self._refresh_model_state()
        lay.addWidget(g)

        g = QGroupBox("时间轴与断句")
        f = _form_layout(g)
        self.sub_maxline = QSpinBox()
        self.sub_maxline.setRange(6, 40)
        self.sub_maxline.setValue(int(s.get("max_line", 18)))
        self.sub_maxline.valueChanged.connect(self._on_sub_changed)
        self.sub_maxdur = QDoubleSpinBox()
        self.sub_maxdur.setRange(2.0, 20.0)
        self.sub_maxdur.setSingleStep(0.5)
        self.sub_maxdur.setValue(float(s.get("max_duration", 6.0)))
        self.sub_maxdur.valueChanged.connect(self._on_sub_changed)
        self.sub_delay = QDoubleSpinBox()
        self.sub_delay.setRange(-10, 10)
        self.sub_delay.setSingleStep(0.1)
        self.sub_delay.setValue(float(s.get("audio_delay", 0.0)))
        self.sub_delay.valueChanged.connect(self._on_sub_changed)
        f.addRow("单条最长字数", self.sub_maxline)
        f.addRow("单条最长(秒)", self.sub_maxdur)
        f.addRow("音画偏移(秒)", self.sub_delay)
        lay.addWidget(g)

        g = QGroupBox("提示词与输出")
        f = QVBoxLayout(g)
        f.addWidget(QLabel("领域提示词（提升专有名词识别）"))
        self.sub_prompt = QLineEdit(s.get("initial_prompt", ""))
        self.sub_prompt.textChanged.connect(self._on_sub_changed)
        f.addWidget(self.sub_prompt)
        self.sub_bom = QCheckBox("SRT 带 BOM（剪映导入不乱码）")
        self.sub_bom.setChecked(bool(s.get("bom", True)))
        self.sub_bom.toggled.connect(self._on_sub_changed)
        self.sub_burn = QCheckBox("合成时烧录字幕到画面")
        self.sub_burn.setChecked(bool(s.get("burn", True)))
        self.sub_burn.toggled.connect(self._on_sub_changed)
        f.addWidget(self.sub_bom)
        f.addWidget(self.sub_burn)
        lay.addWidget(g)

        tip = QLabel("首次使用 large-v3 会自动下载模型（约 3GB，走国内镜像），"
                     "之后秒开。断句过长会自动按词级时间切分，避免长时间卡同一句。\n"
                     "字幕只输出文件：字幕/<编号>.srt（带 BOM），在剪映"
                     "「文本 → 导入字幕」里导入；不生成字幕透明图层。\n"
                     "片段里没有可识别语音时不会生成空字幕文件。")
        tip.setObjectName("dim")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------ 输出页
    def _tab_output(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        o = self.layout["output"]

        g = QGroupBox("素材目录（默认文件位置）")
        f = _form_layout(g)
        self._path_labels: dict[str, QLabel] = {}
        for key, title in (("root", "素材根目录"), ("video", "视频"),
                           ("data", "FIT/GPX 数据"), ("layers", "图层输出"),
                           ("subs", "字幕输出"), ("assets", "预览片 / 说明")):
            lab = QLabel(str(self.paths[key]))
            lab.setObjectName("dim")
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            f.addRow(title, lab)
            self._path_labels[key] = lab
        btn_paths = QPushButton("更改目录…")
        btn_paths.setObjectName("ghost")
        btn_paths.setToolTip("更改视频 / 数据 / 图层 / 字幕 / 素材的默认位置"
                             "（立即保存到 layout.json）")
        btn_paths.clicked.connect(self._edit_paths)
        f.addRow(btn_paths)
        lay.addWidget(g)

        g = QGroupBox("透明图层（剪映里叠在主轨上方）")
        f = _form_layout(g)
        self.out_fps = QComboBox()
        self.out_fps.addItem("1 fps（默认，文件最小）", 1.0)
        self.out_fps.addItem("2 fps", 2.0)
        self.out_fps.addItem("5 fps", 5.0)
        self.out_fps.addItem("与视频一致（剪映最稳，体积/耗时×N）", -1.0)
        idx = self.out_fps.findData(float(self.layout.get("fps", 1)))
        self.out_fps.setCurrentIndex(max(0, idx))
        self.out_fps.currentIndexChanged.connect(self._on_out_changed)
        self.out_codec = QComboBox()
        self.out_codec.addItem("qtrle（无损，剪映支持 Alpha）", "qtrle")
        self.out_codec.addItem("ProRes 4444（体积小很多，剪映支持 Alpha）", "prores4444")
        self.out_codec.addItem("png（无损，兼容性一般）", "png")
        ci = self.out_codec.findData(o.get("codec", "qtrle"))
        self.out_codec.setCurrentIndex(max(0, ci))
        self.out_codec.currentIndexChanged.connect(self._on_out_changed)
        self.ck_single = QCheckBox("只输出一个透明 mov（进度条合并进去）")
        self.ck_single.setChecked(bool(o.get("single_layer", True)))
        self.ck_single.toggled.connect(self._on_out_changed)
        self.ck_notes = QCheckBox("额外写导入说明 / 编号对照表（默认关）")
        self.ck_notes.setChecked(bool(o.get("write_notes", False)))
        self.ck_notes.toggled.connect(self._on_out_changed)
        self.out_clean = QCheckBox("编码后清理中间 PNG 帧（推荐）")
        self.out_clean.setChecked(bool(o.get("clean_frames", True)))
        self.out_clean.toggled.connect(self._on_out_changed)
        self.out_prevsec = QSpinBox()
        self.out_prevsec.setRange(5, 300)
        self.out_prevsec.setSuffix(" 秒")
        self.out_prevsec.setValue(int(o.get("preview_seconds", 20)))
        self.out_prevsec.valueChanged.connect(self._on_out_changed)
        f.addRow("图层帧率", self.out_fps)
        f.addRow("alpha 编码", self.out_codec)
        f.addRow("预览片时长", self.out_prevsec)
        f.addRow(self.ck_single)
        f.addRow(self.ck_notes)
        f.addRow(self.out_clean)

        self.ck_strict = QCheckBox("没有 FIT 数据的片段输出为全透明（推荐）")
        self.ck_strict.setChecked(bool(o.get("strict_data", True)))
        self.ck_strict.setToolTip(
            "开启后：视频里超出 FIT 记录范围的部分（比如先开机后开表）\n"
            "整段图层完全透明，不会把最后一帧数据一直糊在画面上。")
        self.ck_strict.toggled.connect(self._on_out_changed)
        f.addRow(self.ck_strict)
        lay.addWidget(g)

        g = QGroupBox("批量")
        f = _form_layout(g)
        self.ck_batch_preview = QCheckBox("批量时也给每个片段出校对预览片")
        self.ck_batch_preview.setChecked(bool(o.get("batch_preview", False)))
        self.ck_batch_preview.setToolTip("批量主要交付图层给剪映，默认关闭以节省时间")
        self.ck_batch_preview.toggled.connect(self._on_out_changed)
        f.addRow(self.ck_batch_preview)
        tip2 = QLabel("默认产物：图层/01.mov（一个透明图层，数据 + 进度条）+ "
                      "字幕/01.srt；只出进度条时单独放 图层/进度条/01.mov。"
                      "不再生成编号对照表与说明文件。")
        tip2.setObjectName("dim")
        tip2.setWordWrap(True)
        f.addRow(tip2)
        btn_clean_old = QPushButton("清理旧版留下的说明 / 编号表 / 中间帧")
        btn_clean_old.setObjectName("ghost")
        btn_clean_old.clicked.connect(self._cleanup_legacy)
        f.addRow(btn_clean_old)
        lay.addWidget(g)

        self.grp_composite = QGroupBox("完整成品视频（可选）")
        f = _form_layout(self.grp_composite)
        self.out_encoder = QComboBox()
        for enc, label in ENCODER_CHOICES:
            self.out_encoder.addItem(label, enc)
        ei = self.out_encoder.findData(o.get("encoder", "auto"))
        self.out_encoder.setCurrentIndex(max(0, ei))
        self.out_encoder.currentIndexChanged.connect(self._on_out_changed)
        self.out_cq = QSpinBox()
        self.out_cq.setRange(14, 32)
        self.out_cq.setValue(int(o.get("cq", 23)))
        self.out_cq.valueChanged.connect(self._on_out_changed)
        self.out_name = QLineEdit(o.get("out_name", ""))
        self.out_name.setPlaceholderText("留空则自动 <视频名>_final.mp4")
        self.out_name.textChanged.connect(self._on_out_changed)
        f.addRow("编码器", self.out_encoder)
        f.addRow("画质 CQ", self.out_cq)
        f.addRow("输出文件名", self.out_name)
        lay.addWidget(self.grp_composite)

        tip = QLabel(
            "默认只交付一个文件：图层/<编号>.mov（透明，数据挂件 + 进度条已合并）。\n"
            "把它拖到剪映主轨上方、起点对齐即可。\n"
            "· 字幕/01.srt  勾选「语音字幕」才有 → 剪映「文本 → 导入字幕」（只出字幕文件）\n"
            "· 左栏「快捷模式」可只出字幕 / 只出进度条 / 只出数据，不勾的不产空文件\n"
            "· 只出进度条时是 图层/进度条/01.mov，单独一个子目录，不会顶替数据图层\n"
            "· 取消「只输出一个透明 mov」可恢复进度条独立图层（同样落在 进度条/ 子目录）\n"
            "· 校对预览片 / 导入说明默认关闭，需要时在上面勾选\n"
            "图层时长与原片严格一致；没有 FIT 数据的片段全透明。\n"
            "若剪映把图层显示成黑底，把 alpha 编码换成 ProRes 4444 重新生成。")
        tip.setObjectName("dim")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        lay.addStretch(1)
        self.grp_composite.setVisible(self.ck_composite.isChecked())
        return w

    # ------------------------------------------------------------ 文件
    _SUBKEY = {"视频": "video", "数据": "data", "图层": "layers",
               "字幕": "subs", "素材": "assets"}

    # ------------------------------------------------------------ 佳明账号 / 自动下载
    def _init_garmin(self):
        """启动时清掉上次残留的自动下载 FIT，并刷新账号状态。"""
        try:
            removed = garmin_sync.clear_cache(self.project)
            if removed:
                self.log(f"[佳明] 启动时清理上次残留的下载 FIT {len(removed)} 个")
        except Exception:  # noqa: BLE001
            pass
        self._refresh_garmin_ui()

    def _refresh_garmin_ui(self):
        if not hasattr(self, "garmin_lbl"):
            return
        try:
            acc = garmin_sync.load_account(self.project)
        except Exception:  # noqa: BLE001
            acc = {"bound": False}
        if acc.get("bound"):
            who = acc.get("display_name") or acc.get("email") or "佳明账号"
            auto = "自动下载开" if acc.get("auto_download", True) else "自动下载关"
            self.garmin_lbl.setText(
                f"已绑定：{who} · {auto}\n（生成图层后自动删除下载的 FIT）")
            self.btn_garmin.setText("佳明账号（已绑定）")
        else:
            self.garmin_lbl.setText("未绑定（手动放 FIT 文件）")
            self.btn_garmin.setText("佳明账号…")
        if self._garmin_dlg is not None and self._garmin_dlg.isVisible():
            self._garmin_dlg._refresh()

    def _open_garmin_dialog(self):
        dlg = self._garmin_dlg
        if dlg is None:
            dlg = GarminDialog(self)
            self._garmin_dlg = dlg
        else:
            dlg._refresh()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        return dlg

    def _garmin_auto_enabled(self) -> bool:
        try:
            acc = garmin_sync.load_account(self.project)
        except Exception:  # noqa: BLE001
            return False
        return bool(acc.get("bound") and acc.get("auto_download", True))

    def _start_garmin_fetch(self, videos, on_done=None):
        """后台从佳明下载 videos 对应时间的 FIT；完成时调用 on_done(ok, recs, err)。"""
        if on_done is not None:
            self._garmin_cbs.append(on_done)
        if self._garmin_thread is not None and self._garmin_thread.isRunning():
            return
        if not videos:
            cbs, self._garmin_cbs = self._garmin_cbs, []
            for cb in cbs:
                QTimer.singleShot(0, lambda c=cb: c(True, [], ""))
            return
        self._garmin_worker = _GarminFetch(self.project, videos)
        self._garmin_thread = QThread(self)
        self._garmin_worker.moveToThread(self._garmin_thread)
        self._garmin_thread.started.connect(self._garmin_worker.run)
        self._garmin_worker.log.connect(lambda m: self.log(f"[佳明] {m}"))
        self._garmin_worker.done.connect(self._on_garmin_fetched)
        self._garmin_worker.done.connect(self._garmin_thread.quit)
        self._garmin_thread.finished.connect(
            lambda t=self._garmin_thread: self._on_garmin_thread_done(t))
        self._garmin_thread.finished.connect(self._garmin_thread.deleteLater)
        self._garmin_thread.start()

    def _on_garmin_thread_done(self, t=None):
        if t is not None and t is not self._garmin_thread:
            return
        self._garmin_thread = None
        self._garmin_worker = None

    def _on_garmin_fetched(self, ok: bool, recs, err: str):
        self._garmin_worker = None
        added = 0
        if ok:
            for r in recs or []:
                try:
                    p = Path(r["path"])
                except (TypeError, KeyError):
                    continue
                if p.exists() and p not in self._garmin_files:
                    self._garmin_files.append(p)
                    added += 1
            if added:
                self.log(f"[佳明] 已下载 {added} 个 FIT 到缓存（生成图层后自动删除）")
        cbs, self._garmin_cbs = self._garmin_cbs, []
        for cb in cbs:
            try:
                cb(bool(ok), list(recs or []), str(err or ""))
            except Exception as e:  # noqa: BLE001
                self.log(f"[佳明] 处理下载结果出错：{e}")

    def _garmin_auto_fetch(self):
        """绑定了佳明且开启自动下载时：为还没有 FIT 的任务按时间下载并重配。"""
        if not self._garmin_auto_enabled():
            return
        missing = [t["video"] for t in self.task_list
                   if (not t.get("fit")) or (not Path(t["fit"]).exists())]
        if not missing:
            return
        self.log(f"[佳明] 按视频拍摄时间下载 FIT（{len(missing)} 个视频）…")
        self.status("正在从佳明下载 FIT…")

        def _after(ok, recs, err):
            if not ok:
                self.log(f"[佳明] 下载失败：{err}（可手动放 FIT 文件）")
                self.status("佳明下载失败（可手动放 FIT 文件）")
                return
            if recs:
                self.log(f"[佳明] 共下载 {len(recs)} 个 FIT，按时间轴配对…")
                self._pair_unassigned()
            else:
                self.log("[佳明] 没有找到与视频拍摄时间重合的活动"
                         "（无数据片段将输出全透明）")
                self.status("就绪")

        self._start_garmin_fetch(missing, _after)

    def _cleanup_garmin_downloads(self):
        """删除自动下载的 FIT，并把指向这些缓存的配对清掉（下次生成自动重下）。"""
        try:
            removed = garmin_sync.clear_cache(self.project)
        except Exception as e:  # noqa: BLE001
            self.log(f"[佳明] 清理下载的 FIT 失败：{e}")
            return []
        if removed:
            self.log(f"[佳明] 已自动删除下载的 FIT {len(removed)} 个")
        dead = {str(p.resolve()) for p in removed}
        changed = False
        for t in self.task_list:
            f = t.get("fit")
            if f and str(Path(f).resolve()) in dead:
                t["fit"] = None
                t["offset"] = None
                t["auto_offset"] = None
                t["manual"] = False
                t["align_note"] = "已删除自动下载的 FIT，下次生成会重新下载"
                changed = True
        self._garmin_files = [p for p in getattr(self, "_garmin_files", [])
                              if p.exists()]
        if changed:
            self._reload_task_table()
        return removed

    def _scan_files(self):
        """启动时扫描目录，结果只供「按时间对齐」使用，不自动塞进任务表。"""
        def scan(key, exts):
            d = self.paths[key]
            return sorted(f for f in d.iterdir() if f.suffix.lower() in exts) \
                if d.is_dir() else []
        self._dir_videos = scan("video", _VIDEO_EXTS)
        self._dir_datas = scan("data", _DATA_EXTS)
        self.status(f"就绪 · 视频目录 {len(self._dir_videos)} 个视频 / "
                    f"数据目录 {len(self._dir_datas)} 个文件，"
                    "添加视频/数据后会自动按真实时间对齐")

    def _data_pool(self) -> list[Path]:
        """数据候选池 = 启动扫描 + 手动添加/待配对的 + 数据目录里最新的文件
        + 本次从佳明自动下载的 FIT（缓存文件排最后，同分时优先用户自己的文件）。

        每次调用都重列目录，Garmin 后来同步进来的 FIT 也能被自动对齐用上。
        """
        pool: dict[str, Path] = {}
        for p in list(self._dir_datas) + list(self._pending_datas):
            p = Path(p)
            pool[str(p.resolve())] = p
        d = self.paths["data"]
        if d.is_dir():
            for f in sorted(d.iterdir()):
                if f.suffix.lower() in _DATA_EXTS:
                    pool.setdefault(str(f.resolve()), f)
        out = [pool[k] for k in sorted(pool)]
        for p in getattr(self, "_garmin_files", []):
            p = Path(p)
            if not p.exists():
                continue
            key = str(p.resolve())
            if key not in pool:
                pool[key] = p
                out.append(p)
        return out

    def _video_pool(self) -> list[Path]:
        """视频候选池 = 启动扫描 + 已添加任务里的外部视频 + 视频目录最新文件。"""
        pool: dict[str, Path] = {}
        for p in list(self._dir_videos) + [t["video"] for t in self.task_list]:
            p = Path(p)
            pool[str(p.resolve())] = p
        d = self.paths["video"]
        if d.is_dir():
            for f in sorted(d.iterdir()):
                if f.suffix.lower() in _VIDEO_EXTS:
                    pool.setdefault(str(f.resolve()), f)
        return [pool[k] for k in sorted(pool)]

    def _task_snapshot(self) -> list[dict]:
        """任务表快照：key 统一为 resolve 后的绝对路径字符串，供纯函数使用。"""
        return [{
            "video": str(Path(t["video"]).resolve()),
            "fit": str(Path(t["fit"]).resolve()) if t.get("fit") else None,
            "manual": bool(t.get("manual")),
        } for t in self.task_list]

    # ------------------------------------------------------------ 拖放文件
    @staticmethod
    def _drop_files(mime) -> tuple[list[Path], list[Path]]:
        """从拖放数据里挑出视频与 FIT/GPX；拖入文件夹时取其中一层文件。"""
        vids: list[Path] = []
        datas: list[Path] = []
        if not mime or not mime.hasUrls():
            return vids, datas
        seen: set[str] = set()

        def _collect(f: Path):
            if not f.is_file():
                return
            key = str(f.resolve())
            if key in seen:
                return
            suf = f.suffix.lower()
            if suf in _VIDEO_EXTS:
                seen.add(key)
                vids.append(f)
            elif suf in _DATA_EXTS:
                seen.add(key)
                datas.append(f)

        for u in mime.urls():
            if not u.isLocalFile():
                continue
            p = Path(u.toLocalFile())
            if p.is_dir():
                try:
                    for f in sorted(p.iterdir()):
                        _collect(f)
                except OSError:
                    pass
            else:
                _collect(p)
        return vids, datas

    def dragEnterEvent(self, e):
        vids, datas = self._drop_files(e.mimeData())
        if vids or datas:
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        self.dragEnterEvent(e)

    def dropEvent(self, e):
        vids, datas = self._drop_files(e.mimeData())
        if not (vids or datas):
            e.ignore()
            return
        e.acceptProposedAction()
        if vids:
            self._add_videos([str(p) for p in vids])
        if datas:
            self._add_data([str(p) for p in datas])

    def _browse(self, kind):
        if kind == "video":
            ps, _ = QFileDialog.getOpenFileNames(
                self, "选择视频（可多选）", str(self.paths["video"]),
                VIDEO_FILTER)
            if ps:
                self._add_videos(ps)
        else:
            ps, _ = QFileDialog.getOpenFileNames(
                self, "选择 FIT/GPX（可多选）", str(self.paths["data"]),
                "数据 (*.fit *.gpx)")
            if ps:
                self._add_data(ps)

    # ------------------------------------------------------------ 任务表
    def _tasks(self) -> list[dict]:
        return getattr(self, "task_list", [])

    def _add_videos(self, paths=None):
        par = QApplication.activeWindow() or self
        if paths is None:
            ps, _ = QFileDialog.getOpenFileNames(
                par, "选择视频（可多选）", str(self.paths["video"]),
                VIDEO_FILTER)
            paths = ps
        paths = [Path(p) for p in (paths or [])]
        added = 0
        skipped = 0
        for p in paths:
            if any(t["video"].resolve() == p.resolve() for t in self._tasks()):
                skipped += 1
                continue
            self.task_list.append({"video": p, "fit": None, "offset": None,
                                   "status": "等待"})
            added += 1
        if skipped:
            self.log(f"[任务] {skipped} 个视频已在列表里，已跳过")
        if added:
            first = len(self.task_list) - added
            self._reload_task_table()
            self._select_task_row(max(0, first))
            self.log(f"[任务] 添加 {added} 个视频，共 {len(self.task_list)} 条任务")
            # 新视频加入后：后台按真实时间轴对齐全部任务（绝不按目录顺序乱塞）
            self._pair_unassigned()
            # 绑定了佳明且开启自动下载：按视频拍摄时间拉取 FIT 再自动配对
            self._garmin_auto_fetch()

    def _pair_unassigned(self, then=None):
        """后台按真实时间轴给任务表对齐数据（添加视频/数据后自动跑）。

        then: 可选回调，本次配对结果落地后在主线程调用（用于「先下载 → 配对 →
        开始生成」的串联）。
        """
        if then is not None:
            self._pair_then = then
        vids = [Path(t["video"]) for t in self.task_list]
        datas = self._data_pool()
        if not vids or not datas:
            cb = getattr(self, "_pair_then", None)
            self._pair_then = None
            if cb is not None:
                QTimer.singleShot(0, cb)
            return
        self._pair_token += 1
        self.status("按真实时间轴对齐数据…")
        self.log(f"[配对] 为 {len(vids)} 条任务按时间轴对齐 {len(datas)} 份数据…")
        self._pool.start(_PairJob(
            self._job_sig, self._pair_token, self.ff.exe, vids, datas,
            self._pair_probe_cache, merge=True,
            tasks=self._task_snapshot(), run_cache=self._run_cache))

    def _add_data(self, paths=None):
        """添加数据：按真实时间与视频对齐，绝不按选择顺序 / 目录顺序乱塞。

        一律按真实时间轴对齐整张任务表（会纠正之前自动配错的行），
        不看选中行/添加顺序；要给某一行单独指定数据，双击「数据」列。
        还没有任务 → 先收下数据，等添加视频时自动按时间配对。
        """
        par = QApplication.activeWindow() or self
        if paths is None:
            ps, _ = QFileDialog.getOpenFileNames(
                par, "选择 FIT/GPX（可多选）", str(self.paths["data"]),
                "数据 (*.fit *.gpx)")
            paths = ps
        paths = [Path(p) for p in (paths or [])]
        if not paths:
            return
        # 外部路径也算进候选池，后续「自动配对」和补配都能用上
        pool = {str(Path(d).resolve()): Path(d) for d in self._dir_datas}
        for p in paths:
            pool[str(p.resolve())] = p
        self._dir_datas = [pool[k] for k in sorted(pool)]
        if not self.task_list:
            known = {str(p.resolve()) for p in self._pending_datas}
            self._pending_datas += [p for p in paths
                                    if str(p.resolve()) not in known]
            self.log(f"[任务] 已收下 {len(paths)} 份数据；"
                     "添加视频后会自动按真实时间与它们对齐")
            self.status("等待添加视频…")
            return
        self._pair_token += 1
        self.status("按真实时间轴对齐新添加的数据…")
        self.log(f"[配对] 添加 {len(paths)} 份数据，按真实时间轴对齐全部任务…")
        self._pool.start(_PairJob(
            self._job_sig, self._pair_token, self.ff.exe,
            [Path(t["video"]) for t in self.task_list], self._data_pool(),
            self._pair_probe_cache, merge=True,
            tasks=self._task_snapshot(),
            new_datas=[str(p.resolve()) for p in paths],
            run_cache=self._run_cache))

    def _auto_pair(self):
        """自动配对（后台，界面不冻结）：按真实时间轴重建任务表。

        一个 FIT 可以配多个视频（分段录像）；手动指定过的行不会被覆盖；
        时间配不上才按文件名编号兜底，并明确写日志警告。
        """
        vids, datas = self._video_pool(), self._data_pool()
        if not vids:
            QMessageBox.information(self, "提示",
                                    f"视频目录里没有找到视频：\n{self.paths['video']}")
            return
        self._dir_videos = vids
        # _dir_datas 只留用户自己的文件：佳明下载缓存的 FIT 生成后会删除，
        # 不能混进长期数据池（它们仍通过 _garmin_files 参与本次配对）。
        self._dir_datas = [d for d in datas
                           if not garmin_sync.is_cached_file(self.project, d)]
        existing = {str(Path(t["video"]).resolve()): t for t in self.task_list}
        tasks = [{
            "video": str(p.resolve()),
            "fit": (str(Path(existing[str(p.resolve())]["fit"]).resolve())
                    if str(p.resolve()) in existing
                    and existing[str(p.resolve())].get("fit") else None),
            "manual": bool(existing.get(str(p.resolve()), {}).get("manual")),
        } for p in vids]
        self._pair_token += 1
        self.status("按真实时间轴对齐中…（探测视频拍摄时间）")
        self.log(f"[配对] 开始对齐 {len(vids)} 个视频 × {len(datas)} 份数据")
        self._pool.start(_PairJob(
            self._job_sig, self._pair_token, self.ff.exe, vids, datas,
            self._pair_probe_cache, merge=False, tasks=tasks,
            run_cache=self._run_cache))

    def _on_paired(self, token: int, pairs, logs: list, err: str,
                   merge: bool = False, align_info: list | None = None):
        if token != self._pair_token:
            return
        cb = getattr(self, "_pair_then", None)
        self._pair_then = None
        try:
            self._apply_paired(token, pairs, logs, err, merge, align_info)
        finally:
            if cb is not None:
                QTimer.singleShot(0, cb)

    def _apply_paired(self, token: int, pairs, logs: list, err: str,
                      merge: bool = False, align_info: list | None = None):
        if token != self._pair_token:
            return
        for m in logs:
            self.log(m)
        if err:
            self.log(f"[错误] 对齐失败: {err}")
            self.status("对齐失败")
            return
        by_v = {str(Path(v).resolve()): f for v, f in pairs}
        info = {str(Path(r["video"]).resolve()): r
                for r in (align_info or []) if r.get("video")}
        if merge:
            n = 0
            for t in self.task_list:
                key = str(Path(t["video"]).resolve())
                r = info.get(key)
                if r is None:
                    # 兼容旧任务结果（没有对齐信息时只补空行）
                    if not t["fit"] and by_v.get(key):
                        t["fit"] = by_v[key]
                        n += 1
                    continue
                old = t.get("fit")
                # plan_tasks 对不参与决策的行会原样带回旧 fit；返回 None 表示
                # 明确判定「时间不重叠、清掉旧配对」，必须真的清成无数据。
                t["fit"] = Path(r["fit"]) if r["fit"] else None
                t["manual"] = bool(r.get("manual"))
                t["auto_offset"] = r.get("auto_offset")
                t["align_note"] = r.get("note", "")
                if t["fit"] != old:
                    n += 1
                    if t.get("offset") is not None:
                        # 手填偏移是针对旧数据算的，换数据后回到自动对齐
                        t["offset"] = None
            self._reload_task_table()
            self.log(f"[任务] 按真实时间轴对齐完成，更新 {n} 条数据")
            self.status("就绪")
            return
        self.task_list = []
        for v, f in pairs:
            r = info.get(str(Path(v).resolve()), {})
            self.task_list.append({
                "video": Path(v), "fit": f, "offset": None, "status": "等待",
                "manual": bool(r.get("manual")),
                "auto_offset": r.get("auto_offset"),
                "align_note": r.get("note", ""),
            })
        self._reload_task_table()
        if self.task_list:
            self._select_task_row(0)
        nf = sum(1 for t in self.task_list if t["fit"])
        used = {str(Path(t["fit"]).resolve()) for t in self.task_list if t["fit"]}
        unused = [Path(d).name for d in self._dir_datas
                  if str(Path(d).resolve()) not in used]
        self.log(f"[任务] 按时间轴对齐 {len(self.task_list)} 条，其中 {nf} 条有数据"
                 + (f"；未用上的数据文件: {', '.join(unused)}"
                    if unused else "")
                 + "；没配上的片段输出全透明图层（双击数据列可手动指定）")
        self.status(f"对齐完成：{nf}/{len(self.task_list)} 条有数据")

    # ------------------------------------------------------------ 任务表（子窗口转发）
    def _open_task_dialog(self):
        dlg = getattr(self, "_task_dlg", None)
        if dlg is None:
            dlg = TaskListDialog(self)
            self._task_dlg = dlg
        dlg.reload()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _selected_task_rows(self) -> list[int]:
        dlg = getattr(self, "_task_dlg", None)
        return dlg.selected_rows() if dlg is not None else []

    def _select_task_row(self, i: int):
        """选中某条任务并载入预览；子窗口开着时同步高亮那一行。"""
        if not (0 <= i < len(self.task_list)):
            return
        dlg = getattr(self, "_task_dlg", None)
        if dlg is not None:
            dlg.select_row(i)
        self._load_task(i)

    def _reload_task_table(self):
        self._refresh_summary_count()
        dlg = getattr(self, "_task_dlg", None)
        if dlg is not None:
            dlg.reload()

    def _sync_task_offsets(self):
        dlg = getattr(self, "_task_dlg", None)
        if dlg is not None:
            dlg.sync_offsets()

    def _refresh_summary_count(self):
        n = len(self.task_list)
        nf = sum(1 for t in self.task_list if t["fit"])
        if not n:
            self.task_summary.setText("还没有任务 — 点「管理任务…」批量添加视频和 FIT")
        else:
            self.task_summary.setText(
                f"共 {n} 条任务（{nf} 条有 FIT/GPX，{n - nf} 条输出全透明）· "
                f"产物编号 01…{n:02d}")

    def _set_task_status(self, idx: int, ok: bool | None, msg: str):
        if not (0 <= idx < len(self.task_list)):
            return
        if ok is None:
            self.task_list[idx]["status"] = "处理中"
        elif ok:
            self.task_list[idx]["status"] = "完成"
        else:
            self.task_list[idx]["status"] = f"失败：{msg}"[:24]
        dlg = getattr(self, "_task_dlg", None)
        if dlg is not None:
            dlg.set_status(idx)

    def _load_task(self, idx: int):
        """把某条任务载入预览（探测视频/解析 FIT 放后台，界面不卡）。"""
        if not (0 <= idx < len(self.task_list)):
            return
        t = self.task_list[idx]
        self._cur_task = t
        self._cur_task_idx = idx
        self._video_path = t["video"]
        self._fit_path = t["fit"]
        self.meta = None
        self.run = None
        self._ovr = None
        self._pr = None
        self._base_cache.clear()
        self._pv_items = []
        # 作废上一任务还在途的预览任务（避免旧底帧/旧挂件写进新任务）
        self._pv_token += 1
        self._pv_pending = False
        self.offset_spin.blockSignals(True)
        self.offset_spin.setValue(0.0)
        self.offset_spin.blockSignals(False)
        # 事件解析结果是按上一任务缓存的运行时数据，换任务先清掉再重新解析
        self.layout.pop("event", None)
        self._event_key = None
        self._snap = None
        self._snap_sig = ""
        self.canvas.set_scene(None, [])
        self.fit_summary.setText(
            f"{t['video'].name} ← "
            f"{t['fit'].name if t['fit'] else '无数据（全透明图层）'} · 读取中…")
        self._load_token += 1
        self._pool.start(_LoadJob(self._job_sig, self._load_token, self.ff.exe,
                                  t["video"], t["fit"],
                                  self._probe_cache, self._run_cache))
        self._schedule_preview()

    def _on_task_loaded(self, token: int, meta, run, err: str):
        if token != self._load_token:
            return
        t = getattr(self, "_cur_task", None)
        self.meta = meta
        self.run = run
        self._ovr = None
        self._pr = None
        self._base_cache.clear()
        if err:
            self.log(f"[错误] {err}")
        if meta is not None:
            self._set_preview_canvas()
            dur = max(0.0, float(meta.duration or 0))
            self.slider.setRange(0, max(1, int(dur * 10)))
            self.preview_t = min(max(0.0, self.preview_t), dur)
            self.slider.blockSignals(True)
            self.slider.setValue(int(self.preview_t * 10))
            self.slider.blockSignals(False)
        if t is None:
            self._schedule_preview()
            return
        if run is not None and t["fit"]:
            self._fit_path = t["fit"]
            prof = sport_profile(run.sport)
            n_laps = len(run.laps) if run.laps else 1
            if run.sport == "cycling":
                main_metric = f"均速 {run.avg_speed_kmh:.1f} km/h"
            else:
                main_metric = f"均配 {RunData.fmt_pace(run.avg_speed)}"
            power_txt = (f" · 均功率 {run.avg_power:.0f} W"
                         if getattr(run, "has_power", False) else "")
            self.fit_summary.setText(
                f"{t['video'].name} ← {t['fit'].name}：{prof['label']} · "
                f"{run.total_distance / 1000:.2f} km · "
                f"{RunData.fmt_time(run.total_time)} · "
                f"{n_laps} {prof['lap_noun']} · {main_metric}{power_txt}")
            self._on_sport_context(run)
        else:
            self.fit_summary.setText(f"{t['video'].name} ← 无数据（全透明图层）")
        if run is not None and meta is not None:
            if t.get("offset") is not None:
                # 该任务已有手填偏移：预览按手填值来，别被自动对齐覆盖
                self._show_offset(float(t["offset"]))
                self.align_lbl.setText(
                    f"手动偏移 {float(t['offset']):+.1f}s（点「自动对齐」恢复自动）")
            else:
                self.on_align()
        self._ensure_event()
        self._schedule_preview()

    def _on_sport_context(self, run: RunData):
        """数据运动类型变化：同步模板下拉、刷新挂件标签；默认布局可自动套模板。"""
        sport = str(getattr(run, "sport", "running") or "running")
        if hasattr(self, "tpl_sport"):
            j = self.tpl_sport.findData(sport)
            if j >= 0:
                self.tpl_sport.blockSignals(True)
                self.tpl_sport.setCurrentIndex(j)
                self.tpl_sport.blockSignals(False)
        if getattr(self, "_last_sport", None) == sport:
            return
        self._last_sport = sport
        auto = (not getattr(self, "_sport_auto_done", False)
                and sport != "running"
                and is_default_widgets(self.layout, "running"))
        self._sport_auto_done = True
        if auto:
            self._apply_sport_template(sport,
                                       has_power=bool(getattr(run, "has_power", False)))
            self.status(f"检测到{sport_label(sport)}数据，已套用默认挂件模板")
        else:
            self._refresh_widget_list()
            self._build_widget_options(self._sel_widget)

    def _resolve(self, sub, name) -> Path:
        p = Path(name)
        if p.is_absolute():
            return p
        base = self.paths[self._SUBKEY[sub]]
        for c in (base / name, self.project / sub / name, self.project / name):
            if c.exists():
                return c
        return base / name

    def on_pick_video(self):
        """兼容旧调用：重新载入当前选中任务。"""
        rows = self._selected_task_rows()
        if rows:
            self._load_task(rows[0])

    def on_pick_fit(self):
        """兼容旧调用：重新载入当前选中任务。"""
        rows = self._selected_task_rows()
        if rows:
            self._load_task(rows[0])

    def _on_align_clicked(self):
        """点「自动对齐」：重新算自动偏移，并清掉当前任务此前的手填偏移。"""
        if not self.on_align():
            return
        t = getattr(self, "_cur_task", None)
        if t is not None:
            t["auto_offset"] = round(float(self.offset_spin.value()), 1)
            self._set_task_offset(None)

    def on_align(self) -> bool:
        if self.meta is None or self.run is None:
            self.log("[提示] 先选择视频和数据文件")
            return False
        try:
            al = align(str(self._video_path), self.run, offset=None, meta=self.meta)
            self._show_offset(al.offset)
            self.align_lbl.setText(al.describe())
            self.log(f"[对齐] {al.describe()}")
            return True
        except Exception as e:  # noqa: BLE001
            self.log(f"[错误] 对齐失败: {e}")
            return False

    # ------------------------------------------------------------ 预览
    def _set_preview_canvas(self):
        # 预览按 1080p 参考尺度（长边 1920）渲染：960 宽时 k=0.5，标签/单位
        # 只有 8~9px，再加上无底板描边会和笔画糊在一起；1920 时字号与
        # 最终 1080p 成片一致，画布再由 Qt 平滑缩到控件大小，小字明显更清。
        long_side = 1920
        if self.meta and self.meta.width and self.meta.height:
            mw, mh = int(self.meta.width), int(self.meta.height)
            if mw >= mh:
                w = long_side
                h = max(2, round(w * mh / mw))
            else:
                h = long_side
                w = max(2, round(h * mw / mh))
            self.canvas.set_canvas(w, h)
        else:
            self.canvas.set_canvas(long_side, round(long_side * 9 / 16))

    def _offset(self) -> float:
        return float(self.offset_spin.value())

    def _renderer(self) -> OverlayRenderer:
        if self._ovr is None:
            self._ovr = OverlayRenderer(
                self.run, self.layout,
                canvas=(self.canvas._cw, self.canvas._ch),
                offset=self._offset(),
                duration=self.meta.duration if self.meta else self.run.total_time,
                video_time=self.meta.creation_time if self.meta else None)
        return self._ovr

    def _prog_renderer(self) -> ProgressBarRenderer:
        if self._pr is None:
            self._pr = ProgressBarRenderer(
                self.meta.duration if self.meta else 60.0, self.layout,
                canvas=(self.canvas._cw, self.canvas._ch),
                run=self.run, offset=self._offset())
        return self._pr

    def _base_frame(self, t: float) -> QImage | None:
        """同步取底帧（仅供缓存命中时快速贴图，真正的抽帧在后台做）。"""
        return self._base_cache.get(int(round(t)))

    def _layout_snapshot(self) -> dict:
        """给后台线程用的 layout 深拷贝：内容没变就复用，省掉反复拷贝。"""
        sig = hashlib.md5(json.dumps(self.layout, sort_keys=True, default=str)
                          .encode("utf-8")).hexdigest()
        if self._snap is None or sig != self._snap_sig:
            self._snap = copy.deepcopy(self.layout)
            # 预览里进度条由 GUI 分两路画，别让渲染器再内联画一次
            self._snap.setdefault("output", {})["single_layer"] = False
            self._snap_sig = sig
        return self._snap

    def _schedule_preview(self):
        self._preview_timer.start(40)

    def _update_preview(self):
        self.time_lbl.setText(f"{fmt_time(self.preview_t)} / "
                              f"{fmt_time(self.meta.duration if self.meta else 0)}")
        vid = getattr(self, "_video_path", None)
        if self.meta is None and self.run is None and vid is None:
            self.canvas.set_scene(None, [])
            return
        key = int(round(self.preview_t))
        base = self._base_cache.get(key)
        need = base is None and vid is not None and self.meta is not None
        if not need:
            # 底帧已在缓存 → 立刻贴图，挂件沿用上一帧，后台再补最新的
            self.canvas.set_scene(base, self._pv_items)
        # 进度条（时间/百分比模式）不需要 FIT，没配数据也要继续刷新预览
        # 进度条（时间/百分比模式）与日期时间/事件挂件都不需要 FIT，
        # 没配数据也要继续刷新预览
        has_time_w = any(w.get("type") in ("datetime", "event")
                         and w.get("enabled", True)
                         for w in (self.layout.get("widgets") or []))
        if self.run is None and not need and not (
                self.ck_progress.isChecked() or
                (self.ck_overlay.isChecked() and has_time_w)):
            # 没有任何可预览内容 → 清空旧画面（只勾字幕/取消勾选时不留上一帧）
            self._pv_items = []
            self.canvas.set_scene(base, [])
            return
        if self._pv_running >= 2:          # 最多两个后台任务，多了就等最新的
            self._pv_pending = True
            return
        self._pv_token += 1
        self._pv_running += 1
        dur = float(self.meta.duration) if self.meta else (
            float(self.run.total_time) if self.run else 60.0)
        self._pool.start(_PreviewJob(
            self._job_sig, self._pv_token, key, self.ff, vid, self.preview_t,
            self.run, self._layout_snapshot(),
            (self.canvas._cw, self.canvas._ch), self._offset(), dur,
            self.ck_overlay.isChecked(), self.ck_progress.isChecked(), need,
            Path(self.paths["layers"]),
            video_time=(self.meta.creation_time if self.meta else None)))

    def _on_preview_done(self, token: int, key: int, base, items: list, err: str):
        self._pv_running = max(0, self._pv_running - 1)
        if err:
            self.log(f"[预览] {err}")
        if token != self._pv_token:        # 已经有更新的请求（或已切换任务）
            # 旧任务的底帧不能写进缓存，否则会污染新任务的画面
            if self._pv_pending:
                self._pv_pending = False
                self._schedule_preview()
            return
        if base is not None:
            if len(self._base_cache) > 12:   # 1080p 底帧 ~8MB/张，别攒太多
                self._base_cache.clear()
            self._base_cache[key] = pil_to_qimage(base)
        conv: list[dict] = []
        for it in items:
            x, y, w, h = it["rect"]
            img = it.get("img")
            conv.append({"id": it["id"],
                         "img": None if img is None else pil_to_qimage(img),
                         "rect": QRectF(x, y, w, h),
                         "draggable": it["draggable"], "kind": it["kind"]})
        self._pv_items = conv
        self.canvas.set_scene(self._base_cache.get(key), conv)
        if self._pv_pending:
            self._pv_pending = False
            self._schedule_preview()

    def _on_seek(self, v: int):
        self.preview_t = v / 10.0
        self._schedule_preview()

    def _seek_frac(self, frac: float):
        if self.meta:
            self.slider.setValue(int(frac * self.meta.duration * 10))

    def _toggle_play(self):
        if self._play_timer.isActive():
            self._play_timer.stop()
            self.btn_play.setText("播放")
        elif self.meta:
            self._play_timer.start(200)
            self.btn_play.setText("暂停")

    def _play_step(self):
        if not self.meta:
            return
        self.preview_t += 1.0
        if self.preview_t >= self.meta.duration:
            self.preview_t = 0.0
        self.slider.blockSignals(True)
        self.slider.setValue(int(self.preview_t * 10))
        self.slider.blockSignals(False)
        self._update_preview()

    # ------------------------------------------------------------ 画布回调
    def _on_canvas_select(self, wid):
        if wid in (None, "__progress__", "__progress_bar__"):
            self._sel_widget = None
            self._build_widget_options(None)
            if wid == "__progress_bar__":
                self.tabs.setCurrentIndex(1)
            return
        self._sel_widget = wid
        for i in range(self.wlist.count()):
            if self.wlist.item(i).data(Qt.UserRole) == wid:
                self.wlist.blockSignals(True)
                self.wlist.setCurrentRow(i)
                self.wlist.blockSignals(False)
                break
        self._build_widget_options(wid)

    def _on_canvas_move(self, wid, xn, yn):
        if wid == "__progress_bar__":
            self.layout["progress"]["x"] = round(xn, 4)
            self.layout["progress"]["y"] = round(yn, 4)
            self._pr = None
            return
        for spec in self.layout["widgets"]:
            if spec["id"] == wid:
                spec["x"] = round(xn, 4)
                spec["y"] = round(yn, 4)
                break

    def _on_canvas_scale(self, wid, factor):
        if wid == "__progress_bar__":
            p = self.layout["progress"]
            p["width"] = int(max(200, min(4000, p.get("width", 1840) * factor)))
            self.pb_w.blockSignals(True)
            self.pb_w.setValue(p["width"])
            self.pb_w.blockSignals(False)
            self._schedule_preview()
            return
        for spec in self.layout["widgets"]:
            if spec["id"] == wid:
                spec["scale"] = round(max(0.3, min(3.5, spec.get("scale", 1.0) * factor)), 3)
                self._sel_widget = wid
                self._build_widget_options(wid)
                self._schedule_preview()
                break

    # ------------------------------------------------------------ 挂件管理
    def _find_widget(self, wid):
        for spec in self.layout["widgets"]:
            if spec["id"] == wid:
                return spec
        return None

    def _widget_title(self, spec) -> str:
        t = spec.get("type")
        o = spec.get("opts") or {}
        sport = self.run.sport if self.run is not None else "running"
        if t == "value":
            k = o.get("metric", "distance")
            return metric_info(k, sport).get("label", "数值")
        if t == "chart":
            f = o.get("field", "alt")
            return f"{o.get('title') or chart_label(f, sport)}图"
        if t == "elevation":
            axis = "按距离" if o.get("x_axis", "distance") == "distance" else "按时间"
            return f"{axis} · {o.get('width', 700)}×{o.get('height', 150)}"
        if t == "map":
            return "轨迹图"
        if t == "time":
            return "时间卡"
        if t == "progress":
            return "进度条"
        if t == "segment":
            return "区段名"
        if t == "datetime":
            return {"both": "日期+时间", "date": "仅日期",
                    "time": "仅时间"}.get(o.get("fmt", "both"), "日期时间")
        if t == "event":
            return "真实日期 + 当时天气"
        return WIDGET_LABELS.get(t, t)

    def _refresh_widget_list(self):
        self.wlist.blockSignals(True)
        self.wlist.clear()
        for spec in self.layout["widgets"]:
            it = QListWidgetItem(f"{WIDGET_LABELS.get(spec['type'], spec['type'])}"
                                 f" · {self._widget_title(spec)}")
            it.setData(Qt.UserRole, spec["id"])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if spec.get("enabled", True) else Qt.Unchecked)
            self.wlist.addItem(it)
        self.wlist.blockSignals(False)

    def _on_widget_item_changed(self, item: QListWidgetItem):
        wid = item.data(Qt.UserRole)
        spec = self._find_widget(wid)
        if spec is not None:
            spec["enabled"] = item.checkState() == Qt.Checked
            self._schedule_preview()

    def _on_widget_list_select(self, item):
        wid = item.data(Qt.UserRole) if item else None
        self._sel_widget = wid
        self.canvas.set_selected(wid)
        self._build_widget_options(wid)

    def _add_widget(self, wtype: str):
        defaults = {
            "value": dict(metric="hr", x=0.6, y=0.75,
                          color=PALETTE.get("hr", "#FF4D6D")),
            "chart": dict(field="hr", x=0.35, y=0.8, width=520, height=120),
            "elevation": dict(x=0.003, y=0.735, width=700, height=150),
            "map": dict(x=0.75, y=0.05, size=360),
            "time": dict(x=0.03, y=0.6),
            "datetime": dict(x=0.03, y=0.03),
            "event": dict(x=0.78, y=0.0, width=330),
            "progress": dict(x=0.05, y=0.5),
            "segment": dict(x=0.42, y=0.08),
        }
        x = defaults.get(wtype, {}).pop("x", 0.03)
        y = defaults.get(wtype, {}).pop("y", 0.03)
        spec = new_widget(wtype, x, y, **defaults.get(wtype, {}))
        self.layout["widgets"].append(spec)
        self._refresh_widget_list()
        self._sel_widget = spec["id"]
        for i in range(self.wlist.count()):
            if self.wlist.item(i).data(Qt.UserRole) == spec["id"]:
                self.wlist.setCurrentRow(i)
                break
        self._build_widget_options(spec["id"])
        self._schedule_preview()

    def _del_widget(self):
        if not self._sel_widget:
            return
        self.layout["widgets"] = [w for w in self.layout["widgets"]
                                  if w["id"] != self._sel_widget]
        self._sel_widget = None
        self._refresh_widget_list()
        self._build_widget_options(None)
        self.canvas.set_selected(None)
        self._schedule_preview()

    def _dup_widget(self):
        spec = self._find_widget(self._sel_widget)
        if not spec:
            return
        import copy as _copy
        d = _copy.deepcopy(spec)
        # 不能简单拼 "_c"：同一挂件复制两次会撞 id，选中/编辑/删除只命中其中一个
        d["id"] = _wid(d["type"])
        d["x"] = min(0.95, d["x"] + 0.02)
        d["y"] = min(0.95, d["y"] + 0.02)
        self.layout["widgets"].append(d)
        self._refresh_widget_list()
        self._schedule_preview()

    def _apply_sport_template(self, sport: str | None = None, save: bool = True,
                              has_power: bool | None = None):
        """套用跑步/徒步/骑行默认挂件（保留外观/输出/路径/字幕/进度条设置）。"""
        if not sport:
            sport = self.tpl_sport.currentData() if hasattr(self, "tpl_sport") \
                else "running"
        sport = str(sport or "running")
        if has_power is None:
            has_power = bool(getattr(self.run, "has_power", False)) \
                if self.run is not None else False
        self.layout["widgets"] = preset_widgets(sport, has_power=has_power)
        self._sel_widget = None
        self._ovr = self._pr = None
        self._snap = None
        self._snap_sig = ""
        self._refresh_widget_list()
        self._build_widget_options(None)
        try:
            self.canvas.set_selected(None)
        except Exception:
            pass
        self._schedule_preview()
        if save:
            self._save_layout()
        self.log(f"[模板] 已套用「{sport_label(sport)}」数据挂件模板"
                 f"（{len(self.layout['widgets'])} 个挂件"
                 f"{'，含功率' if has_power else ''}）")

    # ------------------------------------------------------------ 挂件选项
    def _build_widget_options(self, wid):
        # 清空
        while self.opts_lay.count():
            it = self.opts_lay.takeAt(0)
            w = it.widget()
            if w:
                w.deleteLater()
            elif it.layout():
                sub = it.layout()
                while sub.count():
                    sit = sub.takeAt(0)
                    sw = sit.widget()
                    if sw:
                        sw.deleteLater()
        spec = self._find_widget(wid) if wid else None
        if spec is None:
            lab = QLabel("在预览上点选一个数据挂件，\n或在上方列表中选择。")
            lab.setObjectName("dim")
            lab.setWordWrap(True)
            self.opts_lay.addWidget(lab)
            self.opts_lay.addStretch(1)
            return

        o = spec.setdefault("opts", {})
        changed = self._schedule_preview

        # 通用：位置 / 缩放 / 透明
        g = QGroupBox("位置与大小")
        f = _form_layout(g)
        xs = QDoubleSpinBox()
        xs.setRange(0, 1)
        xs.setDecimals(3)
        xs.setSingleStep(0.005)
        xs.setValue(spec.get("x", 0))
        xs.valueChanged.connect(lambda v: (spec.__setitem__("x", round(v, 4)), changed()))
        ys = QDoubleSpinBox()
        ys.setRange(0, 1)
        ys.setDecimals(3)
        ys.setSingleStep(0.005)
        ys.setValue(spec.get("y", 0))
        ys.valueChanged.connect(lambda v: (spec.__setitem__("y", round(v, 4)), changed()))
        sc = QDoubleSpinBox()
        sc.setRange(0.3, 3.5)
        sc.setDecimals(2)
        sc.setSingleStep(0.05)
        sc.setValue(spec.get("scale", 1.0))
        sc.valueChanged.connect(lambda v: (spec.__setitem__("scale", round(v, 3)), changed()))
        al = QDoubleSpinBox()
        al.setRange(0.1, 1.0)
        al.setDecimals(2)
        al.setSingleStep(0.05)
        al.setValue(spec.get("alpha", 1.0))
        al.valueChanged.connect(lambda v: (spec.__setitem__("alpha", round(v, 2)), changed()))
        f.addRow("X (0~1)", xs)
        f.addRow("Y (0~1)", ys)
        f.addRow("缩放", sc)
        f.addRow("不透明度", al)
        self.opts_lay.addWidget(g)

        # 对齐快捷
        g2 = QGroupBox("快速对齐")
        row = QGridLayout(g2)
        anchors = [("↖", 0.02, 0.03), ("↑", 0.5, 0.03), ("↗", 0.97, 0.03),
                   ("←", 0.02, 0.5), ("中", 0.5, 0.5), ("→", 0.97, 0.5),
                   ("↙", 0.02, 0.9), ("↓", 0.5, 0.9), ("↘", 0.97, 0.9)]
        for i, (txt, ax, ay) in enumerate(anchors):
            b = QPushButton(txt)
            b.setFixedSize(34, 28)
            b.clicked.connect(lambda _, a=ax, b=ay: self._snap_widget(spec, a, b))
            row.addWidget(b, i // 3, i % 3)
        self.opts_lay.addWidget(g2)

        t = spec["type"]
        # 类型专属
        if t == "value":
            g = QGroupBox("数据项")
            f = _form_layout(g)
            sport = self.run.sport if self.run is not None else "running"
            met = QComboBox()
            for k in metric_keys(sport):
                met.addItem(metric_info(k, sport)["label"], k)
            cur_k = o.get("metric", "distance")
            idx_k = met.findData(cur_k)
            if idx_k < 0:                     # 旧布局里有当前运动不推荐的指标
                met.addItem(metric_info(cur_k, sport)["label"], cur_k)
                idx_k = met.count() - 1
            met.setCurrentIndex(max(0, idx_k))
            met.currentIndexChanged.connect(
                lambda _: self._opt_set(o, "metric", met.currentData()))
            f.addRow("指标", met)
            uni = QComboBox()
            uni.setEditable(True)
            uni.addItems(["（默认）", "km", "m", "km/h", "m/s", "bpm", "spm",
                          "rpm", "W", "/km"])
            raw_u = o.get("unit")
            if raw_u in (None, ""):
                show_u = "（默认）"
            elif raw_u == (METRICS.get(cur_k) or {}).get("unit") \
                    and resolve_unit(cur_k, raw_u, sport) != raw_u:
                show_u = resolve_unit(cur_k, raw_u, sport)   # 换运动后的默认单位
            else:
                show_u = raw_u
            uni.setCurrentText(show_u)
            uni.currentTextChanged.connect(
                lambda v: self._opt_set(o, "unit", None if v in ("（默认）", "") else v))
            f.addRow("单位", uni)
            lab = QLineEdit(o.get("label", ""))
            lab.setPlaceholderText("自定义标签（留空用默认）")
            lab.textChanged.connect(lambda v: self._opt_set(o, "label", v))
            f.addRow("标签", lab)
            dec = QSpinBox()
            dec.setRange(-1, 3)
            dec.setValue(int(o.get("dec", -1)))
            dec.valueChanged.connect(lambda v: self._opt_set(o, "dec", int(v)))
            f.addRow("小数位(-1默认)", dec)
            # 本组副行（与时间卡「本组用时 · 第 N 组」一致；旧控件全部保留）
            pri = QComboBox()
            pri.addItem("自动（按指标）", "auto")
            pri.addItem("total 总量 / 总用时", "total")
            pri.addItem("lap 本组", "lap")
            cur_pri = o.get("primary", "auto")
            if cur_pri not in ("auto", "total", "lap"):
                cur_pri = "auto"
            pri.setCurrentIndex(max(0, pri.findData(cur_pri)))
            pri.setToolTip("距离/用时类指标可切换主数值是「总量」还是「本组」，"
                           "另一项显示在下方副行；其它指标不受影响。")
            pri.currentIndexChanged.connect(
                lambda _: self._opt_set(o, "primary", pri.currentData()))
            f.addRow("主显示", pri)
            sl = QCheckBox("下方显示本组（副行）")
            sl.setToolTip("像时间卡的「本组 00:00 · 第 3 组」一样，在总数值下面"
                          "加一行「本组 400 m · 第 3 组」；独立的「本组距离」"
                          "数值卡仍可继续使用。")
            sl.setChecked(bool(o.get("show_lap", True)))
            sl.toggled.connect(lambda v: self._opt_set(o, "show_lap", v))
            f.addRow(sl)
            su = QComboBox()
            su.setEditable(True)
            su.addItems(["（同主项）", "m", "km"])
            su.setCurrentText(o.get("sub_unit") or "（同主项）")
            su.setToolTip("副行（本组距离/总距离）的单位，可与主数值不同，"
                          "例如主显 km、本组显示 m。")
            su.currentTextChanged.connect(
                lambda v: self._opt_set(o, "sub_unit",
                                        None if v in ("（同主项）", "") else v))
            f.addRow("副行单位", su)
            col = ColorButton(o.get("color", PALETTE.get(o.get("metric", "distance"), "#FFFFFF")))
            col.changed.connect(lambda c: self._opt_set(o, "color", c))
            f.addRow("强调色", col)
            ab = QCheckBox("底部强调条")
            ab.setChecked(bool(o.get("accent_bar", True)))
            ab.toggled.connect(lambda v: self._opt_set(o, "accent_bar", v))
            f.addRow(ab)
            self.opts_lay.addWidget(g)
        elif t == "time":
            g = QGroupBox("时间显示")
            f = _form_layout(g)
            pri = QComboBox()
            pri.addItems(["total 总用时", "lap 本组用时"])
            pri.setCurrentIndex(0 if o.get("primary", "total") == "total" else 1)
            pri.currentIndexChanged.connect(
                lambda i: self._opt_set(o, "primary", "total" if i == 0 else "lap"))
            f.addRow("主显示", pri)
            sb = QCheckBox("同时显示另一项（总/本组）")
            sb.setChecked(o.get("show", "both") != "elapsed")
            sb.toggled.connect(lambda v: self._opt_set(o, "show", "both" if v else "elapsed"))
            f.addRow(sb)
            sl = QCheckBox("显示第几组")
            sl.setChecked(bool(o.get("show_lap", True)))
            sl.toggled.connect(lambda v: self._opt_set(o, "show_lap", v))
            f.addRow(sl)
            col = ColorButton(o.get("color", "#FFFFFF"))
            col.changed.connect(lambda c: self._opt_set(o, "color", c))
            f.addRow("强调色", col)
            self.opts_lay.addWidget(g)
        elif t == "chart":
            g = QGroupBox("曲线图")
            f = _form_layout(g)
            fld = QComboBox()
            sport = self.run.sport if self.run is not None else "running"
            for k in CHART_FIELDS:
                fld.addItem(chart_label(k, sport), k)
            fld.setCurrentIndex(max(0, fld.findData(o.get("field", "alt"))))
            fld.currentIndexChanged.connect(
                lambda _: (self._opt_set(o, "field", fld.currentData()),
                           self._opt_set(o, "color", PALETTE.get(fld.currentData(), "#9B8CFF"))))
            f.addRow("数据", fld)
            win = QComboBox()
            for v, lbl in ((0, "全程"), (60, "近 60 秒"), (120, "近 2 分钟"),
                           (300, "近 5 分钟"), (600, "近 10 分钟")):
                win.addItem(lbl, v)
            win.setCurrentIndex(max(0, win.findData(int(o.get("window", 0)))))
            win.currentIndexChanged.connect(lambda _: self._opt_set(o, "window", win.currentData()))
            f.addRow("窗口", win)
            ww = QSpinBox()
            ww.setRange(120, 2000)
            ww.setValue(int(o.get("width", 520)))
            ww.valueChanged.connect(lambda v: self._opt_set(o, "width", int(v)))
            f.addRow("宽度(px)", ww)
            hh = QSpinBox()
            hh.setRange(50, 600)
            hh.setValue(int(o.get("height", 120)))
            hh.valueChanged.connect(lambda v: self._opt_set(o, "height", int(v)))
            f.addRow("高度(px)", hh)
            col = ColorButton(o.get("color", PALETTE.get(o.get("field", "alt"), "#9B8CFF")))
            col.changed.connect(lambda c: self._opt_set(o, "color", c))
            f.addRow("颜色", col)
            fill = QCheckBox("渐变填充")
            fill.setChecked(bool(o.get("fill", True)))
            fill.toggled.connect(lambda v: self._opt_set(o, "fill", v))
            f.addRow(fill)
            self.opts_lay.addWidget(g)
        elif t == "elevation":
            g = QGroupBox("海拔变化剖面")
            f = _form_layout(g)
            ttl = QLineEdit(o.get("title", "海拔变化"))
            ttl.textChanged.connect(lambda v: self._opt_set(o, "title", v))
            f.addRow("标题", ttl)
            ax = QComboBox()
            ax.addItem("按距离（km）", "distance")
            ax.addItem("按时间（min）", "time")
            ax.setCurrentIndex(max(0, ax.findData(o.get("x_axis", "distance"))))
            ax.currentIndexChanged.connect(
                lambda _: self._opt_set(o, "x_axis", ax.currentData()))
            f.addRow("横轴", ax)
            ww = QSpinBox()
            ww.setRange(240, 2000)
            ww.setValue(int(o.get("width", 700)))
            ww.valueChanged.connect(lambda v: self._opt_set(o, "width", int(v)))
            f.addRow("宽度(px)", ww)
            hh = QSpinBox()
            hh.setRange(60, 600)
            hh.setValue(int(o.get("height", 150)))
            hh.valueChanged.connect(lambda v: self._opt_set(o, "height", int(v)))
            f.addRow("高度(px)", hh)
            sm = QSpinBox()
            sm.setRange(0, 20)
            sm.setToolTip("Garmin 海拔常是离散台阶；数值 N ≈ 全程的 N% 做平滑，"
                          "默认 7 把台阶化成缓坡。0 = 看原始记录")
            sm.setValue(int(o.get("smooth", 7)))
            sm.valueChanged.connect(lambda v: self._opt_set(o, "smooth", int(v)))
            f.addRow("平滑强度", sm)
            col = ColorButton(o.get("color", PALETTE.get("alt", "#9B8CFF")))
            col.changed.connect(lambda c: self._opt_set(o, "color", c))
            f.addRow("已跑段颜色", col)
            col2 = ColorButton(o.get("todo_color", "#FFFFFF8C"))
            col2.changed.connect(lambda c: self._opt_set(o, "todo_color", c))
            f.addRow("未跑段颜色", col2)
            for key, label, default in (
                    ("fill", "渐变填充", True),
                    ("grid", "水平网格", True),
                    ("show_value", "显示当前海拔", True),
                    ("show_ascent", "显示累计爬升", True),
                    ("show_range", "显示区间与横轴刻度", True)):
                ck = QCheckBox(label)
                ck.setChecked(bool(o.get(key, default)))
                ck.toggled.connect(lambda v, k=key: self._opt_set(o, k, v))
                f.addRow(ck)
            self.opts_lay.addWidget(g)
        elif t == "map":
            g = QGroupBox("轨迹图")
            f = _form_layout(g)
            sz = QSpinBox()
            sz.setRange(120, 1200)
            sz.setValue(int(o.get("size", 360)))
            sz.valueChanged.connect(lambda v: self._opt_set(o, "size", int(v)))
            f.addRow("大小(px)", sz)
            km = QCheckBox("公里刻度点")
            km.setChecked(bool(o.get("km_ticks", True)))
            km.toggled.connect(lambda v: self._opt_set(o, "km_ticks", v))
            f.addRow(km)
            tt = QCheckBox("显示「路线」标题")
            tt.setChecked(bool(o.get("show_title", True)))
            tt.toggled.connect(lambda v: self._opt_set(o, "show_title", v))
            f.addRow(tt)
            rc = ColorButton(o.get("route_color", "#FFFFFF5C"))
            rc.changed.connect(lambda c: self._opt_set(o, "route_color", c))
            f.addRow("全程路线色", rc)
            dc = ColorButton(o.get("done_color", "#FF7A45"))
            dc.changed.connect(lambda c: self._opt_set(o, "done_color", c))
            f.addRow("已跑路线色", dc)
            self.opts_lay.addWidget(g)
        elif t == "progress":
            g = QGroupBox("进度条")
            f = _form_layout(g)
            ww = QSpinBox()
            ww.setRange(200, 4000)
            ww.setValue(int(o.get("width", 1200)))
            ww.valueChanged.connect(lambda v: self._opt_set(o, "width", int(v)))
            f.addRow("宽度(px)", ww)
            hh = QSpinBox()
            hh.setRange(3, 40)
            hh.setValue(int(o.get("height", 12)))
            hh.valueChanged.connect(lambda v: self._opt_set(o, "height", int(v)))
            f.addRow("高度", hh)
            md = QComboBox()
            md.addItems(["distance 按距离", "time 按时间", "percent 百分比"])
            md.setCurrentIndex({"distance": 0, "time": 1, "percent": 2}.get(
                o.get("mode", "distance"), 0))
            md.currentIndexChanged.connect(
                lambda i: self._opt_set(o, "mode", ("distance", "time", "percent")[i]))
            f.addRow("模式", md)
            col = ColorButton(o.get("fill_color", "#FF7A45"))
            col.changed.connect(lambda c: self._opt_set(o, "fill_color", c))
            f.addRow("填充色", col)
            sg = QCheckBox("显示区段")
            sg.setChecked(bool(o.get("show_segments", True)))
            sg.toggled.connect(lambda v: self._opt_set(o, "show_segments", v))
            f.addRow(sg)
            self.opts_lay.addWidget(g)
        elif t == "segment":
            g = QGroupBox("区段名称")
            f = _form_layout(g)
            sr = QCheckBox("显示区段剩余时间")
            sr.setChecked(bool(o.get("show_remain", True)))
            sr.toggled.connect(lambda v: self._opt_set(o, "show_remain", v))
            f.addRow(sr)
            col = ColorButton(o.get("color", "#FFFFFF"))
            col.changed.connect(lambda c: self._opt_set(o, "color", c))
            f.addRow("颜色", col)
            self.opts_lay.addWidget(g)
        elif t == "datetime":
            g = QGroupBox("日期时间")
            f = _form_layout(g)
            fm_cb = QComboBox()
            for v, lbl in (("both", "日期 + 时间"), ("date", "仅日期"),
                           ("time", "仅时间")):
                fm_cb.addItem(lbl, v)
            fm_cb.setCurrentIndex(max(0, fm_cb.findData(o.get("fmt", "both"))))
            fm_cb.currentIndexChanged.connect(
                lambda _: self._opt_set(o, "fmt", fm_cb.currentData()))
            f.addRow("显示内容", fm_cb)
            wd = QCheckBox("显示星期几")
            wd.setChecked(bool(o.get("show_weekday", True)))
            wd.toggled.connect(lambda v: self._opt_set(o, "show_weekday", v))
            f.addRow(wd)
            lab = QLineEdit(o.get("label", ""))
            lab.setPlaceholderText("自定义标签（留空不显示）")
            lab.textChanged.connect(lambda v: self._opt_set(o, "label", v))
            f.addRow("标签", lab)
            col = ColorButton(o.get("color", PALETTE.get("time", "#4ECDC4")))
            col.changed.connect(lambda c: self._opt_set(o, "color", c))
            f.addRow("强调色", col)
            hint = QLabel("时间来源：FIT 开始时刻（GPS 授时，优先）或视频拍摄时刻")
            hint.setObjectName("dim")
            hint.setWordWrap(True)
            f.addRow(hint)
            self.opts_lay.addWidget(g)
        elif t == "event":
            g = QGroupBox("事件日期 · 天气")
            f = _form_layout(g)
            ww = QSpinBox()
            ww.setRange(240, 900)
            ww.setValue(int(o.get("width", 330)))
            ww.valueChanged.connect(lambda v: self._opt_set(o, "width", int(v)))
            f.addRow("卡片宽度(px)", ww)
            col = ColorButton(o.get("color", "#FFFFFF"))
            col.changed.connect(lambda c: self._opt_set(o, "color", c))
            f.addRow("文字颜色", col)
            col2 = ColorButton(o.get("icon_color", "#FFD79A"))
            col2.changed.connect(lambda c: self._opt_set(o, "icon_color", c))
            f.addRow("天气图标颜色", col2)
            for key, label, default in (
                    ("show_date", "显示真实日期", True),
                    ("show_weekday", "显示星期几", True),
                    ("show_clock", "显示当前时刻（随视频走动）", True),
                    ("show_time", "显示出发时刻", True),
                    ("show_temp", "显示气温", True),
                    ("show_wind", "显示风速", True),
                    ("show_humidity", "显示湿度", True),
                    ("show_place", "显示地点（手动填写）", False),
                    ("live_weather", "天气随视频时间取对应小时", True)):
                ck = QCheckBox(label)
                ck.setChecked(bool(o.get(key, default)))
                ck.toggled.connect(lambda v, k=key: self._opt_set(o, k, v))
                f.addRow(ck)
            hint = QLabel("日期来自 FIT GPS 授时（或视频元数据），天气按起点 GPS "
                          "查历史天气。数据源、手动填写与缓存在「事件·天气」页。")
            hint.setObjectName("dim")
            hint.setWordWrap(True)
            f.addRow(hint)
            self.opts_lay.addWidget(g)

        self.opts_lay.addStretch(1)

    def _opt_set(self, opts: dict, key: str, value):
        opts[key] = value
        self._schedule_preview()

    def _snap_widget(self, spec, ax, ay):
        # 依据挂件尺寸对齐到九宫格
        try:
            ovr = self._renderer() if self.run else None
            w, h = (ovr.ref_size(spec) if ovr else (300, 100))
        except Exception:
            w, h = 300, 100
        # 换算成归一化半宽/半高（按画布）
        cw, ch = self.canvas._cw, self.canvas._ch
        k = self.canvas._ch / 1080
        hw = w * k / cw / 2
        hh = h * k / ch / 2
        spec["x"] = round(max(0.0, min(1.0, ax - hw)), 4)
        spec["y"] = round(max(0.0, min(1.0, ay - hh)), 4)
        self._schedule_preview()
        self._build_widget_options(spec["id"])

    # ------------------------------------------------------------ 区段
    def _parse_t(self, s: str) -> float:
        s = str(s).strip()
        if not s:
            return 0.0
        try:
            parts = [float(x) for x in s.split(":")]
        except ValueError:
            return 0.0
        if len(parts) == 1:
            return parts[0]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        return parts[0] * 3600 + parts[1] * 60 + parts[2]

    def _fmt_seg_t(self, sec: float) -> str:
        m, s = divmod(int(sec), 60)
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"

    def _seg_add(self):
        segs = self.layout["segments"]
        start = segs[-1]["end"] if segs else 0.0
        dur = self.meta.duration if self.meta else 600.0
        segs.append({"start": start, "end": min(dur, start + 300.0), "name": f"区段{len(segs) + 1}"})
        self._reload_seg_table()
        self._schedule_preview()

    def _seg_clear(self):
        self.layout["segments"] = []
        self._reload_seg_table()
        self._schedule_preview()

    def _seg_import_laps(self):
        if not self.run or not self.run.laps:
            QMessageBox.information(self, "提示", "当前 FIT 没有圈/组信息")
            return
        dur = self.meta.duration if self.meta else 0.0
        segs = laps_to_segments(self.run.laps, self._offset(), dur,
                                noun=sport_profile(self.run.sport)["lap_noun"])
        self.layout["segments"] = segs
        self._reload_seg_table()
        self._schedule_preview()
        self.log(f"[区段] 已从 FIT 导入 {len(segs)} 个组")

    def _reload_seg_table(self):
        self.seg_table.blockSignals(True)
        self.seg_table.setRowCount(0)
        for s in self.layout["segments"]:
            r = self.seg_table.rowCount()
            self.seg_table.insertRow(r)
            self.seg_table.setItem(r, 0, QTableWidgetItem(self._fmt_seg_t(s["start"])))
            self.seg_table.setItem(r, 1, QTableWidgetItem(self._fmt_seg_t(s["end"])))
            self.seg_table.setItem(r, 2, QTableWidgetItem(s.get("name", "")))
            b = QPushButton("×")
            b.setFixedSize(30, 22)
            b.setStyleSheet("padding: 0px; font-size: 14px;")
            b.setObjectName("danger")
            b.clicked.connect(lambda _, row=r: self._seg_del(row))
            self.seg_table.setCellWidget(r, 3, b)
        self.seg_table.blockSignals(False)

    def _seg_del(self, row):
        if 0 <= row < len(self.layout["segments"]):
            self.layout["segments"].pop(row)
            self._reload_seg_table()
            self._schedule_preview()

    def _on_seg_item_changed(self, item):
        r, c = item.row(), item.column()
        if r >= len(self.layout["segments"]):
            return
        s = self.layout["segments"][r]
        if c == 0:
            s["start"] = round(self._parse_t(item.text()), 1)
        elif c == 1:
            s["end"] = round(self._parse_t(item.text()), 1)
        elif c == 2:
            s["name"] = item.text()
        self._schedule_preview()

    def _on_pb_style(self, *_):
        p = self.layout["progress"]
        p["style"] = ("solid", "segmented", "minimal")[self.pb_style.currentIndex()]
        p["mode"] = ("distance", "time", "percent")[self.pb_mode.currentIndex()]
        p["label"] = ("distance", "time", "percent", "pace", "speed",
                      "none")[self.pb_label.currentIndex()]
        p["height"] = int(self.pb_h.value())
        p["width"] = int(self.pb_w.value())
        p["segment_names"] = self.pb_names.isChecked()
        p["km_ticks"] = self.pb_ticks.isChecked()
        self._schedule_preview()

    def _on_pb_color(self, c):
        self.layout["progress"]["fill_color"] = c
        self._schedule_preview()

    # ------------------------------------------------------------ 字幕/输出编辑
    def _on_sub_changed(self, *_):
        s = self.layout["subtitles"]
        s["model"] = self.sub_model.currentData()
        s["language"] = self.sub_lang.currentData()
        s["vad"] = self.sub_vad.isChecked()
        s["max_line"] = int(self.sub_maxline.value())
        s["max_duration"] = float(self.sub_maxdur.value())
        s["audio_delay"] = float(self.sub_delay.value())
        s["initial_prompt"] = self.sub_prompt.text()
        s["bom"] = self.sub_bom.isChecked()
        s["burn"] = self.sub_burn.isChecked()
        s.pop("layer", None)        # 清掉旧版字幕透明图层配置

    # ------------------------------------------------------------ 生成模式
    def _init_generate_mode(self):
        """所有面板都建好后再连联动，避免构建期信号访问未创建的控件。"""
        if getattr(self, "_gen_mode_wired", False):
            return
        self._gen_mode_wired = True
        self.gen_mode.currentIndexChanged.connect(self._apply_gen_mode)
        self._sync_gen_mode()

    def _apply_gen_mode(self, idx: int):
        if self._mode_guard or not (0 <= idx < len(GEN_MODES)):
            return
        spec = GEN_MODES[idx][1]
        if spec is None:                       # 「自定义」不改动任何勾选
            self._update_gen_hint()
            return
        self._mode_guard = True
        try:
            for ck, val in zip((self.ck_overlay, self.ck_progress, self.ck_subs),
                               spec):
                ck.setChecked(val)
            # 只出一种图层时仍合并进唯一 mov，别多产出一个空文件
            if (spec[0] or spec[1]) and not (spec[0] and spec[1]):
                self.ck_single.setChecked(True)
            self._persist_generate_opts()
        finally:
            self._mode_guard = False
        self._sync_gen_mode()

    def _sync_gen_mode(self, *_):
        if self._mode_guard or not hasattr(self, "gen_mode"):
            return
        cur = (self.ck_overlay.isChecked(), self.ck_progress.isChecked(),
               self.ck_subs.isChecked())
        idx = next((i for i, (_t, s) in enumerate(GEN_MODES) if s == cur),
                   len(GEN_MODES) - 1)
        self._mode_guard = True
        try:
            if self.gen_mode.currentIndex() != idx:
                self.gen_mode.setCurrentIndex(idx)
        finally:
            self._mode_guard = False
        self._update_gen_hint()

    def _update_gen_hint(self):
        if not hasattr(self, "gen_hint"):
            return
        ov = self.ck_overlay.isChecked()
        pg = self.ck_progress.isChecked()
        sb = self.ck_subs.isChecked()
        parts = []
        if ov or pg:
            if ov:
                what = "数据 + 进度条" if pg else "数据挂件"
                parts.append(f"图层/01.mov（{what}）")
            else:
                # 只出进度条时单独放子目录，绝不顶替数据图层
                parts.append("图层/进度条/01.mov（进度条）")
        if sb:
            parts.append("字幕/01.srt")
        self.gen_hint.setText("本次产物：" + ("、".join(parts) if parts
                                            else "（未勾选任何内容）"))

    def _persist_generate_opts(self):
        """把当前勾选写回 layout，下次启动仍是上次选的模式。"""
        o = self.layout["output"]
        g = o.setdefault("generate", {})
        g.update({
            "do_overlay": self.ck_overlay.isChecked(),
            "do_progress": self.ck_progress.isChecked(),
            "do_subs": self.ck_subs.isChecked(),
        })
        g.pop("subs_layer", None)
        self.layout["progress"]["enabled"] = g["do_progress"]
        self.layout["subtitles"]["enabled"] = g["do_subs"]
        self.layout["subtitles"].pop("layer", None)

    # ------------------------------------------------------------ 事件·天气页
    def _tab_event(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        cfg = {**DEFAULT_WEATHER, **(self.layout.get("weather") or {})}
        cfg["manual"] = {**DEFAULT_WEATHER["manual"],
                         **(cfg.get("manual") or {})}
        self.layout["weather"] = cfg
        man = cfg["manual"]

        g = QGroupBox("真实事件日期（写进图层，不是电脑当前时间）")
        f = _form_layout(g)
        self.ev_source = QComboBox()
        self.ev_source.addItem("FIT/GPX 起点 · GPS 授时（推荐）", "fit")
        self.ev_source.addItem("视频拍摄时刻（相机时钟可能偏差）", "video")
        self.ev_source.setToolTip(
            "FIT/GPX：记录开始时刻由 GPS 授时，最可信（推荐）\n"
            "视频：视频 creation_time，相机时钟可能有偏差，仅作交叉校验")
        self.ev_source.setCurrentIndex(
            max(0, self.ev_source.findData(cfg.get("time_source", "fit"))))
        self.ev_source.currentIndexChanged.connect(self._on_weather_changed)
        f.addRow("日期来源", self.ev_source)
        hint = QLabel("FIT 由 GPS 授时，最可信；视频元数据只作交叉校验。"
                      "这里只决定卡片写哪一天，与配对无关；配对看的是两个"
                      "时间区段是否重合，不重合才会在任务列表的区段列提示。\n"
                      "图层卡片显示的是本次跑步的固定日期，不会随预览时间轴跳动。")
        hint.setObjectName("dim")
        hint.setWordWrap(True)
        f.addRow(hint)
        lay.addWidget(g)

        g = QGroupBox("当时当地天气（按 FIT 起点 GPS 查历史天气）")
        f = _form_layout(g)
        self.ev_auto = QCheckBox("自动查历史天气（Open-Meteo，免费）")
        self.ev_auto.setToolTip("按 FIT 起点经纬度与跑步日期向 Open-Meteo 查询"
                                "当时逐小时天气；关闭后完全离线，只用手动填写。")
        self.ev_auto.setChecked(bool(cfg.get("auto", True)))
        self.ev_auto.toggled.connect(self._on_weather_changed)
        f.addRow(self.ev_auto)
        self.ev_timeout = QDoubleSpinBox()
        self.ev_timeout.setRange(2.0, 30.0)
        self.ev_timeout.setSuffix(" 秒")
        self.ev_timeout.setValue(float(cfg.get("timeout", 8.0)))
        self.ev_timeout.valueChanged.connect(self._on_weather_changed)
        f.addRow("联网超时", self.ev_timeout)

        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setObjectName("dim")
        f.addRow(sep)
        mh = QLabel("手动填写（离线也能用）：填了哪个就覆盖哪个，其余仍用查询结果")
        mh.setObjectName("dim")
        mh.setWordWrap(True)
        f.addRow(mh)
        self.ev_desc = QLineEdit(str(man.get("desc") or ""))
        self.ev_desc.setPlaceholderText("如：多云转晴（留空 = 用查询结果）")
        self.ev_desc.textChanged.connect(self._on_weather_changed)
        f.addRow("天气文字", self.ev_desc)
        self.ev_icon = QComboBox()
        for lbl, val in ICON_CHOICES:
            self.ev_icon.addItem(lbl, val)
        self.ev_icon.setCurrentIndex(
            max(0, self.ev_icon.findData(man.get("icon", ""))))
        self.ev_icon.currentIndexChanged.connect(self._on_weather_changed)
        f.addRow("天气图标", self.ev_icon)
        for attr, title, key, ph in (
                ("ev_temp", "气温 °C", "temp", "如 18"),
                ("ev_wind", "风速 km/h", "wind", "如 6"),
                ("ev_humidity", "湿度 %", "humidity", "如 72"),
                ("ev_place", "地点（可留空）", "place", "如 虎溪校区")):
            le = QLineEdit(str(man.get(key) or ""))
            le.setPlaceholderText(ph)
            le.textChanged.connect(self._on_weather_changed)
            setattr(self, attr, le)
            f.addRow(title, le)
        lay.addWidget(g)

        g = QGroupBox("解析结果")
        f = _form_layout(g)
        self.ev_summary = QLabel("选中一条任务后自动解析；联网只在首次查询时发生")
        self.ev_summary.setObjectName("dim")
        self.ev_summary.setWordWrap(True)
        self.ev_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        f.addRow(self.ev_summary)
        row = QHBoxLayout()
        b1 = QPushButton("重新查询（跳过缓存）")
        b1.setObjectName("ghost")
        b1.clicked.connect(lambda: self._ensure_event(True))
        b2 = QPushButton("清空天气缓存")
        b2.setObjectName("ghost")
        b2.clicked.connect(self._on_clear_weather_cache)
        row.addWidget(b1)
        row.addWidget(b2)
        row.addStretch(1)
        f.addRow(row)
        tip = QLabel("自动查询会向 Open-Meteo 发送起点经纬度与跑步日期（不含身份信息）。"
                     "天气按整天逐小时缓存到项目 .cache/weather/，跨小时长跑的图层会"
                     "自动切到对应小时的天气；离线时优先用缓存，再退化为手动填写，"
                     "最后只显示真实日期，绝不编造天气。")
        tip.setObjectName("dim")
        tip.setWordWrap(True)
        f.addRow(tip)
        lay.addWidget(g)
        lay.addStretch(1)
        return w

    def _on_weather_changed(self, *_):
        # 构建页面时 combo/spin 的初值会触发信号，等最后一个控件建好再处理
        if not hasattr(self, "ev_place"):
            return
        cfg = self.layout.setdefault("weather", {})
        cfg["auto"] = self.ev_auto.isChecked()
        cfg["time_source"] = str(self.ev_source.currentData() or "fit")
        cfg["timeout"] = float(self.ev_timeout.value())
        cfg["manual"] = {
            "desc": self.ev_desc.text().strip(),
            "icon": str(self.ev_icon.currentData() or ""),
            "temp": self.ev_temp.text().strip(),
            "apparent": "",
            "wind": self.ev_wind.text().strip(),
            "humidity": self.ev_humidity.text().strip(),
            "place": self.ev_place.text().strip(),
        }
        # 手动值渲染器直接读，立刻重画；配置变化则防抖后重新解析一次
        self._ovr = None
        self._snap = None
        self._schedule_preview()
        self._event_timer.start(300)

    def _ensure_event(self, force: bool = False):
        """视频 / FIT / 配置变化时解析一次真实事件信息（后台，不卡界面）。"""
        if self._event_running or (self.run is None and self.meta is None):
            return
        cfg = copy.deepcopy(self.layout.get("weather") or {})
        vid = getattr(self, "_video_path", None)
        key = (str(vid),
               getattr(self.run, "source", "") if self.run is not None else "",
               str(self.meta.creation_time) if self.meta is not None else "",
               round(self._offset(), 1),
               json.dumps(cfg, sort_keys=True, default=str))
        if not force and key == self._event_key and self.layout.get("event"):
            return
        self._event_key = key
        self._event_running = True
        self._pool.start(_EventJob(
            self._job_sig, self.project, cfg, self.run,
            self.meta.creation_time if self.meta is not None else None,
            self._offset(), force))

    def _on_event_ready(self, ev: dict, summary: str):
        self._event_running = False
        if ev:
            self.layout["event"] = ev
            self._ovr = None
            self._snap = None
            self._schedule_preview()
        elif self.layout.pop("event", None) is not None:
            # 解析失败也要清掉上一任务残留的事件日期/天气，回退到基础日期
            self._ovr = None
            self._snap = None
            self._schedule_preview()
        if hasattr(self, "ev_summary"):
            self.ev_summary.setText(summary)
            self.ev_summary.setToolTip((ev or {}).get("time_note") or "")
        dlg = getattr(self, "_task_dlg", None)
        if dlg is not None and dlg.isVisible():
            dlg.reload()

    def _on_clear_weather_cache(self):
        n = clear_cache(self.project)
        self._event_key = None
        if hasattr(self, "ev_summary"):
            self.ev_summary.setText(f"已清空 {n} 份天气缓存，正在重新查询…")
        self._ensure_event(True)

    def _on_out_changed(self, *_):
        # 构建输出页时 setChecked 会提前触发信号，此时其它控件还没建好
        if not hasattr(self, "out_encoder"):
            return
        o = self.layout["output"]
        fps_sel = float(self.out_fps.currentData())
        # -1 表示「与视频一致」，具体数值在收集时按当前视频帧率解析
        self.layout["fps"] = 1.0 if fps_sel < 0 else fps_sel
        o["out_fps"] = 0.0 if fps_sel >= 0 else -1.0
        o["codec"] = self.out_codec.currentData()
        o["clean_frames"] = self.out_clean.isChecked()
        o["single_layer"] = self.ck_single.isChecked()
        o["write_notes"] = self.ck_notes.isChecked()
        o["preview_seconds"] = int(self.out_prevsec.value())
        o["encoder"] = self.out_encoder.currentData() or "auto"
        o["cq"] = int(self.out_cq.value())
        o["out_name"] = self.out_name.text()
        o["strict_data"] = self.ck_strict.isChecked()
        o["batch_preview"] = self.ck_batch_preview.isChecked()

    def _load_layout_to_panels(self):
        self.ck_subs.setChecked(bool(self.layout["subtitles"].get("enabled", False)))
        self.ck_progress.setChecked(bool(self.layout["progress"].get("enabled", True)))
        o = self.layout["output"]
        g = o.get("generate") or {}
        if g:
            # do_progress / do_subs 以 progress.enabled / subtitles.enabled 为准：
            # 老 layout.json 没有 generate 字段时，migrate 补出的默认值不该把
            # 用户原本勾选的字幕开关重置掉。
            self.ck_overlay.setChecked(bool(g.get("do_overlay", True)))
        self.ck_composite.setChecked(bool(o.get("composite", False)))
        self.ck_preview.setChecked(bool(o.get("preview_clip", False)))
        self.ck_single.setChecked(bool(o.get("single_layer", True)))
        self.ck_notes.setChecked(bool(o.get("write_notes", False)))
        self.out_clean.setChecked(bool(o.get("clean_frames", True)))
        self._on_composite_toggled(self.ck_composite.isChecked())
        self._reload_seg_table()
        self._init_generate_mode()

    # ------------------------------------------------------------ 打开目录
    def on_open_project(self):
        _open_path(self.project)

    def on_open_out(self):
        d = self.paths["assets"]
        d.mkdir(parents=True, exist_ok=True)
        _open_path(d)

    def on_open_layers(self, target=None):
        d = Path(target) if target else self.paths["layers"]
        d.mkdir(parents=True, exist_ok=True)
        _open_path(d)

    # ------------------------------------------------------------ 流水线
    def _collect_opts(self) -> dict:
        self._persist_generate_opts()
        self._on_sub_changed()
        self._on_weather_changed()
        self._on_out_changed()
        fps_sel = float(self.out_fps.currentData())
        render_fps = 1.0 if fps_sel < 0 else fps_sel
        # 「与视频一致」：按当前视频帧率重采样输出，剪映导入最稳妥
        out_fps = (float(self.meta.fps) if self.meta else 30.0) if fps_sel < 0 else 0.0
        opts = {
            "fps": render_fps,
            "out_fps": out_fps,
            "codec": self.out_codec.currentData(),
            "clean_frames": self.out_clean.isChecked(),
            "single_layer": self.ck_single.isChecked(),
            "write_notes": self.ck_notes.isChecked(),
            "do_overlay": self.ck_overlay.isChecked(),
            "do_progress": self.ck_progress.isChecked(),
            "do_subs": self.ck_subs.isChecked(),
            "do_composite": self.ck_composite.isChecked(),
            "preview_clip": self.ck_preview.isChecked(),
            "preview_seconds": float(self.out_prevsec.value()),
            "burn_subs": self.sub_burn.isChecked(),
            "encoder": self.out_encoder.currentData() or "auto",
            "cq": int(self.out_cq.value()),
            "offset": float(self.offset_spin.value()),
            "out_name": self.out_name.text().strip() or None,
            "strict": self.ck_strict.isChecked(),
        }
        # 批量时默认不逐片段出预览片（最终在剪映里看），除非显式勾选
        if len(self.task_list) > 1 and not self.ck_batch_preview.isChecked():
            opts["preview_clip"] = False
        return opts

    def _confirm_heavy_render(self) -> bool:
        """高帧率图层会渲染大量 PNG：按估算帧数/磁盘占用做二次确认。

        只估算；真正的硬拦截在 pipeline 里（磁盘剩余不足 1.1 倍会直接报错）。
        """
        if not (self.ck_overlay.isChecked() or self.ck_progress.isChecked()):
            return True
        fps_sel = float(self.out_fps.currentData())
        render_fps = 1.0 if fps_sel < 0 else fps_sel
        if render_fps <= 2:
            return True
        total_frames = 0
        total_bytes = 0
        w_def, h_def = 1920, 1080
        for t in self.task_list:
            vk = str(Path(t["video"]).resolve())
            dur = 0.0
            ent = self._pair_probe_cache.get(vk)
            if ent and len(ent) >= 3:
                dur = float(ent[2] or 0)
            meta = self._probe_cache.get(vk)
            if meta is None and self.meta is not None \
                    and getattr(self, "_video_path", None) == t["video"]:
                meta = self.meta
            if dur <= 0 and meta is not None:
                dur = float(getattr(meta, "duration", 0) or 0)
            if dur <= 0:
                continue
            n = int(math.ceil(dur * render_fps))
            w = int(getattr(meta, "width", 0) or w_def) if meta is not None else w_def
            h = int(getattr(meta, "height", 0) or h_def) if meta is not None else h_def
            total_frames += n
            total_bytes += estimate_frame_bytes((w, h), n)
        if total_frames <= 0:
            return True
        try:
            free = int(shutil.disk_usage(str(self.paths["layers"])).free)
        except OSError:
            free = 0
        heavy = (total_bytes > 3 * 2**30) or (free > 0 and total_bytes > free * 0.5)
        if not heavy:
            return True
        out_fps_txt = ""
        if fps_sel < 0:
            out_fps_txt = (f"，输出按 {float(self.meta.fps) if self.meta else 30:g} fps"
                           "重采样")
        space = f"（目标盘剩余 {free / 2**30:.1f} GB）" if free else ""
        ans = QMessageBox.question(
            self, "高帧率图层确认",
            f"当前图层帧率为 {render_fps:g} fps{out_fps_txt}，预计渲染约 "
            f"{total_frames} 张 PNG，临时占用约 {total_bytes / 2**30:.1f} GB "
            f"磁盘空间{space}，耗时也会明显增加。\n\n确定继续吗？\n"
            "（只有校对短片段才需要高帧率；正常交付用 1 fps 即可）",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return ans == QMessageBox.Yes

    def on_start(self):
        if self._thread and self._thread.isRunning():
            return
        self._sync_task_offsets()
        if not self.task_list:
            QMessageBox.warning(self, "提示",
                                "请先添加视频（可多选）；没有 FIT/GPX 的行仍会"
                                "生成日期时间 / 事件等只依赖视频时刻的图层")
            return
        bad = [t["video"].name for t in self.task_list if not t["video"].exists()]
        if bad:
            QMessageBox.warning(self, "提示", "以下视频不存在：\n" + "\n".join(bad[:5]))
            return
        if not (self.ck_overlay.isChecked() or self.ck_progress.isChecked()
                or self.ck_subs.isChecked()):
            QMessageBox.warning(self, "提示", "请至少勾选一项「生成内容」")
            return
        if self.ck_composite.isChecked() and len(self.task_list) > 1:
            QMessageBox.information(
                self, "提示",
                "批量模式下不建议输出成品视频（最终在剪映里合成），已自动关闭该项。")
            self.ck_composite.setChecked(False)
        if not self._confirm_heavy_render():
            return
        # 佳明账号自动下载：有任务缺 FIT（首次添加 / 上次生成后已自动删除）
        # → 先按视频时间下载并重新配对，配好再开始渲染。
        if self._garmin_auto_enabled():
            missing = [t["video"] for t in self.task_list
                       if (not t.get("fit")) or (not Path(t["fit"]).exists())]
            if missing:
                if self._garmin_thread is not None and self._garmin_thread.isRunning():
                    QMessageBox.information(self, "提示",
                                            "正在从佳明下载 FIT，请等几秒后再点「开始生成」")
                    return
                self.btn_start.setEnabled(False)
                self.log(f"[佳明] 开始生成前先下载 {len(missing)} 个视频对应的 FIT…")
                self.status("正在从佳明下载 FIT…")

                def _after(ok, recs, err):
                    if not ok:
                        self.log(f"[佳明] 下载失败：{err}")
                        ans = QMessageBox.question(
                            self, "佳明下载失败",
                            f"从佳明下载 FIT 失败：\n{err}\n\n是否仍要继续生成？"
                            "（没有数据的片段会输出全透明图层）",
                            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                        if ans != QMessageBox.Yes:
                            self.btn_start.setEnabled(True)
                            self.status("已取消")
                            return
                        self._launch_batch()
                        return
                    if recs:
                        self.log(f"[佳明] 下载 {len(recs)} 个 FIT，按时间轴配对后开始生成…")
                        self._pair_unassigned(then=self._launch_batch)
                        return
                    self.log("[佳明] 没有找到与视频时间重合的活动，"
                             "继续生成（无数据片段输出全透明）")
                    self._launch_batch()

                self._start_garmin_fetch(missing, _after)
                return
        self._launch_batch()

    def _launch_batch(self):
        """真正启动批量渲染线程（on_start 完成佳明下载/配对后调用）。"""
        self._save_layout()
        self.prog_bar.setValue(0)
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        n = len(self.task_list)
        self.status(f"批量处理 {n} 个片段…")
        self.log("=" * 46)
        self.log(f"[开始] 批量生成 {n} 个片段")

        opts = self._collect_opts()
        import copy
        layout_copy = copy.deepcopy(self.layout)
        tasks = [{"video": t["video"], "fit": t["fit"], "number": f"{i + 1:02d}",
                  "offset": t.get("offset")}
                 for i, t in enumerate(self.task_list)]
        for t in self.task_list:
            t["status"] = "排队"
        self._reload_task_table()
        if n == 1 and not opts.get("out_name"):
            opts["out_name"] = f"{self.task_list[0]['video'].stem}_final.mp4"
        self._worker = _Batch(self.project, tasks, layout_copy, opts)
        self._thread = QThread(self)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.log.connect(self.log)
        self._worker.prog.connect(self._on_prog)
        self._worker.task.connect(self._set_task_status)
        self._worker.done.connect(self._on_done)
        self._worker.done.connect(self._thread.quit)
        self._thread.finished.connect(self._thread.deleteLater)
        self._thread.start()

    def on_stop(self):
        if self._worker:
            self._worker.stop()
        self.status("正在停止…")
        self.log("[停止] 已请求停止")

    # ------------------------------------------------------------ 模型
    def _refresh_model_state(self):
        if not hasattr(self, "sub_model"):
            return
        name = self.sub_model.currentData() or "large-v3"
        if name not in self._model_cache:
            # 只扫一次；大模型目录 rglob 很慢，结果缓存住
            self._model_cache[name] = is_model_downloaded(
                name, self.project / "models")
        ok = self._model_cache[name]
        busy = bool(getattr(self, "_fetch_thread", None)
                    and self._fetch_thread.isRunning())
        if busy:
            self.sub_model_state.setText(f"{name}：正在下载…")
            self.btn_fetch_model.setEnabled(False)
        elif ok:
            self.sub_model_state.setText(f"{name}：已就绪，可直接转写")
            self.btn_fetch_model.setEnabled(False)
        else:
            self.sub_model_state.setText(
                f"{name}：尚未下载（首次转写会自动下载，约数 GB）")
            self.btn_fetch_model.setEnabled(True)
        self._refresh_accel_state()

    def _refresh_accel_state(self):
        """字幕页显示推理设备；没有 NVIDIA 显卡且选了 large-v3 时推荐换 medium。"""
        if not hasattr(self, "sub_accel"):
            return
        if self._accel is None:
            try:
                self._accel = detect_accel()
            except Exception as e:  # noqa: BLE001
                self._accel = {"cuda": False, "gpu": "",
                               "reason": f"无法检测显卡（{e}）"}
        acc = self._accel
        as_cuda = bool(acc.get("cuda"))
        if as_cuda:
            gpu = acc.get("gpu") or "NVIDIA 显卡"
            self.sub_accel.setText(f"CUDA 加速可用（{gpu}）")
        else:
            self.sub_accel.setText(
                f"CPU 识别（{acc.get('reason') or '未检测到 NVIDIA 显卡'}）。"
                "没有 NVIDIA 显卡时字幕只能用 CPU，large-v3 会很慢")
        name = self.sub_model.currentData() or "large-v3"
        need = (not as_cuda) and name in ("large-v3", "distil-large-v3")
        if hasattr(self, "btn_cpu_model"):
            self.btn_cpu_model.setVisible(bool(need))

    def _switch_cpu_model(self):
        if not hasattr(self, "sub_model"):
            return
        idx = self.sub_model.findData("medium")
        if idx >= 0:
            self.sub_model.setCurrentIndex(idx)
            self.log("[字幕] 已切换到 medium（CPU 识别更快）")

    def on_fetch_model(self):
        name = self.sub_model.currentData() or "large-v3"
        if getattr(self, "_fetch_thread", None) and self._fetch_thread.isRunning():
            return
        self.log(f"[模型] 开始预下载 {name} …")
        self._fetch_worker = _FetchModel(name, self.project / "models")
        self._fetch_thread = QThread(self)
        self._fetch_worker.moveToThread(self._fetch_thread)
        self._fetch_thread.started.connect(self._fetch_worker.run)
        self._fetch_worker.log.connect(lambda m: self.log(f"[模型] {m}"))
        self._fetch_worker.done.connect(self._on_fetch_done)
        self._fetch_worker.done.connect(self._fetch_thread.quit)
        self._fetch_thread.finished.connect(self._fetch_thread.deleteLater)
        self._fetch_thread.start()
        self._refresh_model_state()

    def _on_fetch_done(self, ok, text):
        self.log(f"[模型] {text}")
        self.status(text)
        self._refresh_model_state()

    def _on_prog(self, frac, text):
        self.prog_bar.setValue(int(max(0.0, min(1.0, frac)) * 100))
        self.status(text or "处理中…")

    def _on_done(self, ok, text):
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.status(text)
        self.log(f"[{'完成' if ok else '结束'}] {text}")
        # 无论成功、失败还是被停止：本次从佳明下载的 FIT 用完即删
        self._cleanup_garmin_downloads()
        if not ok:
            return
        self.prog_bar.setValue(100)
        QApplication.beep()
        res = getattr(self._worker, "result", {}) or {}
        if res.get("rows"):
            return self._show_batch_result(res)
        out = getattr(self._worker, "out", {}) or {}
        got_any = any(out.get(k) for k in ("overlay", "progress", "srt", "ass",
                                           "preview", "video"))
        if not got_any and not out.get("subs_empty"):
            return
        lines = ["已生成，可直接拖进剪映专业版：" if got_any else "本次没有生成文件：", ""]
        for key, title in (("overlay", "透明图层（数据 / 进度条）"),
                           ("progress", "进度条图层（图层/进度条/）"),
                           ("srt", "字幕 SRT"), ("ass", "字幕 ASS"),
                           ("preview", "校对预览片"), ("video", "成品视频")):
            if out.get(key):
                lines.append(f"· {title}：{out[key].name}")
        if out.get("subs_empty"):
            lines.append("· 字幕：未识别到语音，未生成字幕文件")
        if out.get("overlay") and out.get("progress"):
            lines += ["", "数据图层在「图层」目录、进度条图层在「图层/进度条」目录，"
                          "两条轨道各拖一条、起点对齐即可。"]
        elif any(out.get(k) for k in ("overlay", "progress")):
            lines += ["", "透明图层拖到剪映主轨上方、起点对齐即可。"]
        box = QMessageBox(self)
        box.setWindowTitle("生成完成")
        box.setText("\n".join(lines))
        box.setIcon(QMessageBox.Information)
        b_layers = box.addButton("打开图层目录", QMessageBox.AcceptRole) if got_any else None
        box.addButton("知道了", QMessageBox.RejectRole)
        box.exec()
        if b_layers is not None and box.clickedButton() is b_layers:
            # 只出进度条时直接打开「图层/进度条」，省得在根目录里翻
            self.on_open_layers(
                Path(out["progress"]).parent
                if out.get("progress") and not out.get("overlay") else None)

    def _show_batch_result(self, res: dict):
        rows = res["rows"]
        lines = [f"批量完成 {res['ok']}/{res['total']} 个片段", ""]
        for r in rows:
            tag = "√" if not r.get("error") else "×"
            extra = "（全透明）" if not r.get("fit") else ""
            err = f"  ← {r['error'][:40]}" if r.get("error") else ""
            lines.append(f"{tag} {r['number']}  {r['video'].name}{extra}{err}")
        gen = (self.layout.get("output") or {}).get("generate") or {}
        produced = []
        if gen.get("do_overlay"):
            produced.append("图层/<编号>.mov（数据" +
                            (" + 进度条）" if gen.get("do_progress") else "）"))
        elif gen.get("do_progress"):
            produced.append("图层/进度条/<编号>.mov（只出进度条，不与数据图层同名）")
        if gen.get("do_subs"):
            produced.append("字幕/<编号>.srt（仅识别到语音的片段）")
        lines += ["", "产物：" + ("、".join(produced) if produced else "（无）")]
        if res.get("note"):
            lines.append(f"（{res['note'].name}）")
        self.log("[汇总] " + "; ".join(
            f"{r['number']}={r['video'].name}"
            f"{'(全透明)' if not r.get('fit') else ''}"
            f"{'/失败' if r.get('error') else ''}" for r in rows))
        box = QMessageBox(self)
        box.setWindowTitle("批量生成完成")
        box.setText("\n".join(lines))
        box.setIcon(QMessageBox.Information if res["ok"] else QMessageBox.Warning)
        b_layers = box.addButton("打开图层目录", QMessageBox.AcceptRole)
        box.addButton("知道了", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is b_layers:
            self.on_open_layers()

    # ------------------------------------------------------------ 无边框窗口
    def nativeEvent(self, eventType, message):
        # Windows：无边框窗口最大化时把矩形限制在显示器工作区，避免盖住任务栏
        if sys.platform == "win32":
            try:
                if bytes(eventType) in (b"windows_generic_MSG",
                                        b"windows_dispatcher_MSG"):
                    apply_workarea_maximize(message)
            except Exception:  # noqa: BLE001
                pass
        return super().nativeEvent(eventType, message)

    # ------------------------------------------------------------ 关闭
    def closeEvent(self, e):
        _persist = getattr(self, "_persist", True)
        if _persist:                   # 离屏测试不写用户的 layout.json
            self._save_layout()
        # 只保存真实可见窗口的有效状态；离屏/未布局的窗口 sizes 全是 0，
        # 写进设置会让下次启动的三栏全塌掉（预览区消失、文字挤成一团）。
        try:
            if _persist and self.isVisible():
                sz = list(self._split.sizes())
                if len(sz) == 3 and min(sz) >= 80 and sum(sz) >= 600:
                    self._settings.setValue("win/geometry", self.saveGeometry())
                    self._settings.setValue("win/split", sz)
        except Exception:  # noqa: BLE001
            pass
        self._preview_timer.stop()
        self._play_timer.stop()
        if self._worker:
            self._worker.stop()
        if self._thread and self._thread.isRunning():
            self._thread.quit()
            self._thread.wait(1500)
        # 佳明下载缓存：生成没在跑时直接清掉；正在跑的话由 _on_done 清理
        try:
            if self._garmin_thread is not None and self._garmin_thread.isRunning():
                self._garmin_thread.quit()
                self._garmin_thread.wait(800)
            if not (self._thread and self._thread.isRunning()):
                garmin_sync.clear_cache(self.project)
        except Exception:  # noqa: BLE001
            pass
        self._pool.clear()          # 丢弃还没开跑的预览/加载任务
        self._pool.waitForDone(2000)
        super().closeEvent(e)


# ------------------------------------------------------------------ 入口
def main(project: Path | None = None) -> int:
    import sys
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    app = QApplication(sys.argv)
    saved_theme = QSettings("fit-overlay", "qtui").value("ui/theme", "graphite")
    if saved_theme not in THEMES:
        saved_theme = "graphite"
    set_current(saved_theme)
    app.setStyleSheet(build_qss(saved_theme))
    app.setApplicationName("fit-overlay")
    # 首次启动：强制先选素材默认位置（取消/关闭则直接退出，不写 layout.json）
    if not ensure_paths_configured(project or _PROJECT):
        return 0
    win = MainWindow(project)
    win.show()
    return app.exec()
