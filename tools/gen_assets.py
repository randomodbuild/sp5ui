#!/usr/bin/env python3
# Generate the sp5ui font/icon assets.
#
# Rasterizes Inter (SIL OFL 1.1) and Material Icons (Apache 2.0) plus a few
# hand-drawn icons into 4-bit alpha bitmaps and writes:
#   src/sp5ui_assets.h       - C tables compiled into the MCU firmware
#   klippy/sp5ui/metrics.py  - glyph advances/cell heights for host layout
#   tools/sim_assets.json    - the same bitmaps, for tools/simulate.py
#
# Usage: python3 tools/gen_assets.py   (needs Pillow)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json, math, os, sys
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTDIR = os.path.join(ROOT, 'fonts')

# Character codes: printable ASCII plus a few extras mapped after '~'.
FIRST_CODE = 32
EXTRA_CHARS = ['…', '°', '·', '–', '×', 'µ', '•']  # … ° · – × µ •
CHARS = [chr(c) for c in range(32, 127)] + EXTRA_CHARS
GAMMA = 0.80   # alpha exponent: <1 keeps light-on-dark text from looking thin

# Text fonts: (name, file, pixel size, subset or None for all CHARS)
TEXT_FONTS = [
    ('small', 'Inter-Medium.ttf', 15, None),
    ('body',  'Inter-SemiBold.ttf', 18, None),
    ('title', 'Inter-SemiBold.ttf', 23, None),
    ('big',   'Inter-SemiBold.ttf', 44, '0123456789%.:/- °–'),
]

# Icons: name -> Material codepoint, or a 'draw_*' function name below
ICONS = [
    ('home', 0xe88a), ('heat', 0xe80e), ('pause', 0xe034), ('play', 0xe037),
    ('stop', 0xe047), ('more', 0xe5d3), ('tune', 0xe429), ('back', 0xe5c4),
    ('fan', 0xe332), ('speed', 0xe01f), ('zoffset', 0xe259), ('time', 0xe8b5),
    ('timer', 0xe425), ('layers', 0xe53b), ('motors', 0xe898),
    ('screen_off', 0xe3a8), ('restart', 0xe5d5), ('warning', 0xe002),
    ('error', 0xe000), ('ok', 0xe86c), ('info', 0xe88e), ('cool', 0xeb3b),
    ('file', 0xe873), ('close', 0xe5cd), ('check', 0xe5ca),
    ('minus', 0xe15b), ('plus', 0xe145), ('move', 0xe89f),
    ('up', 0xe5d8), ('down', 0xe5db), ('left', 0xe5c4), ('right', 0xe5c8),
    ('load', 0xe884), ('unload', 0xe255), ('flow', 0xe91c),
    ('nozzle', 'draw_nozzle'), ('bed', 'draw_bed'), ('level', 'draw_level'),
    ('spool', 'draw_spool'),
    # Wi-Fi, keyboard and touch calibration
    ('wifi', 0xe63e), ('lock', 0xe897), ('backspace', 0xe14a),
    ('eye', 0xe8f4), ('eye_off', 0xe8f5), ('touch', 0xe913),
    ('wifi_0', 'draw_wifi_0'), ('wifi_1', 'draw_wifi_1'),
    ('wifi_2', 'draw_wifi_2'), ('wifi_3', 'draw_wifi_3'),
    ('wifi_4', 'draw_wifi_4'), ('shift', 'draw_shift'),
    ('shift_on', 'draw_shift_on'),
]
# Icon fonts: (name, pixel size, subset of icon names or None for all)
ICON_FONTS = [
    ('icon_s', 22, None),
    ('icon_l', 34, None),
    ('icon_xl', 60, ['warning', 'error', 'ok', 'info', 'stop', 'restart']),
]
FONT_ORDER = [f[0] for f in TEXT_FONTS] + [f[0] for f in ICON_FONTS]

######################################################################
# Hand-drawn icons (24x24 design grid like Material, drawn at 16x)
######################################################################

SS = 16

def _canvas():
    im = Image.new('L', (24 * SS, 24 * SS), 0)
    return im, ImageDraw.Draw(im)

