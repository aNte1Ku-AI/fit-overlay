"""端到端自检：只出字幕 / 只出进度条 / 只出数据挂件 / 默认合并图层。

用 6 秒合成视频 + 伪造转写结果（不跑 Whisper），验证产物集合、mov 时长、
alpha 内容、中间帧清理，以及「只出字幕时完全不碰 FIT、绝不产字幕图层 mov」。所有文件写在
tests/_tmp_e2e/，不碰用户的 图层 / 字幕 目录。

  PYTHONPATH=... python tests/_pipeline_modes_check.py
"""
from __future__ import annotations

import copy
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from PIL import Image                              # noqa: E402
from fit_overlay import pipeline                  # noqa: E402
from fit_overlay.ffutil import FFmpeg              # noqa: E402
from fit_overlay.layout_model import default_layout  # noqa: E402
from fit_overlay.subtitles import Segment          # noqa: E402

ROOT = PROJECT / "tests" / "_tmp_e2e"
DUR = 6.0
FAILS: list = []


def check(cond, msg):
    if not cond:
        FAILS.append(msg)
    print(f"  {'OK  ' if cond else 'FAIL'} {msg}")


def fake_transcribe(video, prefix, **kw):
    """伪造 Whisper 结果：两条字幕，分别在 1~3s 与 4~5.5s。

    与真实 transcribe 一致：默认只写 SRT，need_ass=True 才额外写 ASS。
    """
    srt = Path(str(prefix) + ".srt")
    srt.parent.mkdir(parents=True, exist_ok=True)
    srt.write_text("1\n00:00:01,000 --> 00:00:03,000\n今天跑了十公里\n\n",
                   encoding="utf-8-sig")
    ass = None
    if kw.get("need_ass"):
        ass = Path(str(prefix) + ".ass")
        ass.write_text("[Script Info]\n", encoding="utf-8")
    return srt, ass, [Segment(1.0, 3.0, "今天跑了十公里，配速五分半"),
                      Segment(4.0, 5.5, "心率一百五十")]


def alpha_stat(ff, mov, t, tag):
    png = ROOT / f"probe_{tag}_{str(t).replace('.', '_')}.png"
    r = ff.run(["-y", "-hide_banner", "-loglevel", "error", "-ss", str(t),
                "-i", str(mov), "-frames:v", "1", "-pix_fmt", "rgba", str(png)])
    if r.returncode != 0 or not png.exists():
        return -1, -1
    a = Image.open(png).convert("RGBA").getchannel("A")
    lo, hi = a.getextrema()
    count = _nonzero(a)
    png.unlink(missing_ok=True)
    return hi, count


def _nonzero(a):
    data = (a.get_flattened_data() if hasattr(a, "get_flattened_data")
            else a.getdata())
    return sum(1 for v in data if v > 0)


def run_case(ff, video, layout, tag, extra):
    opts = {
        "fps": 1.0, "codec": "qtrle", "clean_frames": True,
        "single_layer": True, "write_notes": False, "preview_clip": False,
        "do_composite": False, "numbered": False, "out_fps": 0.0,
        "strict": True, "grace": 1.0, "out_stem": tag,
        "do_overlay": False, "do_progress": False, "do_subs": False,
    }
    opts.update(extra)
    fit = extra.get("fit") or ROOT / "这不存在的.fit"
    logs = []
    out = pipeline.run_pipeline(
        ROOT, video, fit, copy.deepcopy(layout), opts,
        log=lambda m: logs.append(m),
        prog=lambda f, t: None, should_stop=lambda: False)
    print(f"\n[{tag}] 产物 = {[Path(v).name for k, v in out.items() if k in ('overlay', 'progress', 'srt')]}")
    print("  日志尾：" + " | ".join(logs[-2:]))
    return out, logs


