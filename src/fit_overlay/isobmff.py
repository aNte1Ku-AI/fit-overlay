"""极简 ISO-BMFF (mp4/mov) 元数据读取：时长 + creation_time。

不依赖 ffprobe，直接按盒子结构 seek 到 moov/mvhd 解析；**绝不把整个
视频文件读进内存**（14.8GB 的 4K60 素材整读会吃掉十几 GB 内存、在
16GB 机器上直接 MemoryError，而且从存储卡读要几分钟）。解析失败返回
空 dict，由上层回退到 ffmpeg stderr 解析。
"""
from __future__ import annotations

import os
import struct
from datetime import datetime, timezone

# Mac 纪元(1904-01-00) 到 Unix 纪元(1970-01-01) 的秒数
_MAC_EPOCH_DELTA = 2082844800
_BOX_HEAD = 8
_BOX_HEAD_64 = 16
# moov 正常情况下只有几 MB（样本表）；超过这个上限视为异常，不整块读
_MAX_MOOV = 128 * 1024 * 1024


def _read_box_header(f, pos: int, file_size: int):
    """读取 pos 处的盒子头，返回 (type, body_start, box_end)；读不出 → None。"""
    f.seek(pos)
    head = f.read(_BOX_HEAD)
    if len(head) < _BOX_HEAD:
        return None
    size = struct.unpack(">I", head[:4])[0]
    btype = head[4:8]
    header = _BOX_HEAD
    if size == 1:                      # 64 位扩展长度
        ext = f.read(8)
        if len(ext) < 8:
            return None
        size = struct.unpack(">Q", ext)[0]
        header = _BOX_HEAD_64
    elif size == 0:                    # 延伸到文件末尾
        size = file_size - pos
    if size < header or pos + size > file_size:
        return None
    return btype, pos + header, pos + size


def _walk(data: bytes, start: int, end: int, out: list, depth: int = 0) -> None:
    """递归收集 (box_type, body_start, box_end)。"""
    pos = start
    while pos + 8 <= end:
        size = struct.unpack(">I", data[pos:pos + 4])[0]
        btype = data[pos + 4:pos + 8]
        header = 8
        if size == 1:  # 64位扩展长度
            if pos + 16 > end:
                return
            size = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
            header = 16
        elif size == 0:  # 延伸到文件末尾
            size = end - pos
        if size < header or pos + size > end:
            return
        body = pos + header
        out.append((btype, body, pos + size))
        if depth < 4 and btype in (b"moov", b"trak", b"mdia", b"minf", b"stbl",
                                   b"udta", b"edts", b"meta", b"moof", b"traf"):
            inner_start = body
            if btype == b"meta":
                inner_start = body + 4  # QuickTime meta 有 4 字节 version/flags
            _walk(data, inner_start, pos + size, out, depth + 1)
        pos += size


def _parse_mvhd(data: bytes, body: int) -> dict:
    version = data[body]
    if version == 1:
        creation = struct.unpack(">Q", data[body + 4:body + 12])[0]
        timescale = struct.unpack(">I", data[body + 20:body + 24])[0]
        duration = struct.unpack(">Q", data[body + 24:body + 32])[0]
    else:
        creation = struct.unpack(">I", data[body + 4:body + 8])[0]
        timescale = struct.unpack(">I", data[body + 12:body + 16])[0]
        duration = struct.unpack(">I", data[body + 16:body + 20])[0]
    out = {}
    if timescale and duration:
        out["duration"] = duration / timescale
    if creation:
        try:
            out["creation_time"] = datetime.fromtimestamp(
                creation - _MAC_EPOCH_DELTA, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            pass
    return out


def read_video_meta(path: str) -> dict:
    """返回 {"duration": float, "creation_time": datetime(UTC) }，失败返回 {}。

    只读盒子头 + moov 本体（moov 通常在文件尾也能直接 seek 过去），
    大文件的 mdat 媒体数据完全跳过，耗时与文件大小无关。
    """
    try:
        file_size = os.path.getsize(path)
    except OSError:
        return {}
    if file_size < _BOX_HEAD:
        return {}
    try:
        with open(path, "rb") as f:
            pos = 0
            moov = None
            while pos + _BOX_HEAD <= file_size:
                hdr = _read_box_header(f, pos, file_size)
                if hdr is None:
                    break
                btype, body, end = hdr
                if btype == b"moov":
                    moov = (body, end)
                    break
                pos = end
            if moov is None:
                return {}
            body, end = moov
            size = end - body
            if size <= 0 or size > _MAX_MOOV:
                return {}
            f.seek(body)
            data = f.read(size)
    except (OSError, MemoryError, struct.error, OverflowError):
        return {}
    if len(data) < 8:
        return {}
    boxes: list = []
    try:
        _walk(data, 0, len(data), boxes, depth=5)
    except (struct.error, IndexError):
        return {}
    for btype, bbody, _bend in boxes:
        if btype == b"mvhd":
            try:
                return _parse_mvhd(data, bbody)
            except (IndexError, struct.error):
                return {}
    return {}
