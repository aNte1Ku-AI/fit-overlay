"""fit-overlay CLI。

子命令：
  fit        解析 FIT/GPX（跑步 / 徒步 / 骑行）并打印摘要
  align      计算视频↔数据时间轴偏移（可生成校验帧）
  overlay    渲染运动数据透明图层（PNG 序列 → alpha 视频）
  subs       语音识别生成字幕（默认只出一个 SRT）
  progress   生成自定义视频进度条图层
  composite  视频 + 图层合成
  all        一键全流程
"""
from __future__ import annotations

import argparse
import getpass
import json
import shutil
import sys
import time
from pathlib import Path

from . import __version__
from .aligner import align, verify_preview
from .composite import composite, pick_encoder
from .ffutil import FFmpeg, VIDEO_EXTS
from .fit_reader import RunData, read_run
from .layout_model import sport_profile
from .overlay_renderer import OverlayRenderer
from .progressbar import ProgressBarRenderer
from .subtitles import transcribe

_DIRS = {"video": "视频", "data": "数据", "layer": "图层", "out": "素材"}
#: main() 载入 layout 后填充；layout["paths"] 配置素材根目录
_PATHS = None


def _load_layout(path: str | None, project: Path) -> dict:
    if path:
        p = Path(path)
    else:
        p = project / "layout.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def _resolve(project: Path, kind: str, name: str) -> Path:
    """把用户给的文件名落到 视频/数据/图层/素材 目录下（绝对路径除外）。

    已存在的相对路径（如 数据/x.fit）直接使用；裸文件名则在对应目录查找。
    """
    p = Path(name)
    if p.is_absolute():
        return p
    cand = project / p
    if cand.exists():
        return cand
    if _PATHS:
        key = {"video": "video", "data": "data", "layer": "layers",
               "subs": "subs", "out": "assets"}[kind]
        for d in _PATHS.values():
            c = d / name
            if c.exists():
                return c
        return _PATHS[key] / name
    for d in _DIRS.values():
        c = project / d / name
        if c.exists():
            return c
    return project / _DIRS[kind] / name


def _out_path(project: Path, kind: str, name: str) -> Path:
    p = Path(name)
    if p.is_absolute():
        return p
    if _PATHS:
        key = {"video": "video", "data": "data", "layer": "layers",
               "subs": "subs", "out": "assets"}[kind]
        d = _PATHS[key]
    else:
        d = project / _DIRS[kind if kind != "subs" else "layer"]
    d.mkdir(parents=True, exist_ok=True)
    return d / name


def _clean_frames(frames_dir: Path):
    """删除中间 PNG 帧（用户显式要求时才执行）。"""
    files = sorted(frames_dir.glob("*.png"))
    for f in files:
        f.unlink()
    if frames_dir.exists() and not any(frames_dir.iterdir()):
        frames_dir.rmdir()
    print(f"[清理] 已删除 {len(files)} 个中间帧")


# ------------------------------------------------------------------ 子命令
def cmd_gui(args, project, layout, ff):
    """优先 Qt 界面；PySide6 不可用时回退 tkinter。"""
    try:
        from .qtui import main as qt_main
        return qt_main(project)
    except ImportError:
        from .gui import main as gui_main
        return gui_main(project)


def cmd_shortcut(args, project, layout, ff):
    """在桌面创建启动图形界面的快捷方式（Windows）。"""
    from .shortcut import create_shortcut
    out = create_shortcut(project, lnk=args.lnk, name=args.name)
    print(f"[快捷方式] 已创建：{out}")
    print("  双击即可打开图形界面（无命令行黑窗口）")
    return 0


