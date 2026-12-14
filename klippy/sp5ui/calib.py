# sp5ui touch calibration (SCREEN_CALIBRATE).
#
# Five targets are shown one at a time. The four corner taps give the
# raw->screen mapping (which raw axis is screen X, direction, range); the
# centre tap checks it, since a resistive panel read badly is not linear.
#
# A calibration is a tuple:
#   (x_min, x_max, y_min, y_max, flip_x, flip_y, swap_xy)
# with the raw ranges that span the full screen width/height.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
from .gfx import Canvas, CENTER
from . import ui as uimod

W, H = uimod.SCREEN_W, uimod.SCREEN_H
TARGETS = ((40, 40), (440, 40), (440, 280), (40, 280), (240, 160))
OPTIONS = ('touch_x_min', 'touch_x_max', 'touch_y_min', 'touch_y_max',
           'touch_flip_x', 'touch_flip_y', 'touch_swap_xy')
TIMEOUT = 60.        # default seconds without a touch before giving up
SKEWED_PX = 15       # centre error above this means the readings are off

def map_raw(cal, rx, ry):
    x0, x1, y0, y1, fx, fy, swap = cal
    if swap:
        rx, ry = ry, rx
    x = (min(max(rx, x0), x1) - x0) * W // (x1 - x0)
    y = (min(max(ry, y0), y1) - y0) * H // (y1 - y0)
    if fx:
        x = W - x
    if fy:
        y = H - y
    return x, y

def _avg(vals):
    vals = list(vals)
    return sum(vals) / float(len(vals))

def fit(pts):
    """pts: raw (x, y) for each of TARGETS. Returns (cal, errors) where
    errors maps 'centre' and 'corners' to the worst miss in pixels."""
    tl, tr, br, bl = pts[:4]
    # which raw axis moves when the tap moves left->right / top->bottom?
    across = [_avg(p[i] for p in (tr, br)) - _avg(p[i] for p in (tl, bl))
              for i in (0, 1)]
    down = [_avg(p[i] for p in (bl, br)) - _avg(p[i] for p in (tl, tr))
            for i in (0, 1)]
    swap = abs(across[1]) + abs(down[0]) > abs(across[0]) + abs(down[1])
    xi, yi = (1, 0) if swap else (0, 1)

    def axis(lo_pts, hi_pts, idx, lo, hi, size):
        r_lo = _avg(p[idx] for p in lo_pts)
        r_hi = _avg(p[idx] for p in hi_pts)
        slope = (r_hi - r_lo) / float(hi - lo)
        return r_lo - lo * slope, r_lo + (size - lo) * slope

    (lx, hx) = (TARGETS[0][0], TARGETS[1][0])
    (ly, hy) = (TARGETS[0][1], TARGETS[3][1])
    rx0, rxw = axis((tl, bl), (tr, br), xi, lx, hx, W)
    ry0, ryh = axis((tl, tr), (bl, br), yi, ly, hy, H)
    if abs(rxw - rx0) < 300 or abs(ryh - ry0) < 300:
        raise ValueError('Taps too close together')
    clamp = lambda v: int(round(min(max(v, 0), 4095)))
    cal = (clamp(min(rx0, rxw)), clamp(max(rx0, rxw)),
           clamp(min(ry0, ryh)), clamp(max(ry0, ryh)),
           rx0 > rxw, ry0 > ryh, swap)
    if cal[1] - cal[0] < 100 or cal[3] - cal[2] < 100:
        raise ValueError('Taps too close together')
    miss = []
    for (tx, ty), (px, py) in zip(TARGETS, pts):
        mx, my = map_raw(cal, px, py)
        miss.append(int(round(((mx - tx) ** 2 + (my - ty) ** 2) ** .5)))
    return cal, {'corners': max(miss[:4]), 'centre': miss[4]}

def _target(c, x, y, bg):
    c.rect(x - 18, y - 18, 36, 36, uimod.BLUE, bg, r=18)
    c.rect(x - 14, y - 14, 28, 28, bg, uimod.BLUE, r=14)
    c.rect(x - 26, y - 1, 52, 2, uimod.TEXT, bg)
    c.rect(x - 1, y - 26, 2, 52, uimod.TEXT, bg)
    c.rect(x - 3, y - 3, 6, 6, uimod.RED, uimod.TEXT, r=3)

def draw(step, result=None):
    """Ops for one calibration screen: target `step`, or the result."""
    c = Canvas()
    bg = uimod.BG
    c.rect(0, 0, W, H, bg, bg)
    if result is None:
        c.text(60, 92, 360, 30, 'Touch calibration', 'title', uimod.TEXT,
               bg, CENTER)
        c.text(60, 196, 360, 24, 'Tap the centre of the target', 'body',
               uimod.DIM, bg, CENTER)
        c.text(60, 222, 360, 20, 'Point %d of %d' % (step + 1, len(TARGETS)),
               'small', uimod.FAINT, bg, CENTER)
        _target(c, TARGETS[step][0], TARGETS[step][1], bg)
        return c.ops
    ok, info = result
    if ok:
        skewed = info['centre'] > SKEWED_PX
        c.text(60, 96, 360, 30, 'Touch calibrated', 'title',
               uimod.AMBER if skewed else uimod.GREEN, bg, CENTER)
        c.text(60, 136, 360, 24, 'Centre target off by %d px'
               % (info['centre'],), 'body',
               uimod.AMBER if skewed else uimod.DIM, bg, CENTER)
        c.text(60, 162, 360, 20, 'Touch readings look skewed' if skewed
               else 'Run SAVE_CONFIG to keep it', 'small', uimod.FAINT, bg,
               CENTER)
    else:
        c.text(60, 96, 360, 30, 'Calibration failed', 'title', uimod.RED,
               bg, CENTER)
        c.text(60, 136, 360, 24, info, 'body', uimod.DIM, bg, CENTER)
        c.text(60, 162, 360, 20, 'Kept the old settings', 'small',
               uimod.FAINT, bg, CENTER)
    c.text(60, 214, 360, 24, 'Tap anywhere to continue', 'body', uimod.TEXT,
           bg, CENTER)
    return c.ops
