"""【已下线 · 2026-11-14】把字幕渲染成「带 alpha 的透明视频图层」。

用户明确要求：字幕只生成 SRT 文件，不要字幕透明图层 mov。
本模块与 ffutil.encode_alpha_timed 仅保留作底层能力，**主流水线与 GUI
已完全不再调用**，任何配置都不会再产出 <编号>_subs.mov。

原实现：按字幕出现区间生成变时长的 RGBA PNG（有字一帧、空隙一帧），
再用 concat demuxer 编码成 qtrle / prores4444 mov —— 帧数 ≈ 字幕条数×2，
时间精度 1/25s tick，末尾 -c copy -t 精确对齐。若将来要恢复，把 pipeline
的「2b 字幕图层」分支与 GUI 的开关接回来即可。
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from .style import FontBook, hex_rgba

DEFAULT_LAYER_STYLE = {
    "enabled": False,
    "font_size": 0.046,        # 字号 / 视频高度
    "margin_bottom": 0.11,     # 文字底部距画面底 / 视频高度
    "max_width": 0.84,         # 单行最大宽度 / 视频宽度
    "line_gap": 1.22,
    "color": "#FFFFFFFF",
    "outline": "#CC000000",
    "outline_width": 0.0035,   # 描边宽度 / 视频高度
    "box": "#00000000",        # 文字底板，默认全透明（不画）
    "box_padding": 0.014,
    "bold": True,
}


def build_timeline(segments, duration: float, shift: float = 0.0) -> list:
    """把字幕段铺成互不重叠的 (start, end, text)，空隙补透明段。

    segments 的时间是「视频时间轴」，与 write_srt 一致地叠加 shift。
    超出 [0, duration] 的部分裁掉；相邻字幕重叠时以后一条为准，避免叠字。
    """
    duration = max(0.0, float(duration))
    spans = []
    for s in segments or []:
        a = max(0.0, float(s.start) + shift)
        b = min(duration, float(s.end) + shift)
        if b <= a:
            continue
        text = (s.text or "").strip()
        if not text:
            continue
        if spans and a < spans[-1][1]:
            a = spans[-1][1]          # 不倒退，重叠处直接切到下一段
        if b <= a:
            continue
        spans.append([a, b, text])
    out = []
    cur = 0.0
    for a, b, text in spans:
        if a > cur + 0.001:
            out.append((cur, a, ""))
        out.append((a, b, text))
        cur = b
    if cur < duration - 0.001:
        out.append((cur, duration, ""))
    if not out:
        out.append((0.0, max(duration, 0.04), ""))
    # concat demuxer 的时基是 1/25s：短于一个 tick 的空隙无法表达，
    # 直接并进前一段（多显示 ≤40ms），既不丢时间也不会让后面越漂越晚。
    merged: list = []
    for a, b, text in out:
        if not text and (b - a) < 0.04 and merged:
            pa, _pb, pt = merged[-1]
            merged[-1] = (pa, b, pt)
        else:
            merged.append((a, b, text))
    return merged


def _wrap(text: str, draw: ImageDraw.ImageDraw, font, max_w: int) -> list:
    lines, cur = [], ""
    for ch in text.replace("\r", ""):
        if ch == "\n":
            if cur:
                lines.append(cur)
                cur = ""
            continue
        trial = cur + ch
        if cur and draw.textlength(trial, font=font) > max_w:
            lines.append(cur)
            cur = ch
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines or [""]


def _draw_frame(canvas, text, st: dict, fb: FontBook) -> Image.Image:
    w, h = int(canvas[0]), int(canvas[1])
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    size = max(12, int(round(h * float(st.get("font_size", 0.046)))))
    font = fb.font(size, bold=bool(st.get("bold", True)))
    max_w = max(60, int(w * float(st.get("max_width", 0.84))))
    lines = _wrap(text, d, font, max_w)
    line_h = int(size * float(st.get("line_gap", 1.22)))
    total_h = line_h * len(lines)
    bottom = int(h * float(st.get("margin_bottom", 0.11)))
    y0 = max(0, h - bottom - total_h)
    pad = int(h * float(st.get("box_padding", 0.014)))

    box = hex_rgba(st.get("box", "#00000000"))
    if box[3] > 0:
        bw = min(w, max(int(d.textlength(x, font=font)) for x in lines) + pad * 2)
        d.rounded_rectangle(
            [(w - bw) // 2, y0 - pad, (w + bw) // 2, y0 + total_h + pad],
            radius=max(2, int(h * 0.012)), fill=box)

    fill = hex_rgba(st.get("color", "#FFFFFFFF"))
    outline = hex_rgba(st.get("outline", "#CC000000"))
    sw = max(1, int(round(h * float(st.get("outline_width", 0.0035)))))
    for i, line in enumerate(lines):
        cy = y0 + i * line_h + line_h / 2
        d.text((w / 2, cy), line, font=font, fill=fill, anchor="mm",
               stroke_width=sw, stroke_fill=outline)
    return img


def render_sub_layer(segments, canvas, duration: float, frames_dir,
                     style: dict | None = None, shift: float = 0.0,
                     log=None) -> list:
    """生成变时长帧序列，返回 [(png_path, seconds), ...] 供 encode_alpha_timed。"""
    frames_dir = Path(frames_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)
    st = {**DEFAULT_LAYER_STYLE, **(style or {})}
    fb = FontBook()
    blank = frames_dir / "000000.png"
    Image.new("RGBA", (max(1, int(canvas[0])), max(1, int(canvas[1]))),
              (0, 0, 0, 0)).save(blank)

    cache: dict = {}
    items: list = []
    idx = 1
    for a, b, text in build_timeline(segments, duration, shift):
        secs = b - a
        if secs <= 0.001:
            continue
        if not text:
            items.append((blank, secs))
            continue
        p = cache.get(text)
        if p is None:
            p = frames_dir / f"{idx:06d}.png"
            idx += 1
            _draw_frame(canvas, text, st, fb).save(p)
            cache[text] = p
        items.append((p, secs))
    if not items:
        items.append((blank, max(float(duration), 0.04)))
    if log:
        log(f"[字幕图层] {len(cache)} 张文字帧 / {len(items)} 个时间段")
    return items


def cleanup_sub_frames(frames_dir) -> int:
    """编码完清掉中间 PNG（文件被占用时跳过，不影响交付）。"""
    frames_dir = Path(frames_dir)
    n = 0
    for p in frames_dir.glob("*.png"):
        try:
            p.unlink()
            n += 1
        except OSError:
            pass
    try:
        if frames_dir.exists() and not any(frames_dir.iterdir()):
            frames_dir.rmdir()
    except OSError:
        pass
    return n
