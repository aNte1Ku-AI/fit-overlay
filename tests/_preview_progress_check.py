"""自检：只出进度条时预览必须能看到进度条，且进度条产物不与数据图层重名。

以前预览的进度条画在「有 FIT 才渲染」的分支里 → 单独出进度条（尤其这条任务
没配数据）时预览一片空白；产物又写进 图层/01.mov，会把数据图层顶替掉。
本脚本直接测 qtui.preview_items 与 pipeline.layer_names 两个纯函数。

  PYTHONPATH=... python tests/_preview_progress_check.py
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
sys.path.insert(0, str(PROJECT / "tests"))

from fit_overlay.layout_model import default_layout          # noqa: E402
from fit_overlay.pipeline import layer_names                 # noqa: E402
from fit_overlay.qtui import preview_items                   # noqa: E402

FAILS: list = []
CANVAS = (1280, 720)


def check(cond, msg):
    if not cond:
        FAILS.append(msg)
    print(f"  {'OK  ' if cond else 'FAIL'} {msg}")


def ids(items):
    return [it["id"] for it in items]


def main():
    lay = default_layout()
    lay["progress"]["enabled"] = True

    # A 没有 FIT、只勾进度条：预览仍要画出进度条
    a = preview_items(None, lay, CANVAS, 0.0, 300.0, 90.0,
                      overlay_on=False, prog_on=True)
    check("__progress__" in ids(a), "A 无 FIT 时进度条图元仍在")
    check("__progress_bar__" in ids(a), "A 进度条拖拽框仍在（可拖动）")
    img = next((it["img"] for it in a if it["id"] == "__progress__"), None)
    if img is not None:
        hi = img.convert("RGBA").getchannel("A").getextrema()[1]
        check(hi > 0, f"A 进度条确实画出了像素（alpha max={hi}）")

    # B 进度条没勾 / 布局里关掉 → 不画
    b = preview_items(None, lay, CANVAS, 0.0, 300.0, 90.0,
                      overlay_on=False, prog_on=False)
    check(b == [], "B 未勾进度条时预览不画进度条")
    lay_off = default_layout()
    lay_off["progress"]["enabled"] = False
    c = preview_items(None, lay_off, CANVAS, 0.0, 300.0, 90.0,
                      overlay_on=False, prog_on=True)
    # 勾选框（prog_on）就是预览开关：layout 里的旧 enabled=false 不再把
    # 预览进度条藏掉（以前会出现「勾着进度条但预览看不到」）。
    check("__progress__" in ids(c),
          "C layout.enabled=false 但勾选了进度条 → 预览仍画（不再有时不可见）")

    # D 有 FIT：数据挂件 + 进度条一起出
    tmp = PROJECT / "tests" / "_tmp_pv.fit"
    from make_test_fit import write_fit
    from fit_overlay.fit_reader import read_run
    write_fit(str(tmp), 60, start_dt=datetime.now(timezone(timedelta(hours=8))))
    run = read_run(tmp)
    d = preview_items(run, lay, CANVAS, 0.0, 300.0, 90.0,
                      overlay_on=True, prog_on=True)
    check(any(i not in ("__progress__", "__progress_bar__") for i in ids(d)),
          "D 有 FIT 时数据挂件图元存在")
    check("__progress__" in ids(d), "D 有 FIT 时进度条也在")
    d2 = preview_items(run, lay, CANVAS, 0.0, 300.0, 90.0,
                       overlay_on=False, prog_on=True)
    check(ids(d2) == ["__progress__", "__progress_bar__"],
          "D 只勾进度条时预览里不出现数据挂件（原来会一起画）")
    tmp.unlink(missing_ok=True)

    # E 产物命名：进度条单独放子目录，绝不与数据图层同名
    paths = {"layers": Path("L"), "subs": Path("S"), "assets": Path("A")}
    n1 = layer_names(paths, "01", numbered=True)
    check(n1["overlay"] == Path("L") / "01.mov", "E1 数据图层仍是 图层/01.mov")
    check(n1["progress"] == Path("L") / "进度条" / "01.mov",
          "E2 进度条在 图层/进度条/01.mov")
    check(n1["progress"] != n1["overlay"], "E3 两者路径不同名（不互相顶替）")
    check(n1["pframes"].parent == n1["progress"].parent,
          "E4 进度条中间帧也放子目录，不污染图层根目录")
    n2 = layer_names(paths, "晨跑", numbered=False)
    check(n2["progress"].parent.name == "进度条"
          and n2["progress"] != n2["overlay"], "E5 普通命名模式同样分开")

    print("\n失败项：" + ("、".join(FAILS) if FAILS else "无"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
