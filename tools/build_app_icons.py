#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""أيقونات تطبيق لوحة الإدارة (PWA) بهوية مدار الجديدة.

    python3 tools/build_app_icons.py

تكتب في static/app/:
  icon-192.png, icon-512.png            — purpose "any": مربّع بزوايا مدوّرة
  icon-maskable-192.png, -512.png       — purpose "maskable": خلفية كاملة،
                                          والكلمة داخل المنطقة الآمنة (80%)
  apple-touch-icon.png (180)            — iOS يقصّ الزوايا بنفسه، فخلفية كاملة
  favicon-32.png

وأيقونات بوابة الموظف في static/portal/ (icon-192, icon-512, apple-touch-icon):
ملف تعريف البوابة يستعمل الملف نفسه لـ "any" و"maskable"، فتُرسم بخلفية كاملة
والكلمة في المنطقة الآمنة — تصلح للاستعمالين.

الأيقونات مرسومة لا منسوخة: لو تغيّر لون الهوية يُعاد تشغيل الملف.
"""
import os

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'static', 'app')

BG_TOP = (52, 56, 66)      # أفتح قليلًا من الفحمي للعمق
BG_BOTTOM = (22, 24, 29)   # --md-p-hover
INK = (255, 255, 255)
ACCENT = (208, 213, 221)   # --md-n300: خطّ هادئ تحت الكلمة، لا لون حالة
WORD = 'onz'

FONT_CANDIDATES = [
    '/usr/share/fonts/opentype/inter/InterDisplay-Bold.otf',
    '/usr/share/fonts/opentype/inter/Inter-Bold.otf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
]


def _font(size):
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _gradient(size):
    img = Image.new('RGB', (size, size), BG_BOTTOM)
    draw = ImageDraw.Draw(img)
    for y in range(size):
        t = y / max(size - 1, 1)
        c = tuple(round(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * t) for i in range(3))
        draw.line([(0, y), (size, y)], fill=c)
    return img


def _draw_mark(img, safe):
    """الكلمة وخطّها في مربّع عرضه `safe` من مقاس الصورة، في المنتصف."""
    size = img.width
    draw = ImageDraw.Draw(img)
    box = size * safe
    font = _font(round(box * 0.40))
    l, t, r, b = draw.textbbox((0, 0), WORD, font=font)
    w, h = r - l, b - t
    bar_h = max(round(box * 0.035), 2)
    gap = round(box * 0.09)
    total = h + gap + bar_h
    x = (size - w) / 2 - l
    y = (size - total) / 2 - t
    draw.text((x, y), WORD, font=font, fill=INK)
    bar_w = round(box * 0.20)
    by = (size - total) / 2 + h + gap
    draw.rounded_rectangle([(size - bar_w) / 2, by, (size + bar_w) / 2, by + bar_h],
                           radius=bar_h / 2, fill=ACCENT)


def _render(size, *, maskable, rounded):
    scale = 4  # رسم بمقاس أكبر ثم تصغير: حواف ناعمة
    big = size * scale
    img = _gradient(big)
    _draw_mark(img, 0.72 if maskable else 0.92)
    if rounded:
        mask = Image.new('L', (big, big), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, big - 1, big - 1], radius=round(big * 0.22), fill=255)
        out = Image.new('RGBA', (big, big), (0, 0, 0, 0))
        out.paste(img, (0, 0), mask)
        img = out
    return img.resize((size, size), Image.LANCZOS)


def main():
    os.makedirs(OUT, exist_ok=True)
    jobs = {
        'icon-192.png': (192, False, True),
        'icon-512.png': (512, False, True),
        'icon-maskable-192.png': (192, True, False),
        'icon-maskable-512.png': (512, True, False),
        'apple-touch-icon.png': (180, True, False),
        'favicon-32.png': (32, False, True),
    }
    for name, (size, maskable, rounded) in jobs.items():
        _render(size, maskable=maskable, rounded=rounded).save(os.path.join(OUT, name), optimize=True)
        print('wrote', os.path.join('static', 'app', name))
    portal = os.path.join(ROOT, 'static', 'portal')
    for name, size in (('icon-192.png', 192), ('icon-512.png', 512), ('apple-touch-icon.png', 180)):
        _render(size, maskable=True, rounded=False).save(os.path.join(portal, name), optimize=True)
        print('wrote', os.path.join('static', 'portal', name))


if __name__ == '__main__':
    main()
