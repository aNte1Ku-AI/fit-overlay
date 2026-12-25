"""界面皮肤（GUI 主题）。

把 QSS 抽成模板 + 配色变量，提供多套现代化外观，运行时可即时切换：
  graphite 石墨深色 · light 云白浅色 · ocean 深海蓝 · violet 星云紫

用法：
    app.setStyleSheet(build_qss("light"))
    set_current("light")           # 让预览画布等自绘控件同步取色
"""
from __future__ import annotations

from string import Template

_CURRENT = "graphite"

THEMES = {
    "graphite": {
        "name": "石墨 · 深色",
        "accent": "#FF7A45", "accent_hover": "#FF8A5C",
        "accent_press": "#E96E33", "accent_fg": "#14171D",
        "accent_soft": "#FFB25C",
        "bg": "#12151C", "panel": "#181D27", "panel_alt": "#1E2430",
        "input": "#1A2029", "input_focus": "#1D2430", "input_off": "#171C25",
        "border": "#262D3B", "border_hi": "#333C4E", "border_focus": "#43506A",
        "fg": "#E8ECF2", "fg_dim": "#9AA4B2", "fg_mute": "#5A6474",
        "sel": "#2C3648", "hover": "#222A38", "disabled": "#1A1F2A",
        "list": "#151A23", "tooltip": "#1E2430",
        "canvas": "#0D1017", "canvas_frame": "#262D3B", "canvas_bg": "#11151D",
        "hint": "#6B7480", "scroll": "#333C4E", "scroll_hover": "#43506A",
        "danger_bg": "#3A2426", "danger_hover": "#4A2C2F",
        "danger_border": "#6E3B3E", "danger_fg": "#FF8A80",
        "splitter": "#1A1F2A",
    },
    "light": {
        "name": "云白 · 浅色",
        "accent": "#2F6BFF", "accent_hover": "#5184FF",
        "accent_press": "#2456D8", "accent_fg": "#FFFFFF",
        "accent_soft": "#7FA5FF",
        "bg": "#E4E9F1", "panel": "#F7F9FC", "panel_alt": "#E9EEF6",
        "input": "#FAFBFD", "input_focus": "#FDFEFF", "input_off": "#E2E8F1",
        "border": "#CED7E3", "border_hi": "#B8C4D4", "border_focus": "#93ACD9",
        "fg": "#1B2430", "fg_dim": "#5B6879", "fg_mute": "#9AA6B6",
        "sel": "#D5E0F8", "hover": "#DFE7F2", "disabled": "#E2E8F1",
        "list": "#FAFBFD", "tooltip": "#FAFBFD",
        "canvas": "#DCE3ED", "canvas_frame": "#C3CEDD", "canvas_bg": "#EDF1F7",
        "hint": "#7F8C9E", "scroll": "#B8C4D4", "scroll_hover": "#97A7BE",
        "danger_bg": "#F8E2E2", "danger_hover": "#F4D2D2",
        "danger_border": "#E9B3B3", "danger_fg": "#B5342A",
        "splitter": "#CED7E3",
    },
    "ocean": {
        "name": "深海 · 蓝青",
        "accent": "#2DD4BF", "accent_hover": "#5BE7D6",
        "accent_press": "#1FB6A5", "accent_fg": "#06201F",
        "accent_soft": "#67E8F9",
        "bg": "#0B1420", "panel": "#112233", "panel_alt": "#16293C",
        "input": "#0F1E2D", "input_focus": "#12273A", "input_off": "#0C1926",
        "border": "#1E3449", "border_hi": "#2A4560", "border_focus": "#3C6380",
        "fg": "#DCEBF5", "fg_dim": "#8FA9BC", "fg_mute": "#5B7387",
        "sel": "#1C3A50", "hover": "#173044", "disabled": "#0E1C2A",
        "list": "#0E1D2B", "tooltip": "#16293C",
        "canvas": "#08111B", "canvas_frame": "#1E3449", "canvas_bg": "#0C1A28",
        "hint": "#5F7C91", "scroll": "#2A4560", "scroll_hover": "#3C6380",
        "danger_bg": "#38232C", "danger_hover": "#4A2C38",
        "danger_border": "#6B3D4B", "danger_fg": "#FF9AA6",
        "splitter": "#10202F",
    },
    "violet": {
        "name": "星云 · 暗紫",
        "accent": "#A78BFA", "accent_hover": "#BCA6FF",
        "accent_press": "#8B6FEB", "accent_fg": "#17102B",
        "accent_soft": "#F0ABFC",
        "bg": "#14111F", "panel": "#1E1A2E", "panel_alt": "#262039",
        "input": "#1A1628", "input_focus": "#211B33", "input_off": "#171322",
        "border": "#2E2745", "border_hi": "#3B3257", "border_focus": "#5B4C85",
        "fg": "#ECE9F7", "fg_dim": "#A9A0C4", "fg_mute": "#6F668C",
        "sel": "#342B52", "hover": "#292240", "disabled": "#191527",
        "list": "#181427", "tooltip": "#262039",
        "canvas": "#100D1A", "canvas_frame": "#2E2745", "canvas_bg": "#171228",
        "hint": "#766C96", "scroll": "#3B3257", "scroll_hover": "#5B4C85",
        "danger_bg": "#3A2233", "danger_hover": "#4B2C42",
        "danger_border": "#6C3F5C", "danger_fg": "#FFA2C6",
        "splitter": "#1C172C",
    },
}

