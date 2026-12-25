# -*- coding: utf-8 -*-
"""数值卡「本组副行」+ 进度条预览修复自检。

用户需求：
  1. 总距离卡下面像时间卡添加「本组用时」一样，加一行「本组距离」；
     旧的独立「本组距离」数值卡保留，不删任何旧控件/选项。
  2. 进度条有时候预览不可见（layout 里 progress.enabled 与勾选框不同步）。

用法：PYTHONPATH=... QT_QPA_PLATFORM=offscreen python tests/_value_lap_check.py
"""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay.fit_reader import (Lap, RunData, Sample,           # noqa: E402
                                    read_fit)
from fit_overlay.layout_model import (default_layout, new_widget,  # noqa: E402
                                      load_layout)
from fit_overlay.overlay_renderer import (OverlayRenderer,       # noqa: E402
                                          VALUE_LAP_PAIR)
from fit_overlay.qtui import preview_items                       # noqa: E402

PASS = 0
FAIL: list[str] = []
REAL = Path(r"E:\跑步素材\数据\673222153_ACTIVITY.fit")


def ok(cond, msg, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  ok  {msg}")
    else:
        FAIL.append(msg)
        print(f"  FAIL {msg}  {detail}")


def row_diff(img, y0, y1):
    """统计指定纵向区间内不透明像素数。"""
    a = img.getchannel("A")
    px = a.load()
    n = 0
    for y in range(max(0, int(y0)), min(img.size[1], int(y1))):
        for x in range(img.size[0]):
            if px[x, y] > 8:
                n += 1
    return n


def main():
    print("== A. 主/副指标计划（总 ↔ 本组）")
    ok(VALUE_LAP_PAIR["distance"] == ("distance", "lap_distance"),
       "总距离 ↔ 本组距离成对")
    ok(VALUE_LAP_PAIR["elapsed"] == ("elapsed", "lap_time"),
       "总用时 ↔ 本组用时成对")
    plan_total = OverlayRenderer._value_plan({"metric": "distance", "primary": "auto"})
    ok(plan_total == ("distance", "lap_distance", "本组"),
       "总距离卡自动：主=总距离，副=本组", str(plan_total))
    plan_lap = OverlayRenderer._value_plan({"metric": "lap_distance"})
    ok(plan_lap == ("lap_distance", "distance", "总"),
       "本组距离卡自动：主=本组，副=总（旧独立卡语义不变）", str(plan_lap))
    plan_lap_on_total = OverlayRenderer._value_plan(
        {"metric": "distance", "primary": "lap"})
    ok(plan_lap_on_total == ("lap_distance", "distance", "总"),
       "总距离卡可切主显本组、副显总", str(plan_lap_on_total))
    plan_hr = OverlayRenderer._value_plan({"metric": "hr", "show_lap": True})
    ok(plan_hr == ("hr", None, ""), "非距离/用时指标不生成副行", str(plan_hr))
    ok(not OverlayRenderer._value_show_lap({"show_lap": True}, None),
       "无副指标时 show_lap 不生效")
    su = OverlayRenderer._value_sub_unit(
        {"sub_unit": "m"}, "lap_distance", "km")
    ok(su == "m", "副行单位可独立设 m（主 km）")

    print("\n== B. 合成数据：副行渲染与卡高")
    run = None
    if REAL.exists():
        try:
            run = read_fit(REAL)
        except Exception:
            run = None
    if run is None:
        samples = [Sample(t=float(i), speed=1.0, dist=float(i), hr=150,
                          alt=250.0) for i in range(0, 601)]
        laps = [
            Lap(index=0, start_t=0.0, end_t=150.0, start_dist=0.0,
                dist=150.0, timer=150.0, elapsed=150.0),
            Lap(index=1, start_t=150.0, end_t=300.0, start_dist=150.0,
                dist=150.0, timer=150.0, elapsed=150.0),
            Lap(index=2, start_t=300.0, end_t=450.0, start_dist=300.0,
                dist=150.0, timer=150.0, elapsed=150.0),
        ]
        run = RunData(samples=samples, laps=laps, start_time=None)
    if run is not None:
        lay = default_layout()
        d_on = new_widget("value", x=0.0, y=0.0, metric="distance", unit="km",
                          dec=-1, show_lap=True, sub_unit="m")
        d_off = copy.deepcopy(d_on)
        d_off["opts"]["show_lap"] = False
        lay["widgets"] = [d_on]
        ovr = OverlayRenderer(run, lay, canvas=(1080, 1080))
        t = 149.9
        img_on = ovr.render_widget(d_on, t, t)
        img_off = ovr.render_widget(d_off, t, t)
        ok(img_on.size[1] > img_off.size[1] + 10,
           "开启本组副行后卡片增高（留出第二行）",
           f"{img_on.size} vs {img_off.size}")
        w_on, h_on = ovr.ref_size(d_on)
        w_off, h_off = ovr.ref_size(d_off)
        ok(round(h_on - h_off, 1) == 27.0,
           "副行高度 = 27×scale", f"{h_on} vs {h_off}")
        ok(round(h_off, 1) == 128.0,
           "关闭副行时高度与旧版一致（104 + 2×12 留白）", str(h_off))
        # 副行区域（主数值基线以下）在开启时确实画了像素，关闭时没有
        sub_on = row_diff(img_on, img_on.size[1] * 0.72, img_on.size[1] - 8)
        sub_off = row_diff(img_off, img_off.size[1] * 0.72, img_off.size[1] - 8)
        ok(sub_on > sub_off + 100,
           f"主数值下方画出本组距离文字（{sub_on} vs {sub_off} 像素）")

        # 合成数据 t=149.9s 第 1 组结束 → 本组 150 m · 第 1 组
        exp_sub = over_lap_str(run, t)
        ok(exp_sub.startswith("本组 ") and exp_sub.endswith("m · 第 1 组"),
           f"本组副行文本 = {exp_sub}（本组距离 + 第几组）")

        print("\n== C. layout.json：保留旧独立卡 + 总距离开启副行")
        raw = json.loads((PROJECT / "layout.json").read_text(encoding="utf-8"))
        by_id = {w["id"]: w for w in raw["widgets"]}
        if "value_af6bcb" in by_id:
            ok(by_id["value_af6bcb"]["opts"].get("sub_unit") == "m" or
               by_id["value_af6bcb"]["opts"].get("show_lap") is False,
               "总距离卡副行配置为 m（或未启用）")
        if "value_lapd01" in by_id:
            ok(by_id["value_lapd01"]["opts"].get("metric") == "lap_distance",
               "独立本组距离卡指标不变")
        else:
            print("  SKIP 当前 layout.json 已删除旧的独立本组距离卡（用户自定义布局），跳过该项")
        migrated = load_layout(PROJECT / "layout.json")
        vd = next(w for w in migrated["widgets"] if w["id"] == "value_af6bcb")
        ok(vd["opts"]["show_lap"] is True and vd["opts"]["sub_unit"] == "m",
           "migrate 后配置保留")

        # 出效果图：总距离（带本组副行）+ 旧独立本组距离卡 + 时间卡
        from PIL import Image, ImageDraw, ImageFont
        lay2 = load_layout(PROJECT / "layout.json")
        lay2["widgets"] = [w for w in lay2["widgets"]
                           if w["id"] in ("value_af6bcb", "value_lapd01",
                                          "time_ea0096", "value_b95524")]
        ovr2 = OverlayRenderer(run, lay2, canvas=(900, 760))
        shots = []
        for t2 in (50.0, 109.9):
            for w in lay2["widgets"]:
                im = ovr2.render_widget(w, t2, t2)
                shots.append((t2, w["id"], im))
        W = 900
        H = 40 + 2 * 240
        cv = Image.new("RGB", (W, H), (20, 23, 30))
        d = ImageDraw.Draw(cv)
        try:
            f = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 16)
        except Exception:
            f = ImageFont.load_default()
        for i, t2 in enumerate((50.0, 109.9)):
            y = 16 + i * 240
            d.text((20, y), f"跑步 t={t2:.1f}s", fill=(255, 190, 140), font=f)
            x = 20
            for tt, wid, im in shots:
                if tt != t2:
                    continue
                cv.paste(im, (x, y + 26), im)
                x += im.size[0] + 14
        out = PROJECT / "素材" / "总距离_本组距离副行.png"
        cv.save(out)
        ok(out.exists(), f"效果图已生成 {out.name}")

    print("\n== D. 进度条预览可见性（layout.enabled=false 不再藏掉预览）")
    lay = default_layout()
    lay["progress"]["enabled"] = False
    lay["widgets"] = []
    items_on = preview_items(run, lay, (960, 540), 0.0, 600.0, 100.0,
                             overlay_on=True, prog_on=True)
    ids = [it["id"] for it in items_on]
    ok("__progress__" in ids and "__progress_bar__" in ids,
       "勾选进度条（prog_on=True）→ 即使 layout 旧值为 false 也画进度条",
       str(ids))
    bar_img = next(it["img"] for it in items_on if it["id"] == "__progress__")
    ok(bar_img is not None and bar_img.getchannel("A").getbbox() is not None,
       "进度条整画布图含非透明像素")
    items_off = preview_items(run, lay, (960, 540), 0.0, 600.0, 100.0,
                              overlay_on=True, prog_on=False)
    ok(not any(it["id"].startswith("__progress") for it in items_off),
       "取消勾选进度条 → 预览不再画进度条")
    lay["progress"]["enabled"] = True
    items_nofit = preview_items(None, lay, (960, 540), 0.0, 600.0, 100.0,
                                overlay_on=True, prog_on=True)
    ok(any(it["id"] == "__progress__" for it in items_nofit),
       "无 FIT 也预览进度条（时间模式）")

    from fit_overlay.qtui import MainWindow
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    w = MainWindow(PROJECT)
    w._persist = False
    w._save_layout = lambda: None
    w._scan_files = lambda: None
    w._refresh_model_state = lambda: None
    w.layout["progress"]["enabled"] = False
    w.ck_progress.setChecked(False)
    w.ck_progress.setChecked(True)
    ok(w.layout["progress"]["enabled"] is True,
       "GUI 勾选进度条即同步 layout.progress.enabled=true")
    from PySide6.QtWidgets import QCheckBox
    w._on_canvas_select("value_af6bcb")
    texts = [cb.text() for cb in w.findChildren(QCheckBox)]
    ok("下方显示本组（副行）" in texts,
       "数值卡设置里有「下方显示本组（副行）」选项（旧控件没删）")
    ok(any("底部强调条" in t for t in texts),
       "旧选项（底部强调条等）仍然保留")
    w.ck_progress.setChecked(False)
    ok(w.layout["progress"]["enabled"] is False,
       "GUI 取消勾选进度条同步写回 false")
    w.close()

    print(f"\n总计: {PASS} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        for m in FAIL:
            print("  FAIL:", m)
        sys.exit(1)


def over_lap_str(run, t):
    from fit_overlay.overlay_renderer import Metrics
    mm = Metrics(run)
    ld = mm.fmt("lap_distance", t, "m", 0)
    lap = run.lap_at(t).index + 1
    return f"本组 {ld} m · 第 {lap} 组"


if __name__ == "__main__":
    main()
