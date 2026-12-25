# -*- coding: utf-8 -*-
"""诊断：把真实视频与 FIT 的「时间区段」全部列出来，看谁该配、谁被漏配。

两种视频时段解释：
  A  creation_time = 拍摄开始  → [ct, ct + duration]
  B  creation_time = 拍摄结束  → [ct - duration, ct]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fit_overlay.ffutil import FFmpeg            # noqa: E402
from fit_overlay.fit_reader import read_run      # noqa: E402
from fit_overlay.pairing import fmt_ts, overlap_seconds, plan_tasks  # noqa: E402

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".avi", ".mts")
DATA_EXTS = (".fit", ".gpx")


def hhmm(ts):
    if ts is None:
        return "—"
    from datetime import datetime
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


def main():
    cfg = json.loads((ROOT / "layout.json").read_text(encoding="utf-8"))
    p = cfg["paths"]
    base = Path(p["root"])
    vdir, ddir = base / p["video"], base / p["data"]
    vids = sorted(f for f in vdir.iterdir() if f.suffix.lower() in VIDEO_EXTS)
    datas = sorted(f for f in ddir.iterdir() if f.suffix.lower() in DATA_EXTS)
    ff = FFmpeg()
    runs = []
    for d in datas:
        r = read_run(d)
        st = r.start_time.timestamp() if r.start_time else None
        en = st + float(r.total_time or 0) if st else None
        runs.append((str(d.resolve()), st, en))
        print(f"FIT  {d.name}: {hhmm(st)} ~ {hhmm(en)} "
              f"({float(r.total_time or 0) / 60:.1f} min)")

    spans = []
    for v in vids:
        try:
            m = ff.probe(v)
            st = m.creation_time.timestamp() if m.creation_time else None
            spans.append((str(v.resolve()), st, float(m.duration or 0)))
        except Exception as e:  # noqa: BLE001
            spans.append((str(v.resolve()), None, 0.0))
            print(f"  [WARN] 探测失败 {v.name}: {e}")

    tasks = [{"video": k, "fit": None, "manual": False} for k, _, _ in spans]
    rows, _ = plan_tasks(spans, runs, tasks)
    by_v = {r["video"]: r for r in rows}

    print(f"\n{'视频':<38}{'拍摄时段 A':<24}{'时长':<8}"
          f"{'起点差':<10}{'重叠A':<9}{'重叠B':<9} 当前")
    for k, st, du in spans:
        r = by_v[k]
        if st is None:
            print(f"{Path(k).name[:36]:<38}{'读不到拍摄时间':<24}")
            continue
        ov = max((overlap_seconds(st, du, fs, fe) / 60
                  for _, fs, fe in runs if fs is not None), default=0.0)
        ovb = max((overlap_seconds(st - du, du, fs, fe) / 60
                   for _, fs, fe in runs if fs is not None), default=0.0)
        fs = min(f for _, f, _ in runs if f is not None)
        cur = Path(r["fit"]).name if r["fit"] else "（无）"
        print(f"{Path(k).name[:36]:<38}"
              f"{hhmm(st) + '~' + hhmm(st + du):<24}"
              f"{du / 60:<8.1f}{(fs - st) / 60:<+10.1f}"
              f"{ov:<9.1f}{ovb:<9.1f} {cur}")


if __name__ == "__main__":
    main()