def cmd_fit(args, project, layout, ff):
    run = read_run(_resolve(project, "data", args.file))
    prof = sport_profile(run.sport)
    print(f"\n===== {run.source} =====")
    print(f"运动类型   : {prof['label']}（{run.sport}"
          f"{'/' + run.sub_sport if run.sub_sport else ''}，"
          f"{'文件标注' if run.sport_source == 'meta' else '按速度推断'}）")
    print(f"起点时间   : {run.start_time}")
    print(f"总时长     : {RunData.fmt_time(run.total_time)}")
    print(f"总距离     : {run.total_distance / 1000:.2f} km")
    if run.sport == "cycling":
        print(f"平均速度   : {run.avg_speed_kmh:.1f} km/h")
    else:
        print(f"平均配速   : {RunData.fmt_pace(run.avg_speed)} /km")
    print(f"平均心率   : {run.avg_hr:.0f} bpm   最高 {run.max_hr:.0f} bpm")
    print(f"累计爬升   : {run.ascent_at(run.total_time):.0f} m")
    if run.has_power:
        print(f"平均功率   : {run.avg_power:.0f} W   最高 {run.max_power:.0f} W")
    print(f"记录数     : {len(run.samples)}")
    print(f"分段({prof['lap_noun']})  : {len(run.laps) if run.laps else 1}")
    if run.bounds:
        print(f"GPS 范围   : lat {run.bounds[0]:.5f}~{run.bounds[1]:.5f}  "
              f"lon {run.bounds[2]:.5f}~{run.bounds[3]:.5f}")
    return 0


def _align_common(args, project, layout, ff):
    run = read_run(_resolve(project, "data", args.fit))
    meta = ff.probe(_resolve(project, "video", args.video))
    al = align(args.video, run, offset=args.offset, meta=meta)
    return run, meta, al


def cmd_align(args, project, layout, ff):
    run, meta, al = _align_common(args, project, layout, ff)
    print(f"\n视频      : {meta.path}")
    print(f"时长      : {meta.duration:.1f}s  分辨率 {meta.width}x{meta.height}  "
          f"{meta.fps:g}fps")
    print(f"创建时间  : {meta.creation_time}")
    print(f"FIT 起点  : {run.start_time}")
    print(f"对齐结果  : {al.describe()}")
    print(f"→ 视频第 0 秒 = 跑步第 {-al.offset:+.1f} 秒；"
          f"视频第 {meta.duration:.0f} 秒 = 跑步第 {meta.duration - al.offset:.0f} 秒"
          f"（全程 {run.total_time:.0f}s）")
    if args.preview is not None:
        out = _out_path(project, "layer",
                        f"align_check_{Path(args.video).stem}_{args.preview:g}s.png")
        verify_preview(meta.path, run, al.offset, args.preview, str(out))
        print(f"校验图    : {out}")
    return 0


def cmd_overlay(args, project, layout, ff):
    run = read_run(_resolve(project, "data", args.fit))
    meta = ff.probe(_resolve(project, "video", args.video))
    al = align(args.video, run, offset=args.offset, meta=meta)
    fps = args.fps or float(layout.get("fps", 1))

    stem = Path(args.video).stem
    frames_dir = Path(args.frames_dir) if args.frames_dir else \
        _out_path(project, "layer", f"{stem}_frames")
    out = _out_path(project, "layer", args.out or f"{stem}_overlay.mov")

    print(f"[图层] 对齐 offset={al.offset:+.1f}s  渲染 {fps:g}fps  "
          f"画布 {meta.width}x{meta.height}  时长 {meta.duration:.0f}s")
    renderer = OverlayRenderer(run, layout, canvas=(meta.width, meta.height),
                               video_time=meta.creation_time)
    t0 = time.time()
    n = renderer.render_sequence(0.0, meta.duration, fps, frames_dir,
                                 progress_cb=_prog("渲染帧"), t_offset=al.offset)
    print(f"[图层] {n} 帧，耗时 {time.time() - t0:.1f}s")

    ff.encode_alpha(frames_dir, n, out, fps=fps, codec=args.codec)
    print(f"[图层] 输出: {out}")
    if args.clean_frames:
        _clean_frames(frames_dir)
    return 0


