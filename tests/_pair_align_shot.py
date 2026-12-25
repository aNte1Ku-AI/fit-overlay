# -*- coding: utf-8 -*-
"""生成「数据按时间对齐」任务表效果图（offscreen，绝不写用户设置）。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont, QFontDatabase  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from fit_overlay import qtui, themes        # noqa: E402
from fit_overlay.ffutil import FFmpeg       # noqa: E402
from fit_overlay.fit_reader import read_run  # noqa: E402
from fit_overlay.pairing import plan_tasks  # noqa: E402

cfg = json.loads((ROOT / "layout.json").read_text(encoding="utf-8"))
p = cfg["paths"]
base = Path(p["root"])
vdir, ddir = base / p["video"], base / p["data"]
pick = [
    "DJI_20261022190752_0002_D.MP4",   # 别的日期 → 不配
    "DJI_20261115075733_0003_D.MP4",   # 同一次跑步 → 配
    "DJI_20261115084522_0004_D.MP4",   # 同一次跑步 → 配
    "DJI_20261115094926_0006_D.MP4",   # 跑步已结束 → 不配
]
vids = [vdir / n for n in pick]
fit = sorted(ddir.glob("*.fit"))[0]

app = QApplication.instance() or QApplication([])
for fp in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"):
    if Path(fp).exists():
        QFontDatabase.addApplicationFont(fp)
app.setFont(QFont("Microsoft YaHei UI", 9))
app.setStyleSheet(themes.build_qss("graphite"))
w = qtui.MainWindow()
w._persist = False
w._save_layout = lambda: None

ff = FFmpeg()
spans = []
for v in vids:
    m = ff.probe(v)
    st = m.creation_time.timestamp() if m.creation_time else None
    dur = float(m.duration or 0)
    spans.append((str(v.resolve()), st, dur))
    w._pair_probe_cache[str(v.resolve())] = (v.stat().st_mtime,
                                             m.creation_time, dur)
run = read_run(fit)
fst = run.start_time.timestamp()
runs = [(str(fit.resolve()), fst, fst + float(run.total_time or 0))]
w._run_cache[str(fit.resolve())] = run

tasks = [{"video": k, "fit": None, "manual": False} for k, _, _ in spans]
rows, _ = plan_tasks(spans, runs, tasks)
w.task_list = [{"video": Path(k), "fit": None, "offset": None,
                "status": "等待"} for k, _, _ in spans]
w._pair_token = 1
w._on_paired(1, [(Path(r["video"]),
                  Path(r["fit"]) if r["fit"] else None) for r in rows],
             [], "", True, rows)

dlg = qtui.TaskListDialog(w)
w._task_dlg = dlg
dlg.resize(1180, 400)
dlg.show()
app.processEvents()
out = ROOT / "素材" / "界面_数据按时间对齐.png"
dlg.grab().save(str(out))
print(f"已生成 {out}")
