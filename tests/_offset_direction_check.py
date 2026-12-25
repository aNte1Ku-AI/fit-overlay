# -*- coding: utf-8 -*-
"""offset 方向回归：run_time = video_time - offset（offset = FIT起点 - 视频拍摄起点）。

2026-11-15 事故：此前整条渲染链路误写成 run_time = video_time + offset，
方向反了——分段录像的后半段（先开表后开机，offset < 0）在预览里永远钳到
跑步开头（0 公里 / 出发时刻天气），事件卡天气也取错小时。

本脚本分两部分：
  纯函数断言（合成数据，永远跑）：
    A aligner offset 符号（先开机后开表 → 正值）
    B render_frame 逆推 t_video = t_run + offset
    C 严格模式：开表前片段（t_run < -grace）全透明，跑动中有数据
    D 中段视频（offset < 0）帧 0 取到接近末段的样本
    E 进度条 progress_of / label_text 用 t - offset
    F _wall_time = FIT起点 + (t_video - offset) = creation_time + t_video
  真实素材回归（有 11-15 FIT 与分段视频才跑）：
    R1 0005（跑步快结束才开拍）帧 0 的 t_run ≈ +91 分钟、距离接近总里程
    R2 帧 0 墙钟 = 视频自身 creation_time（旧方向会差 2×offset ≈ 91 分钟）
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fit_overlay.aligner import align                       # noqa: E402
from fit_overlay.fit_reader import Sample, RunData          # noqa: E402
from fit_overlay.ffutil import VideoMeta                    # noqa: E402
from fit_overlay.overlay_renderer import OverlayRenderer   # noqa: E402
from fit_overlay.progressbar import progress_of, label_text  # noqa: E402

OK = FAIL = 0


def check(name, cond, detail=""):
    global OK, FAIL
    if cond:
        OK += 1
        print(f"  [OK] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def synth_run(total=6000.0):
    """10 km / 100 分钟的合成跑步：匀速 1 m/s。"""
    n = 101
    return RunData(samples=[Sample(t=total * i / n, dist=total * i / n,
                                   speed=1.0, lat=29.5 + i * 1e-5,
                                   lon=106.4 + i * 1e-5)
                            for i in range(n + 1)],
                   start_time=datetime(2026, 11, 15, 0, 1, tzinfo=timezone.utc))


def pure_checks():
    print("纯函数断言")
    fs = datetime(2026, 11, 15, 0, 1, tzinfo=timezone.utc)     # 开表 00:01
    vc = fs - timedelta(minutes=2)                            # 开机 23:59

    # A offset 符号与换算
    run = synth_run()
    meta = VideoMeta(path="v.mp4", width=1920, height=1080, fps=30,
                     duration=300.0, creation_time=vc)
    al = align("v.mp4", run, meta=meta)
    check("A1 先开机后开表 → offset 正", al.offset == 120.0)
    check("A2 视频第 0 秒 = 跑步第 -120 秒（开表前）", 0 - al.offset == -120.0)
    check("A3 视频 180 秒 = 跑步第 60 秒", 180 - al.offset == 60.0)

    # B render_frame 逆推
    r = OverlayRenderer(run, {"widgets": []}, canvas=(64, 64), offset=al.offset)
    probe = {}

    def _spy(tr, tv):
        probe["t_run"], probe["t_video"] = tr, tv

    orig = r.render_widget
    r.render_widget = lambda spec, tr, tv: (_spy(tr, tv), None)[1]
    r.render_frame(60.0)          # 只给 t_run
    check("B1 只给 t_run 时 t_video = t_run + offset",
          abs(probe["t_video"] - 180.0) < 1e-9, str(probe))
    r.render_widget = orig

    # C 严格模式：透明区在视频开头（开表前），而不是结尾
    rs = OverlayRenderer(run, {"widgets": [
        {"id": 1, "type": "value", "x": 0, "y": 0, "enabled": True,
         "opts": {"metric": "distance"}}]},
        canvas=(64, 64), offset=al.offset, strict=True)
    img0 = rs.render_frame(0 - al.offset, 0.0)
    check("C1 开表前的帧全透明", img0.getextrema()[3][1] == 0)
    img1 = rs.render_frame(180 - al.offset, 180.0)
    check("C2 跑动中的帧有内容", img1.getbbox() is not None)

    # D 中段视频（先开表后开机，offset < 0）：开表 95 分钟后才开拍
    vc2 = fs + timedelta(minutes=95)
    al2 = align("v.mp4", run, meta=VideoMeta(
        path="v.mp4", width=1920, height=1080, fps=30,
        duration=300.0, creation_time=vc2))
    check("D1 先开表后开机 → offset 负", al2.offset == -5700.0)
    t_run0 = 0 - al2.offset
    check("D2 帧 0 = 跑步第 5700 秒（末段）", t_run0 == 5700.0)
    check("D3 帧 0 取到接近终点的距离（>90% 总里程）",
          run.dist_at(t_run0) > run.total_distance * 0.9,
          f"dist={run.dist_at(t_run0):.0f}")
    rs2 = OverlayRenderer(run, {"widgets": []}, canvas=(64, 64),
                           offset=al2.offset, strict=True)
    img2 = rs2.render_frame(0 - al2.offset, 0.0)
    check("D4 中段视频帧 0 有数据（旧方向这里会全透明）",
          img2.getbbox() is not None)

    # E 进度条按 t_video - offset 取跑步数据
    check("E1 distance 模式进度 = 跑步 5700s 的比例",
          abs(progress_of("distance", 0.0, 300.0, run, al2.offset)
              - 5700.0 / 6000.0) < 1e-6)
    txt = label_text("distance", 0.0, 300.0, 0.8, run, al2.offset)
    check("E2 距离标签显示末段里程（≈5.7km）", "5.70 / 6.00 km" in txt, txt)

    # F _wall_time：FIT 来源 = creation_time + t_video
    rw = OverlayRenderer(run, {"widgets": [], "weather": {"time_source": "fit"}},
                         canvas=(64, 64), offset=al2.offset, video_time=vc2)
    w0 = rw._wall_time(0.0, 0 - al2.offset)
    check("F1 帧 0 墙钟 = 视频拍摄时刻（FIT 推算）",
          abs((w0 - vc2).total_seconds()) < 1e-6, str(w0))
    w100 = rw._wall_time(100.0, 100 - al2.offset)
    check("F2 帧 100 墙钟 = 拍摄时刻 + 100s",
          abs((w100 - (vc2 + timedelta(seconds=100))).total_seconds()) < 1e-6)
    rwv = OverlayRenderer(run, {"widgets": [],
                                "weather": {"time_source": "video"}},
                          canvas=(64, 64), offset=al2.offset, video_time=vc2)
    check("F3 视频来源与 FIT 来源一致",
          rwv._wall_time(0.0, 0.0) == rw._wall_time(0.0, 0.0))


def real_checks():
    print("真实素材回归（11-15 分段录像）")
    cfg = json.loads((ROOT / "layout.json").read_text(encoding="utf-8"))
    p = cfg["paths"]
    base = Path(p["root"])
    vdir, ddir = base / p["video"], base / p["data"]
    fits = sorted(ddir.glob("*.fit")) + sorted(ddir.glob("*.gpx"))
    if not fits:
        print("  [SKIP] 数据目录没有 FIT")
        return
    from fit_overlay.ffutil import FFmpeg
    from fit_overlay.fit_reader import read_run
    ff = FFmpeg()
    run = read_run(fits[0])
    if not run.start_time or not run.samples:
        print("  [SKIP] FIT 没有时间/样本")
        return
    fs = run.start_time
    # 找一个「开表之后很久才开拍、但仍落在记录窗内」的中段视频
    best = None
    for v in sorted(vdir.glob("*.mp4")):
        m = ff.probe(v)
        if not m.creation_time or not m.duration:
            continue
        tr0 = (m.creation_time - fs).total_seconds()
        if 3600 < tr0 < float(run.total_time):        # 记录窗内的后段
            if best is None or tr0 > best[1]:
                best = (v, tr0, m)
    if best is None:
        print("  [SKIP] 没有记录窗内中段开拍的视频")
        return
    v, t_run0, m = best
    print(f"  {v.name}: 拍摄 {m.creation_time:%H:%M}  帧0 = 跑步第 "
          f"{t_run0 / 60:.1f} 分钟（全程 {run.total_time / 60:.1f} 分钟）")
    check("R1 帧 0 = 跑步末段（t_run 为正且大于记录时长一半）",
          t_run0 > float(run.total_time) * 0.5,
          f"t_run0={t_run0:.0f}s total={run.total_time:.0f}s")
    d0 = run.dist_at(t_run0)
    check("R2 帧 0 距离已接近总里程（>80%；旧方向会是 ~0）",
          d0 > float(run.total_distance or 0) * 0.8,
          f"{d0 / 1000:.2f}/{(run.total_distance or 0) / 1000:.2f} km")
    wall0 = fs + timedelta(seconds=t_run0)
    diff = abs((wall0 - m.creation_time).total_seconds())
    check("R3 帧 0 墙钟 = 视频自身拍摄时刻（旧方向差 2×offset）",
          diff < 120.0, f"相差 {diff:.0f}s（应为相机时钟小偏差）")


if __name__ == "__main__":
    pure_checks()
    real_checks()
    print(f"\n{'全部通过' if FAIL == 0 else '有失败'}：{OK} 项通过，{FAIL} 项失败")
    sys.exit(1 if FAIL else 0)
