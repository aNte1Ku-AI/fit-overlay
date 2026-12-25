"""无 FIT 数据也能生成「视频真实时间」图层 自检。

验证：
  1. run=None 时 render_frame 只画 datetime / event 挂件，数据挂件不画；
  2. 时刻来自视频 creation_time（_wall_time 回退分支），随帧走动；
  3. 视频、FIT 都没有时间信息 → 整帧全透明（保持旧行为）；
  4. 严格模式：FIT 窗口外的片段不再整段全透明，仍显示日期时间/事件；
  5. resolve_event 在无 FIT 时用视频 creation_time 作为事件时刻；
  6. preview_items 无 FIT 也能出 datetime/event 预览图元；
  7. 端到端：run_pipeline(fit=None) + 带 creation_time 的测试视频 →
     产出的图层 mov 有可见像素（不再是全透明空图层）。

  PYTHONPATH=... python tests/_no_fit_layer_check.py
"""
from __future__ import annotations

import copy
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay.layout_model import default_layout, new_widget  # noqa: E402
from fit_overlay.overlay_renderer import OverlayRenderer         # noqa: E402
from fit_overlay.weather import resolve_event                    # noqa: E402

PASS = 0
FAIL = []


def ok(cond, msg):
    global PASS
    if cond:
        PASS += 1
        print(f"  ok  {msg}")
    else:
        FAIL.append(msg)
        print(f"  FAIL {msg}")


def opaque(img) -> bool:
    return img is not None and img.getbbox() is not None


def make_layout() -> dict:
    lay = default_layout()
    ws = [new_widget("value", metric="distance", x=0.02, y=0.30),
          new_widget("datetime", x=0.02, y=0.02),
          new_widget("event", x=0.60, y=0.02, width=330, height=140)]
    lay["widgets"] = ws
    lay["event"] = {"ok": True,
                    "event_time": "2026-11-15T00:01:00+00:00",
                    "event_local": "2026-11-15T08:01:00+08:00",
                    "time_source": "video", "provider": "none",
                    "hourly": {}, "error": "离线"}
    lay["output"] = {"single_layer": False}     # 预览渲染器不要内联进度条
    lay["progress"] = {"enabled": False}
    return lay


