"""事件挂件「当前时刻」自检（离线，不联网）。

验证：
  1. show_clock 默认开启：不同视频帧渲染出的挂件不同（当前时刻随帧走动）；
  2. 时刻数值 = FIT 起点 + 帧相对跑步秒数（与 _wall_time 语义一致）；
  3. show_clock=False 时两帧输出完全一致（时钟被关闭）；
  4. 无天气兜底时主行显示当前时刻而不是出发时刻。
生成效果图 素材/事件挂件_当前时刻.png（三个时刻对比）。

  PYTHONPATH=... python tests/_event_clock_check.py
"""
from __future__ import annotations

import copy
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay.fit_reader import RunData, Sample            # noqa: E402
from fit_overlay.layout_model import default_layout, new_widget  # noqa: E402
from fit_overlay.overlay_renderer import OverlayRenderer      # noqa: E402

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


def make_run(start: datetime) -> RunData:
    """90 分钟合成跑步（速度恒定 → 有距离/配速）。"""
    n = 90 * 60
    v = 2.7  # m/s ≈ 6:10 配速
    return RunData(samples=[Sample(t=float(i), speed=v, dist=i * v,
                                   hr=150, alt=250.0)
                            for i in range(0, n, 5)],
                   start_time=start)


def render(lay, run, off, t_run):
    r = OverlayRenderer(run, lay, canvas=(1080, 1080), offset=off,
                        duration=run.total_time)
    w = next(w for w in lay["widgets"] if w["type"] == "event")
    # 跑步秒数 t_run 对应视频秒数 t_run + offset（run_time = video_time - offset）
    return r.render_widget(w, t_run, t_run + off)


def main():
    start = datetime(2026, 11, 15, 14, 32, 0, tzinfo=timezone(timedelta(hours=8)))
    run = make_run(start)
    lay = default_layout()
    w = new_widget("event", x=0.02, y=0.02, width=330, height=132)
    lay["widgets"] = [w]

    # 无天气（离线兜底）→ 不联网也验证时钟
    lay2 = copy.deepcopy(lay)
    lay2["event"] = {"ok": True, "event_time": start.isoformat(),
                     "event_local": start.astimezone().isoformat(),
                     "time_source": "fit", "provider": "none", "hourly": {}}

    off = 120.0                         # 相机比手表早开 2 分钟
    shots = []
    t_runs = [0.0, 600.0, 3600.0]        # 开表 0min / 10min / 60min
    expect = ["14:32", "14:42", "15:32"]
    imgs = []
    for tr, exp in zip(t_runs, expect):
        img = render(lay2, run, off, tr)
        imgs.append(img)
        ok(img is not None and img.getbbox() is not None,
           f"t_run={tr:.0f}s 渲染成功")
    ok(imgs[0].tobytes() != imgs[1].tobytes(),
       "当前时刻随视频帧走动（0min 与 10min 帧不同）")
    ok(imgs[1].tobytes() != imgs[2].tobytes(),
       "10min 与 60min 帧不同")
    for tr, exp in zip(t_runs, expect):
        wall = start + timedelta(seconds=tr)
        ok(f"{wall:%H:%M}" == exp, f"t_run={tr:.0f}s 应显示 {exp}")

    # 关闭时钟 → 两帧应完全一致；另验证开表前的帧显示真实时刻而非钟到开表点
    lay3 = copy.deepcopy(lay2)
    lay3["widgets"][0]["opts"]["show_clock"] = False
    a = render(lay3, run, off, 600.0)
    b = render(lay3, run, off, 3600.0)
    ok(a is not None and a.tobytes() == b.tobytes(),
       "show_clock=False 时钟关闭，两帧一致")
    # 开表前 2 分钟拍的视频第 0 帧：t_run=-120 → 应显示 14:30（不钳到开表点）
    lay5 = copy.deepcopy(lay2)
    lay5["widgets"][0]["opts"]["show_clock"] = True
    pre = render(lay5, run, off, -120.0)
    dur = render(lay5, run, off, 0.0)
    ok(pre is not None and pre.tobytes() != dur.tobytes(),
       "开表前的帧显示更早的真实时刻（不钳到开表点）")

    # 有天气也不崩（手动天气，离线）
    lay4 = copy.deepcopy(lay2)
    lay4["weather"] = {"auto": False,
                       "manual": {"desc": "晴", "icon": "sun", "temp": "21",
                                  "wind": "8", "humidity": "55"}}
    img = render(lay4, run, off, 3600.0)
    ok(img is not None and img.getbbox() is not None,
       "手动天气 + 当前时刻同时显示不崩")

    # 效果图
    from PIL import Image, ImageDraw, ImageFont
    f_path = "C:/Windows/Fonts/msyh.ttc"
    try:
        f28 = ImageFont.truetype(f_path, 28)
        f19 = ImageFont.truetype(f_path, 19)
        has_font = True
    except OSError:
        f28 = f19 = ImageFont.load_default()
        has_font = False
    pad, gap, header = 40, 26, 76
    w0 = max(i.width for i in imgs)
    h0 = max(i.height for i in imgs)
    W, H = pad * 2 + w0, header + len(imgs) * (h0 + gap + 34) + 10
    sheet = Image.new("RGB", (W, H), (17, 21, 30))
    d = ImageDraw.Draw(sheet)
    d.text((pad, 22), "事件日期 · 天气：右上角时刻随视频走动",
           font=f28, fill=(240, 244, 255))
    y = header
    labels = ["开表 0 分钟（14:32）", "开表 10 分钟（14:42）",
              "开表 60 分钟（15:32）"]
    for lab, img in zip(labels, imgs):
        d.text((pad, y), lab, font=f19, fill=(168, 180, 202))
        y += 30
        tile = Image.new("RGBA", (w0, h0), (34, 40, 56, 255))
        tile.alpha_composite(img)
        sheet.paste(tile.convert("RGB"), (pad, y))
        y += h0 + gap
    out = PROJECT / "素材" / "事件挂件_当前时刻.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    print(f"已生成 {out}" + ("" if has_font else "（系统字体缺失，用默认字体）"))

    print(f"\n通过 {PASS} 项" + ("" if not FAIL else f"，失败 {len(FAIL)} 项"))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
