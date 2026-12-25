"""一键流水线：渲染透明图层 + 字幕，最终合成交给剪映专业版。

默认交付极简（只留一个透明图层视频）：
  · 图层/<片名>.mov        唯一透明图层（数据挂件 + 进度条已合并）
  · 图层/进度条/<片名>.mov   单独的进度条图层（不与数据图层同名，互不顶替）
  · 字幕/<片名>.srt        可选字幕文件（SRT 带 BOM，剪映「文本→导入字幕」不乱码）
字幕只输出 SRT 文件，不生成字幕透明图层 mov（2026-11-14 用户明确不要）。
「生成内容」支持任意组合：只出字幕、只出进度条、只出数据挂件都可以，
不勾的图层不会生成空文件；只出字幕时连 FIT 读取/对齐都跳过。
中间 PNG 帧编码完自动清理；默认不写任何说明文件 / 编号对照表 / 预览片。
本模块默认不输出完整成品视频（composite 默认关闭）。
"""
from __future__ import annotations

import copy
import math
import shutil
import time
from pathlib import Path

from .aligner import align
from .composite import composite, pick_encoder
from .ffutil import FFmpeg
from .fit_reader import read_run
from .layout_model import resolve_paths
from .mp_render import render_overlay_parallel
from .overlay_renderer import OverlayRenderer  # noqa: F401 (保持对外 API)
from .progressbar import ProgressBarRenderer
from .subtitles import transcribe

#: 剪映专业版导入提示（写进交付清单）
JIANYING_TIPS = """\
剪映专业版导入步骤
────────────────────────────────────
1) 新建草稿，把原始视频拖到主轨道（第 1 轨）。
2) 把透明图层 {overlay} 拖到上方轨道，拉到与主轨同长、起点对齐。
   数据挂件与进度条已合并进这一个 mov；图层自带 alpha 通道，
   直接叠在画面上，不需要抠像/混合模式。
   若这次是单独出的进度条图层（{progress}），把它放到再上面一条轨道，起点同样对齐。
   若剪映把某条图层识别成不透明黑底，改输出编码为 prores4444 再导一次。
3) {subs_step}
4) 时间轴对齐：本次 offset = {offset:.2f}s（run_time = video_time − offset，
   offset = FIT 起点 − 视频拍摄起点）。
   图层已按该偏移渲染，只要图层与主视频起点对齐即可，不要再手动挪动。
5) 导出：分辨率/帧率/码率按你的成片设置即可。
"""


