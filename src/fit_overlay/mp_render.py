"""多进程并行渲染数据图层帧（速度优化的关键）。

数据图层是整个流程最耗时的环节（长视频 + 4K 时每帧要画 9 个挂件）。
把帧按区间分给多个 CPU 进程并行渲染，整体可快 6~10 倍；
子进程失败时自动回退单进程，保证可用。
"""
from __future__ import annotations

import math
import os
import pickle
import sys
from pathlib import Path

#: 每个渲染进程的固定开销（Python + PIL + numpy + 渲染器对象）
_WORKER_BASE_MEM = 240 * 1024 * 1024
#: 每像素的临时内存倍数：RGBA 画布 + 图层/缩放临时副本约 5 份
_PER_PIXEL_FACTOR = 5
#: 给系统与主进程留的余量
_MEM_RESERVE = 1024 * 1024 * 1024


def available_memory_bytes() -> int:
    """系统当前可用内存（字节）；取不到时返回 0（表示不做内存限制）。"""
    try:
        if os.name == "nt":
            import ctypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = _MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(st)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                # 同时看物理内存和提交上限，避免页面文件很大时高估
                return int(min(st.ullAvailPhys, st.ullAvailPageFile))
        elif sys.platform.startswith("linux"):
            info: dict[str, int] = {}
            with open("/proc/meminfo", encoding="utf-8") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    info[k] = int(v.split()[0]) * 1024
            return int(info.get("MemAvailable", info.get("MemFree", 0)))
        elif sys.platform == "darwin":
            import subprocess
            r = subprocess.run(["sysctl", "-n", "hw.memsize"],
                               capture_output=True, text=True, timeout=2)
            total = int((r.stdout or "0").strip() or 0)
            return total // 2          # macOS 取不到可用内存：按总量一半估计
    except Exception:  # noqa: BLE001
        pass
    return 0