def main():
    if ROOT.exists():
        shutil.rmtree(ROOT)
    ROOT.mkdir(parents=True)
    ff = FFmpeg()
    video = ROOT / "clip.mp4"
    r = ff.run(["-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", f"testsrc=size=640x360:rate=25:duration={DUR:g}",
                "-f", "lavfi", "-i", "anullsrc=channel_layout=mono:sample_rate=16000",
                "-t", f"{DUR:g}", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-shortest", str(video)])
    if r.returncode != 0 or not video.exists():
        print("生成测试视频失败：" + (r.stderr or "")[-1000:])
        return 1
    print(f"测试视频：{ff.probe(video)}")

    layout = default_layout()
    layout["paths"] = {"root": str(ROOT), "video": ".", "data": ".",
                       "layers": "L", "subs": "S", "assets": "A"}
    pipeline.transcribe = fake_transcribe

    # A) 只要字幕 SRT：不能有任何 mov，也不能读 FIT
    a, la = run_case(ff, video, layout, "A", {"do_subs": True})
    check("srt" in a and not any(k in a for k in ("overlay", "progress", "subs_layer")),
          "A 只有 SRT，没有多余 mov")
    check(any("跳过 FIT" in m for m in la), "A 跳过了 FIT 读取 / 对齐")
    check(not list((ROOT / "L").glob("*.mov")), "A 图层目录为空")
    check(not list((ROOT / "S").glob("*.ass")) and "ass" not in a,
          "A 字幕只产出一个 SRT（不再多出 .ass）")

    # B) 回归：旧版 layout / 旧调用方即使写了 subs_layer=True，也只出 SRT
    layout["subtitles"]["layer"] = {"enabled": True}
    layout["output"].setdefault("generate", {})["subs_layer"] = True
    b, lb = run_case(ff, video, layout, "B",
                     {"do_subs": True, "subs_layer": True})
    layout["subtitles"].pop("layer", None)
    layout["output"]["generate"].pop("subs_layer", None)
    check("srt" in b and "subs_layer" not in b,
          "B 只有 SRT，旧字幕图层开关被忽略")
    check(not any("字幕图层" in m for m in lb), "B 日志里没有字幕图层阶段")
    check(not list((ROOT / "L").glob("*_subs.mov")),
          "B 图层目录没有 _subs.mov")
    check(not list((ROOT / "L").glob("*_subs_frames")),
          "B 没有字幕中间帧目录")

    # C) 只要进度条图层：落到「图层/进度条/」子目录，不占数据图层的文件名
    c, lc = run_case(ff, video, layout, "C", {"do_progress": True})
    check("progress" in c and "overlay" not in c, "C 只产出一个进度条图层")
    check(bool(c.get("progress")) and Path(c["progress"]).parent.name == "进度条",
          f"C 进度条落在「图层/进度条」（{c.get('progress')}）")
    check(not list((ROOT / "L").glob("C.mov")) and not list((ROOT / "L").glob("C_*.mov")),
          "C 没有占用数据图层文件名 图层/C.mov")
    check(any("仅进度条" in m and "进度条" in m for m in lc), "C 走的是仅进度条分支")
    if c.get("progress"):
        d = ff.probe(c["progress"]).duration
        check(abs(d - DUR) < 0.12, f"C 时长 {d:.3f}s ≈ {DUR:.1f}s")
        hi, n = alpha_stat(ff, c["progress"], 3.0, "C3")
        check(n > 100, f"C 进度条有可见像素（{n}）")

    # D) 只要数据挂件但没有 FIT：全透明 mov
    d_out, ld = run_case(ff, video, layout, "D", {"do_overlay": True})
    check(d_out.get("empty") is True, "D 输出全透明图层")
    if d_out.get("overlay"):
        hi, n = alpha_stat(ff, d_out["overlay"], 3.0, "D3")
        check(n == 0, f"D 画面全透明（{n} 个非透明像素）")

    # E) 回归：默认模式（数据挂件 + 进度条合并进唯一 mov），带真实 FIT
    sys.path.insert(0, str(PROJECT / "tests"))
    from make_test_fit import write_fit
    fit = ROOT / "run.fit"
    write_fit(str(fit), 60,
              start_dt=datetime.now(timezone(timedelta(hours=8)))
              - timedelta(seconds=30))
    e, le = run_case(ff, video, layout, "E",
                     {"do_overlay": True, "do_progress": True,
                      "offset": 0.0, "fit": fit,
                      "weather_network": False})
    check("overlay" in e and "progress" not in e, "E 默认只产出一个合并 mov")
    if e.get("overlay"):
        d = ff.probe(e["overlay"]).duration
        check(abs(d - DUR) < 0.12, f"E 时长 {d:.3f}s ≈ {DUR:.1f}s")
        hi, n = alpha_stat(ff, e["overlay"], 3.0, "E3")
        check(n > 200, f"E 数据挂件 + 进度条都画上了（{n} 像素）")

    # C2) 关键回归：同一片段先出数据图层、再单出进度条，两者互不顶替
    ov_path = Path(e["overlay"]) if e.get("overlay") else None
    size_before = ov_path.stat().st_size if ov_path else 0
    c2, lc2 = run_case(ff, video, layout, "E", {"do_progress": True})
    check(bool(ov_path) and ov_path.stat().st_size == size_before,
          f"C2 单出进度条后数据图层 {ov_path.name if ov_path else '-'} 未被顶替")
    check(bool(c2.get("progress")) and (ROOT / "L" / "进度条" / "E_progress.mov").exists(),
          "C2 进度条另存 图层/进度条/E_progress.mov")

    # C3) 取消「只输出一个透明 mov」：数据图层 + 独立进度条图层同时存在
    c3, lc3 = run_case(ff, video, layout, "I",
                       {"do_overlay": True, "do_progress": True,
                        "single_layer": False, "fit": fit, "offset": 0.0,
                        "weather_network": False})
    check(bool(c3.get("overlay")) and bool(c3.get("progress")),
          "C3 数据图层与进度条图层各出一份")
    check(Path(c3.get("progress", "")).parent.name == "进度条"
          and Path(c3.get("overlay", "")).parent == ROOT / "L",
          "C3 两者目录分开（图层/ 与 图层/进度条/）")

    # G) 事件日期·天气挂件：离线手动覆盖也要画出真实日期 + 天气
    ev_lay = copy.deepcopy(layout)
    ev_lay["widgets"] = [w for w in ev_lay["widgets"]
                         if w.get("type") == "event"]
    ev_lay["weather"] = {
        "auto": False, "time_source": "fit",
        "manual": {"desc": "晴", "icon": "sun", "temp": "21",
                   "wind": "8", "humidity": "55", "place": "虎溪"},
    }
    # fps=10 → 60 帧，强制走 mp_render 的 spawn 并行路径，验证 event 能随
    # layout 序列化到渲染子进程（子进程不联网、不重复查询天气）
    g, lg = run_case(ff, video, ev_lay, "G",
                     {"do_overlay": True, "offset": 0.0, "fit": fit,
                      "weather_network": False, "fps": 10.0})
    check(any("[事件]" in m and "21°C" in m for m in lg),
          "G 日志里有真实事件日期与手动天气")
    check(any("FIT GPS" in m for m in lg), "G 事件时刻来自 FIT GPS 授时")
    if g.get("overlay"):
        hi, n = alpha_stat(ff, g["overlay"], 3.0, "G3")
        check(n > 100, f"G 事件卡片画进了透明图层（{n} 像素）")
    check(not (ROOT / "layout.json").exists(),
          "G 没有把运行时事件数据写进 layout.json")

    # F) 回归：批量只出字幕（两个片段，第二个没有 FIT）
    tasks = [{"video": video, "fit": fit, "number": "01"},
             {"video": video, "fit": None, "number": "02"}]
    batch_opts = {
        "fps": 1.0, "codec": "qtrle", "clean_frames": True,
        "single_layer": True, "write_notes": False, "preview_clip": False,
        "do_composite": False, "out_fps": 0.0, "strict": True, "grace": 1.0,
        "do_overlay": False, "do_progress": False, "do_subs": True,
        "offset": 0.0,
    }
    res = pipeline.run_batch(ROOT, tasks, copy.deepcopy(layout), batch_opts,
                             log=lambda m: None, prog=lambda f, t: None,
                             should_stop=lambda: False)
    print(f"\n[F] 批量 {res['ok']}/{res['total']}")
    check(res["ok"] == 2, "F 两个片段都成功（无 FIT 的也照常出字幕）")
    check((ROOT / "S" / "01.srt").exists() and (ROOT / "S" / "02.srt").exists(),
          "F 两个 SRT 都在")
    check(not list((ROOT / "L").glob("01.mov")), "F 没有多产空图层 mov")
    check(not list((ROOT / "S").glob("*.ass")), "F 批量也只出 SRT（无 .ass）")

    # H) 例外：勾选「合成并烧录字幕」时才额外写 ASS（内部烧录用）
    h, lh = run_case(ff, video, layout, "H",
                     {"do_subs": True, "burn_subs": True,
                      "do_overlay": True, "do_composite": True, "fit": fit,
                      "offset": 0.0, "fps": 1.0})
    check(h.get("ass") is not None and Path(h["ass"]).exists(),
          "H 烧录时仍会生成 ASS（仅内部用）")
    check("srt" in h, "H 主字幕仍是 SRT")
    check(any("\u00b7 \u70e7\u5f55\u5b57\u5e55" in m for m in lh),
          "H 日志标明烧录字幕")

    print("\n失败项：" + ("、".join(FAILS) if FAILS else "无"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