def cmd_subs(args, project, layout, ff):
    sub_cfg = layout.get("subtitles") or {}
    video = _resolve(project, "video", args.video)
    stem = Path(args.video).stem
    prefix = _out_path(project, "layer", args.out_prefix or stem)
    print(f"[字幕] 视频 {video}")
    srt, ass, segs = transcribe(
        video, prefix,
        model=args.model or sub_cfg.get("model", "medium"),
        language=args.lang or sub_cfg.get("language", "zh"),
        shift=args.shift, ff=ff,
        initial_prompt=args.initial_prompt or sub_cfg.get("initial_prompt"),
        progress_cb=lambda m: print(f"[字幕] {m}"))
    print(f"[字幕] 共 {len(segs)} 条字幕")
    print(f"[字幕] 输出: {srt}" if srt is not None
          else "[字幕] 未识别到语音，未生成字幕文件")
    return 0


def cmd_progress(args, project, layout, ff):
    video = _resolve(project, "video", args.video)
    meta = ff.probe(video)
    run = None
    if args.fit:
        run = read_run(_resolve(project, "data", args.fit))
    layout = dict(layout)
    prog_cfg = dict(layout.get("progress") or {})
    if args.mode:
        prog_cfg["mode"] = args.mode
    if args.label:
        prog_cfg["label"] = args.label
    layout["progress"] = prog_cfg

    stem = Path(args.video).stem
    # 进度条单独放「图层/进度条/」子目录，避免和数据图层同名互相顶替
    frames_dir = _out_path(project, "layer", f"进度条/_{stem}_progress_frames")
    out = _out_path(project, "layer",
                    args.out or f"进度条/{stem}_progress.mov")

    print(f"[进度条] 模式 {prog_cfg.get('mode')}  时长 {meta.duration:.1f}s  "
          f"画布 {meta.width}x{meta.height}")
    r = ProgressBarRenderer(meta.duration, layout,
                            canvas=(meta.width, meta.height), run=run,
                            offset=args.offset)
    t0 = time.time()
    n = r.render_sequence(args.fps, frames_dir, progress_cb=_prog("渲染进度条"))
    print(f"[进度条] {n} 帧，耗时 {time.time() - t0:.1f}s")
    ff.encode_alpha(frames_dir, n, out, fps=args.fps)
    print(f"[进度条] 输出: {out}")
    if args.clean_frames:
        _clean_frames(frames_dir)
    return 0


def cmd_composite(args, project, layout, ff):
    video = _resolve(project, "video", args.video)
    layers = [_resolve(project, "layer", l) for l in args.layers]
    out = _out_path(project, "out", args.out)
    enc = pick_encoder(ff, args.encoder)
    print(f"[合成] 编码器 {enc}  图层 {len(layers)} 层")
    if args.burn_subs:
        print(f"[合成] 烧录字幕 {args.burn_subs}")
    composite(video, layers, out, burn_ass=args.burn_subs,
              encoder=args.encoder, cq=args.cq, ff=ff)
    print(f"[合成] 输出: {out}")
    return 0


def cmd_batch(args, project, layout, ff):
    """批量生成数字编号图层（默认一个 01.mov；字幕按需另出 01.srt）。

    用法示例：
        python -m fit_overlay batch                      # 视频目录×数据目录顺序配对
        python -m fit_overlay batch 01.MP4 02.MP4 --fits a.fit b.fit
        python -m fit_overlay batch --subs               # 顺便出字幕
    没有配到数据的片段 → 输出与原片等长的全透明图层。
    """
    from .pipeline import run_batch

    def _pick(files, exts, base_key):
        if files:
            return [_resolve(project, "video" if base_key == "video" else "data", f)
                    for f in files]
        d = (_PATHS or {}).get(base_key) or (project / _DIRS[
            "video" if base_key == "video" else "data"])
        return sorted(f for f in d.iterdir() if f.suffix.lower() in exts) \
            if d.is_dir() else []

    videos = _pick(args.videos, VIDEO_EXTS, "video")
    fits = _pick(args.fits, (".fit", ".gpx"), "data")
    if not videos:
        raise SystemExit("[batch] 没有找到视频")
    tasks = []
    for i, v in enumerate(videos):
        tasks.append({"video": v, "fit": fits[i] if i < len(fits) else None,
                      "number": f"{i + 1:02d}", "offset": args.offset})
    print(f"[batch] {len(tasks)} 条任务（{sum(1 for t in tasks if t['fit'])} 条有数据）")
    for t in tasks:
        print(f"  {t['number']}  {t['video'].name}"
              f"{' ← ' + t['fit'].name if t['fit'] else '（全透明）'}")
    opts = {
        "fps": args.fps or float(layout.get("fps", 1)),
        "codec": (layout.get("output") or {}).get("codec", "qtrle"),
        "clean_frames": bool(args.clean_frames
                             or (layout.get("output") or {}).get("clean_frames")),
        "do_overlay": True,
        "do_progress": bool((layout.get("progress") or {}).get("enabled", True)),
        "do_subs": bool(args.subs),
        "do_composite": False,
        "preview_clip": False,
        "offset": args.offset,
    }
    res = run_batch(project, tasks, layout, opts,
                    log=print,
                    prog=lambda f, t: print(f"\r[{f * 100:5.1f}%] {t:<40}",
                                            end="", flush=True),
                    should_stop=lambda: False,
                    on_task=lambda i, ok, m: print(
                        f"\n[{'✓' if ok else '✗' if ok is False else '·'}] "
                        f"{i + 1:02d} {m}"))
    print(f"\n[batch] 完成 {res['ok']}/{res['total']}")
    if res.get("note"):
        print(f"[batch] 编号对照表 → {res['note']}")
    return 0 if res["ok"] == res["total"] else 1