def plan_workers(canvas: tuple, n: int, workers: int = 0) -> int:
    """按 CPU 核数、总帧数与可用内存决定并行渲染进程数。

    - workers > 0：直接指定（界面/调用方显式值优先）；
    - 否则先按 CPU 与工作量取 ``min(cpu-2, 12, n//25)``，帧数 <60 时单进程；
    - 环境变量 ``FIT_OVERLAY_WORKERS`` 可再压低上限（低配机器手动限制）；
    - 最后按可用内存收缩：每个进程按「固定 240MB + 画布像素×5×4 字节」估算，
      给系统留 1GB 余量。内存不足时宁可少开进程，避免频繁换页 / OOM。
    """
    n = max(1, int(n))
    if workers > 0:
        return max(1, min(int(workers), n))
    cpu = os.cpu_count() or 4
    w = max(1, min(cpu - 2, 12, max(1, n // 25)))
    if n < 60:
        w = 1
    env = os.environ.get("FIT_OVERLAY_WORKERS", "").strip()
    if env:
        try:
            v = int(env)
            if v > 0:
                w = min(w, v)
        except ValueError:
            pass
    avail = available_memory_bytes()
    if avail > 0 and w > 1:
        cw = int(canvas[0]) if canvas and len(canvas) >= 2 and canvas[0] else 0
        ch = int(canvas[1]) if canvas and len(canvas) >= 2 and canvas[1] else 0
        per = _WORKER_BASE_MEM + max(0, cw) * max(0, ch) * 4 * _PER_PIXEL_FACTOR
        budget = max(0, avail - _MEM_RESERVE)
        fit = max(1, int(budget // per))
        w = min(w, fit)
    return max(1, w)


def _worker(payload: dict) -> int:
    """渲染 [i0, i1) 的全局帧号区间，返回渲染帧数。"""
    from .overlay_renderer import OverlayRenderer  # 延迟导入（子进程）
    from .fit_reader import RunData  # noqa: F401 确保 pickle 可还原

    run = pickle.loads(payload["run"])
    r = OverlayRenderer(run, payload["layout"], canvas=payload["canvas"],
                        offset=payload["offset"],
                        duration=float(payload.get("duration", 0.0)),
                        strict=bool(payload.get("strict", False)),
                        grace=float(payload.get("grace", 1.0)),
                        video_time=payload.get("video_time"))
    fps = float(payload["fps"])
    out = Path(payload["frames_dir"])
    count = 0
    for gi in range(int(payload["i0"]), int(payload["i1"])):
        tv = gi / fps
        r.render_frame(tv - payload["offset"], tv).save(out / f"{gi:06d}.png")
        count += 1
    return count


def render_overlay_parallel(run, layout: dict, canvas: tuple, offset: float,
                            fps: float, duration: float, frames_dir: str | Path,
                            workers: int = 0, progress_cb=None,
                            strict: bool = False, grace: float = 1.0,
                            video_time=None, log=None) -> int:
    """渲染 [0, duration] 的帧序列。返回总帧数。

    strict=True 时，落在 FIT 记录范围之外的帧渲染为全透明，
    保证没有数据的片段在成片里完全看不见。
    video_time：视频拍摄开始时刻（tz-aware datetime），供日期时间挂件使用。
    log：可选日志回调，用于告知实际开了几个并行进程及内存依据。
    """
    from .fit_reader import RunData  # noqa

    frames_dir = Path(frames_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)
    n = max(1, int(math.ceil(duration * fps)))

    cpu = os.cpu_count() or 4
    workers = plan_workers(canvas, n, workers)
    if log:
        try:
            mem = available_memory_bytes()
            mem_txt = f"，可用内存 {mem / 2**30:.1f} GB" if mem else ""
        except Exception:  # noqa: BLE001
            mem_txt = ""
        if workers > 1:
            log(f"并行渲染：{workers} 个进程（CPU {cpu} 核{mem_txt}）")
        else:
            log(f"单进程渲染（CPU {cpu} 核{mem_txt}）")
    if workers <= 1 or n < 60:
        # 帧太少，单进程即可
        from .overlay_renderer import OverlayRenderer
        r = OverlayRenderer(run, layout, canvas=canvas, offset=offset,
                            duration=duration, strict=strict, grace=grace,
                            video_time=video_time)
        for gi in range(n):
            tv = gi / fps
            r.render_frame(tv - offset, tv).save(frames_dir / f"{gi:06d}.png")
            if progress_cb and (gi % 20 == 0 or gi == n - 1):
                progress_cb(gi + 1, n)
        return n

    # 分块
    per = int(math.ceil(n / workers))
    payload_run = pickle.dumps(run)
    chunks = []
    for gi0 in range(0, n, per):
        gi1 = min(n, gi0 + per)
        chunks.append({
            "run": payload_run, "layout": layout, "canvas": canvas,
            "offset": float(offset), "fps": float(fps),
            "duration": float(duration),
            "frames_dir": str(frames_dir), "i0": gi0, "i1": gi1,
            "strict": bool(strict), "grace": float(grace),
            "video_time": video_time,
        })

    done = 0
    try:
        import multiprocessing as mp
        ctx = mp.get_context("spawn")
        with ctx.Pool(processes=min(workers, len(chunks))) as pool:
            for cnt in pool.imap_unordered(_worker, chunks):
                done += cnt
                if progress_cb:
                    progress_cb(min(done, n), n)
        return n
    except Exception:
        # 并行失败 → 单进程兜底
        from .overlay_renderer import OverlayRenderer
        r = OverlayRenderer(run, layout, canvas=canvas, offset=offset,
                            duration=duration, strict=strict, grace=grace,
                            video_time=video_time)
        for gi in range(n):
            tv = gi / fps
            r.render_frame(tv - offset, tv).save(frames_dir / f"{gi:06d}.png")
            if progress_cb and (gi % 20 == 0 or gi == n - 1):
                progress_cb(gi + 1, n)
        return n
