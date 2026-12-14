#!/usr/bin/env python3
# Pixel-exact simulator of the sp5ui MCU renderer (src/sp5ui.c).
# Renders op lists into a 480x320 RGB565-quantized image so screens can be
# previewed without flashing. The integer math here mirrors the C code.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json, os
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 480, 320

def isqrt(n):
    # Same bitwise integer square root as sp5ui.c
    res, bit = 0, 1 << 30
    while bit > n:
        bit >>= 2
    while bit:
        if n >= res + bit:
            n -= res + bit
            res = (res >> 1) + bit
        else:
            res >>= 1
        bit >>= 2
    return res

def lut(fg, bg):
    fr, fgg, fb = fg >> 11, (fg >> 5) & 0x3f, fg & 0x1f
    br, bgg, bb = bg >> 11, (bg >> 5) & 0x3f, bg & 0x1f
    out = []
    for a in range(16):
        r = (br * (15 - a) + fr * a + 7) // 15
        g = (bgg * (15 - a) + fgg * a + 7) // 15
        b = (bb * (15 - a) + fb * a + 7) // 15
        out.append((r << 11) | (g << 5) | b)
    return out

def to_rgb(c):
    r, g, b = c >> 11, (c >> 5) & 0x3f, c & 0x1f
    return ((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2))

class Sim:
    def __init__(self, assets=os.path.join(HERE, 'sim_assets.json')):
        with open(assets) as f:
            a = json.load(f)
        self.first = a['first_code']
        self.fonts = a['fonts']
        self.fb = [0] * (W * H)

    def put(self, x, y, c):
        if 0 <= x < W and 0 <= y < H:
            self.fb[y * W + x] = c

    def corner_alpha(self, px, py, w, h, r):
        if r <= 0:
            return 15
        if px < r:
            dx = 2 * r - 2 * px - 1
        elif px >= w - r:
            dx = 2 * px + 1 - 2 * (w - r)
        else:
            return 15
        if py < r:
            dy = 2 * r - 2 * py - 1
        elif py >= h - r:
            dy = 2 * py + 1 - 2 * (h - r)
        else:
            return 15
        d16 = isqrt(64 * (dx * dx + dy * dy))
        cov = 16 * r + 8 - d16
        return 0 if cov <= 0 else (15 if cov >= 15 else cov)

    def op_rect(self, x, y, w, h, r, split, c1, c2, bg):
        l1, l2 = lut(c1, bg), lut(c2, bg)
        for py in range(h):
            for px in range(w):
                a = self.corner_alpha(px, py, w, h, r)
                self.put(x + px, y + py, (l1 if px < split else l2)[a])

    def op_text(self, x, y, w, h, fa, fg, bg, data):
        font = self.fonts[fa & 0x0f]
        align = fa >> 4
        glyphs = font['glyphs']
        cell_h = font['cell_h']
        gl = []
        for b in data:
            i = b - self.first
            if 0 <= i < len(glyphs) and glyphs[i][0]:
                gl.append(glyphs[i])
        total = sum(g[0] for g in gl)
        if align == 1:
            xs = (w - total) >> 1
        elif align == 2:
            xs = w - total
        else:
            xs = 0
        voff = (h - cell_h) >> 1
        lt = lut(fg, bg)
        for py in range(h):
            ty = py - voff
            gi, gx = 0, 0
            for px in range(w):
                a = 0
                tx = px - xs
                if 0 <= ty < cell_h and 0 <= tx < total:
                    while tx >= gx + gl[gi][0]:
                        gx += gl[gi][0]
                        gi += 1
                    adv, x0, y0, gw, gh, bits = gl[gi]
                    lx = tx - gx - x0
                    ly = ty - y0
                    if 0 <= lx < gw and 0 <= ly < gh:
                        a = int(bits[ly * gw + lx], 16)
                self.put(x + px, y + py, lt[a])

    def run(self, ops):
        for op in ops:
            if op[0] == 'rect':
                self.op_rect(*op[1:])
            elif op[0] == 'text':
                self.op_text(*op[1:])

    def image(self, scale=1):
        im = Image.new('RGB', (W, H))
        im.putdata([to_rgb(c) for c in self.fb])
        if scale != 1:
            im = im.resize((W * scale, H * scale), Image.NEAREST)
        return im