def write_delivery_note(path: Path, stem: str, out: dict, offset: float) -> Path:
    """写一份「交付清单 + 剪映导入步骤」文本到素材目录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"交付清单 · {stem}", ""]
    if out.get("overlay"):
        lines.append(f"数据图层（透明 mov）：{out['overlay']}")
    if out.get("progress"):
        lines.append(f"进度条图层（透明 mov）：{out['progress']}")
    if out.get("srt"):
        lines.append(f"字幕 SRT（剪映导入）：{out['srt']}")
    if out.get("ass"):
        lines.append(f"字幕 ASS（高级用法）：{out['ass']}")
    if out.get("preview"):
        lines.append(f"校对预览片（短，非成品）：{out['preview']}")
    if out.get("video"):
        lines.append(f"成品视频：{out['video']}")
    subs_step = (f"字幕：剪映 → 文本 → 导入字幕 → 选 {out['srt']}（已带 BOM，不会乱码）。"
                 if out.get("srt") else
                 "字幕：本次未识别到语音，未生成字幕文件（无空 SRT）。")
    lines += ["", JIANYING_TIPS.format(
        overlay=out.get("overlay", "（未生成）"),
        progress=out.get("progress", "（未生成）"),
        subs_step=subs_step,
        offset=offset)]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _clean_frames(frames_dir: Path, log=None) -> int:
    """编码后清理中间 PNG 帧；个别文件被占用也不影响交付。"""
    n, busy = 0, 0
    for f in frames_dir.glob("*.png"):
        try:
            f.unlink()
            n += 1
        except OSError:
            busy += 1
    try:
        if frames_dir.exists() and not any(frames_dir.iterdir()):
            frames_dir.rmdir()
    except OSError:
        pass
    if log:
        log(f"[清理] 中间帧 {n} 张"
            + (f"（{busy} 张被占用，已跳过）" if busy else ""))
    return n


def layer_names(paths: dict, stem: str, numbered: bool = False) -> dict:
    """产物命名。批量模式（numbered）用短数字编号，避免文件名过长。

      编号模式： 图层/01.mov  图层/进度条/01.mov  字幕/01.srt
      普通模式： 图层/<片名>_overlay.mov / 图层/进度条/<片名>_progress.mov / 字幕/<片名>.srt

    进度条单独输出时一律落到「图层/进度条/」子目录：它和数据图层是两个独立图层
    （剪映里分别放两条轨道），同名会互相顶替，绝不能共用一个文件名。
    """
    pdir = paths["layers"] / "进度条"
    if numbered:
        return {
            "overlay": paths["layers"] / f"{stem}.mov",
            "progress": pdir / f"{stem}.mov",
            "subs": paths["subs"] / stem,
            "preview": paths["assets"] / f"{stem}_预览.mp4",
            "frames": paths["layers"] / f"_{stem}_frames",
            "pframes": pdir / f"_{stem}_frames",
            "note": paths["assets"] / f"{stem}_说明.txt",
        }
    return {
        "overlay": paths["layers"] / f"{stem}_overlay.mov",
        "progress": pdir / f"{stem}_progress.mov",
        "subs": paths["subs"] / stem,
        "preview": paths["assets"] / f"{stem}_预览.mp4",
        "frames": paths["layers"] / f"{stem}_frames",
        "pframes": pdir / f"_{stem}_progress_frames",
        "note": paths["assets"] / f"{stem}_剪映导入说明.txt",
    }


def estimate_frame_bytes(canvas: tuple | None, n_frames: int) -> int:
    """估算 n 帧透明 PNG 中间帧的峰值磁盘占用（偏保守）。

    实测透明底的数据挂件 PNG 压缩率很高，但不同画布/挂件数量差别大；
    这里按「每像素 0.35 字节、每帧至少 60KB」估算，用来提前拦住
    「与视频一致 30/60 fps」把磁盘写满的情况。
    """
    w = int(canvas[0]) if canvas and len(canvas) >= 2 and canvas[0] else 1920
    h = int(canvas[1]) if canvas and len(canvas) >= 2 and canvas[1] else 1080
    per = max(60_000, int(abs(w) * abs(h) * 0.35))
    return int(max(0, n_frames)) * per


def run_pipeline(project: str | Path, video: str | Path, fit: str | Path | None,
                 layout: dict, opts: dict, log, prog, should_stop) -> dict:
    """执行流水线。opts 见 GUI 采集；返回产物路径字典。

    fit 可以为空：表示该片段没有 FIT 数据。此时日期时间 / 事件等
    只依赖视频拍摄时刻的挂件仍会正常渲染（时刻来自视频 creation_time），
    数据挂件自动隐藏；只有视频也没有任何时间信息时才输出全透明图层
    （字幕等仍正常生成）。
    """
    project = Path(project)
    video = Path(video)
    fit = Path(fit) if fit else None
    # 下面会往 layout 写运行时开关 / 事件信息，避免污染调用方（批量任务复用同一份）
    layout = copy.deepcopy(layout)
    ff = FFmpeg()
    out: dict = {}

    fps = float(opts.get("fps", layout.get("fps", 1)))
    codec = opts.get("codec", (layout.get("output") or {}).get("codec", "qtrle"))
    _out_cfg = layout.get("output") or {}
    clean = bool(opts.get("clean_frames", _out_cfg.get("clean_frames", True)))
    write_notes = bool(opts.get("write_notes", _out_cfg.get("write_notes", False)))
    # 默认：进度条直接画进数据图层帧 → 整个任务只产出一个透明 mov
    single_layer = bool(opts.get("single_layer",
                                 _out_cfg.get("single_layer", True)))
    if opts.get("separate_progress"):
        single_layer = False
    do_overlay = bool(opts.get("do_overlay", True))
    do_progress = bool(opts.get("do_progress",
                                (layout.get("progress") or {}).get("enabled", True)))
    sub_cfg = layout.get("subtitles") or {}
    do_subs = bool(opts.get("do_subs", sub_cfg.get("enabled", False)))
    # 字幕透明图层已下线：即使旧 layout.json / 旧调用方传了 subs_layer，
    # 也一律忽略，字幕只交付 SRT 文件。
    subs_shift = float(opts.get("subs_shift", sub_cfg.get("audio_delay", 0.0)))
    # 只有数据挂件 / 进度条需要 FIT；只做字幕时连读取/对齐都跳过，
    # 这样即使任务表里 FIT 配错或压根没有，也不会挡住纯字幕转写。
    need_run = bool(do_overlay or do_progress)
    # 最终合成在剪映里做，这里默认关；只保留可选的短预览片用于校对
    do_composite = bool(opts.get("do_composite",
                                 (layout.get("output") or {}).get("composite", False)))
    # 把开关同步进 layout，渲染器据此决定是否内联画进度条
    layout.setdefault("output", {})["single_layer"] = single_layer
    layout.setdefault("progress", {})["enabled"] = do_progress
    want_preview = bool(opts.get("preview_clip",
                                 (layout.get("output") or {}).get("preview_clip", False)))
    preview_sec = float(opts.get("preview_seconds",
                                 (layout.get("output") or {}).get("preview_seconds", 20)))
    burn_subs = bool(opts.get("burn_subs", sub_cfg.get("burn", True))) and do_subs
    encoder = opts.get("encoder", (layout.get("output") or {}).get("encoder", "auto"))
    cq = int(opts.get("cq", (layout.get("output") or {}).get("cq", 23)))
    out_fps = float(opts.get("out_fps", (layout.get("output") or {}).get("out_fps", 0)) or 0)
    offset = opts.get("offset")          # None → 自动
    out_name = opts.get("out_name") or f"{video.stem}_final.mp4"
    # 批量模式：数字编号命名（01 / 02 …），文件名尽量短
    numbered = bool(opts.get("numbered", False))
    out_stem = opts.get("out_stem") or (None if numbered else video.stem)
    if numbered and not out_stem:
        out_stem = video.stem
    # 严格模式：没有 FIT 数据的时间段输出全透明（默认开启）
    strict = bool(opts.get("strict",
                           (layout.get("output") or {}).get("strict_data", True)))
    grace = float(opts.get("grace", (layout.get("output") or {}).get("grace", 1.0)))
    # 只有真正要出成品时才启用（预览片不烧字幕，避免与剪映里的字幕重复）
    burn_in_full = burn_subs and do_composite

    log("[读取] 解析视频信息…")
    meta = ff.probe(video)
    dso = meta.duration
    run = read_run(fit) if (need_run and fit and fit.exists()) else None
    if need_run and fit and fit.exists():
        log(f"[读取] FIT/GPX：{fit.name}")
    elif not need_run:
        log("[信息] 本次不需要 FIT 数据，跳过 FIT 读取与时间轴对齐")
    if run is not None:
        al = align(str(video), run, offset=offset, meta=meta)
        log(f"[对齐] {al.describe()}")
        log(f"[信息] 视频 {meta.width}x{meta.height} {meta.duration:.0f}s · "
            f"数据 {run.total_distance / 1000:.2f}km / "
            f"{run.fmt_time(run.total_time)} · {len(run.laps)} 组")
        # 防呆：视频「拍摄区段」与 FIT「记录区段」必须真有重合，否则大概率是
        # 配错了 FIT 文件（曾出现 10-22 视频配到 10-29 记录的事故）。
        # 判据只看两个区段是否重合，绝不看「FIT 起点 − 视频起点」相差多少：
        # 分段录像的拍摄起点可能比开表晚几十分钟，但整段仍落在记录区段里。
        r0 = al.offset
        r1 = al.offset + float(run.total_time or 0.0)
        cov = min(dso, r1) - max(0.0, r0)
        if cov <= 0.0:
            raise RuntimeError(
                f"FIT 记录区段与视频拍摄区段完全不重合（offset={al.offset:+.0f}s）："
                f"疑似配错了数据文件，请检查任务配对。"
                f"记录区段相对视频 [{r0:+.0f}s, {r1:+.0f}s]，视频时长 {dso:.0f}s")
        if abs(al.offset) > 86400:
            # 起点差很大也可能是超长记录 / 分段录像，只要区段有重合就不拦
            log(f"[提示] 两个起点相差 {abs(al.offset) / 86400:.1f} 天，但时间区段"
                f"仍有 {cov:.0f}s 重合，按区段配对继续渲染")
        if cov < dso * 0.3:
            log(f"[提示] 数据仅覆盖视频开头 {cov:.0f}s / {dso:.0f}s，"
                "若不符合预期请检查配对或 offset")
        elif strict and cov < dso * 0.995:
            log(f"[提示] 数据覆盖 {cov:.0f}s / 视频 {dso:.0f}s"
                f"（多出的部分输出为全透明）")
    else:
        offset = float(offset or 0.0)
        al = None
        if not (fit and fit.exists()):
            log("[信息] 该片段没有 FIT/GPX 数据"
                + (" → 数据图层输出为全透明" if (do_overlay or do_progress) else "")
                + "，其余产物（字幕等）照常生成")

    # 输出目录（按 layout["paths"] 解析：默认在项目目录的 图层/字幕 下）
    paths = resolve_paths(project, layout)
    for key in ("layers", "subs", "assets"):
        paths[key].mkdir(parents=True, exist_ok=True)
    log(f"[目录] 图层 → {paths['layers']} · 字幕 → {paths['subs']} · 素材 → {paths['assets']}")

    names = layer_names(paths, out_stem or video.stem, numbered)
    stem = out_stem or video.stem
    off = al.offset if al is not None else float(offset or 0.0)
    dso = float(meta.duration)
    layers: list[Path] = []

    # 磁盘空间自检：高帧率（「与视频一致」等）会渲染大量 PNG 中间帧，
    # 编码完才会清理，渲染期间必须能同时放下全部帧——提前拦住撑爆磁盘。
    want_frames = bool(do_overlay or do_progress)
    if want_frames and fps > 0 and dso > 0:
        n_est = int(math.ceil(dso * fps))
        need = estimate_frame_bytes((meta.width, meta.height), n_est)
        try:
            free = int(shutil.disk_usage(str(paths["layers"])).free)
        except OSError:
            free = 0
        if free > 0:
            if need > free * 0.9:
                raise RuntimeError(
                    f"中间帧约需 {need / 2**30:.1f} GB 磁盘空间（{n_est} 帧），"
                    f"但输出盘仅剩 {free / 2**30:.1f} GB，已停止渲染。\n"
                    "把「图层帧率」改为 1 fps（默认）或 2 fps，或清理磁盘后再试。")
            if need > free * 0.5:
                log(f"[提示] 中间帧约需 {need / 2**30:.1f} GB（{n_est} 帧），"
                    f"输出盘剩余 {free / 2**30:.1f} GB，注意磁盘空间")

    # 真实事件日期 + 当时当地天气：整个任务只解析一次，注入 layout 后随帧
    # payload 传给所有渲染进程（渲染子进程绝不联网、不重复查询）。
    if (do_overlay or do_progress) and any(
            w.get("type") == "event" for w in (layout.get("widgets") or [])):
        from .weather import resolve_event
        layout["event"] = resolve_event(
            project, layout, run, meta.creation_time, offset=off,
            allow_network=bool(opts.get("weather_network", True)), log=log)
    else:
        layout.pop("event", None)

    def stage(base, span, name):
        def cb(done, total):
            if should_stop():
                raise RuntimeError("已被用户停止")
            prog(base + span * done / max(1, total), f"{name} {done}/{total}")
        return cb

    # 进度分配（只出某项时把权重归一化给那一项）
    want_layer = bool(do_overlay or do_progress)
    do_preview = want_preview and want_layer
    w_overlay = 0.46 if (do_overlay or (single_layer and do_progress)) else 0.0
    w_subs = 0.30 if do_subs else 0.0
    # 单图层 + 有 FIT：进度条内联进数据图层；单图层但无 FIT 时数据图层里
    # 只剩时间挂件，内联进度条画不了 → 进度条走「图层/进度条/」单独一步
    w_prog = 0.16 if (do_progress and (not single_layer or run is None)) else 0.0
    w_comp = 0.08 if (do_composite or do_preview) else 0.0
    total = (w_overlay + w_subs + w_prog + w_comp) or 1.0
    w_overlay, w_subs, w_prog, w_comp = (
        x / total for x in (w_overlay, w_subs, w_prog, w_comp))
    cursor = 0.0

    # 1) 唯一透明图层（数据挂件 + 进度条合并；严格与原视频等长）
    progress_done = False
    if do_overlay or (single_layer and do_progress):
        mov = names["overlay"]
        # 没有 FIT 也能出图层：日期时间 / 事件挂件只依赖视频拍摄时刻。
        # 视频、FIT 都没有任何时间信息时才走全透明兜底。
        _has_time_src = run is not None or meta.creation_time is not None
        _has_time_widget = _has_time_src and any(
            w.get("type") in ("datetime", "event") and w.get("enabled", True)
            for w in (layout.get("widgets") or []))
        if do_overlay and (run is not None or _has_time_widget):
            t1 = time.time()
            frames = names["frames"]
            n = render_overlay_parallel(
                run, layout, canvas=(meta.width, meta.height), offset=off,
                fps=fps, duration=dso, frames_dir=frames,
                progress_cb=stage(cursor, w_overlay, "渲染数据图层"),
                strict=strict, grace=grace, video_time=meta.creation_time,
                log=lambda m: log(f"[图层] {m}"))
            if should_stop():
                raise RuntimeError("已被用户停止")
            log(f"[图层] 渲染 {n} 帧用时 {time.time() - t1:.0f}s，编码中…")
            ff.encode_alpha(frames, n, mov, fps=fps, codec=codec,
                            out_fps=out_fps, total_duration=dso)
            if clean:
                _clean_frames(frames, log)
            layers.append(mov)
            out["overlay"] = mov
            if run is None:
                log(f"[图层] 无 FIT 数据 → 只渲染日期时间/事件（视频真实时刻）"
                    f"→ {mov.name}")
            else:
                log(f"[图层] → {mov.name}（{n} 帧 / {dso:.2f}s）")
        elif do_overlay:
            # 勾了数据挂件但视频和 FIT 都没有任何时间信息 → 输出等长全透明图层；
            # 若同时勾了进度条，后面第 3 步仍会把进度条单独落到「图层/进度条/」。
            ff.make_empty_alpha(mov, meta.width, meta.height, dso,
                                fps=fps, codec=codec, out_fps=out_fps)
            layers.append(mov)
            out["overlay"] = mov
            out["empty"] = True
            log(f"[图层] 无数据 → 全透明 {dso:.2f}s（与原视频等长）→ {mov.name}")
        elif do_progress:
            # 只勾进度条 → 本次只产进度条图层，放到「图层/进度条/」
            # 独立子目录，绝不占用数据图层的文件名（否则两者会互相顶替）。
            frames = names["pframes"]
            pmov = names["progress"]
            pr = ProgressBarRenderer(dso, layout,
                                     canvas=(meta.width, meta.height),
                                     run=run, offset=off)
            n = pr.render_sequence(fps, frames,
                                   progress_cb=stage(cursor, w_overlay, "渲染进度条"))
            ff.encode_alpha(frames, n, pmov, fps=fps, codec=codec,
                            out_fps=out_fps, total_duration=dso)
            if clean:
                _clean_frames(frames, log)
            layers.append(pmov)
            out["progress"] = pmov
            progress_done = True
            log(f"[进度条] 仅进度条 → {pmov.name}"
                f"（{n} 帧，保存在「{pmov.parent.name}」子目录）")
    cursor += w_overlay

    # 2) 字幕
    ass_path = None
    segs = []
    if do_subs:
        if should_stop():
            raise RuntimeError("已被用户停止")
        t1 = time.time()
        prefix = names["subs"]
        srt, ass, segs = transcribe(
            video, prefix,
            model=sub_cfg.get("model", "large-v3"),
            language=sub_cfg.get("language", "zh"),
            shift=subs_shift,
            ff=ff,
            initial_prompt=sub_cfg.get("initial_prompt") or None,
            max_duration=float(sub_cfg.get("max_duration", 6.0)),
            max_line=int(sub_cfg.get("max_line", 18)),
            merge_short=float(sub_cfg.get("merge_short", 0.8)),
            use_vad=bool(sub_cfg.get("vad", True)),
            bom=bool(sub_cfg.get("bom", True)),
            denoise=bool(sub_cfg.get("denoise", False)),
            vad_threshold=float(sub_cfg.get("vad_threshold", 0.35)),
            need_ass=burn_in_full,
            progress_cb=lambda m: (prog(cursor + w_subs * 0.5, m), log(f"[字幕] {m}")))
        if should_stop():
            raise RuntimeError("已被用户停止")
        if srt is not None:
            out["srt"] = srt
            if ass is not None:
                ass_path = ass
                out["ass"] = ass
            log(f"[字幕] {len(segs)} 条 ({time.time() - t1:.0f}s) → {srt.name}"
                + ("（另存 ASS 供烧录）" if ass is not None else ""))
        else:
            out["subs_empty"] = True
            log(f"[字幕] 未识别到语音（0 条，{time.time() - t1:.0f}s），"
                "不生成字幕文件")
    cursor += w_subs

    # 3) 进度条（单图层模式已在数据图层帧里画过，这里只在「单独输出」
    #    或单图层但无 FIT——内联画不了——时跑，落到「图层/进度条/」）
    if do_progress and (not single_layer or run is None) and not progress_done:
        t1 = time.time()
        pframes = names["pframes"]
        pmov = names["progress"]
        pr = ProgressBarRenderer(dso, layout,
                                 canvas=(meta.width, meta.height),
                                 run=run, offset=off)
        pn = pr.render_sequence(fps, pframes,
                                progress_cb=stage(cursor, w_prog, "渲染进度条"))
        if should_stop():
            raise RuntimeError("已被用户停止")
        ff.encode_alpha(pframes, pn, pmov, fps=fps, codec=codec,
                        out_fps=out_fps, total_duration=dso)
        if clean:
            _clean_frames(pframes, log)
        layers.append(pmov)
        out["progress"] = pmov
        log(f"[进度条] {pn} 帧 ({time.time() - t1:.0f}s) → {pmov.name}")
    cursor += w_prog

    # 4a) 校对预览片（短，只开头若干秒；不烧字幕）
    if do_preview:
        if should_stop():
            raise RuntimeError("已被用户停止")
        prev = names["preview"]
        sec = max(3.0, min(preview_sec, dso))
        prog(cursor, "生成校对预览片…")
        composite(video, layers, prev, burn_ass=None, encoder=encoder, cq=cq,
                  ff=ff, duration=sec, log=log)
        out["preview"] = prev
        log(f"[预览] 开头 {sec:.0f}s → {prev.name}（仅用于校对，不是成品）")
        cursor += w_comp * 0.35

    # 4b) 完整成品（一般不需要，剪映里合成）
    if do_composite:
        if should_stop():
            raise RuntimeError("已被用户停止")
        outp = paths["assets"] / out_name
        outp.parent.mkdir(parents=True, exist_ok=True)
        enc = pick_encoder(ff, encoder)
        burn = ass_path if burn_in_full else None
        log(f"[合成] {enc} · {len(layers)} 层 · {'烧录字幕' if burn else '不烧录字幕'}")
        prog(cursor, f"合成中（{enc}）…")
        composite(video, layers, outp, burn_ass=burn, encoder=encoder, cq=cq,
                  ff=ff, log=log)
        out["video"] = outp
        log(f"[合成] → {outp}")

    # 5) 交付清单（默认不写，避免目录里堆满说明文件）
    if write_notes:
        note = write_delivery_note(names["note"], stem, out, off)
        out["note"] = note
    out["number"] = stem if numbered else None
    out["offset"] = off
    parts = []
    for key, title in (("overlay", "图层"), ("progress", "进度条"),
                       ("srt", "字幕")):
        if out.get(key):
            parts.append(f"{title} → {Path(out[key]).name}")
    log("[完成] " + (" · ".join(parts) if parts else "本次没有勾选任何产物"))
    prog(1.0, "完成")
    return out


def write_batch_map(paths: dict, rows: list[dict]) -> Path:
    """写「编号 ↔ 原始文件」对照表，方便在剪映里对号入座。"""
    p = paths["layers"] / "编号对应.txt"
    lines = ["编号对照表（数字编号 → 原始文件）", "=" * 46, ""]
    for r in rows:
        lines.append(f"{r['number']}  {r['video'].name}"
                     f"{'  ←  ' + r['fit'].name if r.get('fit') else '  ←  无数据（全透明）'}")
        if r.get("srt"):
            lines.append(f"     字幕  {r['srt'].name}")
        if r.get("error"):
            lines.append(f"     失败  {r['error']}")
    lines += ["", "图层：图层目录  <编号>.mov（数据 + 进度条，透明）",
              "进度条单独输出时在  图层/进度条/  <编号>.mov（与数据图层分开）",
              "字幕：字幕目录  <编号>.srt",
              "把 01.mov 拖到剪映主轨第 2 轨、起点对齐即可。"]
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def run_batch(project: str | Path, tasks: list[dict], layout: dict, opts: dict,
              log, prog, should_stop, on_task=None) -> dict:
    """批量处理多个「视频 + FIT」片段。

    tasks: [{video: Path, fit: Path|None, number: str}]
    每个片段独立自动对齐，产物按 number 命名（01 / 02 …）；
    没有 FIT 的片段 → 输出与原视频等长的全透明图层。
    on_task(idx, ok, msg) 用于让界面更新每行状态。
    """
    import copy

    n = len(tasks)
    rows: list[dict] = []
    ok_n = 0
    for i, task in enumerate(tasks):
        if should_stop():
            raise RuntimeError("已被用户停止")
        num = task.get("number") or f"{i + 1:02d}"
        video = Path(task["video"])
        fit = Path(task["fit"]) if task.get("fit") else None
        base, span = i / n, 1.0 / n
        log("─" * 46)
        log(f"[{num}/{n:02d}] {video.name}"
            f"{' · ' + fit.name if fit else ' · 无数据'}")
        if on_task:
            on_task(i, None, "处理中")
        row = {"number": num, "video": video, "fit": fit}
        try:
            t_opts = dict(opts)
            # 每行可单独指定偏移（未指定 → 各自自动对齐）
            t_opts["offset"] = task.get("offset")
            tout = run_pipeline(
                project, video, fit, copy.deepcopy(layout),
                {**t_opts, "numbered": True, "out_stem": num},
                log=lambda m, _n=num: log(f"[{_n}] {m}"),
                prog=lambda f, t, _b=base, _s=span, _n=num: prog(
                    _b + _s * max(0.0, min(1.0, f)), f"[{_n}] {t}"),
                should_stop=should_stop)
            row["srt"] = tout.get("srt")
            row["overlay"] = tout.get("overlay")
            row["progress"] = tout.get("progress")
            row["note"] = tout.get("note")
            row["offset"] = tout.get("offset")
            ok_n += 1
            msg = "全透明图层" if tout.get("empty") else "完成"
            if tout.get("overlay"):
                log(f"[{num}] {msg} → {Path(tout['overlay']).name}")
            if on_task:
                on_task(i, True, msg)
        except Exception as e:  # noqa: BLE001  单个失败不影响其余片段
            row["error"] = str(e)
            log(f"[{num}] 失败：{e}")
            if on_task:
                on_task(i, False, str(e))
        rows.append(row)

    note = None
    if bool(opts.get("write_notes",
                     (layout.get("output") or {}).get("write_notes", False))):
        try:
            note = write_batch_map(resolve_paths(Path(project), layout), rows)
        except Exception:  # noqa: BLE001
            note = None
    prog(1.0, f"批量完成 {ok_n}/{n}")
    return {"rows": rows, "note": note, "ok": ok_n, "total": n}