def cmd_all(args, project, layout, ff):
    run = read_run(_resolve(project, "data", args.fit))
    video = _resolve(project, "video", args.video)
    meta = ff.probe(video)
    al = align(video, run, offset=args.offset, meta=meta)
    fps = args.fps or float(layout.get("fps", 1))
    stem = Path(args.video).stem
    print(f"\n[all] 视频 {meta.width}x{meta.height} {meta.duration:.0f}s  "
          f"FIT {run.total_distance / 1000:.2f}km/{RunData.fmt_time(run.total_time)}")
    print(f"[all] {al.describe()}")

    layers: list[Path] = []

    # 1) 数据图层
    frames_dir = _out_path(project, "layer", f"{stem}_frames")
    overlay_mov = _out_path(project, "layer", f"{stem}_overlay.mov")
    renderer = OverlayRenderer(run, layout, canvas=(meta.width, meta.height),
                               video_time=meta.creation_time)
    t0 = time.time()
    n = renderer.render_sequence(0.0, meta.duration, fps, frames_dir,
                                 progress_cb=_prog("渲染数据图层"),
                                 t_offset=al.offset)
    ff.encode_alpha(frames_dir, n, overlay_mov, fps=fps)
    if args.clean_frames:
        _clean_frames(frames_dir)
    layers.append(overlay_mov)
    print(f"[all] 数据图层 {n} 帧 ({time.time() - t0:.1f}s) → {overlay_mov}")

    # 2) 字幕
    ass_path = None
    if args.subs:
        sub_cfg = layout.get("subtitles") or {}
        prefix = _out_path(project, "subs", stem)
        srt, ass, segs = transcribe(
            video, prefix,
            model=args.subs_model or sub_cfg.get("model", "medium"),
            language=args.lang or sub_cfg.get("language", "zh"),
            shift=args.subs_shift, ff=ff,
            initial_prompt=args.initial_prompt or sub_cfg.get("initial_prompt"),
            need_ass=not args.no_burn_subs,
            progress_cb=lambda m: print(f"[all] {m}"))
        ass_path = ass
        print(f"[all] 字幕 {len(segs)} 条 → {srt}" if srt is not None
              else "[all] 未识别到语音，未生成字幕文件")

    # 3) 进度条
    if args.progress:
        layout2 = dict(layout)
        prog_cfg = dict(layout2.get("progress") or {})
        prog_cfg["mode"] = args.progress_mode
        prog_cfg["label"] = args.progress_label
        layout2["progress"] = prog_cfg
        pframes = _out_path(project, "layer", f"进度条/_{stem}_progress_frames")
        pmov = _out_path(project, "layer", f"进度条/{stem}_progress.mov")
        pr = ProgressBarRenderer(meta.duration, layout2,
                                 canvas=(meta.width, meta.height), run=run,
                                 offset=al.offset)
        pn = pr.render_sequence(fps, pframes, progress_cb=_prog("渲染进度条"))
        ff.encode_alpha(pframes, pn, pmov, fps=fps)
        if args.clean_frames:
            _clean_frames(pframes)
        layers.append(pmov)
        print(f"[all] 进度条 {pn} 帧 ({args.progress_mode}) → {pmov}")

    if args.layer_only:
        print("[all] --layer-only：仅生成图层，跳过合成")
        return 0

    # 4) 合成
    out = _out_path(project, "out", args.out or f"{stem}_final.mp4")
    burn = None if args.no_burn_subs else ass_path
    enc = pick_encoder(ff, args.encoder)
    print(f"[all] 合成中（{enc}，{'烧录字幕' if burn else '不烧录字幕'}）…")
    composite(video, layers, out, burn_ass=burn, encoder=args.encoder,
              cq=args.cq, ff=ff)
    print(f"\n[all] 完成 → {out}")
    return 0


