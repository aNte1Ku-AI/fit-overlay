# -*- coding: utf-8 -*-
"""FIT 单组（laps）解析自检：操场跑步 / 户外跑两种模式。

2026-12-19 修复：
  Garmin 操场跑步（sport 消息 sub_sport=track）的 FIT 里，lap 消息的
  `timestamp` 全部等于活动开始时刻（不是每圈结束时间）。旧 read_fit 拿
  `timestamp` 当圈尾 → end <= start → **0 个 lap** →「本组用时」退化成
  总用时、第 x 组不出现、进度条「从 FIT 组导入」无组可导入。
  现在：按 message_index 排序，start_time 当圈起点，total_elapsed_time /
  total_timer_time 当圈长（timestamp 只兜底），lap.total_distance 当该组
  距离；lap_distance 按 record 进度映射到该组 FIT 距离（操场 400/200m）。

  PYTHONPATH=... python tests/_lap_segment_check.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay.fit_reader import Lap, RunData, Sample, read_fit  # noqa: E402
from fit_overlay.layout_model import default_layout, new_widget    # noqa: E402
from fit_overlay.overlay_renderer import Metrics, OverlayRenderer  # noqa: E402
from fit_overlay.qtui import laps_to_segments                      # noqa: E402

PASS = 0
FAIL: list[str] = []


def ok(cond, msg, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  ok  {msg}")
    else:
        FAIL.append(msg)
        print(f"  FAIL {msg}  {detail}")


REAL = Path(r"E:\跑步素材\数据\673222153_ACTIVITY.fit")


def make_synth_run():
    """600s 合成跑步：1m/s，150s 一圈（含一点取整误差模拟）。"""
    samples = [Sample(t=float(i), speed=1.0, dist=float(i), hr=150,
                      alt=250.0) for i in range(0, 601)]
    laps = [
        Lap(index=0, start_t=0.0, end_t=150.0, start_dist=0.0,
            dist=150.0, timer=149.6, elapsed=149.6),
        Lap(index=1, start_t=150.0, end_t=300.0, start_dist=150.0,
            dist=150.0, timer=150.0, elapsed=150.0),
        Lap(index=2, start_t=300.0, end_t=450.0, start_dist=300.0,
            dist=150.0, timer=150.0, elapsed=150.0),
    ]
    return RunData(samples=samples, laps=laps,
                   start_time=None)


def main():
    print("== A. 合成数据：lap_at / 圈空隙 / lap_distance 映射 / 无 laps")
    run = make_synth_run()
    ok(run.lap_at(0.0).index == 0, "t=0 属于第 1 组")
    ok(run.lap_at(149.9).index == 0, "t=149.9 仍属第 1 组")
    ok(run.lap_at(150.0).index == 1, "t=150 切到第 2 组")
    ok(run.lap_at(299.5).index == 1, "t=299.5 属第 2 组")
    ok(run.lap_at(449.0).index == 2, "t=449 属第 3 组")
    ok(run.lap_at(599.0).index == 2, "t=599（最后一组之后）仍给最后一组")

    m = Metrics(run)
    ok(m.fmt("lap_time", 100.0) == "01:40", "lap_time 第 1 组 100s = 01:40",
       m.fmt("lap_time", 100.0))
    ok(m.fmt("lap_time", 250.0) == "01:40", "lap_time 第 2 组 250s = 01:40")
    ok(m.fmt("lap_index", 250.0) == "2", "lap_index 第 2 组 = 2",
       m.fmt("lap_index", 250.0))
    ok(m.fmt("lap_distance", 75.0, "m") == "75", "本组距离 75m（m 单位）",
       m.fmt("lap_distance", 75.0, "m"))
    ok(m.fmt("lap_distance", 149.9, "m") == "150", "本组结束时 = 150m",
       m.fmt("lap_distance", 149.9, "m"))
    ok(m.fmt("lap_distance", 149.9, "km") == "0.15", "本组距离 km = 0.15",
       m.fmt("lap_distance", 149.9, "km"))
    ok(m.fmt("lap_distance", 200.0, "m") == "50", "第 2 组 50s → 本组 50m",
       m.fmt("lap_distance", 200.0, "m"))
    ok(m.fmt("distance", 200.0, "m") == "200", "总距离也可用 m 单位",
       m.fmt("distance", 200.0, "m"))
    ok(m.fmt("distance", 200.0, "km") == "0.20", "总距离 km 仍 2 位小数",
       m.fmt("distance", 200.0, "km"))

    # 圈间空隙（取整误差）仍归上一组
    run_gap = make_synth_run()
    run_gap.laps[0].end_t = 149.6
    run_gap.laps[1].start_t = 150.4
    ok(run_gap.lap_at(150.0).index == 0, "圈间空隙 t=150 仍归上一组（不跳组）")

    # 无 laps 的旧数据：单组覆盖全程（行为不变）
    none_run = RunData(samples=[Sample(t=float(i), dist=float(i))
                                for i in range(0, 101)])
    ok(len(none_run.laps) == 0 and none_run.lap_at(50).start_t == 0.0
       and none_run.lap_at(50).end_t == 100.0, "无 laps 时单一圈覆盖全程")
    ok(none_run.lap_distance(50.0) == 50.0, "无 laps 时 lap_distance = 累计距离")

    print("\n== B. laps_to_segments：视频时间轴 = 跑步轴 + offset（含裁剪）")
    segs = laps_to_segments(run.laps, 208.0, 0.0)
    ok(len(segs) == 3, f"3 组全部导入（{len(segs)}）")
    ok(segs[0]["start"] == 208.0 and segs[0]["end"] == 358.0,
       "offset=+208：第 1 组视频时间 208→358", str(segs[0]))
    ok(segs[1]["start"] == 358.0 and segs[1]["end"] == 508.0,
       "第 2 组 358→508", str(segs[1]))
    ok(segs[0]["name"] == "第1组" and segs[2]["name"] == "第3组", "组名 第N组")
    segs2 = laps_to_segments(run.laps, -100.0, 300.0)
    ok(segs2[0]["start"] == 0.0 and segs2[-1]["end"] == 300.0,
       "负 offset 起点裁到 0，尾端裁到视频时长", str(segs2))

    print("\n== C. 真实操场跑步 FIT（sub_sport=track / 26 组 / 8000m）")
    if REAL.exists():
        rr = read_fit(REAL)
        laps = rr.laps
        ok(len(laps) == 26, f"解析出 26 组（原 0 组；现 {len(laps)}）")
        ok(sum(lp.dist for lp in laps) == 8000.0,
           f"各组 FIT 距离合计 8000m（{sum(lp.dist for lp in laps)}）")
        ok(all(lp.end_t > lp.start_t for lp in laps), "每组 start < end")
        ok(all(laps[i].start_t < laps[i + 1].start_t for i in range(len(laps) - 1)),
           "组起点严格递增")
        ok(laps[0].start_t == 0.0, "第 1 组从 0 开始")
        ok(laps[0].dist == 400.0 and laps[2].dist == 200.0,
           "第 1 组 400m / 第 3 组 200m（操场跑道整值）")
        ok(all(abs(laps[i + 1].start_t - laps[i].end_t) <= 1.5
               for i in range(len(laps) - 1)), "各组首尾衔接（取整误差 ≤1.5s）")
        ok(rr.lap_at(50.0).index == 0, "t=50 第 1 组")
        ok(rr.lap_at(110.0).index == 0, "t=110 第 1 组（109.81s 才结束）")
        ok(rr.lap_at(111.0).index == 1, "t=111 第 2 组")
        ok(rr.lap_at(219.2).index == 1 or rr.lap_at(219.2).index == 2,
           "t=219.2 落在第 2/3 组边界（不崩）")
        ok(rr.lap_at(2246.8).index == 24, "t=2246.8 第 25 组（57.9s）")
        ok(rr.lap_at(2247.2).index == 25, "t=2247.2 第 26 组（尾圈 0.7s）")
        mm = Metrics(rr)
        ok(mm.fmt("lap_time", 110.0) == "01:50", "真实：第 1 组 110s → 01:50",
           mm.fmt("lap_time", 110.0))
        ok(mm.fmt("lap_time", 111.0) == "00:00", "真实：第 2 组开头 00:00")
        ok(mm.fmt("lap_time", 220.0) in ("00:01", "00:00"),
           "真实：第 3 组 220s → 00:01（219 开始）",
           mm.fmt("lap_time", 220.0))
        ok(mm.fmt("lap_distance", 109.9, "m") == "400",
           "真实：第 1 组结束时本组距离 400 m",
           mm.fmt("lap_distance", 109.9, "m"))
        ok(mm.fmt("lap_distance", 109.9, "km") == "0.40",
           "真实：第 1 组结束时本组距离 0.40 km")
        ok(mm.fmt("lap_distance", 110.5, "m") == "400",
           "真实：圈间取整空隙（109.81~111）仍显示 400 m",
           mm.fmt("lap_distance", 110.5, "m"))
        ok(mm.fmt("lap_index", 109.5) == "1", "组数 1")
        ok(mm.fmt("lap_index", 111.0) == "2", "组数 2")
        # 渲染不报错（time 卡 + 本组距离 m 单位数值卡）
        lay = default_layout()
        tw = new_widget("time", x=0.02, y=0.02, show="both", show_lap=True)
        vw = new_widget("value", x=0.02, y=0.2, metric="lap_distance",
                        unit="m", dec=0, color="#36CFC9")
        lay["widgets"] = [tw, vw]
        ovr = OverlayRenderer(rr, lay, canvas=(1080, 1080))
        img_t = ovr.render_widget(tw, 50.0, 50.0)
        img_v = ovr.render_widget(vw, 50.0, 50.0)
        ok(img_t is not None and img_t.size[0] > 100
           and img_v is not None and img_v.size[0] >= 100,
           "单组时间卡 + 本组距离(m) 数值卡渲染成功")

        # 出效果图：4 个时刻的（时间卡 + 本组距离）
        try:
            from PIL import Image, ImageDraw, ImageFont
            cells = []
            for t in (50.0, 110.5, 219.5, 2246.8):
                it = ovr.render_widget(tw, t, t)
                iv = ovr.render_widget(vw, t, t)
                cells.append((t, it, iv))
            W = max(c[1].size[0] + c[2].size[0] + 70 for c in cells) + 40
            H = 4 * 185 + 40
            cv = Image.new("RGB", (W, H), (26, 28, 34))
            d = ImageDraw.Draw(cv)
            try:
                f = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 16)
            except Exception:
                f = ImageFont.load_default()
            for i, (t, it, iv) in enumerate(cells):
                y = 20 + i * 185
                d.text((20, y), f"跑步 t = {t:.1f}s", fill=(220, 220, 220), font=f)
                cv.paste(it, (20, y + 25), it)
                cv.paste(iv, (20 + it.size[0] + 15, y + 25), iv)
            out = PROJECT / "素材" / "单组_按FIT分段.png"
            out.parent.mkdir(parents=True, exist_ok=True)
            cv.save(out)
            ok(out.exists(), f"效果图已生成 {out.name}")
        except Exception as e:  # noqa: BLE001
            ok(False, f"效果图生成失败: {e}")
    else:
        print("  （跳过：没有真实操场 FIT）")

    print(f"\n总计: {PASS} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        for m in FAIL:
            print("  FAIL:", m)
        sys.exit(1)


if __name__ == "__main__":
    main()
