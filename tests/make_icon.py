"""生成 fit-overlay 应用图标（icon.png / icon.ico）。

设计：深色圆角方形 + 环形「路线/进度」弧 + 橙色已跑弧 + 发光定位点 + 底部数据柱。
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

S = 1024  # 超采样绘制，之后缩小
OUT = Path(__file__).resolve().parents[1]


def lerp(a, b, f):
    return tuple(int(a[i] + (b[i] - i) * f) if False else
                 int(a[i] + (b[i] - a[i]) * f) for i in range(3))


def main():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # ---- 圆角方形底（对角渐变）----
    r = int(S * 0.22)
    top = (30, 40, 62)
    bot = (13, 16, 24)
    grad = Image.new("RGB", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        f = y / S
        for x in range(0, S, 8):
            fx = x / S
            c = lerp(top, bot, (f * 0.65 + fx * 0.35))
            gd.rectangle([x, y, x + 8, y], fill=c)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=r, fill=255)
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    # 内描边高光
    d.rounded_rectangle([3, 3, S - 4, S - 4], radius=r - 2,
                        outline=(255, 255, 255, 26), width=3)

    # ---- 环形路线 ----
    cx, cy = S / 2, S / 2 - S * 0.02
    R = S * 0.30
    lw = int(S * 0.052)
    box = [cx - R, cy - R, cx + R, cy + R]
    # 全程（暗）
    d.arc(box, start=0, end=360, fill=(255, 255, 255, 46), width=lw)
    # 已跑（橙，-90° → 150°）
    d.arc(box, start=-90, end=150, fill=(255, 122, 69, 255), width=lw)

    # 起点（空心圆）
    import math
    sx = cx + R * math.cos(math.radians(-90))
    sy = cy + R * math.sin(math.radians(-90))
    rr = int(S * 0.028)
    d.ellipse([sx - rr, sy - rr, sx + rr, sy + rr],
              outline=(255, 255, 255, 230), width=int(S * 0.014))

    # 终点发光定位点
    ex = cx + R * math.cos(math.radians(150))
    ey = cy + R * math.sin(math.radians(150))
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gdd = ImageDraw.Draw(glow)
    for gr, ga in ((int(S * 0.075), 70), (int(S * 0.05), 120)):
        gdd.ellipse([ex - gr, ey - gr, ex + gr, ey + gr], fill=(255, 122, 69, ga))
    glow = glow.filter(ImageFilter.GaussianBlur(int(S * 0.02)))
    img = Image.alpha_composite(img, glow)
    d = ImageDraw.Draw(img)
    cr = int(S * 0.030)
    d.ellipse([ex - cr, ey - cr, ex + cr, ey + cr], fill=(255, 255, 255, 255))
    d.ellipse([ex - cr, ey - cr, ex + cr, ey + cr],
              outline=(255, 122, 69, 255), width=int(S * 0.014))

    # ---- 中心数据柱（代表数据叠加）----
    bw = int(S * 0.052)
    gap = int(S * 0.055)
    base_y = cy + S * 0.115
    heights = [0.10, 0.17, 0.13, 0.21]
    cols = [(255, 255, 255, 150), (255, 122, 69, 235),
            (255, 255, 255, 150), (120, 224, 166, 235)]
    n = len(heights)
    tot = n * bw + (n - 1) * gap
    x0 = cx - tot / 2
    for i, (hfrac, c) in enumerate(zip(heights, cols)):
        x = x0 + i * (bw + gap)
        h = S * hfrac
        d.rounded_rectangle([x, base_y - h, x + bw, base_y],
                            radius=int(bw * 0.35), fill=c)

    # ---- 顶部细小心率脉冲线 ----
    pts = [(cx - S * 0.13, cy - S * 0.16), (cx - S * 0.07, cy - S * 0.16),
           (cx - S * 0.04, cy - S * 0.22), (cx, cy - S * 0.10),
           (cx + S * 0.04, cy - S * 0.22), (cx + S * 0.07, cy - S * 0.16),
           (cx + S * 0.13, cy - S * 0.16)]
    d.line(pts, fill=(255, 122, 69, 230), width=int(S * 0.02), joint="curve")

    img = img.resize((S, S))
    # 输出多尺寸
    out_png = OUT / "icon.png"
    img256 = img.resize((256, 256), Image.LANCZOS)
    img256.save(out_png)
    img.save(OUT / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                                      (64, 64), (128, 128), (256, 256)])
    print("saved", out_png, OUT / "icon.ico")


if __name__ == "__main__":
    main()
