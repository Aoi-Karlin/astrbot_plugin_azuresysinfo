"""生成内置背景壁纸：深蓝极光 + 冷暖光斑，给毛玻璃提供折射层次。

    python .tools/make_bg.py
"""

import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageStat

W, H = 1600, 2000
OUT = Path(__file__).resolve().parent.parent / "assets" / "bg_aurora.jpg"
OUT.parent.mkdir(exist_ok=True)

random.seed(7121999)

# --- 底：竖向深蓝渐变
base = Image.new("RGB", (W, H))
top = (9, 13, 34)
bottom = (20, 18, 58)
draw = ImageDraw.Draw(base)
for y in range(H):
    t = y / (H - 1)
    draw.line([(0, y), (W, y)], fill=tuple(round(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))

# --- 光斑：大半径模糊圆，screen 叠加（低强度，避免叠成白）
blobs = Image.new("RGB", (W, H), (0, 0, 0))
bdraw = ImageDraw.Draw(blobs)
palette = [
    (26, 74, 210),   # 电光蓝
    (0, 130, 190),   # 青
    (96, 64, 200),   # 紫罗兰
    (150, 40, 110),  # 品红
    (0, 150, 130),   # 青绿
    (200, 120, 40),  # 暖橙
]
spots = [
    (0.12, 0.14, 0.40, 0),
    (0.88, 0.12, 0.34, 2),
    (0.74, 0.40, 0.40, 1),
    (0.20, 0.50, 0.34, 3),
    (0.52, 0.74, 0.44, 2),
    (0.94, 0.84, 0.34, 1),
    (0.06, 0.90, 0.32, 4),
    (0.42, 0.28, 0.22, 5),
]
for cx, cy, r, color in spots:
    radius = int(r * W)
    x, y = int(cx * W), int(cy * H)
    bdraw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=palette[color])

blobs = blobs.filter(ImageFilter.GaussianBlur(170))
blobs = ImageEnhance.Brightness(blobs).enhance(0.34)
image = ImageChops.screen(base, blobs)

# --- 右上角光源：给玻璃一个明确的折射方向
glow = Image.new("RGB", (W, H), (0, 0, 0))
glow_draw = ImageDraw.Draw(glow)
glow_draw.ellipse(
    [int(0.55 * W), int(-0.10 * H), int(1.20 * W), int(0.42 * H)],
    fill=(150, 215, 255),
)
glow = glow.filter(ImageFilter.GaussianBlur(200))
glow = ImageEnhance.Brightness(glow).enhance(0.42)
image = ImageChops.screen(image, glow)

# --- 散景光点：玻璃模糊需要高频细节才看得出来
bokeh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
bokeh_draw = ImageDraw.Draw(bokeh)
for _ in range(46):
    bx = random.uniform(0, W)
    by = random.uniform(0, H)
    radius = random.uniform(5, 38)
    alpha = random.randint(26, 96)
    tint = random.choice([(210, 240, 255), (150, 220, 255), (205, 190, 255)])
    bokeh_draw.ellipse(
        [bx - radius, by - radius, bx + radius, by + radius],
        fill=(*tint, alpha),
    )
bokeh = bokeh.filter(ImageFilter.GaussianBlur(3))
image = Image.alpha_composite(image.convert("RGBA"), bokeh).convert("RGB")

# --- 斜向光带，模拟窗光
beam = Image.new("RGB", (W, H), (0, 0, 0))
bdraw = ImageDraw.Draw(beam)
bdraw.polygon(
    [(int(-0.1 * W), int(0.42 * H)), (int(0.55 * W), int(-0.1 * H)),
     (int(0.78 * W), int(0.06 * H)), (int(0.12 * W), int(0.66 * H))],
    fill=(70, 110, 190),
)
beam = beam.filter(ImageFilter.GaussianBlur(240))
beam = ImageEnhance.Brightness(beam).enhance(0.55)
image = ImageChops.screen(image, beam)

# --- 暗角
vignette = Image.new("L", (W, H), 0)
vdraw = ImageDraw.Draw(vignette)
vdraw.ellipse([int(-0.25 * W), int(-0.2 * H), int(1.25 * W), int(1.2 * H)], fill=255)
vignette = vignette.filter(ImageFilter.GaussianBlur(260))
dark = Image.new("RGB", (W, H), (4, 6, 16))
image = Image.composite(image, dark, vignette)

# --- 细噪点，消除渐变色带（低透明度混合，只扰动 ±3 左右）
noise = Image.effect_noise((W, H), 8).convert("L")
noise_rgb = Image.merge("RGB", (noise, noise, noise))
image = Image.blend(image, noise_rgb, 0.015)

image.save(OUT, "JPEG", quality=90, optimize=True, progressive=True)
print(f"{OUT} {OUT.stat().st_size // 1024} KB")