def _p(*pts):
    return [(x * SS, y * SS) for x, y in pts]

def draw_nozzle():
    im, d = _canvas()
    d.rectangle(_p((9.5, 1.5), (14.5, 5)), fill=255)            # heat break
    d.rounded_rectangle(_p((4.5, 5), (19.5, 13.5)), radius=2 * SS, fill=255)
    d.polygon(_p((7.5, 13.5), (16.5, 13.5), (13.6, 18.6), (10.4, 18.6)),
              fill=255)                                          # nozzle
    d.rectangle(_p((10.9, 18.4), (13.1, 21)), fill=255)          # tip
    d.rectangle(_p((7, 8), (17, 10.4)), fill=0)                  # fin slot
    return im

def draw_bed():
    im, d = _canvas()
    d.rounded_rectangle(_p((2, 16.5), (22, 20.5)), radius=1.5 * SS, fill=255)
    for cx in (7, 12, 17):
        pts = []
        for i in range(41):
            y = 3 + 10.5 * i / 40.0
            x = cx + 1.4 * math.sin((y - 3) / 10.5 * 2 * math.pi)
            pts.append((x * SS, y * SS))
        d.line(pts, fill=255, width=int(2.1 * SS), joint='curve')
        for (x, y) in (pts[0], pts[-1]):
            r = 1.05 * SS
            d.ellipse((x - r, y - r, x + r, y + r), fill=255)
    return im

def draw_level():
    im, d = _canvas()
    d.rounded_rectangle(_p((2, 11), (22, 13.2)), radius=1 * SS, fill=255)
    # left: arrow down onto the bar, right: arrow up from below
    d.rectangle(_p((5.9, 2), (8.1, 6)), fill=255)
    d.polygon(_p((3.5, 5.5), (10.5, 5.5), (7, 9.5)), fill=255)
    d.rectangle(_p((15.9, 18), (18.1, 22)), fill=255)
    d.polygon(_p((13.5, 18.5), (20.5, 18.5), (17, 14.5)), fill=255)
    return im

def draw_spool():
    im, d = _canvas()
    d.ellipse(_p((2.5, 2.5), (21.5, 21.5)), fill=255)
    d.ellipse(_p((5, 5), (19, 19)), fill=0)
    d.ellipse(_p((9, 9), (15, 15)), fill=255)
    d.ellipse(_p((10.8, 10.8), (13.2, 13.2)), fill=0)
    for ang in (90, 210, 330):
        a = math.radians(ang)
        x0, y0 = 12 + 3 * math.cos(a), 12 + 3 * math.sin(a)
        x1, y1 = 12 + 7.5 * math.cos(a), 12 + 7.5 * math.sin(a)
        d.line(_p((x0, y0), (x1, y1)), fill=255, width=int(1.8 * SS))
    return im

# Wi-Fi signal: a wedge, lit up to the level, the rest dim
WIFI_RADII = (0, 7.5, 11.5, 15.5, 20)

def _wifi(level):
    im, d = _canvas()
    def wedge(r, fill):
        cx, cy = 12 * SS, 20.5 * SS
        d.pieslice((cx - r * SS, cy - r * SS, cx + r * SS, cy + r * SS),
                   225, 315, fill=fill)
    wedge(WIFI_RADII[-1], 64)
    if level:
        wedge(WIFI_RADII[level], 255)
    return im

def draw_wifi_0(): return _wifi(0)
def draw_wifi_1(): return _wifi(1)
def draw_wifi_2(): return _wifi(2)
def draw_wifi_3(): return _wifi(3)
def draw_wifi_4(): return _wifi(4)

SHIFT_PTS = ((12, 3.5), (20.5, 12.5), (15.5, 12.5), (15.5, 20),
             (8.5, 20), (8.5, 12.5), (3.5, 12.5))

def draw_shift():
    im, d = _canvas()
    pts = _p(*SHIFT_PTS)
    d.line(pts + [pts[0]], fill=255, width=int(2 * SS), joint='curve')
    return im

def draw_shift_on():
    im, d = _canvas()
    pts = _p(*SHIFT_PTS)
    d.polygon(pts, fill=255)
    d.line(pts + [pts[0]], fill=255, width=int(2 * SS), joint='curve')
    return im

