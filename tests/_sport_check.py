# -*- coding: utf-8 -*-
"""自检：徒步 / 骑行运动数据图层（跑步之外的运动类型）。

覆盖：
  A. 运动类型识别：FIT sport/sub_sport、GPX <type>、无标注时按速度推断
  B. 功率 / 踏频 / 步频：FIT power 字段、GPX 嵌套扩展；跑步/徒步单侧步频 ×2，
     骑行 rpm 保持；真实跑步 FIT 若存在则校验步频换算到 spm
  C. 运动化指标与模板：骑行=速度/踏频(rpm)/功率/无步幅；徒步=配速/步频/爬升/段
  D. 渲染：骑行/徒步默认模板能出非空帧，数值/单位/量词正确，曲线支持功率
  E. 进度条速度标签；GUI 检测到骑行数据时自动套用骑行模板

用法（Git Bash）：
  QT_QPA_PLATFORM=offscreen PYTHONPATH=".../site-packages;.../src" python tests/_sport_check.py
"""
from __future__ import annotations

import math
import os
import shutil
import statistics
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
sys.path.insert(0, str(PROJECT / "tests"))

import numpy as np                                     # noqa: E402

from make_test_fit import write_fit                    # noqa: E402
from fit_overlay.fit_reader import (RunData, Sample,  # noqa: E402
                                    infer_sport, read_run, sport_from_text)
from fit_overlay.layout_model import (default_layout,  # noqa: E402
                                      is_default_widgets, metric_info,
                                      metric_keys, preset_widgets,
                                      resolve_unit, sport_label)
from fit_overlay.overlay_renderer import OverlayRenderer  # noqa: E402
from fit_overlay.progressbar import label_text           # noqa: E402

PASS = 0
FAIL: list[str] = []
REAL_RUN = Path(r"E:\跑步素材\数据\675276712_ACTIVITY.fit")


