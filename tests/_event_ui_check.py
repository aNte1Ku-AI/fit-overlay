"""事件日期·天气：GUI 设置 / 挂件 / 任务表 / 持久化自检。

  PYTHONPATH=... QT_QPA_PLATFORM=offscreen python tests/_event_ui_check.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase  # noqa: E402
from PySide6.QtWidgets import QApplication, QGroupBox  # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay.fit_reader import RunData, Sample              # noqa: E402
from fit_overlay.layout_model import (WIDGET_TYPES, new_widget,  # noqa: E402
                                      save_layout)
from fit_overlay.overlay_renderer import OverlayRenderer       # noqa: E402
from fit_overlay.weather import event_values, resolve_event     # noqa: E402
from fit_overlay.qtui import MainWindow, TaskListDialog         # noqa: E402

FAILS: list = []


def check(cond, msg):
    if not cond:
        FAILS.append(msg)
    print(f"  {'OK  ' if cond else 'FAIL'} {msg}")


class _FakeMeta:
    def __init__(self, dt):
        self.creation_time = dt
        self.duration = 600.0        # 拍摄区段 10 分钟


class _FakeRun:
    def __init__(self, dt):
        self.start_time = dt
        self.source = ""
        self.total_time = 3600.0     # 记录区段 60 分钟


def main():
    app = QApplication([])
    for fp in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"):
        if Path(fp).exists():
            QFontDatabase.addApplicationFont(fp)
    app.setFont(QFont("Microsoft YaHei UI", 9))

    w = MainWindow(PROJECT)
    w._save_layout = lambda: None
    w._scan_files = lambda: None
    w._refresh_model_state = lambda: None
    w._schedule_preview = lambda: None
    w.show()
    app.processEvents()

    # 1) 挂件与页面
    check("event" in WIDGET_TYPES, "挂件类型表里有 event")
    check(any(x["type"] == "event" for x in w.layout["widgets"]),
          "用户 layout.json 里已有事件挂件")
    tabs = [w.tabs.tabText(i) for i in range(w.tabs.count())]
    check("事件·天气" in tabs, f"右栏有事件·天气页（{tabs}）")
    for attr in ("ev_source", "ev_auto", "ev_desc", "ev_icon", "ev_temp",
                 "ev_wind", "ev_humidity", "ev_place", "ev_summary"):
        check(hasattr(w, attr), f"事件页控件 {attr} 存在")
    check(w.ev_source.currentData() == "fit", "默认时间来源是 FIT GPS 授时")
    check(w.ev_auto.isChecked(), "默认自动查历史天气")

    # 2) 手动覆盖写回 layout，并真的进入渲染值
    w.ev_desc.setText("多云转晴")
    w.ev_temp.setText("19")
    w.ev_wind.setText("7")
    w.ev_humidity.setText("63")
    w.ev_icon.setCurrentIndex(max(0, w.ev_icon.findData("partly")))
    w._on_weather_changed()
    man = w.layout["weather"]["manual"]
    check(man["desc"] == "多云转晴" and man["temp"] == "19"
          and man["icon"] == "partly", f"手动填写写回配置：{man}")
    ev = {"hourly": {}, "provider": "manual"}
    v = event_values(ev, datetime.now(timezone.utc), man)
    check(v["temp"] == 19.0 and v["desc"] == "多云转晴"
          and v["icon"] == "partly", f"手动覆盖进入渲染值：{v}")

    # 3) 时间来源切换
    w.ev_source.setCurrentIndex(w.ev_source.findData("video"))
    w._on_weather_changed()
    check(w.layout["weather"]["time_source"] == "video",
          "可切换为视频 creation_time 作为日期来源")
    w.ev_source.setCurrentIndex(w.ev_source.findData("fit"))
    w._on_weather_changed()

    # 4) 挂件页能添加 event 并显示专属属性
    n0 = len(w.layout["widgets"])
    w._add_widget("event")
    check(len(w.layout["widgets"]) == n0 + 1, "可通过「＋添加」再加一个事件挂件")
    titles = [g.title() for g in w.findChildren(QGroupBox)]
    print("    属性分组：", [t for t in titles if "事件" in t or "海拔" in t])
    check("事件日期 · 天气" in titles, "挂件属性面板出现事件专属分组")
    check(any(cb.text() == "天气随视频时间取对应小时"
              for cb in w.findChildren(type(w.ck_overlay))),
          "事件专属开关存在")
    w.layout["widgets"].pop()

    # 5) 真实日期来自 FIT GPS，且按配置可切换
    st = datetime(2026, 10, 22, 11, 8, 59, tzinfo=timezone.utc)
    vt = st - timedelta(seconds=66)
    run = RunData(samples=[Sample(t=0.0, lat=29.567, lon=106.464),
                           Sample(t=60.0, lat=29.568, lon=106.465)],
                  start_time=st)
    lay = {"widgets": [new_widget("event")],
           "weather": {"time_source": "fit"}}
    r = OverlayRenderer(run, lay, canvas=(1920, 1080), offset=66.0,
                        video_time=vt)
    check(r._wall_time(0.0, 0.0) == vt,
          "FIT 来源：帧 0 墙钟 = FIT 起点 − offset = 拍摄时刻")
    check(r._wall_time(100.0, 34.0) == st + timedelta(seconds=34),
          "FIT 来源：帧 t 墙钟 = FIT 起点 + (t_video − offset)")
    lay["weather"]["time_source"] = "video"
    r2 = OverlayRenderer(run, lay, canvas=(1920, 1080), offset=66.0,
                         video_time=vt)
    check(r2._wall_time(0.0, 0.0) == vt, "切到视频来源后 = creation_time")

    # 6) 离线解析：不联网、不编造天气，但日期与时间来源正确
    lay_off = {"weather": {"time_source": "fit", "auto": True}}
    off = resolve_event(PROJECT, lay_off, run, vt, offset=66.0,
                        allow_network=False)
    check(off["ok"] and off["time_source"] == "fit",
          "离线也能解析真实事件日期")
    check(off["provider"] in ("none", "cache"),
          f"离线只使用缓存或明确无天气（provider={off['provider']}）")
    # 换一组没有缓存的坐标：必须明确返回「无天气」而不是编造
    far = RunData(samples=[Sample(t=0.0, lat=-33.87, lon=151.21)],
                  start_time=st)
    off2 = resolve_event(PROJECT, lay_off, far, vt, offset=0.0,
                         allow_network=False)
    check(not off2["hourly"] and off2["provider"] == "none"
          and "失败" in off2["error"], "完全离线且不命中缓存时不编造天气")
    off_lay = {**lay, "event": off}
    img = OverlayRenderer(run, off_lay, canvas=(1920, 1080), offset=66.0,
                          video_time=vt).render_widget(
                              off_lay["widgets"][0], -66.0, 0.0)
    check(img is not None and img.getbbox() is not None,
          "离线状态仍能画出日期卡片")

    # 7) 运行时 event 不写进 layout.json
    w.layout["event"] = {"ok": True, "hourly": {"time": ["x"]}}
    tmp = PROJECT / "tests" / "_event_save_check.json"
    save_layout(tmp, w.layout)
    saved = json.loads(tmp.read_text(encoding="utf-8"))
    check("event" not in saved, "保存布局时剔除运行时 event 数据")
    check("weather" in saved, "天气设置会正常持久化")
    tmp.unlink(missing_ok=True)
    w.layout.pop("event", None)

    # 8) 后台解析回调注入
    w._on_event_ready(off, "2026-10-22 19:08 周四 · 天气不可用")
    check(w.layout.get("event", {}).get("ok") is True,
          "后台解析结果注入界面布局")
    check("19:08" in w.ev_summary.text(), "事件页摘要同步更新")
    w.layout.pop("event", None)

    # 9) 任务表新增「事件日期」列，并能识别 7 天错配
    v1, f1 = PROJECT / "视频" / "a.MP4", PROJECT / "数据" / "a.fit"
    v2, f2 = PROJECT / "视频" / "b.MP4", PROJECT / "数据" / "b.fit"
    w._probe_cache[str(v1.resolve())] = _FakeMeta(vt)
    w._probe_cache[str(v2.resolve())] = _FakeMeta(vt - timedelta(days=7))
    w._run_cache[str(f1.resolve())] = _FakeRun(st)
    w._run_cache[str(f2.resolve())] = _FakeRun(st)
    w.task_list = [
        {"video": v1, "fit": f1, "offset": None, "status": "等待"},
        {"video": v2, "fit": f2, "offset": None, "status": "等待"},
    ]
    dlg = TaskListDialog(w)
    dlg.reload()
    app.processEvents()
    check(dlg.tbl.columnCount() == 6, "任务表有 6 列")
    check("事件日期" in dlg.tbl.horizontalHeaderItem(5).text(),
          "第 6 列是事件日期")
    c1 = dlg.tbl.item(0, 5).text()
    c2 = dlg.tbl.item(1, 5).text()
    print(f"    事件日期列：{c1!r} / {c2!r}")
    check("10-22" in c1 and "/" in c1, "正常配对显示 FIT / 视频时刻")
    check(dlg.tbl.item(1, 5).foreground().color() == QColor("#FF6B6B"),
          "相差 7 天的错配被标红")
    check("配错" in dlg.tbl.item(1, 5).toolTip(), "错配提示写进 tooltip")
    dlg.close()

    # 10) 真实事件解析任务：直接跑 _EventJob 的逻辑（离屏 + 沙箱下 QThreadPool
    #     里的 ff.probe 子进程会被卡住，线程调度本身由 Qt 保证，这里验逻辑链路）
    from fit_overlay.ffutil import FFmpeg
    from fit_overlay.fit_reader import read_run as _read_run
    from fit_overlay.qtui import _EventJob
    vids = sorted(Path(r"E:\跑步素材\视频").glob("*.MP4"))
    fits = sorted(Path(r"E:\跑步素材\数据").glob("*.fit"))
    if vids and fits:
        w.layout.pop("event", None)
        run = _read_run(fits[0])
        meta = FFmpeg().probe(vids[0])
        w.run, w.meta = run, meta
        _EventJob(w._job_sig, PROJECT,
                  json.loads(json.dumps(w.layout["weather"])),
                  run, meta.creation_time, 0.0).run()
        bg_ev = w.layout.get("event", {})
        print("    事件解析：", bg_ev.get("event_local"),
              bg_ev.get("provider"), "小时数据",
              len((bg_ev.get("hourly") or {}).get("time") or []))
        check(bool(bg_ev.get("ok")), "事件解析任务把真实事件注入界面布局")
        check(bool((bg_ev.get("hourly") or {}).get("time"))
              or bg_ev.get("provider") in ("manual", "none"),
              "事件解析拿到了天气或明确降级")
        # 同步调用 run() 不会走 Qt 信号回调；显式投递结果验证回调链路
        from fit_overlay.weather import describe
        w._on_event_ready(bg_ev, describe(bg_ev))
        check(bool(w.ev_summary.text().strip())
              and w.layout.get("event", {}).get("ok") is True,
              "事件页摘要由解析回调刷新")
    else:
        print("  SKIP 真实事件解析（没有真实素材）")
    w.close()

    print("\n失败项：" + ("、".join(FAILS) if FAILS else "无"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
