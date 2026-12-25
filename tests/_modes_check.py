"""离屏自检：快捷生成模式 ↔ 勾选框 ↔ 采集 opts 是否一致。

  QT_QPA_PLATFORM=offscreen PYTHONPATH=... python tests/_modes_check.py
不写用户 QSettings / layout.json；纯离屏逻辑校验。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from PySide6.QtGui import QFont                      # noqa: E402
from PySide6.QtWidgets import QApplication          # noqa: E402

from fit_overlay.qtui import GEN_MODES, MainWindow  # noqa: E402
from fit_overlay.themes import build_qss, set_current  # noqa: E402


def main():
    app = QApplication([])
    app.setFont(QFont("Microsoft YaHei UI", 9))
    set_current("graphite")
    app.setStyleSheet(build_qss("graphite"))
    w = MainWindow(PROJECT)
    w._save_layout = lambda: None
    w._scan_files = lambda: None
    w._refresh_model_state = lambda: None
    w.show()
    app.processEvents()

    fails = []
    print(f"启动模式：{w.gen_mode.currentText()}  |  {w.gen_hint.text()}")
    for i, (title, spec) in enumerate(GEN_MODES):
        if spec is None:
            continue
        w.gen_mode.setCurrentIndex(i)
        app.processEvents()
        got = (w.ck_overlay.isChecked(), w.ck_progress.isChecked(),
               w.ck_subs.isChecked())
        opts = w._collect_opts()
        got_opts = (opts["do_overlay"], opts["do_progress"], opts["do_subs"])
        lay = w.layout["output"]["generate"]
        got_lay = (lay["do_overlay"], lay["do_progress"], lay["do_subs"])
        ok = got == spec and got_opts == spec and got_lay == spec
        print(f"  {'OK ' if ok else 'FAIL'} [{i}] {title}")
        print(f"       勾选={got}  opts={got_opts}  layout={got_lay}")
        print(f"       {w.gen_hint.text()}")
        if not ok:
            fails.append(title)
        # 下拉框应回显成同一模式（不是「自定义」）
        if w.gen_mode.currentIndex() != i:
            fails.append(f"{title} → 下拉框回显错位")
    # 手动勾一个下拉里没有的组合 → 自动落到「自定义」
    w.ck_overlay.setChecked(True)
    w.ck_progress.setChecked(False)
    w.ck_subs.setChecked(True)
    app.processEvents()
    print(f"手动组合 → {w.gen_mode.currentText()}")
    if w.gen_mode.currentIndex() != len(GEN_MODES) - 1:
        fails.append("手动组合未落到「自定义」")
    # 字幕透明图层已下线：界面没有开关、配置/opts 里没有残留键
    if hasattr(w, "sub_layer_ck"):
        fails.append("界面仍存在字幕透明图层勾选框")
    opts = w._collect_opts()
    if "subs_layer" in opts or "subs_layer" in w.layout["output"]["generate"]:
        fails.append("仍在向下游传递 subs_layer")
    if "layer" in w.layout["subtitles"]:
        fails.append("字幕配置里仍残留 layer 节")
    print(f"字幕图层残留检查：opts={list(opts)[:3]}… "
          f"generate={w.layout['output']['generate']}")

    w.close()
    print("\n失败项：" + ("、".join(fails) if fails else "无"))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
