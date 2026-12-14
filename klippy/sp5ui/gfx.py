# sp5ui drawing primitives: turn rectangles/text into MCU draw ops.
#
# Two op kinds exist on the MCU (see src/sp5ui.c):
#   ('rect', x, y, w, h, r, split, c1, c2, bg)
#       rounded rectangle, anti-aliased corners blended against bg;
#       pixels left of `split` use c1, the rest c2 (progress bars).
#   ('text', x, y, w, h, fa, fg, bg, data)
#       fills the box with bg and draws `data` (font codes) in font
#       fa & 0x0f with alignment fa >> 4 (0=left 1=center 2=right),
#       vertically centered on the font's cap height.
# Colors are RGB565 ints.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
from . import metrics

LEFT, CENTER, RIGHT = 0, 1, 2
MAX_TEXT = 36          # must match SP5UI_MAX_TEXT in the firmware
_ELLIPSIS = metrics.FIRST_CODE + 95          # first extra char

def rgb565(c):
    r, g, b = (c >> 16) & 0xff, (c >> 8) & 0xff, c & 0xff
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)

_CODEMAP = {}
for _i, _ch in enumerate(metrics.EXTRA_CHARS):
    _CODEMAP[_ch] = 127 + _i

def encode(s):
    out = bytearray()
    for ch in s:
        o = ord(ch)
        if 32 <= o < 127:
            out.append(o)
        elif ch in _CODEMAP:
            out.append(_CODEMAP[ch])
        else:
            out.append(ord('?'))
    return bytes(out)

def text_width(data, font):
    adv = metrics.ADVANCE[font]
    first = metrics.FIRST_CODE
    w = 0
    for b in data:
        i = b - first
        if 0 <= i < len(adv):
            w += adv[i]
    return w

def fit(s, font, width):
    """Encode s, truncating with an ellipsis so it fits width pixels
    and the board's MAX_TEXT bytes per text op."""
    data = encode(s)
    ell = bytes([_ELLIPSIS])
    if len(data) > MAX_TEXT:
        data = data[:MAX_TEXT - 1]
        while data and text_width(data + ell, font) > width:
            data = data[:-1]
        return data.rstrip(b' ') + ell
    if text_width(data, font) <= width:
        return data
    while data and text_width(data + ell, font) > width:
        data = data[:-1]
    return data.rstrip(b' ') + ell

def wrap(s, font, width, max_lines):
    """Greedy word wrap into at most max_lines encoded lines."""
    words = s.split()
    lines, cur = [], ''
    for wd in words:
        trial = (cur + ' ' + wd).strip()
        if not cur or (len(trial) <= MAX_TEXT - 2
                       and text_width(encode(trial), font) <= width):
            cur = trial
        else:
            lines.append(cur)
            cur = wd
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1] + ' …'
    return [fit(l, font, width) for l in lines]

class Canvas:
    """Collects ops. Colors are given as 0xRRGGBB."""
    def __init__(self):
        self.ops = []
    def rect(self, x, y, w, h, color, bg, r=0, split=None, color2=None):
        if w <= 0 or h <= 0:
            return
        r = max(0, min(r, w // 2, h // 2))
        if split is None:
            split = w
        c1 = rgb565(color)
        c2 = rgb565(color2 if color2 is not None else color)
        self.ops.append(('rect', x, y, w, h, r, max(0, min(split, w)),
                         c1, c2, rgb565(bg)))
    def text(self, x, y, w, h, s, font, fg, bg, align=LEFT):
        if w <= 0 or h <= 0:
            return
        data = s if isinstance(s, bytes) else fit(s, font, w)
        fa = metrics.FONT_IDS[font] | (align << 4)
        self.ops.append(('text', x, y, w, h, fa, rgb565(fg), rgb565(bg),
                         data))
    def icon(self, x, y, w, h, name, font, fg, bg):
        code = metrics.ICON_CODES[name]
        fa = metrics.FONT_IDS[font] | (CENTER << 4)
        self.ops.append(('text', x, y, w, h, fa, rgb565(fg), rgb565(bg),
                         bytes([code])))
