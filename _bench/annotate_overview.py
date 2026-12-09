"""给界面截图加区域标注（编号圆圈），用于手册的「界面速览」"""
import os
from PIL import Image, ImageDraw, ImageFont

SRC = r"d:\CPUUsageTrack\docs\images\01_idle.png"
OUT = r"d:\CPUUsageTrack\docs\images\00_overview.png"

img = Image.open(SRC).convert("RGB")
draw = ImageDraw.Draw(img, "RGBA")

# 尝试用系统字体，退化到默认
def load_font(size):
    for name in ("Dengb.ttf", "Deng.ttf", "msyhbd.ttc", "msyh.ttc",
                 "simhei.ttf", "simsun.ttc", "arialbd.ttf"):
        for base in (r"C:\Windows\Fonts",):
            p = os.path.join(base, name)
            if os.path.exists(p):
                try:
                    return ImageFont.truetype(p, size)
                except Exception:
                    continue
    return ImageFont.load_default()


font = load_font(20)
font_small = load_font(15)

ACCENT = (88, 166, 255, 255)      # 蓝色
FILL = (13, 17, 23, 235)

# (编号, 圆圈中心 x, 圆圈中心 y, 标签文字, 标签宽)
marks = [
    (1, 530, 44, "状态栏", 0),
    (2, 24, 120, "图表区", 0),
    (3, 24, 424, "告警列表", 0),
    (4, 24, 552, "控制面板", 0),
    (5, 24, 638, "帧率行", 0),
]

R = 15
for num, cx, cy, label, _ in marks:
    # 实心圆 + 边框
    draw.ellipse([cx - R, cy - R, cx + R, cy + R], fill=ACCENT, outline=(255, 255, 255, 180), width=2)
    txt = str(num)
    bbox = draw.textbbox((0, 0), txt, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text((cx - tw / 2, cy - th / 2 - 2), txt, font=font, fill=(13, 17, 23, 255))
    # 标签文字（半透明底 + 白字）
    lx, ly = cx + R + 8, cy - 11
    tb = draw.textbbox((0, 0), label, font=font_small)
    lw = tb[2] - tb[0]
    draw.rounded_rectangle([lx - 6, ly - 3, lx + lw + 6, ly + 22], radius=4, fill=FILL,
                           outline=(88, 166, 255, 120), width=1)
    draw.text((lx, ly), label, font=font_small, fill=(201, 209, 217, 255))

img.save(OUT, "PNG")
print(f"saved {OUT} {img.size}")
