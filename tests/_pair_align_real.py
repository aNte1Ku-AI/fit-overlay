# -*- coding: utf-8 -*-
"""真实素材回归：只有与 FIT 同一时段的视频才该被自动配上。

用 E:\\跑步素材 下真实的 DJI 视频 + Garmin FIT，走完整的
ffprobe/ISO-BMFF 探测 → FIT 解析 → pairing.plan_tasks → _PairJob 链路，
验证历史事故（10-22 视频配到别的日期的 FIT）不会再发生。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fit_overlay.ffutil import FFmpeg            # noqa: E402
from fit_overlay.fit_reader import read_run      # noqa: E402
from fit_overlay.pairing import fmt_ts, fmt_window, plan_tasks  # noqa: E402

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".avi", ".mts")
DATA_EXTS = (".fit", ".gpx")


def main():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    cfg = json.loads((ROOT / "layout.json").read_text(encoding="utf-8"))
    p = cfg["paths"]
    base = Path(p["root"])
    vdir, ddir = base / p["video"], base / p["data"]
    vids = sorted(f for f in vdir.iterdir()
                  if f.suffix.lower() in VIDEO_EXTS)
    datas = sorted(f for f in ddir.iterdir()
                   if f.suffix.lower() in DATA_EXTS)
    print(f"素材根 {base} · 视频 {len(vids)} 个 / 数据 {len(datas)} 份")
    if not vids or not datas:
        print("[SKIP] 真实素材不完整")
        return

    ff = FFmpeg()
    spans = []
    for v in vids:
        try:
            m = ff.probe(v)
            st = m.creation_time.timestamp() if m.creation_time else None
            spans.append((str(v.resolve()), st, float(m.duration or 0)))
        except Exception as e:  # noqa: BLE001
            spans.append((str(v.resolve()), None, 0.0))
            print(f"  [WARN] 探测失败 {v.name}: {e}")
    runs = []
    for d in datas:
        r = read_run(d)
        st = r.start_time.timestamp() if r.start_time else None
        runs.append((str(d.resolve()), st,
                     st + float(r.total_time or 0) if st else None))
        print(f"  FIT {d.name}: {fmt_ts(st)} · {r.total_time / 60:.1f} min")

    tasks = [{"video": k, "fit": None, "manual": False} for k, _, _ in spans]
    rows, logs = plan_tasks(spans, runs, tasks)
    for x in logs:
        if "兜底" in x or "没有时间信息" in x or "读不到拍摄时间" in x:
            print("  " + x)

    print("\n视频                                  视频区段        FIT 区段        重合min  数据")
    paired, unpaired = 0, 0
    for r in rows:
        name = Path(r["video"]).name[:38]
        fit = Path(r["fit"]).name if r["fit"] else "（无 · 全透明）"
        vw = fmt_window(r["video_start"], r["video_end"])
        fw = fmt_window(r["fit_start"], r["fit_end"])
        ov = f"{r['overlap_raw'] / 60:.1f}" if r["overlap_raw"] else "—"
        print(f"{name:<38}  {vw:<19}{fw:<19}{ov:<9}{fit}")
        if r["fit"]:
            paired += 1
            assert r["auto_offset"] is not None, "配上数据却没有自动 offset"
            # 判据只看两个时间区段是否重合，不看两个起点相差多少
            assert r["overlap_raw"] is not None and r["overlap_raw"] > 0, \
                "配上数据的片段，两个时间区段必须真的有重合"
            assert r["video_start"] < r["fit_end"] \
                and r["video_end"] > r["fit_start"], "区段端点与配对结果矛盾"
        else:
            unpaired += 1
    print(f"\n自动配上 {paired} 条 / 未配（全透明）{unpaired} 条")
    assert paired >= 1, "真实素材里应该至少有一条能对上"
    assert unpaired >= 1, "不同日期的视频绝不该被自动配上数据"

    # 模拟历史事故：把最早那条视频硬塞上唯一的 FIT
    bad = [dict(t) for t in tasks]
    bad[0]["fit"] = runs[0][0]
    rows_bad, _ = plan_tasks(spans, runs, bad)
    print(f"错配模拟：{Path(spans[0][0]).name} 强塞 {datas[0].name} → "
          f"自动对齐后 {Path(rows_bad[0]['fit']).name if rows_bad[0]['fit'] else '已清空'}")
    assert rows_bad[0]["fit"] is None, "跨天错配必须被清掉"

    # 完整 _PairJob 链路（同步跑 run()，不依赖 offscreen 线程池调度）
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("[SKIP] 无 PySide6，跳过 _PairJob 链路")
    else:
        from fit_overlay import qtui
        app = QApplication.instance() or QApplication([])
        sig = qtui._JobSignals()
        results = []
        sig.paired.connect(lambda *a: results.append(a))
        cache, rcache = {}, {}
        for _ in range(2):        # 第 1 次探测填缓存，第 2 次走缓存路径
            job = qtui._PairJob(sig, 1, ff.exe,
                                [v for v in vids], [d for d in datas],
                                cache, merge=True, tasks=tasks,
                                run_cache=rcache)
            job.run()
        assert len(results) == 2, "_PairJob 没发出结果信号"
        a, b = results
        assert not a[3] and not b[3], f"后台对齐报错: {a[3]} / {b[3]}"
        pa = {str(Path(v).resolve()): f for v, f in a[1]}
        pb = {str(Path(v).resolve()): f for v, f in b[1]}
        assert pa == pb, "走缓存与不走缓存的配对结果不一致"
        n = sum(1 for f in pa.values() if f)
        print(f"_PairJob 两次结果一致：{len(pa)} 条任务，{n} 条按时间配上数据，"
              f"每行带回 {len(a[5])} 条对齐信息")
        assert n == paired, "_PairJob 与纯函数结果不一致"
        assert all(r.get("auto_offset") is not None
                   for r in a[5] if r.get("fit"))
        del app
    print("\n真实素材回归通过")


if __name__ == "__main__":
    main()
