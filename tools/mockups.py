#!/usr/bin/env python3
# Render every sp5ui screen with sample data through the pixel-exact
# simulator. Usage: python3 tools/mockups.py OUTDIR
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'klippy'))
sys.path.insert(0, HERE)
from sp5ui import ui as uimod          # noqa: E402
from sp5ui import gfx                  # noqa: E402
from simulate import Sim               # noqa: E402
from PIL import Image, ImageDraw       # noqa: E402

class FakeHost:
    addon_dir = '~/sp5ui'
    def __init__(self):
        self.log = []
    def run_gcode(self, script, busy):
        self.log.append(script)
    def set_backlight(self, on):
        self.log.append('backlight %s' % on)
    def firmware_restart(self):
        self.log.append('FIRMWARE_RESTART')
    def host_restart(self):
        self.log.append('RESTART')
    def calibrate(self):
        self.log.append('calibrate')
    def jog_start(self, axis, sign):
        self.log.append('jog %s %+d' % (axis, sign))
    def jog_stop(self):
        self.log.append('jog stop')
    def wifi_refresh(self):
        self.log.append('wifi refresh')
    def wifi_scan(self):
        self.log.append('wifi scan')
    def wifi_connect(self, ssid, password, security):
        self.log.append('wifi connect %s' % ssid)

NOW = time.mktime((2026, 12, 13, 16, 42, 0, 0, 0, -1))

BASE = {'kstate': 'ready', 'pstate': 'standby', 'ext': (24.6, 0),
        'bed': (23.1, 0), 'fan': 0.0, 'speed': 100, 'flow': 100,
        'zoff': 0.0, 'homed': '', 'pos': (0, 0, 0),
        'info': {'ip': '192.168.1.50', 'klipper': 'v0.14.0-17',
                 'mcu': 'v0.14.0-17 + sp5ui', 'mcu_load': '0.9%',
                 'ui_load': '0.1%', 'ui_slice': '212 µs'}}

PRINTING = dict(BASE, pstate='printing', ext=(214.8, 215), bed=(60.2, 60),
                fan=1.0, file='SP5_benchy_0.25mm_PLA_2h14m.gcode',
                progress=0.47, pdur=3720, layer=(54, 118), homed='xyz')

WIFI_STATUS = {'present': True, 'enabled': True, 'state': 'connected',
               'ssid': 'Home Net', 'signal': 72, 'security': 'WPA2',
               'ip': '192.168.1.50'}
NETWORKS = [
    {'ssid': 'Home Net', 'signal': 72, 'security': 'WPA2', 'active': True},
    {'ssid': 'Neighbour 5G', 'signal': 54, 'security': 'WPA2 WPA3',
     'active': False},
    {'ssid': 'Cafe Guest', 'signal': 31, 'security': '', 'active': False},
    {'ssid': 'Garage', 'signal': 12, 'security': 'WPA2', 'active': False},
    {'ssid': 'Far away', 'signal': 5, 'security': 'WPA2', 'active': False}]

def wifi(u, page='wifi', can_change=True, **kb):
    u.wifi.update(status=dict(WIFI_STATUS), can_change=can_change,
                  networks=list(NETWORKS))
    if page == 'wifi_pw':
        u.pick_network(NETWORKS[1])
        u.kb.update(kb)
    else:
        u.go(page)

def scenes():
    yield 'home', BASE, lambda u: None
    yield 'home_heating', dict(BASE, ext=(143.2, 215), bed=(60.0, 60)), \
        lambda u: None
    yield 'printing', PRINTING, lambda u: u.go('print')
    yield 'paused', dict(PRINTING, pstate='paused'), lambda u: u.go('print')
    yield 'stop_confirm', PRINTING, lambda u: (u.go('print'), u.ask_stop())
    yield 'tune', dict(PRINTING, speed=110, zoff=-0.02), \
        lambda u: u.go('tune')
    yield 'complete', dict(PRINTING, pstate='complete', progress=1.0,
                           tdur=8100), lambda u: u.go('print')
    yield 'preheat', BASE, lambda u: u.go('preheat')
    yield 'more', BASE, lambda u: u.go('more')
    yield 'move', dict(BASE, homed='xyz', pos=(150.0, 150.0, 10.0)), \
        lambda u: u.go('move')
    yield 'filament', dict(BASE, ext=(201.0, 200)), \
        lambda u: u.go('filament')
    yield 'info', BASE, lambda u: u.go('info')
    yield 'wifi', BASE, lambda u: wifi(u)
    yield 'wifi_setup', BASE, lambda u: wifi(u, can_change=False)
    yield 'wifi_list', BASE, lambda u: wifi(u, 'wifi_list')
    yield 'wifi_notice', BASE, lambda u: (
        wifi(u, 'wifi_list', can_change=False), u.pick_network(NETWORKS[1]))
    yield 'wifi_pw', BASE, lambda u: wifi(u, 'wifi_pw', text='sunfl0wer',
                                          shift=1)
    yield 'wifi_pw_123', BASE, lambda u: wifi(u, 'wifi_pw', text='sunfl0wer',
                                              layer='123', show=True)
    yield 'error', dict(BASE, kstate='shutdown',
                        kmsg='MCU \'mcu\' shutdown: Heater extruder not '
                             'heating at expected rate. See the '
                             '\'verify_heater\' section in docs/Config_'
                             'Reference.md for the parameters that control '
                             'this check.'), lambda u: None

CUT = set()
_fit = gfx.fit
def fit_and_note(s, font, width):
    data = _fit(s, font, width)
    if data != gfx.encode(s):
        CUT.add(s)
    return data
gfx.fit = fit_and_note

def main():
    out = sys.argv[1] if len(sys.argv) > 1 else '.'
    os.makedirs(out, exist_ok=True)
    shots = []
    for name, status, setup in scenes():
        u = uimod.UI(FakeHost())
        u.update(status)
        setup(u)
        sim = Sim()
        ops = u.render(NOW)
        sim.run(ops)
        for op in ops:
            if op[0] == 'text' and gfx._ELLIPSIS in op[-1]:
                print('%s: text cut: %r' % (name, op[-1]))
        im = sim.image()
        im.save(os.path.join(out, name + '.png'))
        shots.append((name, im, len(ops)))
        # incremental update cost: change one temperature
        s2 = dict(status, ext=(status['ext'][0] + 1, status['ext'][1]))
        u.update(s2)
        inc = u.render(NOW)
        print('%-14s %3d ops full, %d ops after a temp change'
              % (name, len(ops), len(inc)))
    for s in sorted(CUT):
        print('text cut to fit: %r' % s)
    # contact sheet
    cols, pad = 3, 14
    rows = (len(shots) + cols - 1) // cols
    sheet = Image.new('RGB', (cols * (480 + pad) + pad,
                              rows * (320 + pad + 22) + pad), (40, 42, 46))
    d = ImageDraw.Draw(sheet)
    for i, (name, im, n) in enumerate(shots):
        x = pad + (i % cols) * (480 + pad)
        y = pad + (i // cols) * (320 + pad + 22)
        d.text((x, y), name, fill=(200, 200, 200))
        sheet.paste(im, (x, y + 18))
    sheet.save(os.path.join(out, 'all_screens.png'))

if __name__ == '__main__':
    main()