def main():
    vt = datetime(2026, 11, 15, 8, 1, 0,
                  tzinfo=timezone(timedelta(hours=8)))   # 视频拍摄起点
    lay = make_layout()

    # ---------- 1) 无 FIT：只画 datetime/event，随帧走动 ----------
    r = OverlayRenderer(None, lay, canvas=(1080, 1080), offset=0.0,
                        duration=600.0, video_time=vt)
    f0 = r.render_frame(0.0, 0.0)
    f1 = r.render_frame(0.0, 600.0)
    ok(opaque(f0), "无 FIT：render_frame 有内容（不再是全透明）")
    ok(f0.tobytes() != f1.tobytes(), "无 FIT：时刻随视频帧走动")
    # 期望内容 = 只保留时间挂件（datetime + event）的渲染结果
    dt_only = copy.deepcopy(lay)
    dt_only["widgets"] = [w for w in lay["widgets"]
                          if w["type"] in ("datetime", "event")]
    r_dt = OverlayRenderer(None, dt_only, canvas=(1080, 1080),
                           video_time=vt)
    ok(r.render_frame(0.0, 300.0).tobytes()
       == r_dt.render_frame(0.0, 300.0).tobytes(),
       "无 FIT 帧内容 = 只保留时间挂件的渲染结果（数据挂件确实没画）")

    # ---------- 2) 完全没有时间信息 → 全透明 ----------
    lay_nt = copy.deepcopy(lay)
    lay_nt["event"] = {}
    r2 = OverlayRenderer(None, lay_nt, canvas=(1080, 1080))
    f = r2.render_frame(0.0, 0.0)
    ok(not opaque(f), "视频/FIT 都无时间信息 → 整帧全透明（旧行为保留）")

    # ---------- 3) 严格模式：窗口外仍显示时间挂件 ----------
    from fit_overlay.fit_reader import RunData, Sample
    start = datetime(2026, 11, 15, 8, 3, 0,
                     tzinfo=timezone(timedelta(hours=8)))
    run = RunData(samples=[Sample(t=float(i), speed=2.7, dist=i * 2.7)
                           for i in range(0, 600, 5)], start_time=start)
    lay_s = copy.deepcopy(lay)
    lay_s["event"] = {}
    r3 = OverlayRenderer(run, lay_s, canvas=(1080, 1080), offset=0.0,
                         duration=3000.0, strict=True, video_time=vt)
    out = r3.render_frame(3000.0, 3000.0)      # 远超 FIT 窗口（600s）
    ok(opaque(out), "严格模式窗口外：不再整段全透明，时间挂件仍在")
    lay_t = copy.deepcopy(lay_s)
    lay_t["widgets"] = [w for w in lay_s["widgets"]
                        if w["type"] in ("datetime", "event")]
    r_t = OverlayRenderer(run, lay_t, canvas=(1080, 1080), offset=0.0,
                          duration=3000.0, strict=True, video_time=vt)
    ok(out.tobytes() == r_t.render_frame(3000.0, 3000.0).tobytes(),
       "严格模式窗口外内容与「仅时间挂件」一致（数据挂件被隐藏）")

    # ---------- 4) resolve_event 无 FIT → 视频时刻 ----------
    ev = resolve_event(PROJECT, {"weather": {"auto": False}}, None, vt)
    ok(ev.get("ok") is True and ev.get("time_source") == "video",
       f"无 FIT 时事件时刻来自视频（time_source={ev.get('time_source')}）")

    # ---------- 5) preview_items 无 FIT ----------
    from fit_overlay.qtui import preview_items
    items = preview_items(None, copy.deepcopy(lay), (1080, 1080), 0.0,
                          600.0, 120.0, overlay_on=True, prog_on=False,
                          video_time=vt)
    kinds = {it["kind"] for it in items}
    ok(bool(items) and kinds <= {"datetime", "event"},
       f"无 FIT 预览只出时间挂件（kinds={sorted(kinds)}）")

    # ---------- 6) 端到端：run_pipeline(fit=None) ----------
    ff = None
    try:
        from fit_overlay.ffutil import FFmpeg
        ff = FFmpeg()
    except Exception as e:  # noqa: BLE001
        print(f"  跳过端到端（无 ffmpeg）：{e}")
        _finish()
        return 0
    tmp = PROJECT / "tests" / "_no_fit_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    video = tmp / "nofit_src.mp4"
    rr = ff.run(["-y", "-hide_banner", "-loglevel", "error",
                 "-f", "lavfi",
                 "-i", "testsrc=size=640x360:rate=25:duration=20",
                 "-metadata", "creation_time=2026-11-15T00:01:00Z",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)])
    if rr.returncode != 0 or not video.exists():
        print("  跳过端到端（测试视频生成失败）")
        _finish()
        return 0
    from fit_overlay.pipeline import run_pipeline
    lay_e = copy.deepcopy(lay)
    lay_e["output"] = {"single_layer": True, "write_notes": False,
                       "preview_clip": False, "clean_frames": True}
    lay_e["progress"] = {"enabled": False}
    logs = []
    out = run_pipeline(PROJECT, video, None, lay_e,
                       {"do_overlay": True, "weather_network": False,
                        "out_name": "nofit_layer.mov"},
                       log=logs.append,
                       prog=lambda f, t: None,
                       should_stop=lambda: False)
    mov = out.get("overlay")
    ok(bool(mov) and Path(mov).exists(),
       f"无 FIT 端到端产出图层 mov（{mov}）")
    ok(not out.get("empty"), "无 FIT 端到端不是全透明空图层")
    # 直接抽帧验证可见像素
    if mov:
        chk = tmp / "chk.png"
        # qtrle 不支持 -ss 精确抽帧，直接取第一帧验证
        res = ff.run(["-y", "-hide_banner", "-loglevel", "error",
                      "-i", str(mov), "-frames:v", "1", str(chk)])
        if res.returncode == 0 and chk.exists():
            from PIL import Image
            im = Image.open(chk).convert("RGBA")
            alpha = im.getchannel("A")
            n = sum(1 for p in alpha.getdata() if p > 8)
            ok(n > 50, f"图层首帧有可见像素（{n}）")
            chk.unlink(missing_ok=True)
        else:
            ok(False, f"图层抽帧失败 rc={res.returncode} "
                      f"err={(res.stderr or '')[-300:]}")
    ok(any("日期时间" in m or "事件" in m for m in logs),
       "端到端日志说明无 FIT 时只渲染时间挂件")

    # 无 FIT + 单图层 + 进度条：数据图层只剩时间挂件，内联进度条画不了，
    # 进度条仍要落到「图层/进度条/」子目录，不能丢
    lay_p = copy.deepcopy(lay)
    lay_p["output"] = {"single_layer": True, "write_notes": False,
                       "preview_clip": False, "clean_frames": True}
    lay_p["progress"] = {"enabled": True, "mode": "percent"}
    logs2 = []
    out2 = run_pipeline(PROJECT, video, None, lay_p,
                        {"do_overlay": True, "do_progress": True,
                         "single_layer": True, "weather_network": False,
                         "out_stem": "nofit_p"},
                        log=logs2.append, prog=lambda f, t: None,
                        should_stop=lambda: False)
    pm = out2.get("progress")
    ok(bool(out2.get("overlay")),
       "无 FIT + 进度条：时间挂件图层仍然产出")
    ok(bool(pm) and Path(pm).exists() and Path(pm).parent.name == "进度条",
       f"无 FIT + 进度条：进度条落到「进度条」子目录（{pm}）")

    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    _finish()
    return 0


def _finish():
    print(f"\n通过 {PASS} 项" + ("" if not FAIL else f"，失败 {len(FAIL)} 项"))
    if FAIL:
        for m in FAIL:
            print("  - " + m)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