def ok(cond, msg, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  ok  {msg}")
    else:
        FAIL.append(msg)
        print(f"  FAIL {msg}  {detail}")


def make_gpx(path: Path, sport_type: str, speed: float, secs: int = 40,
             cad: float | None = None, power: float | None = None,
             hr: float | None = None):
    """生成匀速直线 GPX（带可选 Garmin 轨迹点扩展）。"""
    lat = 29.5630
    lon0 = 106.3080
    dlon = speed / (111320.0 * math.cos(math.radians(lat)))
    t0 = datetime(2026, 11, 1, 8, 0, 0, tzinfo=timezone.utc)
    pts = []
    for i in range(secs + 1):
        lon = lon0 + dlon * i
        inner = ""
        if hr is not None:
            inner += f"<gpxtpx:hr>{hr}</gpxtpx:hr>"
        if cad is not None:
            inner += f"<gpxtpx:cad>{cad}</gpxtpx:cad>"
        if power is not None:
            inner += f"<gpxtpx:power>{power}</gpxtpx:power>"
        ext = (f"<extensions><gpxtpx:TrackPointExtension>{inner}"
               f"</gpxtpx:TrackPointExtension></extensions>") if inner else ""
        ts = (t0 + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%SZ")
        pts.append(f'<trkpt lat="{lat}" lon="{lon:.7f}"><ele>{200 + i * 0.1:.1f}</ele>'
                   f'<time>{ts}</time>{ext}</trkpt>')
    typ = f"<type>{sport_type}</type>" if sport_type else ""
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<gpx version="1.1" creator="test" '
           'xmlns="http://www.topografix.com/GPX/1/1" '
           'xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">'
           f'<trk><name>t</name>{typ}<trkseg>{"".join(pts)}</trkseg></trk></gpx>')
    path.write_text(xml, encoding="utf-8")
    return path


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="fit_sport_"))
    try:
        print("== A. 运动类型识别")
        for raw, exp in (("running", "running"), ("cycling", "cycling"),
                         ("hiking", "hiking"), ("walking", "hiking"),
                         ("mountaineering", "hiking"),
                         ("road_biking", "cycling"), ("mountain_biking", "cycling"),
                         ("indoor_cycling", "cycling"), ("e_biking", "cycling"),
                         ("trail_running", "running"), ("treadmill", "running")):
            ok(sport_from_text(raw) == exp, f"类型文本 {raw} → {exp}",
               str(sport_from_text(raw)))
        ok(sport_from_text("generic") is None, "generic 不强行归类（走速度推断）")

        cyc_fit = tmp / "cycling.fit"
        write_fit(str(cyc_fit), 600, sport="cycling", sub_sport="road_biking",
                  power=True)
        hike_fit = tmp / "hiking.fit"
        write_fit(str(hike_fit), 600, sport="hiking")
        run_fit = tmp / "running.fit"
        write_fit(str(run_fit), 600, sport="running")

        rc = read_run(str(cyc_fit))
        rh = read_run(str(hike_fit))
        rr = read_run(str(run_fit))
        ok(rc.sport == "cycling" and rc.sport_source == "meta",
           "FIT sport=cycling 识别为骑行", f"{rc.sport}/{rc.sport_source}")
        ok(rc.sub_sport != "", "保留原始 sub_sport", rc.sub_sport)
        ok(rh.sport == "hiking" and rh.sport_source == "meta",
           "FIT sport=hiking 识别为徒步", f"{rh.sport}/{rh.sport_source}")
        ok(rr.sport == "running" and rr.sport_source == "meta",
           "FIT sport=running 识别为跑步", f"{rr.sport}/{rr.sport_source}")

        # GPX <type> 与嵌套扩展
        g_cyc = make_gpx(tmp / "cyc.gpx", "cycling", 7.0, cad=88, power=210, hr=142)
        g_hik = make_gpx(tmp / "hik.gpx", "hiking", 1.2, cad=54, hr=108)
        rgc = read_run(str(g_cyc))
        rgh = read_run(str(g_hik))
        ok(rgc.sport == "cycling" and rgc.sport_source == "meta",
           "GPX <type>cycling → 骑行", f"{rgc.sport}/{rgc.sport_source}")
        ok(rgh.sport == "hiking" and rgh.sport_source == "meta",
           "GPX <type>hiking → 徒步", f"{rgh.sport}/{rgh.sport_source}")
        ok(statistics.median([s.cadence for s in rgc.samples]) == 88.0,
           "GPX 骑行踏频保持 rpm（不翻倍）",
           str(statistics.median([s.cadence for s in rgc.samples])))
        ok(statistics.median([s.hr for s in rgc.samples]) == 142.0,
           "GPX 嵌套 TrackPointExtension 心率可读")
        ok(statistics.median([s.power for s in rgc.samples]) == 210.0,
           "GPX 嵌套扩展功率可读")
        ok(rgc.has_power and abs(rgc.avg_power - 210.0) < 1e-6,
           "GPX 平均功率汇总", f"{rgc.avg_power}")
        ok(abs(statistics.median([s.cadence for s in rgh.samples]) - 108.0) < 1e-6,
           "GPX 徒步单侧步频 54 → 108 spm",
           str(statistics.median([s.cadence for s in rgh.samples])))

        # 无类型标注：按速度推断
        r1 = read_run(str(make_gpx(tmp / "n1.gpx", "", 7.0)))
        r2 = read_run(str(make_gpx(tmp / "n2.gpx", "", 1.2)))
        r3 = read_run(str(make_gpx(tmp / "n3.gpx", "", 3.0)))
        ok(r1.sport == "cycling" and r1.sport_source == "inferred",
           "无 type：7 m/s → 骑行（推断）", f"{r1.sport}/{r1.sport_source}")
        ok(r2.sport == "hiking" and r2.sport_source == "inferred",
           "无 type：1.2 m/s → 徒步（推断）", f"{r2.sport}/{r2.sport_source}")
        ok(r3.sport == "running" and r3.sport_source == "inferred",
           "无 type：3 m/s → 跑步（推断）", f"{r3.sport}/{r3.sport_source}")
        ok(infer_sport([Sample(t=0, speed=0.5)]) == "hiking", "infer_sport 慢速=徒步")

        print("\n== B. 功率与步频换算")
        pws = [s.power for s in rc.samples if s.power is not None]
        ok(rc.has_power and len(pws) == len(rc.samples), "FIT 每个 record 解析到功率")
        ok(150 < rc.avg_power < 230 and rc.max_power >= rc.avg_power,
           "骑行平均/最大功率合理", f"{rc.avg_power:.1f}/{rc.max_power:.1f}")
        hc = statistics.median([s.cadence for s in rh.samples])
        ok(90 <= hc <= 120, "FIT 徒步单侧步频 54 → 约 108 spm", f"{hc}")
        rcc = statistics.median([s.cadence for s in rr.samples])
        ok(rcc >= 160, "FIT 跑步步频（已是 spm）不被二次翻倍", f"{rcc}")
        # 真实 Garmin 跑步 FIT（cadence 字段是单侧 RPM）
        if REAL_RUN.exists():
            real = read_run(str(REAL_RUN))
            med = statistics.median([s.cadence for s in real.samples
                                     if s.cadence and s.cadence > 0])
            ok(real.sport == "running" and 150 <= med <= 210,
               "真实 Garmin 跑步 FIT 步频换算为 spm（约 170~190）", f"{med}")
            st = [s for s in real.samples if s.speed and s.speed > 2
                  and s.cadence and s.cadence > 0]
            if st:
                stride = statistics.median(
                    [s.speed * 60 / s.cadence for s in st])
                ok(0.9 <= stride <= 1.6, "真实跑步步幅回到合理范围（~1.2m）",
                   f"{stride:.2f}")

        print("\n== C. 运动化指标 / 模板")
        cad_c = metric_info("cadence", "cycling")
        ok(cad_c["label"] == "踏频" and cad_c["unit"] == "rpm",
           "骑行 cadence → 踏频 rpm", str(cad_c))
        cad_h = metric_info("cadence", "hiking")
        ok(cad_h["label"] == "步频" and cad_h["unit"] == "spm",
           "徒步 cadence → 步频 spm", str(cad_h))
        ok("stride" not in metric_keys("cycling"), "骑行可选指标不含步幅")
        ok("power" in metric_keys("cycling") and "avg_speed" in metric_keys("cycling"),
           "骑行可选指标含功率 / 平均速度")
        ok("ascent" in metric_keys("hiking"), "徒步可选指标含爬升")
        ok(metric_info("lap_time", "hiking")["label"] == "本段用时",
           "徒步圈术语：本段用时")
        ok(metric_info("lap_time", "cycling")["label"] == "本圈用时",
           "骑行圈术语：本圈用时")
        ok(metric_info("lap_time", "running")["label"] == "本组用时",
           "跑步术语保持不变（本组用时）")
        ok(resolve_unit("cadence", "spm", "cycling") == "rpm",
           "旧挂件 spm 单位切到骑行自动按 rpm 显示")
        ok(resolve_unit("cadence", "spm", "running") == "spm",
           "跑步 spm 单位保持")
        ok(resolve_unit("cadence", "rpm", "hiking") == "rpm",
           "显式自定义单位不被覆盖")

        def metrics_of(ws, wtype="value"):
            return [(w.get("opts") or {}).get("metric") for w in ws
                    if w.get("type") == wtype]

        row_run = metrics_of(preset_widgets("running"))
        row_hik = metrics_of(preset_widgets("hiking"))
        row_cyc = metrics_of(preset_widgets("cycling", has_power=True))
        row_cyc_np = metrics_of(preset_widgets("cycling", has_power=False))
        ok(row_run == ["distance", "pace", "hr", "cadence", "stride", "alt"],
           "跑步模板保持原指标行", str(row_run))
        ok(row_hik == ["distance", "pace", "hr", "cadence", "ascent", "alt"],
           "徒步模板：步幅 → 累计爬升", str(row_hik))
        ok(row_cyc == ["distance", "speed", "hr", "cadence", "power", "alt"],
           "骑行模板：速度 + 踏频 + 功率", str(row_cyc))
        ok(row_cyc_np == ["distance", "speed", "hr", "cadence", "ascent", "alt"],
           "骑行无功率数据：用累计爬升补位", str(row_cyc_np))
        cyc_units = {w["opts"]["metric"]: w["opts"]["unit"]
                     for w in preset_widgets("cycling", has_power=True)
                     if w["type"] == "value"}
        ok(cyc_units.get("cadence") == "rpm" and cyc_units.get("speed") == "km/h"
           and cyc_units.get("power") == "W",
           "骑行模板单位：rpm / km/h / W", str(cyc_units))
        ok(is_default_widgets(default_layout(), "running"),
           "default_layout() 仍是跑步默认排布（旧行为兼容）")
        ok(not is_default_widgets(default_layout("cycling", True), "running"),
           "骑行模板不会被误判为跑步默认")

        print("\n== D. 渲染：骑行 / 徒步")
        lay_c = default_layout("cycling", has_power=True)
        ovr = OverlayRenderer(rc, lay_c, canvas=(1920, 1080), offset=0.0,
                              duration=rc.total_time)
        ok(ovr.lap_noun == "圈", "骑行量词=圈", ovr.lap_noun)
        ok(OverlayRenderer._value_plan({"metric": "distance"}, "圈")
           == ("distance", "lap_distance", "本圈"), "骑行总距离副行=本圈")
        ok(ovr.metrics.raw("stride", 120) is None, "骑行步幅返回空（显示 --）")
        pv = ovr.metrics.raw("power", 120)
        ok(pv is not None and 100 < pv < 300, "骑行功率可查询", str(pv))
        ok(abs(ovr.metrics.raw("avg_speed", 120) - rc.avg_speed_kmh) < 1e-6,
           "平均速度 km/h 可查询")
        ok(ovr.metrics.fmt("cadence", 120) == f"{ovr.metrics.raw('cadence', 120):.0f}",
           "踏频格式化正常", ovr.metrics.fmt("cadence", 120))
        img_c = ovr.render_frame(120.0, 120.0)
        a = np.asarray(img_c.getchannel("A"))
        ok(a.max() > 0 and int((a > 8).sum()) > 3000,
           "骑行图层帧非空（默认模板全部挂件可渲染）", f"{int((a > 8).sum())}")
        # 功率曲线（新增 CHART_FIELDS）也能画
        pw_spec = {"id": "chart_p", "type": "chart", "enabled": True,
                   "x": 0.1, "y": 0.5, "scale": 1.0,
                   "opts": {"field": "power", "title": "功率", "width": 520,
                            "height": 120, "show_value": True, "fill": True,
                            "color": "#FFD666", "window": 0}}
        img_p = ovr.render_widget(pw_spec, 120.0, 120.0)
        ok(img_p is not None and np.asarray(img_p.getchannel("A")).max() > 0,
           "功率曲线挂件可渲染")

        lay_h = default_layout("hiking")
        ovrh = OverlayRenderer(rh, lay_h, canvas=(1920, 1080), offset=0.0,
                               duration=rh.total_time)
        ok(ovrh.lap_noun == "段", "徒步量词=段", ovrh.lap_noun)
        ok(ovrh.metrics.raw("ascent", 300) > 0, "徒步累计爬升可查询",
           str(ovrh.metrics.raw("ascent", 300)))
        ok(OverlayRenderer._value_plan({"metric": "lap_distance"}, "段")
           == ("lap_distance", "distance", "总"), "本段距离卡主副行方向不变")
        img_h = ovrh.render_frame(300.0, 300.0)
        ah = np.asarray(img_h.getchannel("A"))
        ok(ah.max() > 0 and int((ah > 8).sum()) > 3000,
           "徒步图层帧非空（默认模板全部挂件可渲染）", f"{int((ah > 8).sum())}")

        # 自定义挂件（旧布局）在骑行数据上也能画：spm 单位自适应 rpm
        old = default_layout()      # 跑步默认挂件
        ovro = OverlayRenderer(rc, old, canvas=(1920, 1080), offset=0.0,
                               duration=rc.total_time)
        img_o = ovro.render_frame(120.0, 120.0)
        ok(np.asarray(img_o.getchannel("A")).max() > 0,
           "旧跑步挂件直接看骑行数据不报错（单位自动 rpm / 步幅 --）")

        print("\n== E. 进度条速度标签 / GUI 自动模板")
        txt = label_text("speed", 10.0, 100.0, 0.1, rc, 0.0)
        ok(txt.startswith("速度 ") and txt.endswith("km/h"), "进度条速度标签",
           txt)
        ok(label_text("pace", 10.0, 100.0, 0.1, rc, 0.0).startswith("配速"),
           "进度条配速标签保持")

        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import QApplication
        from fit_overlay.qtui import MainWindow
        from fit_overlay.themes import build_qss, set_current
        app = QApplication.instance() or QApplication([])
        app.setFont(QFont("Microsoft YaHei UI", 9))
        set_current("graphite")
        app.setStyleSheet(build_qss("graphite"))
        proj = tmp / "proj"
        proj.mkdir()
        w = MainWindow(proj)
        w._save_layout = lambda: None
        w._scan_files = lambda: None
        w._refresh_model_state = lambda: None
        w.show()
        app.processEvents()
        ok(hasattr(w, "tpl_sport") and w.tpl_sport.count() == 3,
           "挂件页有跑步/徒步/骑行模板选择")
        w._on_sport_context(rc)
        app.processEvents()
        row_after = metrics_of(w.layout["widgets"])
        ok(w.tpl_sport.currentData() == "cycling",
           "加载骑行数据后模板下拉自动选中骑行")
        ok(row_after == ["distance", "speed", "hr", "cadence", "power", "alt"],
           "默认布局遇到骑行数据自动套用骑行挂件", str(row_after))
        ok(w.wlist.count() == len(w.layout["widgets"]),
           "挂件列表随模板刷新")
        # 再加载徒步：不自动换掉用户已套用的布局，但下拉同步为徒步
        w.run = rh
        w._on_sport_context(rh)
        app.processEvents()
        ok(w.tpl_sport.currentData() == "hiking", "换徒步数据后下拉同步为徒步")
        # 手动套用徒步模板
        w._apply_sport_template("hiking")
        app.processEvents()
        ok(metrics_of(w.layout["widgets"]) ==
           ["distance", "pace", "hr", "cadence", "ascent", "alt"],
           "手动套用徒步模板生效")
        asc_w = next(w for w in w.layout["widgets"]
                     if (w.get("opts") or {}).get("metric") == "ascent")
        ok("累计爬升" in w._widget_title(asc_w),
           "挂件列表标题按运动标签显示（累计爬升）", w._widget_title(asc_w))
        w.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n总计：{PASS} 项通过，{len(FAIL)} 项失败")
    if FAIL:
        for f in FAIL:
            print("  -", f)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
