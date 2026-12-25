"""海拔变化挂件自检 + 效果图。

用真实 FIT/视频生成两张预览：
  素材/海拔变化图层效果.png   真实跑步帧 + 用户 layout.json 全部挂件叠加
  素材/海拔变化三时刻.png     0% / 40% / 80% 三个时刻的剖面（已跑段高亮变化）
同时验证：没有海拔数据的 FIT 不会崩、横轴按时间回退正常。

  PYTHONPATH=... python tests/_elevation_preview.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay.ffutil import FFmpeg                     # noqa: E402
from fit_overlay.fit_reader import RunData, Sample, read_run  # noqa: E402
from fit_overlay.layout_model import load_layout, new_widget  # noqa: E402
from fit_overlay.overlay_renderer import OverlayRenderer   # noqa: E402

DATA_DIR = Path(r"E:\跑步素材\数据")
VIDEO = Path(r"E:\跑步素材\视频\DJI_20261112200009_0011_D.MP4")
OUT_DIR = PROJECT / "素材"
OUT1 = OUT_DIR / "海拔变化图层效果.png"
OUT2 = OUT_DIR / "海拔变化三时刻.png"
FONT = "C:/Windows/Fonts/msyh.ttc"


def pick_fit() -> tuple[Path, RunData]:
    best = None
    for p in sorted(DATA_DIR.glob("*.fit")):
        try:
            run = read_run(p)
        except Exception as e:
            print(f"  跳过 {p.name}: {e}")
            continue
        alts = [s.alt for s in run.samples if s.alt is not None]
        rng = (max(alts) - min(alts)) if alts else 0.0
        desc = (f"海拔 {min(alts):.0f}~{max(alts):.0f} m (起伏 {rng:.0f} m)"
                if alts else "无海拔字段")
        print(f"  {p.name}: {len(run.samples)} 样本, {desc}, "
              f"{run.total_time / 60:.1f} min")
        if alts:
            uniq = sorted({round(a, 1) for a in alts})
            print(f"    海拔取值 {len(uniq)} 种: {uniq[:10]}"
                  f"{' …' if len(uniq) > 10 else ''}")
            mid_i = len(alts) // 2
            print(f"    抽样 前/中/后: {[round(a, 1) for a in alts[:5]]} / "
                  f"{[round(a, 1) for a in alts[mid_i:mid_i + 5]]} / "
                  f"{[round(a, 1) for a in alts[-5:]]}")
        if best is None or rng > best[0]:
            best = (rng, p, run)
    if best is None:
        raise RuntimeError("数据目录里没有可读的 FIT")
    return best[1], best[2]


def font(size: int, bold: bool = False):
    p = FONT.replace("msyh.ttc", "msyhbd.ttc") if bold else FONT
    return ImageFont.truetype(p, size)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    fit_path, run = pick_fit()
    print(f"选用 {fit_path.name}")
    lay = load_layout(PROJECT / "layout.json")
    elev = next((w for w in lay["widgets"] if w["type"] == "elevation"), None)
    if elev is None:
        raise RuntimeError("layout.json 里没有 elevation 挂件")
    orig_enabled = {w["id"]: w.get("enabled", True) for w in lay["widgets"]}
    for w in lay["widgets"]:
        w["enabled"] = w is elev            # 三时刻对比只画海拔剖面

    # ---------- 1) 三时刻对比（同一画布，深色底便于看透明图层） ----------
    r = OverlayRenderer(run, lay, canvas=(1920, 1080), duration=run.total_time)
    shots = []
    for frac in (0.0, 0.4, 0.8):
        t = run.total_time * frac
        shots.append((frac, r.render_widget(elev, t, t)))
    w0 = max(s.width for _, s in shots)
    h0 = max(s.height for _, s in shots)
    pad, gap, header = 36, 26, 74
    W = pad * 2 + w0
    H = header + pad + len(shots) * (h0 + gap + 34) + 20
    sheet = Image.new("RGB", (W, H), (16, 19, 28))
    d = ImageDraw.Draw(sheet)
    d.text((pad, 22), "海拔变化剖面 · 已跑段高亮随时间推进", font=font(30, True),
           fill=(240, 244, 255))
    y = header
    for frac, shot in shots:
        d.text((pad, y), f"进度 {frac * 100:.0f}%  ·  "
                         f"{run.total_time * frac / 60:.1f} min",
               font=font(20), fill=(168, 178, 200))
        y += 34
        tile = Image.new("RGBA", (w0, h0), (30, 34, 48, 255))
        tile.alpha_composite(shot)
        sheet.paste(tile.convert("RGB"), (pad, y))
        y += h0 + gap
    sheet.save(OUT2)
    print(f"已生成 {OUT2}")

    # ---------- 2) 真实视频帧叠加（完整布局，检查与其它挂件是否冲突） ----------
    for w in lay["widgets"]:
        w["enabled"] = orig_enabled[w["id"]]
    if VIDEO.exists():
        ff = FFmpeg()
        tmp = PROJECT / "tests" / "_elev_frame.png"
        res = ff.run(["-y", "-hide_banner", "-loglevel", "error",
                      "-ss", "1", "-i", str(VIDEO), "-frames:v", "1",
                      "-vf", "scale=1920:1080:force_original_aspect_ratio=increase",
                      str(tmp)])
        if res.returncode == 0 and tmp.exists():
            bg = Image.open(tmp).convert("RGBA")
            r2 = OverlayRenderer(run, lay, canvas=bg.size,
                                 duration=run.total_time)
            layer = r2.render_frame(run.total_time * 0.45,
                                    run.total_time * 0.45)
            bg.alpha_composite(layer)
            bg.convert("RGB").save(OUT1)
            tmp.unlink(missing_ok=True)
            print(f"已生成 {OUT1}")
        else:
            print("抽帧失败，跳过真实画面效果图：" + (res.stderr or "")[-300:])

    # ---------- 3) 容错：无海拔 / 无距离 ----------
    empty = RunData(samples=[Sample(t=float(i), dist=float(i) * 2)
                             for i in range(6)])
    lay2 = {"widgets": [new_widget("elevation")]}
    r3 = OverlayRenderer(empty, lay2, canvas=(1920, 1080))
    img = r3.render_widget(lay2["widgets"][0], 3.0, 3.0)
    assert img is not None and img.getbbox() is not None, "无海拔数据时应给出提示"
    # 横轴按时间（没有距离记录）
    only_alt = RunData(samples=[Sample(t=float(i) * 10, alt=200 + i * 3)
                                for i in range(8)])
    r4 = OverlayRenderer(only_alt, lay2, canvas=(1920, 1080))
    img2 = r4.render_widget(lay2["widgets"][0], 40.0, 40.0)
    assert img2 is not None and img2.getbbox() is not None, "按时间横轴应能渲染"
    print("容错检查通过：无海拔数据 / 无距离记录均不崩溃")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
