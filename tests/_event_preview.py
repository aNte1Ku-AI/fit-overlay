"""真实事件日期 · 天气挂件自检 + 效果图。

用「时间轴上真正配对」的 FIT/视频生成：
  素材/事件日期天气效果.png   真实跑步帧 + layout.json 全部挂件叠加
  素材/事件日期天气三态.png   自动查询 / 手动填写 / 完全离线 三态对比
同时验证：手动覆盖优先、离线不联网不崩、跨小时天气会变、无 FIT 时间不崩。

  PYTHONPATH=... python tests/_event_preview.py
"""
from __future__ import annotations

import copy
import sys
from datetime import timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay.aligner import align                          # noqa: E402
from fit_overlay.ffutil import FFmpeg                         # noqa: E402
from fit_overlay.fit_reader import RunData, Sample, read_run  # noqa: E402
from fit_overlay.layout_model import load_layout, new_widget  # noqa: E402
from fit_overlay.overlay_renderer import OverlayRenderer     # noqa: E402
from fit_overlay.pairing import match_by_time                # noqa: E402
from fit_overlay.weather import (describe, event_values,      # noqa: E402
                                 resolve_event)

DATA_DIR = Path(r"E:\跑步素材\数据")
VIDEO_DIR = Path(r"E:\跑步素材\视频")
OUT_DIR = PROJECT / "素材"
OUT1 = OUT_DIR / "事件日期天气效果.png"
OUT2 = OUT_DIR / "事件日期天气三态.png"
FONT = "C:/Windows/Fonts/msyh.ttc"


def font(size: int, bold: bool = False):
    p = FONT.replace("msyh.ttc", "msyhbd.ttc") if bold else FONT
    return ImageFont.truetype(p, size)