# ------------------------------------------------------------------ 工具
def cmd_garmin(args, project, layout, ff):
    """佳明账号：绑定 / 查看状态 / 解绑 / 按视频时间下载 FIT 到数据目录。"""
    from . import garmin_sync
    act = args.action
    if act == "status":
        ok, msg = garmin_sync.available()
        print("佳明依赖 : " + ("已安装" if ok else "未安装（" + msg.splitlines()[0] + "）"))
        acc = garmin_sync.load_account(project)
        if acc.get("bound"):
            print(f"绑定状态 : 已绑定 {acc.get('display_name') or acc['email']}"
                  f"（{acc.get('email', '')}，{'中国区' if acc.get('is_cn') else '国际区'}）")
        else:
            print("绑定状态 : 未绑定（在图形界面的「佳明账号…」里绑定）")
        print("自动下载 : " + ("开" if acc.get("auto_download", True) else "关"))
        cache = garmin_sync.cache_dir(project)
        n = len(list(cache.iterdir())) if cache.is_dir() else 0
        print(f"下载缓存 : {cache}（{n} 个文件，图形界面生成完成/启动时会自动清理）")
        return 0
    if act == "logout":
        garmin_sync.logout(project)
        removed = garmin_sync.clear_cache(project)
        print(f"[佳明] 已解绑并删除下载缓存 {len(removed)} 个文件")
        return 0
    if act == "login":
        email = args.email or input("佳明账号邮箱：").strip()
        pwd = getpass.getpass("佳明账号密码（不回显、不保存）：")
        res = garmin_sync.start_login(project, email, pwd, is_cn=bool(args.cn))
        if res.get("status") == "mfa":
            code = input("两步验证码：").strip()
            res = garmin_sync.finish_login(project, res.get("state"), code,
                                           email=email, is_cn=bool(args.cn))
        acc = res.get("account") or {}
        print(f"[佳明] 绑定成功：{acc.get('display_name') or acc.get('email')}"
              f"（{acc.get('email', '')}）")
        return 0
    if act == "fetch":
        vids = [Path(v) if Path(v).is_absolute() else _resolve(project, "video", v)
                for v in (args.videos or [])]
        if not vids:
            d = _PATHS["video"] if _PATHS else project / "视频"
            vids = sorted(p for p in d.iterdir()
                          if p.suffix.lower() in {e.lower() for e in VIDEO_EXTS}) \
                if d.is_dir() else []
        if not vids:
            print("[错误] 没有视频：请在命令后给视频文件，或把视频放进视频目录")
            return 1
        spans = []
        for v in vids:
            try:
                m = ff.probe(v)
            except Exception as e:  # noqa: BLE001
                print(f"[佳明] 视频探测失败 {v.name}：{e}")
                continue
            if m.creation_time is None:
                print(f"[佳明] {v.name} 没有可用拍摄时间，跳过")
                continue
            spans.append({"video": str(v),
                          "start": m.creation_time.timestamp(),
                          "duration": float(m.duration or 0)})
        recs = garmin_sync.fetch_fits(project, spans, log=print)
        dest = _PATHS["data"] if _PATHS else project / "数据"
        dest.mkdir(parents=True, exist_ok=True)
        moved = 0
        for r in recs:
            src = Path(r["path"])
            if src.exists():
                shutil.move(str(src), str(dest / src.name))
                print(f"[佳明] 已保存到数据目录：{dest / src.name}")
                moved += 1
        garmin_sync.clear_cache(project)
        print(f"[佳明] 完成：下载 {moved} 个 FIT → {dest}")
        return 0 if moved or not recs else 1
    return 2


