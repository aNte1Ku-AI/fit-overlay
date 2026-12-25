# -*- coding: utf-8 -*-
"""fit-overlay 图形界面静默启动器（pythonw 运行，无命令行黑窗口）。

双击本文件即可打开图形界面；也可由桌面快捷方式调用。
"""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))

# 如果项目里有 .venv，而当前不是由 .venv 的 pythonw 启动（比如系统 .pyw 关联指向
# 没装依赖的 Python），自动切换到 .venv 的 pythonw 重新启动，避免双击报缺模块。
_VENV_PYW = os.path.join(ROOT, ".venv", "Scripts", "pythonw.exe")
try:
    _self = os.path.normcase(os.path.abspath(sys.executable))
    _want = os.path.normcase(os.path.abspath(_VENV_PYW))
except Exception:  # noqa: BLE001
    _self = _want = ""
if os.path.isfile(_VENV_PYW) and _self != _want:
    import subprocess
    subprocess.Popen([_VENV_PYW, os.path.abspath(__file__), *sys.argv[1:]],
                     cwd=ROOT, close_fds=True)
    raise SystemExit(0)

sys.path.insert(0, os.path.join(ROOT, "src"))
os.chdir(ROOT)
sys.argv = ["fit-overlay", "--project", ROOT, "gui"]

from fit_overlay.cli import main  # noqa: E402

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:  # noqa: BLE001  图形环境下也要能看到致命错误
        import traceback
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            _app = QApplication.instance() or QApplication(sys.argv)
            QMessageBox.critical(None, "fit-overlay 启动失败",
                                 f"{e}\n\n{traceback.format_exc()[-800:]}")
        except Exception:
            # 连 Qt 都起不来时，把错误写到日志文件
            with open(os.path.join(ROOT, "启动错误.log"), "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        raise