THEME_ORDER = ["graphite", "light", "ocean", "violet"]

_QSS = Template("""
* { font-family: "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC",
    "Source Han Sans SC", "Segoe UI", "WenQuanYi Micro Hei", sans-serif;
    font-size: 13px; color: ${fg}; outline: none; }
QLabel { min-height: 19px; background: transparent; }
QWidget { background: transparent; }
QMainWindow { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
    stop:0 ${bg2}, stop:1 ${bg}); border: 1px solid ${border}; }
QDialog { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
    stop:0 ${bg2}, stop:1 ${bg}); }
QToolTip { background: ${tooltip}; color: ${fg}; border: 1px solid ${border_hi};
    padding: 6px 9px; border-radius: 8px; }

/* ---- 自绘标题栏（无系统边框） ---- */
QFrame#topbar { background: transparent; border: none;
    border-bottom: 1px solid ${border}; }
QFrame#tbsep { background: ${border_hi}; border: none; border-radius: 0; }
QLabel#brand { font-size: 16px; font-weight: 800; color: ${fg}; }
QLabel#title { font-size: 18px; font-weight: 700; color: ${fg}; }
QLabel#sub { color: ${fg_dim}; font-size: 11px; font-weight: 500;
    background: ${panel}; border: 1px solid ${border}; border-radius: 10px;
    padding: 2px 9px; min-height: 0; }
QLabel#section { color: ${fg_dim}; font-size: 12px; font-weight: 600; }
QLabel#dim { color: ${fg_dim}; }

/* ---- 分组卡片 ---- */
QGroupBox { background: ${panel}; border: 1px solid ${border};
    border-radius: 12px; margin-top: 0px;
    padding: 31px 12px 12px 12px;
    font-weight: 700; color: ${fg_dim}; font-size: 12px; }
QGroupBox::title { subcontrol-origin: padding; subcontrol-position: top left;
    left: 14px; top: 10px; padding: 0 0 0 8px; background: transparent;
    border: none; border-left: 3px solid ${accent}; color: ${fg};
    font-size: 12px; font-weight: 700; }

/* ---- 按钮 ---- */
QPushButton { background: ${panel_alt}; border: 1px solid ${border_hi};
    border-radius: 9px; padding: 6px 14px; color: ${fg}; }
QPushButton:hover { background: ${hover}; border-color: ${border_focus}; }
QPushButton:pressed { background: ${sel}; }
QPushButton:disabled { background: ${disabled}; color: ${fg_mute};
    border-color: ${border}; }
QPushButton#primary { background: ${accent}; border: 1px solid ${accent};
    color: ${accent_fg}; font-weight: 700; font-size: 14px;
    padding: 8px 16px; border-radius: 10px; }
QPushButton#primary:hover { background: ${accent_hover};
    border-color: ${accent_hover}; }
QPushButton#primary:pressed { background: ${accent_press};
    border-color: ${accent_press}; }
QPushButton#primary:disabled { background: ${disabled}; color: ${fg_mute};
    border-color: ${border}; }
QPushButton#danger { background: ${danger_bg}; border: 1px solid ${danger_border};
    color: ${danger_fg}; }
QPushButton#danger:hover { background: ${danger_hover};
    border-color: ${danger_border}; }
QPushButton#danger:disabled { background: ${disabled}; color: ${fg_mute};
    border-color: ${border}; }
QPushButton#ghost { background: transparent; border: 1px solid transparent;
    color: ${fg_dim}; padding: 6px 11px; }
QPushButton#ghost:hover { background: ${hover}; border-color: transparent;
    color: ${fg}; }
QPushButton#ghost:pressed { background: ${sel}; }
QPushButton#ghost:disabled { background: transparent; color: ${fg_mute}; }
QPushButton#titlebtn { background: transparent; border: 1px solid transparent;
    color: ${fg_dim}; font-size: 12px; padding: 5px 10px; border-radius: 8px; }
QPushButton#titlebtn:hover { background: ${hover}; color: ${fg}; }
QPushButton#titlebtn:pressed { background: ${sel}; }
QPushButton#titlebtn:disabled { color: ${fg_mute}; background: transparent; }

/* ---- 输入控件 ---- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { background: ${input};
    border: 1px solid ${border}; border-radius: 9px; padding: 6px 10px;
    min-height: 20px; min-width: 86px;
    selection-background-color: ${accent}; selection-color: ${accent_fg}; }
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {
    border-color: ${border_hi}; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border: 1px solid ${accent}; background: ${input_focus}; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
    color: ${fg_mute}; background: ${input_off}; border-color: ${border}; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox::down-arrow { width: 0; height: 0; border-left: 4px solid transparent;
    border-right: 4px solid transparent; border-top: 5px solid ${fg_dim}; }
QComboBox QAbstractItemView { background: ${panel_alt}; border: 1px solid ${border_hi};
    border-radius: 10px; padding: 4px; selection-background-color: ${sel};
    selection-color: ${fg}; outline: none; }
QComboBox QAbstractItemView::item { padding: 6px 9px; border-radius: 6px; }
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right;
    width: 18px; border: none; border-top-right-radius: 8px;
    background: transparent; margin: 2px 2px 0 0; }
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right;
    width: 18px; border: none; border-bottom-right-radius: 8px;
    background: transparent; margin: 0 2px 2px 0; }
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {
    background: ${hover}; border-radius: 4px; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    width: 0; height: 0; border-left: 4px solid transparent;
    border-right: 4px solid transparent; border-bottom: 4px solid ${fg_dim}; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    width: 0; height: 0; border-left: 4px solid transparent;
    border-right: 4px solid transparent; border-top: 4px solid ${fg_dim}; }
QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled,
QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {
    border-top-color: ${fg_mute}; border-bottom-color: ${fg_mute}; }

/* ---- 标签页：胶囊标签 + 无边框面板 ---- */
QTabWidget::pane { border: none; background: transparent; top: 0px; }
QTabBar { background: transparent; }
QTabBar::tab { background: transparent; color: ${fg_dim}; padding: 7px 13px;
    border: none; border-radius: 8px; margin: 4px 2px 6px 0; }
QTabBar::tab:selected { background: ${sel}; color: ${accent}; font-weight: 700; }
QTabBar::tab:hover:!selected { background: ${hover}; color: ${fg}; }

/* ---- 滑块 / 进度 ---- */
QSlider::groove:horizontal { height: 4px; background: ${border};
    border-radius: 2px; }
QSlider::sub-page:horizontal { background: ${accent}; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; height: 14px; margin: -6px 0;
    border-radius: 7px; background: ${fg}; border: 2px solid ${accent}; }
QSlider::handle:horizontal:hover { background: ${accent}; width: 16px;
    margin: -7px 0; }
QSlider::handle:horizontal:disabled { background: ${fg_mute};
    border-color: ${border_hi}; }

QProgressBar { background: ${input}; border: 1px solid ${border};
    border-radius: 5px; text-align: center; color: ${fg_dim};
    font-size: 11px; max-height: 12px; }
QProgressBar::chunk { background: ${accent}; border-radius: 4px; }

/* ---- 列表 / 表格 / 日志 ---- */
QPlainTextEdit, QListWidget, QTableWidget { background: ${list};
    border: 1px solid ${border}; border-radius: 10px; color: ${fg}; }
QPlainTextEdit { padding: 8px 10px; color: ${fg_dim}; }
QListWidget { padding: 4px; }
QListWidget::item { padding: 7px 9px; border-radius: 6px; margin: 1px 0; }
QListWidget::item:selected { background: ${sel}; color: ${fg}; }
QListWidget::item:hover { background: ${hover}; }
QTableWidget { gridline-color: ${border}; alternate-background-color: ${panel}; }
QTableWidget::item { padding: 3px 5px; }
QTableWidget::item:selected { background: ${sel}; color: ${fg}; }
QTableCornerButton::section { background: ${panel_alt}; border: none; }
QHeaderView::section { background: ${panel_alt}; color: ${fg_dim}; border: none;
    border-bottom: 1px solid ${border}; padding: 7px 6px; font-weight: 600; }
QHeaderView::section:hover { color: ${fg}; }

/* ---- 勾选框 ---- */
QCheckBox { spacing: 8px; min-height: 22px; padding: 1px 0; }
QCheckBox:hover { color: ${fg}; }
QCheckBox::indicator { width: 16px; height: 16px; border-radius: 5px;
    border: 1px solid ${border_focus}; background: ${input}; }
QCheckBox::indicator:hover { border-color: ${accent}; }
QCheckBox::indicator:checked { border-color: ${accent};
    background: ${accent}; }
QCheckBox::indicator:checked:hover { border-color: ${accent_hover};
    background: ${accent_hover}; }
QCheckBox::indicator:disabled { border-color: ${border}; background: ${input_off}; }
QCheckBox::indicator:checked:disabled { background: ${border_hi}; }

/* ---- 菜单 ---- */
QMenu { background: ${panel_alt}; border: 1px solid ${border_hi};
    border-radius: 10px; padding: 5px; }
QMenu::item { padding: 7px 24px 7px 12px; border-radius: 6px; color: ${fg}; }
QMenu::item:selected { background: ${sel}; color: ${fg}; }
QMenu::item:disabled { color: ${fg_mute}; }
QMenu::separator { height: 1px; background: ${border_hi}; margin: 5px 8px; }

/* ---- 滚动区 / 分隔条 ---- */
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 2px; }
QScrollBar::handle:vertical { background: ${scroll}; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: ${scroll_hover}; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: transparent; height: 9px; margin: 2px; }
QScrollBar::handle:horizontal { background: ${scroll}; border-radius: 4px; min-width: 30px; }
QScrollBar::handle:horizontal:hover { background: ${scroll_hover}; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QSplitter::handle { background: transparent; }
QSplitter::handle:horizontal { width: 8px; }
QSplitter::handle:hover { background: ${border_hi}; border-radius: 3px; }
QSplitter::handle:vertical { height: 8px; }
QFrame#card { background: ${panel}; border: 1px solid ${border}; border-radius: 12px; }
QFrame#footer { background: ${panel}; border: 1px solid ${border};
    border-radius: 10px; }
""")


def _mix(c1: str, c2: str, t: float) -> str:
    """线性混合两个 #RRGGBB 颜色（t=0 取 c1，t=1 取 c2）。"""
    def rgb(h: str) -> tuple:
        h = h.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    try:
        a, b = rgb(c1), rgb(c2)
        return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))
    except (ValueError, TypeError):
        return c1


def build_qss(name: str | None = None) -> str:
    """生成指定（或当前）主题的 QSS。"""
    c = dict(THEMES.get(name or _CURRENT) or THEMES["graphite"])
    # 派生色：渐变背景 / 卡片亮面
    c.setdefault("bg2", _mix(c["bg"], c["panel"], 0.75))
    c.setdefault("panel_hi", _mix(c["panel_alt"], c["border_hi"], 0.35))
    return _QSS.safe_substitute(c)


def set_current(name: str) -> None:
    global _CURRENT
    if name in THEMES:
        _CURRENT = name


def current() -> str:
    return _CURRENT


def colors() -> dict:
    return THEMES.get(_CURRENT, THEMES["graphite"])