def _prog(desc: str):
    """渲染进度回调：每约 5% 打印一次。"""
    state = {"last": -1, "n": None}

    def cb(done, total):
        state["n"] = total
        pct = int(done * 100 / max(1, total))
        if pct >= state["last"] + 5:
            state["last"] = pct
            print(f"  {desc}: {done}/{total} ({pct}%)", flush=True)

    return cb


# ------------------------------------------------------------------ 入口
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fit-overlay",
        description="运动视频数据叠加（跑步 / 徒步 / 骑行）：FIT/GPX 透明图层 / 时间轴对齐 / Whisper 字幕 / 自定义进度条")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--layout", help="layout.json 路径（默认 <项目>/layout.json）")
    p.add_argument("--project", default=".", help="项目根目录（默认当前目录）")
    p.add_argument("--ffmpeg", help="ffmpeg 可执行文件路径")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("gui", help="启动图形界面")
    sp.set_defaults(func=cmd_gui)

    sp = sub.add_parser("shortcut", help="在桌面创建图形界面快捷方式（Windows）")
    sp.add_argument("--lnk", help="快捷方式输出路径（默认 桌面\\fit-overlay.lnk）")
    sp.add_argument("--name", default="fit-overlay", help="快捷方式名称（默认 fit-overlay）")
    sp.set_defaults(func=cmd_shortcut)

    sp = sub.add_parser("fit", help="解析 FIT/GPX 并显示摘要")
    sp.add_argument("file", help="数据文件（数据/ 目录下或绝对路径）")
    sp.set_defaults(func=cmd_fit)

    sp = sub.add_parser("align", help="视频↔FIT 时间轴对齐")
    sp.add_argument("video")
    sp.add_argument("fit")
    sp.add_argument("--offset", type=float, default=None, help="手动指定偏移（秒）")
    sp.add_argument("--preview", type=float, default=None,
                    help="在视频该秒数处生成叠图校验帧")
    sp.set_defaults(func=cmd_align)

    sp = sub.add_parser("overlay", help="渲染运动数据透明图层（跑步/徒步/骑行）")
    sp.add_argument("video")
    sp.add_argument("fit")
    sp.add_argument("--offset", type=float, default=None)
    sp.add_argument("--fps", type=float, default=None, help="图层帧率（默认取 layout）")
    sp.add_argument("--out", help="输出 mov（默认 图层/<片名>_overlay.mov）")
    sp.add_argument("--frames-dir", help="PNG 帧目录")
    sp.add_argument("--codec", default="qtrle", help="qtrle/png")
    sp.add_argument("--clean-frames", action="store_true",
                    help="编码完成后删除中间 PNG 帧（默认保留）")
    sp.set_defaults(func=cmd_overlay)

    sp = sub.add_parser("subs", help="语音识别生成字幕")
    sp.add_argument("video")
    sp.add_argument("--model", default=None,
                    help="tiny/base/small/medium/large-v3（默认取 layout）")
    sp.add_argument("--lang", default=None)
    sp.add_argument("--shift", type=float, default=0.0, help="字幕整体平移（秒）")
    sp.add_argument("--out-prefix", help="输出前缀（默认 图层/<片名>）")
    sp.add_argument("--initial-prompt", default=None,
                    help="领域提示词，如：马拉松、跑步、配速、公里、心率")
    sp.set_defaults(func=cmd_subs)

    sp = sub.add_parser("progress", help="生成自定义视频进度条图层")
    sp.add_argument("video")
    sp.add_argument("--fit", help="提供 FIT 后支持距离模式")
    sp.add_argument("--offset", type=float, default=0.0)
    sp.add_argument("--mode", choices=["time", "distance", "percent"], default=None)
    sp.add_argument("--label",
                    choices=["distance", "time", "percent", "pace", "none"],
                    default=None)
    sp.add_argument("--fps", type=float, default=1.0)
    sp.add_argument("--out", help="输出 mov（默认 图层/进度条/<片名>_progress.mov）")
    sp.add_argument("--clean-frames", action="store_true")
    sp.set_defaults(func=cmd_progress)

    sp = sub.add_parser("composite", help="视频 + 透明图层合成")
    sp.add_argument("video")
    sp.add_argument("--layers", nargs="+", required=True, help="alpha 视频（按顺序叠加）")
    sp.add_argument("--out", required=True, help="输出（素材/ 目录下或绝对路径）")
    sp.add_argument("--burn-subs", help="烧录 ASS 字幕")
    sp.add_argument("--encoder", default="auto",
                    help="auto / h264_nvenc / h264_amf / h264_qsv / libx264 / av1_nvenc")
    sp.add_argument("--cq", type=int, default=23)
    sp.set_defaults(func=cmd_composite)

    sp = sub.add_parser("all", help="一键全流程")
    sp.add_argument("video")
    sp.add_argument("fit")
    sp.add_argument("--offset", type=float, default=None)
    sp.add_argument("--fps", type=float, default=None)
    sp.add_argument("--subs", action="store_true", help="生成并烧录字幕")
    sp.add_argument("--subs-model", default=None)
    sp.add_argument("--subs-shift", type=float, default=0.0)
    sp.add_argument("--lang", default=None)
    sp.add_argument("--initial-prompt", default=None)
    sp.add_argument("--no-burn-subs", action="store_true",
                    help="生成字幕但不烧录（仅输出 SRT）")
    sp.add_argument("--progress", action="store_true", help="附加进度条")
    sp.add_argument("--progress-mode", default="time",
                    choices=["time", "distance", "percent"])
    sp.add_argument("--progress-label", default="distance",
                    choices=["distance", "time", "percent", "pace", "none"])
    sp.add_argument("--encoder", default="auto")
    sp.add_argument("--cq", type=int, default=23)
    sp.add_argument("--out", help="输出（默认 素材/<片名>_final.mp4）")
    sp.add_argument("--layer-only", action="store_true", help="只出图层不合成")
    sp.add_argument("--clean-frames", action="store_true")
    sp.set_defaults(func=cmd_all)

    sp = sub.add_parser("batch", help="批量：把视频目录与数据目录按顺序配对，"
                        "每个片段输出数字编号的透明图层（01.mov）+ 可选字幕")
    sp.add_argument("videos", nargs="*",
                    help="视频文件（可多个；留空则取视频目录全部，按文件名排序）")
    sp.add_argument("--fits", nargs="*",
                    help="FIT/GPX 文件（可多个；留空则取数据目录全部并按顺序配对）")
    sp.add_argument("--offset", type=float, default=None,
                    help="统一偏移；留空则每对各自自动对齐")
    sp.add_argument("--fps", type=float, default=None)
    sp.add_argument("--subs", action="store_true", help="同时生成字幕")
    sp.add_argument("--clean-frames", action="store_true")
    sp.set_defaults(func=cmd_batch)

    sp = sub.add_parser("garmin", help="佳明账号：绑定 / 查看状态 / 解绑 / "
                        "按视频拍摄时间下载 FIT 到数据目录")
    sp.add_argument("action", choices=["login", "status", "logout", "fetch"])
    sp.add_argument("videos", nargs="*", help="fetch：视频文件（留空取视频目录全部）")
    sp.add_argument("--email", help="login：佳明账号邮箱")
    sp.add_argument("--cn", action="store_true",
                    help="login：中国区账号（connect.garmin.cn）")
    sp.set_defaults(func=cmd_garmin)
    return p


def main(argv=None):
    global _PATHS
    args = build_parser().parse_args(argv)
    project = Path(args.project).resolve()
    layout = _load_layout(args.layout, project)
    from .layout_model import resolve_paths
    _PATHS = resolve_paths(project, layout)
    ff = FFmpeg(args.ffmpeg)
    try:
        return args.func(args, project, layout, ff)
    except Exception as e:
        print(f"\n[错误] {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
