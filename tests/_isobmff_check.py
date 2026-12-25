"""isobmff 元数据解析 + 大文件不整读 自检。

背景（2026-12-19 事故）：旧 `read_video_meta` 用 `f.read()` 把整个 MP4
读进内存 —— 14.8GB 的 DJI 4K60 素材导致探测耗时 ~4 分钟 / MemoryError，
_PairJob 探测失败后还把 (mtime, None, 0.0) 缓存住 → 添加 FIT 时永远报
「有视频读不到拍摄时间」，任务显示「无（全透明）」。

验证：
  1. 合成 MP4（moov 在尾部，ffmpeg 默认）与 faststart（moov 在前）都能解析；
  2. duration / creation_time 与 ffmpeg 解析一致；
  3. 大文件不整读：用稀疏文件造 2GB 带 moov 的伪 MP4，解析耗时 < 1s 且
     内存增量很小（旧实现会读 2GB）；
  4. 损坏/极短文件返回 {} 不抛异常；
  5. 回归：真实 F: 素材（存在时）解析 < 1s，视频区段与 FIT 2026-12-17
     数据区段重合，plan_tasks 能自动配对（不再「读不到拍摄时间」）。

  PYTHONPATH=... python tests/_isobmff_check.py
"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay.ffutil import FFmpeg            # noqa: E402
from fit_overlay.isobmff import read_video_meta  # noqa: E402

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


def make_mp4(ff: FFmpeg, out: Path, faststart: bool,
             creation: str = "2026-12-17T11:20:26Z") -> bool:
    args = ["-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=size=160x90:rate=10:duration=3",
            "-metadata", f"creation_time={creation}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if faststart:
        args += ["-movflags", "+faststart"]
    args += [str(out)]
    r = ff.run(args)
    return r.returncode == 0 and out.exists()


def main():
    ff = FFmpeg()
    tmp = Path(tempfile.mkdtemp(prefix="isobmff_chk_"))
    try:
        # ---------- 1/2) moov 在尾 + moov 在前 ----------
        for name, fast in (("tail.mp4", False), ("fast.mp4", True)):
            p = tmp / name
            if not make_mp4(ff, p, fast):
                ok(False, f"生成测试视频失败 {name}")
                continue
            m = ff.probe(p)
            iso = read_video_meta(str(p))
            ok(bool(iso.get("duration")), f"{name}：解析出时长 "
               f"{iso.get('duration')}")
            ok(abs(float(iso.get("duration", 0)) - m.duration) < 0.05,
               f"{name}：时长与 ffmpeg 一致（{iso.get('duration')} vs "
               f"{m.duration}）")
            ok(iso.get("creation_time") is not None
               and m.creation_time is not None
               and abs(iso["creation_time"].timestamp()
                       - m.creation_time.timestamp()) < 1.5,
               f"{name}：creation_time 与 ffmpeg 一致"
               f"（{iso.get('creation_time')}）")

        # ---------- 3) 2GB 稀疏大文件不整读 ----------
        # 构造：ftyp + 一个 2GB 的 free/mdat 盒子（稀疏 seek 写头尾）+ moov
        small = tmp / "fast.mp4"
        iso_small = read_video_meta(str(small)) if small.exists() else {}
        if iso_small.get("duration"):
            raw = small.read_bytes()
            # 取 small 的 moov 盒子字节
            pos, moov = 0, b""
            while pos + 8 <= len(raw):
                size = struct.unpack(">I", raw[pos:pos + 4])[0]
                bt = raw[pos + 4:pos + 8]
                if size == 1:
                    size = struct.unpack(">Q", raw[pos + 8:pos + 16])[0]
                if bt == b"moov":
                    moov = raw[pos:pos + size]
                    break
                pos += size
            big = tmp / "big_sparse.mp4"
            with open(big, "wb") as f:
                f.write(b"\x00\x00\x00\x10ftypisom\x00\x00\x00\x00")
                f.write(struct.pack(">I", 2 * 1024 * 1024 * 1024)
                        + b"mdat")                       # 2GB 盒子，中间是空洞
                f.seek(16 + 2 * 1024 * 1024 * 1024)      # 跳过 mdat = 稀疏文件
                f.write(moov)
            t0 = time.time()
            iso_big = read_video_meta(str(big))
            dt = time.time() - t0
            ok(iso_big.get("duration") == iso_small.get("duration"),
               f"2GB 稀疏文件：duration 解析正确（{iso_big.get('duration')}）")
            ok(iso_big.get("creation_time") == iso_small.get("creation_time"),
               "2GB 稀疏文件：creation_time 解析正确")
            ok(dt < 0.5, f"2GB 稀疏文件：seek 解析耗时 {dt * 1000:.1f}ms < 500ms")

        # ---------- 4) 损坏 / 极短文件 ----------
        bad = tmp / "bad.mp4"
        bad.write_bytes(b"not a video")
        ok(read_video_meta(str(bad)) == {}, "损坏文件 → 返回 {} 不抛异常")
        tiny = tmp / "tiny.mp4"
        tiny.write_bytes(b"\x00" * 4)
        ok(read_video_meta(str(tiny)) == {}, "极短文件 → 返回 {} 不抛异常")
        ok(read_video_meta(str(tmp / "missing.mp4")) == {},
           "不存在文件 → 返回 {} 不抛异常")

        # ---------- 5) 真实素材回归 ----------
        real = Path(r"F:\DCIM\DJI_001\DJI_20261217192025_0002_D.MP4")
        fit = Path(r"E:\跑步素材\数据\673222153_ACTIVITY.fit")
        if real.exists():
            t0 = time.time()
            iso = read_video_meta(str(real))
            dt = time.time() - t0
            ok(bool(iso.get("creation_time")) and bool(iso.get("duration")),
               f"真实 4K60 素材解析成功（{iso.get('creation_time')}，"
               f"{iso.get('duration', 0):.0f}s）")
            ok(dt < 1.0, f"真实 14GB 素材解析耗时 {dt * 1000:.1f}ms < 1s")
            if iso.get("duration"):
                ok(abs(iso["duration"] - 2299.24) < 5.0,
                   f"真实素材时长 ≈ 2299s（{iso['duration']:.2f}s）")
            if fit.exists():
                from fit_overlay.fit_reader import read_run
                from fit_overlay.pairing import plan_tasks
                run = read_run(fit)
                vk, fk = str(real.resolve()), str(fit.resolve())
                spans = [(vk, iso["creation_time"].timestamp(), iso["duration"])]
                runs = [(fk, run.start_time.timestamp(),
                         run.start_time.timestamp() + run.total_time)]
                rows, logs = plan_tasks(
                    spans, runs, [{"video": vk, "fit": None, "manual": False}])
                ok(rows[0]["fit"] == fk,
                   "plan_tasks：真实视频 ↔ FIT 按区段重合自动配对")
                ok(not any("读不到拍摄时间" in m for m in logs),
                   "plan_tasks：不再出现「读不到拍摄时间」")
                if rows[0]["fit"]:
                    off = rows[0]["auto_offset"]
                    ok(off is not None and abs(off - 46.0) < 120.0,
                       f"auto_offset ≈ FIT起点−视频起点（{off:+.1f}s）")
                    print(f"  视频区段 {iso['creation_time']} +{iso['duration']:.0f}s"
                          f" ↔ FIT {run.start_time} +{run.total_time:.0f}s"
                          f" · 重合 {rows[0]['overlap'] / 60:.1f} min")
            else:
                print("  跳过 plan_tasks 回归（FIT 不存在）")
        else:
            print("  跳过真实素材回归（F: 素材不在）")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n通过 {PASS} 项" + ("" if not FAIL else f"，失败 {len(FAIL)} 项"))
    if FAIL:
        for m in FAIL:
            print("  - " + m)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
