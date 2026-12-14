#!/usr/bin/env python3
# Compare the real firmware rasterizer (built from src/sp5ui.c by
# test_render.c) with simulate.py on every mockup scene.
# Usage: python3 tools/test_firmware_render.py path/to/test_render
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import array, subprocess, sys, time
sys.path.insert(0, __import__('os').path.dirname(__file__))
import mockups
from mockups import uimod, FakeHost, NOW, scenes
from simulate import Sim

def to_lines(ops):
    out = []
    for op in ops:
        if op[0] == 'rect':
            out.append('R ' + ' '.join(str(v) for v in op[1:]))
        else:
            out.append('T %d %d %d %d %d %d %d %s' % (op[1:8] + (op[8].hex() or '20',)))
    return '\n'.join(out) + '\n'

def main():
    exe = sys.argv[1]
    bad = 0
    for name, status, setup in scenes():
        u = uimod.UI(FakeHost())
        u.update(status)
        setup(u)
        ops = u.render(NOW)
        # a few incremental updates too, to exercise partial redraws
        u.pressed = u.widgets[-1].key if u.widgets[-1].tap else None
        ops += u.render(NOW)
        u.pressed = None
        ops += u.render(NOW)
        sim = Sim()
        sim.run(ops)
        for step in ('1', '3000', '13000'):
            r = subprocess.run([exe, step], input=to_lines(ops).encode(),
                               capture_output=True)
            fb = array.array('H')
            fb.frombytes(r.stdout)
            diff = sum(1 for a, b in zip(fb, sim.fb) if a != b)
            info = r.stderr.decode().strip()
            if diff or r.returncode:
                bad += 1
            print('%-14s step=%-5s %-40s %s' % (name, step, info,
                  'MISMATCH %d px' % diff if diff else
                  'DROPPED OPS' if r.returncode else 'OK'))
    sys.exit(1 if bad else 0)

if __name__ == '__main__':
    main()
