"""Draw the face-cover sticker as a transparent PNG.

A soft, puffy white cloud with a sleepy closed-eye face and blush, in the
style of the privacy sticker used by the benchmark creator. The centre is
fully opaque so it hides a face; only the outer rim fades out.
"""
import math
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

N = 1024            # output size
SS = 3              # supersampling for smooth strokes
M = N * SS


def px(v):
    return v * M


def stroke(draw, points, width, fill):
    """Polyline with round caps and joins."""
    draw.line(points, fill=fill, width=int(width), joint='curve')
    r = width / 2
    for x, y in (points[0], points[-1]):
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)


def arc_points(cx, cy, rx, ry, start, end, steps=48):
    return [(cx + rx * math.cos(math.radians(a)), cy + ry * math.sin(math.radians(a)))
            for a in np.linspace(start, end, steps)]


def body():
    """Puffy cloud: a main disc plus overlapping puffs, feathered at the rim."""
    mask = Image.new('L', (M, M), 0); d = ImageDraw.Draw(mask)
    c = M / 2; main = px(.33)
    d.ellipse([c - main, c - main, c + main, c + main], fill=255)
    for k in range(9):
        a = math.radians(k * 40 + 10); r = px(.105 + .012 * (k % 3))
        x = c + math.cos(a) * px(.30); y = c + math.sin(a) * px(.30)
        d.ellipse([x - r, y - r, x + r, y + r], fill=255)
    solid = mask.filter(ImageFilter.GaussianBlur(px(.012)))
    glow = mask.filter(ImageFilter.GaussianBlur(px(.05)))
    alpha = np.maximum(np.asarray(solid, np.float32), np.asarray(glow, np.float32) * .75)
    # Very light cool shading toward the lower edge gives the cloud some volume.
    yy = np.linspace(0, 1, M)[:, None]
    shade = np.clip((yy - .55) / .35, 0, 1) * 14
    rgb = np.stack([255 - shade, 255 - shade * .7, 255 - shade * .2], -1).repeat(M, 1).reshape(M, M, 3) if False else None
    base = np.zeros((M, M, 4), np.float32)
    base[..., 0] = 255 - shade; base[..., 1] = 255 - shade * .75; base[..., 2] = 255 - shade * .35
    base[..., 3] = alpha
    return Image.fromarray(base.clip(0, 255).astype(np.uint8), 'RGBA')


def blush():
    layer = Image.new('RGBA', (M, M), (0, 0, 0, 0)); d = ImageDraw.Draw(layer)
    for cx in (.335, .665):
        d.ellipse([px(cx - .075), px(.565), px(cx + .075), px(.645)], fill=(255, 140, 165, 150))
    layer = layer.filter(ImageFilter.GaussianBlur(px(.018)))
    d = ImageDraw.Draw(layer)
    for cx in (.335, .665):                      # three short shy strokes
        for k in (-1, 0, 1):
            x = px(cx + k * .03)
            stroke(d, [(x - px(.007), px(.618)), (x + px(.007), px(.592))], px(.0085), (240, 105, 135, 230))
    return layer


def face():
    layer = Image.new('RGBA', (M, M), (0, 0, 0, 0)); d = ImageDraw.Draw(layer)
    ink = (58, 42, 46, 255)
    for cx in (.385, .615):                      # sleepy closed eyes
        stroke(d, arc_points(px(cx), px(.515), px(.052), px(.04), 15, 165), px(.019), ink)
        for a, length in ((150, .028), (125, .026)) if cx < .5 else ((30, .028), (55, .026)):
            # little lashes on the outer corner
            x0, y0 = px(cx) + px(.052) * math.cos(math.radians(a)), px(.515) + px(.04) * math.sin(math.radians(a))
            out = math.radians(a)
            stroke(d, [(x0, y0), (x0 + math.cos(out) * px(length), y0 + math.sin(out) * px(length))], px(.011), ink)
    # tiny cat-like mouth
    stroke(d, arc_points(px(.485), px(.568), px(.015), px(.014), 10, 170, 24), px(.011), ink)
    stroke(d, arc_points(px(.515), px(.568), px(.015), px(.014), 10, 170, 24), px(.011), ink)
    return layer


def sparkles():
    layer = Image.new('RGBA', (M, M), (0, 0, 0, 0)); d = ImageDraw.Draw(layer)
    for x, y, r in ((.27, .36, .028), (.74, .33, .02)):
        x, y, r = px(x), px(y), px(r)
        d.polygon([(x, y - r), (x + r * .28, y - r * .28), (x + r, y), (x + r * .28, y + r * .28),
                   (x, y + r), (x - r * .28, y + r * .28), (x - r, y), (x - r * .28, y - r * .28)], fill=(255, 214, 120, 235))
    return layer


def main(path):
    img = body()
    for layer in (blush(), face(), sparkles()):
        img = Image.alpha_composite(img, layer)
    img.resize((N, N), Image.LANCZOS).save(path)


if __name__ == '__main__':
    main(sys.argv[1])
