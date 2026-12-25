# -*- coding: utf-8 -*-
"""从 exe 的 PE 资源里直接提取最高分辨率图标，输出标准 .ico。

ExtractIconEx / SHGetFileInfo 只能拿到系统尺寸（32x32），
WPS 这类程序真正的 256x256 图标藏在 RT_GROUP_ICON 资源里，只能解析 PE 拿到。
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

RT_ICON = 3
RT_GROUP_ICON = 14


class PE:
    def __init__(self, path: str):
        self.d = Path(path).read_bytes()
        e_lfanew = struct.unpack_from("<I", self.d, 0x3C)[0]
        if self.d[e_lfanew:e_lfanew + 4] != b"PE\x00\x00":
            raise ValueError("不是有效的 PE 文件")
        coff = e_lfanew + 4
        self.nsec = struct.unpack_from("<H", self.d, coff + 2)[0]
        size_opt = struct.unpack_from("<H", self.d, coff + 16)[0]
        opt = coff + 20
        magic = struct.unpack_from("<H", self.d, opt)[0]
        dd_off = opt + (112 if magic == 0x20B else 96)   # PE32+ / PE32
        self.res_rva, self.res_size = struct.unpack_from("<II", self.d, dd_off + 16)
        self.sections = []
        s_off = opt + size_opt
        for i in range(self.nsec):
            o = s_off + i * 40
            name = self.d[o:o + 8].rstrip(b"\x00").decode("ascii", "replace")
            vsize, vaddr, rsize, raw = struct.unpack_from("<IIII", self.d, o + 8)
            self.sections.append((vaddr, vsize, raw, rsize, name))

    def rva2off(self, rva: int) -> int:
        for vaddr, vsize, raw, rsize, _ in self.sections:
            if vaddr <= rva < vaddr + max(vsize, rsize):
                return raw + (rva - vaddr)
        raise ValueError(f"RVA 0x{rva:X} 不在任何节内")

    def _dir_entries(self, off: int):
        n_named, n_id = struct.unpack_from("<HH", self.d, off + 12)
        out = []
        for i in range(n_named + n_id):
            o = off + 16 + i * 8
            name_id, off_data = struct.unpack_from("<II", self.d, o)
            out.append((name_id, off_data))
        return out

    def find_resource(self, rtype: int) -> dict[int, tuple[int, int]]:
        """返回 {资源ID: (数据RVA, 大小)}。"""
        base = self.rva2off(self.res_rva)
        for tid, t_off in self._dir_entries(base):
            if not (tid & 0x80000000) and tid != rtype:
                continue
            lvl2 = base + (t_off & 0x7FFFFFFF)
            out = {}
            for rid, r_off in self._dir_entries(lvl2):
                lvl3 = base + (r_off & 0x7FFFFFFF)
                for _lang, d_off in self._dir_entries(lvl3):
                    rva, size = struct.unpack_from(
                        "<II", self.d, base + (d_off & 0x7FFFFFFF) + 0)
                    out[rid & 0x7FFFFFFF] = (rva, size)
                    break
            return out
        return {}


def build_ico(exe: str, out_ico: str) -> tuple[int, int, str]:
    pe = PE(exe)
    groups = pe.find_resource(RT_GROUP_ICON)
    icons = pe.find_resource(RT_ICON)
    if not groups or not icons:
        raise ValueError("该 exe 没有图标资源")

    gid = sorted(groups)[0]
    rva, _ = groups[gid]
    off = pe.rva2off(rva)
    _res, _typ, count = struct.unpack_from("<HHH", pe.d, off)
    entries = []
    for i in range(count):
        o = off + 6 + i * 14
        (w, h, colors, _r, planes, bpp, size, nid) = struct.unpack_from("<BBBBHHII", pe.d, o)
        entries.append({"w": w or 256, "h": h or 256, "bpp": bpp,
                        "size": size, "id": nid})

    # 选面积最大、色深最高的那个
    best = max(entries, key=lambda e: (e["w"] * e["h"], e["bpp"]))
    data_rva, data_size = icons[best["id"]]
    data = pe.d[pe.rva2off(data_rva): pe.rva2off(data_rva) + data_size]

    png = data[:4] == b"\x89PNG"
    if png:
        # 声明尺寸可能和实际 PNG 不符（常见 512x512 只声明 256），以图像本身为准
        import io
        from PIL import Image
        img = Image.open(io.BytesIO(data)).convert("RGBA")
        w, h = img.size
        if max(w, h) > 256:          # ICO 规范上限 256，缩一下保证各程序都能认
            img = img.resize((256, 256), Image.LANCZOS)
            w = h = 256
        buf = io.BytesIO()
        img.save(buf, "PNG")
        data = buf.getvalue()
    else:                            # BMP(DIB) 条目：ICO 规范要求高度含 AND mask
        bih = struct.unpack_from("<IiiHHI", data, 0)
        bh = bih[2]
        data = bytearray(data)
        struct.pack_into("<i", data, 8, bh * 2)
        data = bytes(data)
        w, h = best["w"], best["h"]
    hdr = struct.pack("<HHH", 0, 1, 1)
    ent = struct.pack("<BBBBHHII", 0 if w >= 256 else w, 0 if h >= 256 else h,
                      0, 0, 1, best["bpp"], len(data), 6 + 16)
    Path(out_ico).write_bytes(hdr + ent + data)
    return w, h, ("PNG" if png else "BMP")


if __name__ == "__main__":
    exe, out = sys.argv[1], sys.argv[2]
    w, h, kind = build_ico(exe, out)
    print(f"{out}: {w}x{h} {kind}  ({Path(out).stat().st_size} bytes)")
