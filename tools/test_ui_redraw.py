#!/usr/bin/env python3
# The UI only sends what changed between frames. Drive it through page
# changes, typing, keyboard layers, presses, toasts and dialogs, and after
# every step check the incrementally drawn screen is pixel-identical to a
# full redraw of the same state. Also flags widgets on one page that
# partly overlap (each costs extra redraws and usually means a layout slip).
# Usage: python3 tools/test_ui_redraw.py
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'klippy'))
sys.path.insert(0, HERE)
from sp5ui import ui as uimod          # noqa: E402
from simulate import Sim               # noqa: E402
from sp5ui import gfx                  # noqa: E402
from mockups import (FakeHost, BASE, PRINTING, NOW, NETWORKS,   # noqa: E402
                     WIFI_STATUS)

FAILS = []

def check(cond, msg):
    print('%-60s %s' % (msg, 'ok' if cond else 'FAIL'))
    if not cond:
        FAILS.append(msg)

class Screen:
    def __init__(self, status):
        self.u = uimod.UI(FakeHost())
        self.u.update(status)
        self.sim = Sim()
        self.steps = 0
        self.bad = []
        self.overlaps = set()
        self.frame()

    def frame(self, now=NOW):
        u = self.u
        self.sim.run(u.render(now))
        self.steps += 1
        lint(u, self.overlaps)
        # a full redraw of the same state, on a fresh screen
        ref = Sim()
        u.full = True
        ref.run(u.render(now))
        if ref.fb != self.sim.fb:
            n = sum(1 for a, b in zip(ref.fb, self.sim.fb) if a != b)
            self.bad.append('%s step %d: %d pixels differ'
                            % (u.page, self.steps, n))
            self.sim.image().save(os.path.join(
                HERE, '..', 'mockups', 'redraw_fail_%d.png' % self.steps))
            self.sim.fb = list(ref.fb)

    def tap(self, key, hold=0.):
        wd = self.u._find(key)
        assert wd is not None, key
        x, y = wd.x + wd.w // 2, wd.y + wd.h // 2
        self.u.touch_down(x, y, 0.)
        self.frame()                         # pressed look
        if hold:
            t = 0.
            while t < hold:
                t += 0.05
                self.u.tick(t)
            self.frame()
        self.u.touch_up()
        self.frame()

def lint(u, seen):
    ws = u.widgets
    for i, a in enumerate(ws):
        ab = (a.x, a.y, a.w, a.h)
        for b in ws[i + 1:]:
            bb = (b.x, b.y, b.w, b.h)
            if not uimod._overlap(ab, bb):
                continue
            inside = (a.x <= b.x and a.y <= b.y and b.x + b.w <= a.x + a.w
                      and b.y + b.h <= a.y + a.h)
            if inside:                       # sits on top of it: fine
                continue
            seen.add('%s: %s %s / %s %s' % (u.page, a.key, ab, b.key, bb))

def run():
    # home -> more -> wifi -> networks -> keyboard and back
    s = Screen(BASE)
    s.tap('home.more')
    s.u.host.wifi_refresh = lambda: None
    s.tap('more.wifi')
    s.u.wifi.update(status=dict(WIFI_STATUS), can_change=True)
    s.frame()
    s.u.wifi['busy'] = 'Joining Neighbour 5G…'
    s.frame()
    s.u.wifi['busy'] = None
    s.u.wifi['can_change'] = False           # setup note appears
    s.frame()
    s.u.wifi['can_change'] = True            # and goes away
    s.frame()
    # installed somewhere with a long path: the note still fits
    s.u.host.addon_dir = '~/klipper-robin-nano-tft'
    s.u.wifi['can_change'] = False
    s.u.full = True
    ops = s.u.render(NOW)
    s.sim.run(ops)
    cut = [o[-1] for o in ops if o[0] == 'text' and gfx._ELLIPSIS in o[-1]]
    check(not cut, 'long install path: Wi-Fi setup note not cut off %s'
          % (cut or ''))
    s.u.host.addon_dir = '~/sp5ui'
    s.u.wifi['can_change'] = True
    s.frame()
    s.u.host.wifi_scan = lambda: s.u.wifi.update(scanning=True)
    s.tap('wf.list')
    s.u.wifi.update(scanning=False, networks=list(NETWORKS))
    s.frame()
    s.tap('wl.down')                         # page 2: one row left
    s.tap('wl.up')
    s.u.wifi['networks'] = NETWORKS[:2]      # fewer networks after a rescan
    s.frame()
    s.u.wifi['networks'] = list(NETWORKS)
    s.frame()
    s.tap('wl.1')
    for key in ['kb.r0.0', 'kb.shift', 'kb.r1.3', 'kb.shift', 'kb.shift',
                'kb.r2.0', 'kb.r2.1', 'kb.shift', 'kb.layer', 'kb.r1.9',
                'kb.r0.4', 'kb.shift', 'kb.r1.2', 'kb.shift', 'kb.layer',
                'kb.eye', 'kb.r1.8', 'kb.eye', 'kb.space']:
        s.tap(key)
    s.tap('kb.bksp', hold=0.5)
    s.u.kb['text'] = 'x' * 40                # long text scrolls with an …
    s.frame()
    s.u.kb['text'] = 'abcdefgh'              # Join turns green
    s.frame()
    s.u.flash('Couldn\'t join: Wrong password?')
    s.frame()
    s.frame(NOW + 10)                        # toast expires
    s.tap('hdr.back')
    s.tap('hdr.back')
    s.tap('hdr.back')
    # move page with jogging and the live position
    s.u.update(dict(BASE, homed='xyz', pos=(150., 150., 10.)))
    s.tap('more.move')
    s.tap('mv.X1')
    s.tap('mv.Y-1', hold=0.8)
    s.u.update(dict(BASE, homed='xyz', pos=(150., 112.5, 10.)))
    s.frame()
    s.tap('mv.z+', hold=0.6)
    s.tap('hdr.back')
    s.tap('hdr.back')
    check(not s.bad, 'Wi-Fi, keyboard and move: incremental == full redraw'
          ' (%d frames)' % s.steps)
    for b in s.bad[:8]:
        print('   ', b)
    # printing: progress, temps, pause and stop dialog
    p = Screen(PRINTING)
    for prog in (0.48, 0.5, 0.75):
        p.u.update(dict(PRINTING, progress=prog, ext=(213.9, 215)))
        p.frame()
    p.u.update(dict(PRINTING, pstate='paused'))
    p.frame()
    p.u.update(PRINTING)
    p.frame()
    check(not p.bad, 'printing: incremental == full redraw (%d frames)'
          % p.steps)
    for b in p.bad[:8]:
        print('   ', b)
    over = sorted(s.overlaps | p.overlaps)
    check(not over, 'no partly overlapping widgets')
    for o in over:
        print('   ', o)

if __name__ == '__main__':
    run()
    sys.exit(1 if FAILS else 0)