######################################################################
# Rasterizing
######################################################################

def quant(a):
    if a <= 0:
        return 0
    return max(0, min(15, int(round(15.0 * (a / 255.0) ** GAMMA))))

def crop_glyph(img, adv, cell_h):
    # img: 'L' image exactly adv x cell_h. Returns (x0,y0,w,h,nibbles)
    px = img.load()
    vals = [[quant(px[x, y]) for x in range(adv)] for y in range(cell_h)]
    xs = [x for x in range(adv) for y in range(cell_h) if vals[y][x]]
    ys = [y for y in range(cell_h) for x in range(adv) if vals[y][x]]
    if not xs:
        return (0, 0, 0, 0, [])
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    nib = [vals[y][x] for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
    return (x0, y0, x1 - x0 + 1, y1 - y0 + 1, nib)

def build_text_font(name, fname, size, subset):
    font = ImageFont.truetype(os.path.join(FONTDIR, fname), size)
    asc, desc = font.getmetrics()
    capt = font.getbbox('H', anchor='ls')[1]          # negative: above base
    cap_h = -capt
    chars = subset if subset else ''.join(CHARS)
    top = min(font.getbbox(c, anchor='ls')[1] for c in chars if c.strip())
    bot = max(font.getbbox(c, anchor='ls')[3] for c in chars if c.strip())
    half = max(-top - cap_h / 2.0, bot + cap_h / 2.0)
    cell_h = int(math.ceil(2 * half))
    base = int(round(cell_h / 2.0 + cap_h / 2.0))
    glyphs, clipped = [], []
    for c in CHARS:
        if subset is not None and c not in subset:
            glyphs.append((0, (0, 0, 0, 0, [])))
            continue
        adv = int(round(font.getlength(c)))
        if adv <= 0:
            glyphs.append((0, (0, 0, 0, 0, [])))
            continue
        pad = size
        big = Image.new('L', (adv + 2 * pad, cell_h), 0)
        ImageDraw.Draw(big).text((pad, base), c, font=font, fill=255,
                                 anchor='ls')
        bb = big.getbbox()
        if bb and (bb[0] < pad or bb[2] > pad + adv):
            clipped.append(c)
        img = big.crop((pad, 0, pad + adv, cell_h))
        glyphs.append((adv, crop_glyph(img, adv, cell_h)))
    if clipped:
        print('  %s: side-bearing clipped: %s' % (name, ''.join(clipped)))
    return dict(name=name, cell_h=cell_h, glyphs=glyphs, kind='text')

def render_icon(spec, size):
    if isinstance(spec, str):
        hi = globals()[spec]()
        img = hi.resize((size, size), Image.LANCZOS)
        return img
    font = ImageFont.truetype(os.path.join(FONTDIR, 'MaterialIcons-Regular.woff2'),
                              size * 4)
    hi = Image.new('L', (size * 4, size * 4), 0)
    ImageDraw.Draw(hi).text((0, 0), chr(spec), font=font, fill=255)
    return hi.resize((size, size), Image.LANCZOS)

def build_icon_font(name, size, subset):
    glyphs = []
    for i in range(len(CHARS)):
        if i >= len(ICONS):
            glyphs.append((0, (0, 0, 0, 0, [])))
            continue
        iname, spec = ICONS[i]
        if subset is not None and iname not in subset:
            glyphs.append((size, (0, 0, 0, 0, [])))
            continue
        img = render_icon(spec, size)
        glyphs.append((size, crop_glyph(img, size, size)))
    return dict(name=name, cell_h=size, glyphs=glyphs, kind='icon')

######################################################################
# Output
######################################################################

def pack_nibbles(nib):
    out = bytearray()
    for i in range(0, len(nib), 2):
        hi = nib[i]
        lo = nib[i + 1] if i + 1 < len(nib) else 0
        out.append((hi << 4) | lo)
    return out

def write_c(fonts, path):
    lines = ['// Generated by tools/gen_assets.py - do not edit.',
             '// Text: Inter, Copyright (c) 2016 The Inter Project Authors,',
             '//   SIL Open Font License 1.1 (see fonts/Inter-OFL.txt).',
             '// Icons: Material Icons, Copyright Google LLC, Apache License',
             '//   2.0 (see fonts/MaterialIcons-LICENSE.txt); plus original',
             '//   nozzle/bed/level/spool/wifi/shift drawings.',
             '',
             '#define SP5UI_FIRST_CODE %d' % FIRST_CODE,
             '#define SP5UI_NUM_CODES %d' % len(CHARS),
             '#define SP5UI_NUM_FONTS %d' % len(fonts), '']
    total = 0
    for fi, f in enumerate(fonts):
        bits = bytearray()
        entries = []
        for adv, (x0, y0, w, h, nib) in f['glyphs']:
            off = len(bits)
            bits += pack_nibbles(nib)
            entries.append((off, adv, x0, y0, w, h))
        assert len(bits) < 65536, f['name']
        total += len(bits) + 8 * len(entries)
        lines.append('// font %d: %s (cell height %d)' % (fi, f['name'], f['cell_h']))
        lines.append('static const uint8_t sp5ui_bits_%d[%d] = {' % (fi, max(1, len(bits))))
        data = bits if bits else bytearray(1)
        for i in range(0, len(data), 24):
            lines.append('    ' + ','.join('0x%02x' % b for b in data[i:i + 24]) + ',')
        lines.append('};')
        lines.append('static const struct sp5ui_glyph sp5ui_glyphs_%d[%d] = {' % (fi, len(entries)))
        for e in entries:
            lines.append('    {%d,%d,%d,%d,%d,%d},' % e)
        lines.append('};')
        lines.append('')
    lines.append('static const struct sp5ui_font sp5ui_fonts[SP5UI_NUM_FONTS] = {')
    for fi, f in enumerate(fonts):
        lines.append('    { sp5ui_bits_%d, sp5ui_glyphs_%d, %d }, // %s'
                     % (fi, fi, f['cell_h'], f['name']))
    lines.append('};')
    with open(path, 'w') as fh:
        fh.write('\n'.join(lines) + '\n')
    return total

def write_metrics(fonts, path):
    out = ['# Generated by tools/gen_assets.py - do not edit.',
           'FIRST_CODE = %d' % FIRST_CODE,
           'EXTRA_CHARS = %r' % (''.join(EXTRA_CHARS),),
           'FONT_IDS = %r' % ({f['name']: i for i, f in enumerate(fonts)},),
           'CELL_H = %r' % ({f['name']: f['cell_h'] for f in fonts},),
           'ICON_CODES = %r' % ({n: FIRST_CODE + i for i, (n, s) in enumerate(ICONS)},),
           'ADVANCE = {']
    for f in fonts:
        out.append('    %r: %r,' % (f['name'], [g[0] for g in f['glyphs']]))
    out.append('}')
    with open(path, 'w') as fh:
        fh.write('\n'.join(out) + '\n')

def write_sim(fonts, path):
    data = {'first_code': FIRST_CODE, 'fonts': []}
    for f in fonts:
        data['fonts'].append({
            'name': f['name'], 'cell_h': f['cell_h'],
            'glyphs': [[adv, x0, y0, w, h, ''.join('%x' % n for n in nib)]
                       for adv, (x0, y0, w, h, nib) in f['glyphs']]})
    with open(path, 'w') as fh:
        json.dump(data, fh, separators=(',', ':'))

def main():
    assert len(ICONS) <= len(CHARS)
    fonts = []
    for name, fname, size, subset in TEXT_FONTS:
        fonts.append(build_text_font(name, fname, size, subset))
    for name, size, subset in ICON_FONTS:
        fonts.append(build_icon_font(name, size, subset))
    for f in fonts:
        print('  %-8s cell_h=%d' % (f['name'], f['cell_h']))
    nbytes = write_c(fonts, os.path.join(ROOT, 'src', 'sp5ui_assets.h'))
    write_metrics(fonts, os.path.join(ROOT, 'klippy', 'sp5ui', 'metrics.py'))
    write_sim(fonts, os.path.join(ROOT, 'tools', 'sim_assets.json'))
    print('asset flash size: %d bytes' % nbytes)

if __name__ == '__main__':
    main()