def pick_pair(ff: FFmpeg):
    """按时间轴挑一对真正对应的 FIT / 视频（绝不按顺序乱配）。"""
    runs, spans, rmap, vmap = [], [], {}, {}
    for p in sorted(DATA_DIR.glob("*.fit")):
        try:
            r = read_run(p)
            if not r.start_time:
                continue
            st = r.start_time.timestamp()
            runs.append((p, st, st + r.total_time))
            rmap[p] = r
        except Exception as e:
            print(f"  跳过 {p.name}: {e}")
    for v in sorted(VIDEO_DIR.glob("*.MP4")):
        try:
            m = ff.probe(v)
            if not m.creation_time:
                continue
            spans.append((v, m.creation_time.timestamp(), m.duration))
            vmap[v] = m
        except Exception as e:
            print(f"  跳过 {v.name}: {e}")
    pairs = match_by_time(spans, runs)
    for v, d in pairs.items():
        if v in vmap and d in rmap:
            return v, vmap[v], d, rmap[d]
    raise RuntimeError("没有找到时间轴上配对的 FIT / 视频")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ff = FFmpeg()
    video, meta, fit_path, run = pick_pair(ff)
    al = align(str(video), run, meta=meta)
    off = al.offset
    print(f"配对：{video.name}  ←→  {fit_path.name}  offset={off:+.1f}s")

    lay = load_layout(PROJECT / "layout.json")
    ev_w = next((w for w in lay["widgets"] if w["type"] == "event"), None)
    if ev_w is None:
        ev_w = new_widget("event", x=0.825, y=0.0)
        lay["widgets"].append(ev_w)

    # ---------- 1) 自动查询 ----------
    auto = copy.deepcopy(lay)
    auto["event"] = resolve_event(PROJECT, auto, run, meta.creation_time,
                                  offset=off, log=lambda s: print(" ", s))
    print("  自动：", describe(auto["event"], auto["weather"]["manual"]))
    assert auto["event"]["ok"], "真实事件时刻解析失败"
    assert auto["event"]["hourly"].get("time"), "没有取到逐小时天气"
    vals = event_values(auto["event"],
                        run.start_time, auto["weather"]["manual"])
    assert vals.get("desc"), "天气描述为空"
    print("  出发时天气：", vals)

    # ---------- 2) 手动覆盖 / 3) 完全离线 ----------
    manual = copy.deepcopy(lay)
    manual["weather"]["auto"] = False
    manual["weather"]["manual"] = {
        "desc": "晴", "icon": "sun", "temp": "21", "wind": "8",
        "humidity": "55", "place": "虎溪",
    }
    manual["event"] = resolve_event(PROJECT, manual, run, meta.creation_time,
                                    offset=off, allow_network=False)
    mv = event_values(manual["event"], run.start_time,
                      manual["weather"]["manual"])
    assert mv["temp"] == 21.0 and mv["desc"] == "晴", f"手动覆盖未生效: {mv}"
    print("  手动：", describe(manual["event"], manual["weather"]["manual"]))

    offline = copy.deepcopy(lay)
    offline["event"] = {
        "ok": True,
        "event_time": run.start_time.isoformat(),
        "event_local": run.start_time.astimezone().isoformat(),
        "time_source": "fit", "provider": "none", "hourly": {},
        "error": "天气查询失败（离线）",
    }
    print("  离线：", describe(offline["event"]))

    # ---------- 三态对比图 ----------
    cases = [
        ("自动：FIT GPS 授时 + Open-Meteo 历史天气", auto),
        ("手动：完全离线也能指定当时的天气", manual),
        ("离线：只显示真实日期，不编造天气", offline),
    ]
    shots = []
    for label, cfg in cases:
        r = OverlayRenderer(run, cfg, canvas=(1920, 1080), offset=off,
                            duration=meta.duration,
                            video_time=meta.creation_time)
        shots.append((label, r.render_widget(ev_w, 300.0 - off, 300.0)))
    w0 = max(s.width for _, s in shots)
    h0 = max(s.height for _, s in shots)
    pad, gap, header = 40, 30, 80
    W = pad * 2 + w0 + 340
    H = header + pad + len(shots) * (h0 + gap + 40) + 30
    sheet = Image.new("RGB", (W, H), (17, 21, 30))
    d = ImageDraw.Draw(sheet)
    d.text((pad, 22), "事件日期 · 天气  三种数据来源", font=font(30, True),
           fill=(240, 244, 255))
    y = header
    for label, shot in shots:
        d.text((pad, y), label, font=font(19), fill=(168, 180, 202))
        y += 34
        tile = Image.new("RGBA", (w0, h0), (34, 40, 56, 255))
        tile.alpha_composite(shot)
        sheet.paste(tile.convert("RGB"), (pad, y))
        y += h0 + gap
    sheet.save(OUT2)
    print(f"已生成 {OUT2}")

    # ---------- 真实画面叠加（全部挂件，检查是否遮挡） ----------
    r2 = OverlayRenderer(run, auto, canvas=(1920, 1080), offset=off,
                         duration=meta.duration, video_time=meta.creation_time)
    tmp = PROJECT / "tests" / "_event_frame.png"
    res = ff.run(["-y", "-hide_banner", "-loglevel", "error",
                  "-ss", "1", "-i", str(video), "-frames:v", "1",
                  "-vf", "scale=1920:1080:force_original_aspect_ratio=increase",
                  str(tmp)])
    if res.returncode == 0 and tmp.exists():
        bg = Image.open(tmp).convert("RGBA").resize((1920, 1080))
        bg.alpha_composite(r2.render_frame(300.0 - off, 300.0))
        bg.convert("RGB").save(OUT1)
        tmp.unlink(missing_ok=True)
        print(f"已生成 {OUT1}")
    else:
        print("抽帧失败，跳过真实画面效果图：" + (res.stderr or "")[-300:])

    # ---------- 容错 ----------
    # 4) 跨小时长跑：天气应随时间取对应小时
    e = auto["event"]
    hours = e["hourly"].get("temperature_2m") or []
    t0 = run.start_time
    a = event_values(e, t0)["temp"]
    b = event_values(e, t0 + timedelta(hours=6))["temp"]
    print(f"  跨 6 小时温度：{a} → {b}（全天 {len(hours)} 个小时数据）")
    assert len({round(x, 1) for x in hours if x is not None}) > 1, \
        "整天温度没有变化，无法验证按小时取值"
    assert a != b, "跨小时没有切换天气数据"
    # 5) 连时间信息都没有 → 只画「--」，不崩
    empty = RunData(samples=[Sample(t=float(i)) for i in range(5)])
    bare = {"widgets": [new_widget("event")]}
    img = OverlayRenderer(empty, bare, canvas=(1920, 1080)).render_widget(
        bare["widgets"][0], 2.0, 2.0)
    assert img is not None and img.getbbox() is not None, "无时间信息应给出占位"
    # 6) 完全没有 event 数据、但有 FIT 时间 → 退化为日期时间卡
    noev = copy.deepcopy(lay)
    noev.pop("event", None)
    r3 = OverlayRenderer(run, noev, canvas=(1920, 1080), offset=off,
                         duration=meta.duration, video_time=meta.creation_time)
    img2 = r3.render_widget(next(w for w in noev["widgets"]
                                 if w["type"] == "event"), off + 60, 60)
    assert img2 is not None and img2.getbbox() is not None, "离线退化渲染失败"
    print("容错检查通过：无时间信息 / 无天气数据 / 跨小时切换均正常")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
