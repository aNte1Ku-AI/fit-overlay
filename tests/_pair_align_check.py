# -*- coding: utf-8 -*-
"""自检：添加的数据自动按真实时间与视频对齐。

纯函数部分（不需要 PySide6）：
  A 乱序 + 一 FIT 多视频 + 自动 offset
  B 纠正旧错配 / manual 行不被覆盖
  C 跨天错配绝不自动配
  D 选中行定向分配（只动选中的行）
  E 缺时间信息 / 编号兜底
  F offset 与 aligner.align 完全一致
  J 只按「两个时间区段是否重合」配对（用户 2026-11-15 明确要求）
GUI 部分（有 PySide6 才跑，offscreen）：
  G 添加数据走后台时间轴对齐，不再按顺序 zip 塞进任务行
  H 先加数据后加视频：数据进候选池
  I 对齐结果写回任务表 / 「自动 +Ns」显示 / sync_offsets 不误判 / 手动指定保护
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fit_overlay.pairing import (MAX_OFFSET, TOL, fmt_ts, fmt_window,  # noqa: E402
                                 match_by_time, overlap_seconds,
                                 overlap_window, plan_tasks, window)

BASE = datetime(2026, 11, 15, 7, 0, 0, tzinfo=timezone.utc).timestamp()
DAY = 86400.0
OK = 0


def ts(sec: float) -> float:
    return BASE + sec


def check(label: str, cond: bool, extra: str = ""):
    global OK
    if cond:
        OK += 1
        print(f"  [OK] {label}")
    else:
        print(f"  [FAIL] {label} {extra}")
        raise AssertionError(label + " " + extra)


def pure_checks():
    print("== 纯函数：按时间轴对齐 ==")
    fa, fb = "/data/run_A_1115.fit", "/data/run_B_1117.fit"
    v1, v2, v3 = "/video/cam_a.mp4", "/video/cam_b.mp4", "/video/cam_c.mp4"
    runs = [(fb, ts(2 * DAY), ts(2 * DAY + 2700)),
            (fa, ts(0), ts(2700))]                      # 故意和视频顺序相反
    spans = [(v3, ts(2 * DAY - 60), 600),              # 11-17 的片段
             (v1, ts(-120), 600),                       # 11-15 第一段
             (v2, ts(1500), 600)]                       # 11-15 第二段（分段录像）
    tasks = [{"video": k, "fit": None, "manual": False} for k, _, _ in spans]

    # A 乱序 + 一数据多视频 + offset
    rows, logs = plan_tasks(spans, runs, tasks)
    got = {r["video"]: r for r in rows}
    check("A1 乱序按时间配对（v3←B, v1/v2←A）",
          got[v3]["fit"] == fb and got[v1]["fit"] == fa
          and got[v2]["fit"] == fa,
          str({k: Path(v["fit"]).name if v["fit"] else None
               for k, v in got.items()}))
    check("A2 一个 FIT 可配多个视频（分段录像）",
          sum(1 for r in rows if r["fit"] == fa) == 2)
    check("A3 自动 offset = FIT 起点 - 视频拍摄",
          got[v1]["auto_offset"] == 120.0
          and got[v2]["auto_offset"] == -1500.0
          and got[v3]["auto_offset"] == 60.0,
          str([r["auto_offset"] for r in rows]))
    check("A4 每行都记下真实时刻",
          got[v1]["video_start"] == ts(-120)
          and got[v1]["fit_start"] == ts(0)
          and fmt_ts(ts(0)) != "—")
    check("A5 变化行写日志（含 offset/重叠）",
          len([x for x in logs if x.startswith("[对齐]")]) == 3
          and any("offset" in x for x in logs))
    check("A6 旧接口 match_by_time 仍可用",
          match_by_time(spans, runs)[v1] == fa)

    # B 纠正旧错配 / manual 保护
    wrong = [dict(tasks[0]), dict(tasks[1]), dict(tasks[2])]
    wrong[1]["fit"] = fb                 # 之前按目录顺序塞错的
    rows2, _ = plan_tasks(spans, runs, wrong)
    check("B1 自动对齐纠正旧错配", rows2[1]["fit"] == fa)
    wrong[1]["manual"] = True
    rows3, _ = plan_tasks(spans, runs, wrong)
    check("B2 manual 行不被自动对齐覆盖", rows3[1]["fit"] == fb)
    check("B3 manual 行仍算出 offset 供核对",
          rows3[1]["auto_offset"] is None,   # B 与 v1 无重叠 → 不给假 offset
          str(rows3[1]["auto_offset"]))
    check("B4 manual 行标记保留", rows3[1]["manual"] is True)
    # 历史事故场景：老视频被塞了别的日期的 FIT，且没有任何数据与之重叠
    spans_b = [("/video/old_clip.mp4", ts(-10 * DAY), 600)]
    runs_b = [(fa, ts(0), ts(2700))]
    rows_b, logs_b = plan_tasks(
        spans_b, runs_b,
        [{"video": spans_b[0][0], "fit": fa, "manual": False}])
    check("B5 时间齐全却完全不重叠 → 清掉旧错配",
          rows_b[0]["fit"] is None and any("清空旧配对" in x for x in logs_b))
    rows_b2, _ = plan_tasks(
        spans_b, runs_b,
        [{"video": spans_b[0][0], "fit": fa, "manual": True}])
    check("B6 手动指定的错配仍被尊重", rows_b2[0]["fit"] == fa)
    rows_b3, _ = plan_tasks(
        [("/video/old_clip.mp4", None, 600)], runs_b,
        [{"video": "/video/old_clip.mp4", "fit": fa, "manual": False}])
    check("B7 视频缺拍摄时间时不误清旧配对", rows_b3[0]["fit"] == fa)

    # C 跨天错配（历史事故：10-22 视频配 10-29 FIT）
    spans_c = [("/video/clip_C.mp4", ts(7 * DAY), 600)]
    runs_c = [(fa, ts(0), ts(2700))]
    rows_c, logs_c = plan_tasks(spans_c, runs_c,
                                [{"video": spans_c[0][0], "fit": None,
                                  "manual": False}])
    check("C1 相差 7 天绝不自动配", rows_c[0]["fit"] is None)
    check("C2 相差 7 天不产生自动 offset", rows_c[0]["auto_offset"] is None)
    check("C3 无时间重叠时给出提示", any("无" in x or "⚠" in x for x in logs_c))
    check("C4 旧 1 天起点差门槛已废弃（仅保留常量兼容）",
          MAX_OFFSET == 86400.0 and TOL == 60.0)
    check("C5 overlap_seconds 容差语义",
          overlap_seconds(ts(0), 600, ts(700), ts(1300), tol=TOL) == -40.0
          and overlap_seconds(ts(0), 600, ts(630), ts(1300), tol=TOL) == 30.0)

    # D 选中行定向（只动选中的行、只用本次新加的数据）
    tasks_d = [{"video": k, "fit": None, "manual": False} for k, _, _ in spans]
    rows_d, logs_d = plan_tasks(spans, runs, tasks_d, selected=[1, 2],
                                new_datas=[fa])
    check("D1 只给选中行分配", rows_d[0]["fit"] is None
          and rows_d[1]["fit"] == fa and rows_d[2]["fit"] == fa)
    check("D2 定向分配标记为 manual（不再被自动重排）",
          rows_d[1]["manual"] and rows_d[2]["manual"]
          and not rows_d[0]["manual"])
    check("D3 定向只能用本次新加的数据",
          all(r["fit"] in (None, fa) for r in rows_d))
    check("D4 定向成功时不误报未改动",
          not any("未改动" in x for x in logs_d))
    rows_d2, logs_d2 = plan_tasks(spans, runs, tasks_d, selected=[0],
                                  new_datas=[fa])
    check("D5 选中行与新数据时间不重叠时不硬配",
          rows_d2[0]["fit"] is None and any("未改动" in x for x in logs_d2))

    # E 缺时间信息 → 不臆造；文件名编号兜底要显式告警
    spans_e = [("/video/DJI_0005.MP4", None, 600)]
    runs_e = [("/data/20261115_0005.fit", ts(0), ts(2700))]
    rows_e, logs_e = plan_tasks(spans_e, runs_e,
                                [{"video": spans_e[0][0], "fit": None,
                                  "manual": False}])
    check("E1 视频没拍摄时间时只按编号兜底（有告警）",
          rows_e[0]["fit"] == runs_e[0][0]
          and any("兜底" in x for x in logs_e))
    check("E2 兜底行不给假 offset", rows_e[0]["auto_offset"] is None)
    check("E3 兜底行写明来源", "编号兜底" in rows_e[0]["note"])
    rows_e2, logs_e2 = plan_tasks(spans_e, runs_e,
                                  [{"video": spans_e[0][0], "fit": None,
                                    "manual": False}], fallback=False)
    check("E4 关掉兜底后宁缺勿错", rows_e2[0]["fit"] is None)
    rows_e3, logs_e3 = plan_tasks(
        [("/video/DJI_0005.MP4", ts(0), 600)],
        [("/data/20261115_0005.fit", None, None)],
        [{"video": "/video/DJI_0005.MP4", "fit": None, "manual": False}])
    check("E5 数据没时间信息时提示手动", any("没有时间信息" in x for x in logs_e3))

    # F 与 aligner.align 完全一致（run_time = video_time + offset）
    from fit_overlay.aligner import align
    dt = datetime.fromtimestamp(ts(0), tz=timezone.utc)
    vdt = datetime.fromtimestamp(ts(-120), tz=timezone.utc)
    al = align("x.mp4", SimpleNamespace(start_time=dt),
               meta=SimpleNamespace(creation_time=vdt))
    check("F1 offset 与 aligner 一致", al.offset == 120.0
          and al.offset == got[v1]["auto_offset"])
    check("F2 offset 语义（先开机后开表 → 正值）",
          al.offset > 0 and (dt - vdt).total_seconds() == 120.0)


def segment_checks():
    """用户 2026-11-15：不许只看两个起点，只看两个时间区段是否重合。"""
    print("== 时间区段重合判据 ==")
    fa = "/data/run_1115.fit"

    # J1 起点差 90 分钟（分段录像末段），但视频整段落在这次跑步里 → 必须配
    s1 = [("/video/late_segment.MP4", ts(5400), 300)]   # 90 min 后开始，5 min
    r1 = [(fa, ts(0), ts(7200))]                         # 2 小时记录
    rows1, _ = plan_tasks(s1, r1,
                          [{"video": s1[0][0], "fit": None, "manual": False}])
    check("J1 起点差 90 分钟、区段重合 → 必须配",
          rows1[0]["fit"] == fa, str(rows1[0]))
    check("J2 自动 offset 用两个起点算（-5400s），但资格由区段决定",
          rows1[0]["auto_offset"] == -5400.0
          and rows1[0]["overlap_raw"] == 300.0)
    check("J3 带回完整区段端点",
          rows1[0]["video_start"] == ts(5400)
          and rows1[0]["video_end"] == ts(5700)
          and rows1[0]["fit_start"] == ts(0)
          and rows1[0]["fit_end"] == ts(7200))

    # J4 起点差 > 1 天但区段重合（超长记录/视频）：旧 MAX_OFFSET 会误杀
    s2 = [("/video/very_long.MP4", ts(-90000), 200000)]  # 跨 2 天多的录像
    r2 = [(fa, ts(0), ts(7200))]
    rows2, _ = plan_tasks(s2, r2,
                          [{"video": s2[0][0], "fit": None, "manual": False}])
    check("J4 两个起点相差 25 小时、区段重合 → 仍必须配",
          rows2[0]["fit"] == fa and abs(rows2[0]["auto_offset"]) > 86400,
          f"offset={rows2[0]['auto_offset']}")
    check("J5 区段端点正确覆盖 FIT 整段",
          rows2[0]["overlap_raw"] == 7200.0)

    # J6 视频在 FIT 结束 5 分钟后才开始（超出 60s 时钟容差）→ 不配
    s3 = [("/video/after_run.MP4", ts(7500), 300)]
    r3 = [(fa, ts(0), ts(7200))]
    rows3, logs3 = plan_tasks(
        s3, r3, [{"video": s3[0][0], "fit": fa, "manual": False}])
    check("J6 起点只差 50 分钟、区段不重合 → 不配且清旧配对",
          rows3[0]["fit"] is None
          and any("清空旧配对" in x for x in logs3), str(rows3[0]))

    # J6b 只差 10 秒（小于时钟容差）允许配，但必须标明「仅容差相邻」
    s3b = [("/video/after_run_10s.MP4", ts(7210), 300)]
    rows3b, _ = plan_tasks(
        s3b, r3, [{"video": s3b[0][0], "fit": None, "manual": False}])
    check("J6b 容差内相邻可以配，但明确标注不是真重合",
          rows3b[0]["fit"] == fa and rows3b[0]["overlap_raw"] == -10.0
          and "时钟容差" in rows3b[0]["note"], str(rows3b[0]))

    # J7 起点相近但视频在 FIT 之前（先开机、跑完才录？）→ 同样不配
    s4 = [("/video/before_run.MP4", ts(-600), 300)]
    rows4, _ = plan_tasks(s4, r3,
                          [{"video": s4[0][0], "fit": None, "manual": False}])
    check("J7 起点只差 10 分钟、区段不重合 → 不配", rows4[0]["fit"] is None)

    # J8 时间信息齐全、文件名编号高度相似，但区段不重合 → 绝不编号兜底
    s5 = [("/video/DJI_20261115_0007.MP4", ts(10 * DAY), 300)]
    r5 = [("/data/20261115_0007.fit", ts(0), ts(7200))]
    rows5, logs5 = plan_tasks(
        s5, r5, [{"video": s5[0][0], "fit": None, "manual": False}])
    check("J8 编号相同但区段不重合 → 不编号兜底",
          rows5[0]["fit"] is None
          and not any("兜底" in x for x in logs5), str(logs5))

    # J9 恰好擦边 1 秒重合 → 也要配
    s6 = [("/video/edge.MP4", ts(7199), 300)]
    rows6, _ = plan_tasks(s6, r3,
                          [{"video": s6[0][0], "fit": None, "manual": False}])
    check("J9 只重合 1 秒 → 仍配", rows6[0]["fit"] == fa
          and rows6[0]["overlap_raw"] == 1.0)

    # J10 一个 FIT 配多个分段视频，各段起点差不同但都落在记录区段内
    s7 = [("/video/a.MP4", ts(-120), 600),
          ("/video/b.MP4", ts(1500), 300),
          ("/video/c.MP4", ts(6900), 600)]
    rows7, _ = plan_tasks(s7, r3,
                          [{"video": k, "fit": None, "manual": False}
                           for k, _, _ in s7])
    check("J10 一 FIT 三段视频（起点差 0/25/115 分钟）全配",
          all(x["fit"] == fa and x["overlap_raw"] > 0 for x in rows7),
          str([(x["auto_offset"], x["overlap_raw"]) for x in rows7]))

    # J11 工具函数：区段 / 重合端点 / 可读文本
    vs, ve = window(ts(5400), 300)
    ov, raw, lo, hi = overlap_window(ts(5400), 300, ts(0), ts(7200), tol=TOL)
    check("J11 window/overlap_window 端点正确",
          (vs, ve) == (ts(5400), ts(5700)) and raw == 300.0
          and ov == 360.0 and lo == ts(5400) and hi == ts(5700))
    check("J12 fmt_window 输出两个时刻",
          "~" in fmt_window(ts(0), ts(7200)) and "—" == fmt_window(None, None))
    check("J13 日志写明区段重合而不是两个起点",
          any("视频区段" in x and "重合" in x
              for x in plan_tasks(s1, r1,
                                  [{"video": s1[0][0], "fit": None,
                                    "manual": False}])[1]))

    # J14 视频时长读不到（区段退化成 1 秒点）→ 不能据此判「区段不重合」
    s8 = [("/video/no_duration.MP4", ts(9000), 0.0)]
    rows8, logs8 = plan_tasks(
        s8, r3, [{"video": s8[0][0], "fit": fa, "manual": False}])
    check("J14 缺时长时不误清旧配对、给出提示",
          rows8[0]["fit"] == fa
          and any("读不到时长" in x for x in logs8), str(logs8))
    check("J15 起点落在记录区段内时，缺时长也按 1 秒区段配上",
          plan_tasks([("/video/in_run.MP4", ts(3000), 0.0)], r3,
                     [{"video": "/video/in_run.MP4", "fit": None,
                       "manual": False}])[0][0]["fit"] == fa)


def gui_checks():
    print("== GUI 联动（offscreen）==")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("  [SKIP] 当前解释器没有 PySide6，跳过 GUI 部分")
        return
    from fit_overlay import qtui

    app = QApplication.instance() or QApplication([])
    w = qtui.MainWindow()
    w._persist = False                      # 离屏绝不写 QSettings / layout.json
    w._save_layout = lambda: None
    fake_v = ROOT / "视频" / "_align_check_a.mp4"
    fake_f = ROOT / "数据" / "_align_check_run.fit"
    w.task_list = [{"video": fake_v, "fit": None, "offset": None,
                    "status": "等待"}]

    # G 添加数据：走后台时间轴对齐，而不是同步按选中顺序 zip
    captured = {}

    class FakeJob:
        def __init__(self, *a, **kw):
            captured.update(kw)
            captured["args"] = a

    class FakePool:
        def start(self, job):
            captured["started"] = True

    old_job, old_pool = qtui._PairJob, w._pool
    qtui._PairJob, w._pool = FakeJob, FakePool()
    try:
        w._add_data([str(fake_f)])
    finally:
        qtui._PairJob, w._pool = old_job, old_pool
    check("G1 添加数据派发后台对齐任务", captured.get("started") is True)
    check("G2 传任务表快照给纯函数",
          captured.get("tasks") and captured["tasks"][0]["video"]
          == str(fake_v.resolve()))
    check("G3 本次新数据作为候选",
          str(fake_f.resolve()) in (captured.get("new_datas") or []))
    check("G4 不再同步按选中顺序塞 fit", w.task_list[0]["fit"] is None)
    check("G5 外部数据也进入候选池",
          str(fake_f.resolve()) in [str(p.resolve()) for p in w._data_pool()])

    # H 先加数据、后加视频
    w.task_list = []
    w._pending_datas = []
    w._add_data([str(fake_f)])
    check("H1 无任务时先收下数据", len(w._pending_datas) == 1)
    check("H2 待配对数据进入候选池",
          str(fake_f.resolve()) in [str(p.resolve()) for p in w._data_pool()])

    # I 对齐结果写回 + 表格显示 + 手动保护
    w.task_list = [{"video": fake_v, "fit": None, "offset": None,
                    "status": "等待"}]
    dlg = qtui.TaskListDialog(w)
    w._task_dlg = dlg
    row = {"video": str(fake_v.resolve()), "fit": str(fake_f.resolve()),
           "manual": False, "auto_offset": 118.0, "overlap": 2400.0,
           "video_start": ts(-118), "fit_start": ts(0),
           "note": "", "changed": True}
    w._pair_token = 7
    w._on_paired(7, [(fake_v, fake_f)], ["[对齐] 自检"], "", True, [row])
    check("I1 写回配对数据", w.task_list[0]["fit"] == fake_f)
    check("I2 写回自动 offset", w.task_list[0]["auto_offset"] == 118.0)
    dlg.reload()
    check("I3 偏移列显示「自动 +118s」",
          dlg.tbl.item(0, 3).text() == "自动 +118s",
          dlg.tbl.item(0, 3).text())
    dlg.sync_offsets()
    check("I4 「自动 +Ns」不会被当成手填秒数",
          w.task_list[0]["offset"] is None)
    dlg.tbl.item(0, 3).setText("+25.5s")
    dlg.sync_offsets()
    check("I5 手填覆盖仍可用", w.task_list[0]["offset"] == 25.5)
    # 双击数据列 = 手动指定（这里直接验证标记逻辑所依赖的写回规则）
    row2 = dict(row, manual=True, fit=str(fake_f.resolve()),
                auto_offset=118.0, changed=False)
    w._on_paired(7, [(fake_v, fake_f)], [], "", True, [row2])
    check("I6 手动标记随对齐结果写回（不被自动重排抹掉）",
          w.task_list[0]["manual"] is True)

    # I7/I8 事件日期列按「时间窗是否重叠」核对，而不是 FIT 起点与拍摄时刻之差
    base_dt = datetime.fromtimestamp(ts(0), tz=timezone.utc)
    w._run_cache[str(fake_f.resolve())] = SimpleNamespace(
        start_time=base_dt, total_time=3600.0)
    w._pair_probe_cache[str(fake_v.resolve())] = (
        0.0, base_dt + timedelta(minutes=44), 300.0)
    cell_ok = dlg._event_cell({"video": fake_v, "fit": fake_f,
                               "auto_offset": -2640.0})
    check("I7 分段录像第二段（拍摄晚 44 分钟）按区段重合判为正常",
          "区段重合" in cell_ok.toolTip()
          and "不是配对依据" in cell_ok.toolTip()
          and "⚠" not in cell_ok.text(), cell_ok.toolTip())
    w._pair_probe_cache[str(fake_v.resolve())] = (
        0.0, base_dt + timedelta(days=7), 300.0)
    cell_bad = dlg._event_cell({"video": fake_v, "fit": fake_f})
    check("I8 跨天错配仍明确报警",
          "两个时间区段不重合" in cell_bad.toolTip()
          and "配错" in cell_bad.toolTip()
          and "⚠" in cell_bad.text(), cell_bad.toolTip())
    check("I9 表格显示两个完整时间区段（起~止）",
          cell_ok.text().count("~") == 2, cell_ok.text())
    check("I10 表头点明时间区段", "区段" in
          dlg.tbl.horizontalHeaderItem(5).text())
    cell_none = dlg._event_cell({"video": fake_v, "fit": None})
    check("I11 没配数据的行标明「—」而不是把视频区段误当 FIT 区段",
          cell_none.text().startswith("— / ")
          and "未指定数据" in cell_none.toolTip(), cell_none.text())
    print("  [OK] GUI 联动完成")


if __name__ == "__main__":
    pure_checks()
    segment_checks()
    gui_checks()
    print(f"\n全部通过：{OK} 项断言")
