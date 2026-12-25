# -*- coding: utf-8 -*-
"""fit-overlay 图形界面静默启动器（pythonw 运行，无命令行黑窗口）。

双击本文件即可打开图形界面；也可由桌面快捷方式调用。
"""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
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
