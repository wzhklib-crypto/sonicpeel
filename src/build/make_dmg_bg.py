#!/usr/bin/env python3
# 生成 DMG 安装窗口背景图（640x420，先 4 倍绘制再缩小）
from PIL import Image, ImageDraw, ImageFilter, ImageFont
import random

S = 4
W, H = 640 * S, 420 * S
img = Image.new("RGB", (W, H), (247, 245, 252))
d = ImageDraw.Draw(img, "RGBA")

# 柔和渐变底
for y in range(H):
    t = y / H
    r = int(250 - 6 * t); g = int(247 - 4 * t); b = int(255 - 6 * t)
    d.line([(0, y), (W, y)], fill=(r, g, b))

# 彩色雾团（和 app 玻璃底纹同一套色）
random.seed(7)
blobs = [
    (0.12, 0.10, 0.42, (150, 178, 255, 90)),
    (0.88, 0.05, 0.38, (255, 176, 208, 80)),
    (0.72, 0.92, 0.45, (186, 165, 255, 70)),
    (0.05, 0.85, 0.40, (168, 226, 255, 70)),
]
for cx, cy, rr, col in blobs:
    r = int(rr * W)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.ellipse([cx * W - r, cy * H - r, cx * W + r, cy * H + r], fill=col)
    layer = layer.filter(ImageFilter.GaussianBlur(int(60 * S)))
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
d = ImageDraw.Draw(img, "RGBA")

TITLE = "/System/Library/Fonts/STHeiti Medium.ttc"
BODY = "/System/Library/Fonts/Hiragino Sans GB.ttc"

def font(path, size):
    return ImageFont.truetype(path, int(size * S))

def center(text, fy, f, fill):
    tw = d.textlength(text, font=f)
    d.text(((W - tw) / 2, fy * S), text, font=f, fill=fill)

INK = (26, 26, 34, 255)
SUB = (104, 106, 122, 255)
ACCENT = (58, 92, 235, 255)

# 标题
center("安装 SonicPeel", 40, font(TITLE, 30), INK)
center("把左边的 SonicPeel 拖到右边的「应用程序」文件夹", 86, font(BODY, 14), SUB)

# 中间箭头（图标位置：左 160pt、右 480pt，垂直中心 232pt）
y = 200 * S
x0, x1 = 236 * S, 404 * S
d.line([(x0, y), (x1 - 14 * S, y)], fill=ACCENT, width=int(3.2 * S))
d.polygon([(x1, y), (x1 - 20 * S, y - 11 * S), (x1 - 20 * S, y + 11 * S)], fill=ACCENT)

# 底部提示
center("第一次打开：右键点图标 → 选「打开」", 372, font(BODY, 12), (120, 122, 140, 255))
center("SonicPeel 1.0  ·  全程离线，不上传任何音频", 393, font(BODY, 10.5), (150, 152, 168, 255))

out = img.resize((640, 420), Image.LANCZOS)
out.save("/tmp/dmg_bg.png")
print("saved /tmp/dmg_bg.png", out.size)
