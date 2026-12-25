"""离屏自检：素材默认位置的首次设置、校验、后续更改与持久化。

用法（Git Bash）：
  QT_QPA_PLATFORM=offscreen PYTHONPATH=".../site-packages;.../src" python tests/_paths_setup_check.py
只在临时目录里读写 layout.json / 建目录，不碰用户真实设置与素材。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings                            # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase                 # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay import qtui                                   # noqa: E402
from fit_overlay.layout_model import (default_layout, ensure_path_dirs,  # noqa: E402
                                      load_layout, path_setup_required,
                                      resolve_paths, save_layout, set_paths_root)
from fit_overlay.themes import build_qss, set_current          # noqa: E402

FAILS: list[str] = []


def ok(cond, msg):
    print(("  OK  " if cond else "  FAIL") + "  " + msg)
    if not cond:
        FAILS.append(msg)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="fit_paths_"))
    try:
        ini = tmp / "_settings"
        ini.mkdir()
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(ini))
        app = QApplication([])
        for fp in (r"C:/Windows/Fonts/msyh.ttc", r"C:/Windows/Fonts/msyhbd.ttc"):
            if Path(fp).exists():
                QFontDatabase.addApplicationFont(fp)
        app.setFont(QFont("Microsoft YaHei UI", 9))
        set_current("graphite")
        app.setStyleSheet(build_qss("graphite"))

        # A. 纯函数
        print("A. 布局路径辅助函数")
        lay = default_layout()
        ok(path_setup_required(lay), "默认空 root → 需要首次设置")
        root = tmp / "我的素材"
        set_paths_root(lay, root)
        ok(not path_setup_required(lay), "写入 root 后不再要求设置")
        ps = resolve_paths(tmp / "proj", lay)
        ok(ps["video"] == root.resolve() / "视频" and ps["assets"] == root.resolve() / "素材",
           "五个子目录落在 root 下")
        ensure_path_dirs(ps)
        ok(all((root.resolve() / n).is_dir()
               for n in ("视频", "数据", "图层", "字幕", "素材")),
           "ensure_path_dirs 建齐五个子文件夹")

        # B. 对话框校验与预览
        print("B. PathSetupDialog")
        proj = tmp / "proj"
        proj.mkdir()
        lay2 = default_layout()
        dlg = qtui.PathSetupDialog(lay2, proj, first_run=True)
        ok(dlg.btn_ok.isEnabled() and bool(dlg.root_edit.text().strip()),
           "首次打开有默认建议目录，确定按钮可用")
        dlg.root_edit.setText("")
        ok(not dlg.btn_ok.isEnabled(), "清空路径后确定按钮禁用")
        p, err = dlg._validated_root()
        ok(p is None and "选择" in err, "空路径校验报错")
        badfile = tmp / "not_a_dir.txt"
        badfile.write_text("x", encoding="utf-8")
        dlg.root_edit.setText(str(badfile))
        p, err = dlg._validated_root()
        ok(p is None and "文件" in err, "路径指向文件时校验报错")
        r_new = tmp / "第一次素材"
        dlg.root_edit.setText(str(r_new))
        p, err = dlg._validated_root()
        ok(err == "" and p == r_new.resolve(), "合法路径校验通过")
        ok(dlg._preview["layers"].text() == str(r_new.resolve() / "图层"),
           "预览随输入实时更新")
        dlg.show()
        app.processEvents()
        dlg.grab().save(str(PROJECT / "tests" / "_paths_dialog.png"))
        dlg._confirm()
        ok(dlg.result() == QDialog.Accepted and dlg.selected_root() == r_new.resolve(),
           "确认后接受并返回所选目录")
        ok((r_new.resolve() / "数据").is_dir() and (r_new.resolve() / "字幕").is_dir(),
           "确认时已建好子文件夹")
        dlg.deleteLater()

        # C. 首次启动强制设置（ensure_paths_configured）
        print("C. ensure_paths_configured")
        proj2 = tmp / "proj_fresh"
        proj2.mkdir()
        calls = {"n": 0}
        RealDlg = qtui.PathSetupDialog

        class FakeDlg:
            mode = "reject"
            picked = None

            def __init__(self, layout, project, first_run=False, parent=None):
                calls["n"] += 1
                FakeDlg.first_run = first_run

            def exec(self):
                return (QDialog.Accepted if FakeDlg.mode == "accept"
                        else QDialog.Rejected)

            def selected_root(self):
                return FakeDlg.picked

        qtui.PathSetupDialog = FakeDlg
        FakeDlg.mode = "reject"
        ok(qtui.ensure_paths_configured(proj2) is False,
           "首次启动取消 → 返回 False")
        ok(not (proj2 / "layout.json").exists(), "取消时不写 layout.json")
        FakeDlg.mode = "accept"
        FakeDlg.picked = tmp / "首次选定"
        ok(qtui.ensure_paths_configured(proj2) is True, "确认 → 返回 True")
        saved = json.loads((proj2 / "layout.json").read_text(encoding="utf-8"))
        ok(saved["paths"]["root"] == str((tmp / "首次选定").resolve()),
           "首次设置写入 layout.json 的 paths.root")
        ok((tmp / "首次选定" / "视频").is_dir(), "首次设置建好子文件夹")
        n_before = calls["n"]
        ok(qtui.ensure_paths_configured(proj2) is True and calls["n"] == n_before,
           "已配置后再次启动不再弹窗")
        qtui.PathSetupDialog = RealDlg

        # D. 主窗口里更改目录
        print("D. MainWindow._apply_paths_root / 输出页入口")
        proj3 = tmp / "proj_main"
        proj3.mkdir()
        rootA = tmp / "根A"
        lay3 = default_layout()
        set_paths_root(lay3, rootA)
        save_layout(proj3 / "layout.json", lay3)
        ensure_path_dirs(resolve_paths(proj3, lay3))
        (rootA / "视频" / "clipA.mp4").write_bytes(b"")
        w = qtui.MainWindow(proj3)
        w._save_layout_orig = w._save_layout
        w.show()
        for _ in range(4):
            app.processEvents()
        ok(w.paths["video"] == rootA.resolve() / "视频", "启动按 layout.json root 解析路径")
        ok(hasattr(w, "_path_labels") and "更改目录" not in w._path_labels["root"].text()
           and w._path_labels["root"].text() == str(rootA.resolve()),
           "输出页显示素材根目录与标签")
        rootB = tmp / "根B"
        (rootB / "视频").mkdir(parents=True)
        (rootB / "视频" / "clipB.mp4").write_bytes(b"")
        ok(w._apply_paths_root(rootB) is True, "更改到新目录成功")
        ok(w.paths["layers"] == rootB.resolve() / "图层"
           and w._path_labels["layers"].text() == str(rootB.resolve() / "图层"),
           "self.paths 与界面标签同步更新")
        rel = json.loads((proj3 / "layout.json").read_text(encoding="utf-8"))
        ok(rel["paths"]["root"] == str(rootB.resolve()), "新 root 立即写回 layout.json")
        ok([p.name for p in w._dir_videos] == ["clipB.mp4"], "更改后重新扫描新视频目录")
        ok((rootB.resolve() / "素材").is_dir(), "新目录自动建子文件夹")
        # 失败回退：目标是一个文件
        bad = tmp / "bad_root.txt"
        bad.write_text("x", encoding="utf-8")
        orig_warn = qtui.QMessageBox.warning
        qtui.QMessageBox.warning = lambda *a, **k: QMessageBox.Ok
        try:
            ok(w._apply_paths_root(bad) is False, "目标不可用（指向文件）→ 返回 False")
        finally:
            qtui.QMessageBox.warning = orig_warn
        ok(w.paths["root"] == rootB.resolve()
           and w.layout["paths"]["root"] == str(rootB.resolve()),
           "失败时路径配置回滚")
        ok(load_layout(proj3 / "layout.json")["paths"]["root"] == str(rootB.resolve()),
           "失败时未污染磁盘上的 layout.json")
        w.close()
        app.processEvents()

        print(f"\n失败项：{len(FAILS)}")
        for f in FAILS:
            print("  -", f)
        return 1 if FAILS else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
