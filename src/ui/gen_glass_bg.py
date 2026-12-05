#!/usr/bin/env python3
"""用 AppKit/CIFilter 生成一张磨砂玻璃背景图（浅色 + 彩色模糊光斑 + 细微噪点）。"""
import sys
from AppKit import (NSImage, NSBitmapImageRep, NSColor, NSBezierPath,
                    NSMakeRect, NSGraphicsContext, NSCompositeSourceOver)
from Foundation import NSURL
W, H = 800, 1000

img = NSImage.alloc().initWithSize_((W, H))
img.lockFocus()

# 浅色底渐变
for y in range(0, H, 2):
    t = y / H
    r = int(238 + 10*t); g = int(242 + 8*t); b = int(248 + 6*t)
    NSColor.colorWithCalibratedRed_green_blue_alpha_(r/255, g/255, b/255, 1.0).setFill()
    NSBezierPath.fillRect_(NSMakeRect(0, y, W, 2))

# 柔和彩色光斑 (位置, 半径, 颜色) —— 均匀分布，模拟磨砂玻璃后的彩色桌面
blobs = [
    (0.12, 0.12, 340, (0.38, 0.60, 0.95)),   # 左上蓝
    (0.88, 0.20, 320, (0.96, 0.52, 0.70)),   # 右上粉
    (0.10, 0.50, 300, (0.45, 0.85, 0.78)),   # 左中青
    (0.90, 0.55, 340, (0.55, 0.68, 0.98)),   # 右中蓝紫
    (0.18, 0.88, 320, (0.98, 0.80, 0.50)),   # 左下暖黄
    (0.82, 0.90, 340, (0.60, 0.85, 0.95)),   # 右下青蓝
    (0.50, 0.35, 280, (0.85, 0.70, 0.98)),   # 中上淡紫
    (0.50, 0.72, 300, (0.95, 0.65, 0.80)),   # 中下粉
]
for (fx, fy, rad, (cr, cg, cb)) in blobs:
    cx, cy = W*fx, H*fy
    for k in range(24, 0, -1):
        rr = rad*k/24
        a = 0.055 * (1 - k/26)
        NSColor.colorWithCalibratedRed_green_blue_alpha_(cr, cg, cb, a).setFill()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx-rr, cy-rr, rr*2, rr*2)).fill()

img.unlockFocus()

# 直接保存（光斑用多层低透明圆叠加，本身已柔和）
tiff = img.TIFFRepresentation()
rep = NSBitmapImageRep.alloc().initWithData_(tiff)
png = rep.representationUsingType_properties_(4, None)  # NSPNGFileType=4
outpath = sys.argv[1] if len(sys.argv) > 1 else "glass_bg.png"
png.writeToFile_atomically_(outpath, True)
print("SAVED", outpath)
