# sp5ui: touch UI for the stock MKS Robin TFT35 screen of MKS Robin Nano
# V1.x printers (e.g. Two Trees SP5), driven through the printer board
# (needs the sp5ui MCU firmware add-on, see build-firmware.sh).
#
# [sp5ui]
# #mcu: mcu
# #screen_timeout: 600     # seconds without touch before the screen sleeps
#                          # (never while printing); 0 disables
# #clock_24h: False
# #presets: PLA 200 60, PETG 240 80, ABS 250 100
# #home_gcode: G28
# #level_gcode: G28
# #    Z_TILT_ADJUST
# #    G28 Z
# #touch_x_min: 150        # raw XPT2046 calibration
# #touch_x_max: 1850
# #touch_y_min: 220
# #touch_y_max: 1830
# #touch_flip_x: False
# #touch_flip_y: True
# #touch_swap_xy: False
# #touch_spi_prescaler: 6   # touch bus speed: 36MHz / 2^(n+1)
# #touch_shift: 4           # where the 12-bit reading sits in the raw bits
# #touch_z_min: 40          # pressure needed to count as a touch
# #lcd_write_addset: 15     # LCD bus write timing in 72MHz cycles; smaller
# #lcd_write_datast: 15     # is faster (SCREEN_LCD_CHECK finds safe values)
# #idle_slice_us: 1000      # drawing slice when no print is running (the
#                           # board always uses 200us while printing)
# #jog_mode: smooth         # hold-to-move: smooth or pulse
# #jog_quick_stop: True     # shorten Klipper's motion buffer while a hold
#                           # jog runs (stops ~0.3s after release, not ~0.9s)
#
# SCREEN_TOUCH_DUMP and SCREEN_TOUCH_SETUP help find the touch_spi/shift/z
# settings. SCREEN_CALIBRATE shows touch targets and sets the touch_*
# options; SCREEN_LCD_CHECK tests LCD bus speeds by writing and reading back
# test patterns and sets lcd_write_* (SAVE_CONFIG keeps either).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import collections, logging, os, socket, time
from . import ui as uimod, calib, jog as jogmod, wifi as wifimod

BACKGROUND_PRIORITY_CLOCK = 0x7fffffff00000000
STATUS_INTERVAL = 0.5
RECT_FMT = ("sp5ui_rect x=%hu y=%hu w=%hu h=%hu r=%c split=%hu"
            " c1=%hu c2=%hu bg=%hu")
TEXT_FMT = "sp5ui_text x=%hu y=%hu w=%hu h=%hu fa=%c fg=%hu bg=%hu text=%*s"
TOUCH_CFG_FMT = ("sp5ui_touch_config prescaler=%c shift=%c zmin=%hu"
                 " cmd_z=%c cmd_x=%c cmd_y=%c")
TOUCH_RAW_FMT = "sp5ui_touch_raw z=%u x1=%u x2=%u y1=%u y2=%u"
PACE_FMT = "sp5ui_pace slice_us=%hu gap_us=%hu"
LCD_TIMING_FMT = "sp5ui_lcd_timing addset=%c datast=%c"
LCD_PATTERN_FMT = "sp5ui_lcd_pattern x=%hu y=%hu w=%hu h=%hu seed=%u"
LCD_READ_FMT = "sp5ui_lcd_read x=%hu y=%hu w=%hu h=%hu count=%c"
LCD_DATA_FMT = "sp5ui_lcd_data ok=%c data=%*s"
PRINT_PACE = (200, 100)     # slice/gap in us while a print is running
HOLD_TICK = 0.05
WIFI_REFRESH = 5.
# LCD write timings tried by SCREEN_LCD_CHECK, slowest first: (addset, datast)
LCD_TIMINGS = [(15, 15), (10, 10), (6, 8), (4, 6), (3, 5), (2, 4), (2, 3),
               (1, 3), (1, 2), (0, 2), (1, 1), (0, 1)]
LCD_CHECK_BOX = (400, 300, 32, 2)

def addon_dir():
    """Where this add-on is checked out (the module is symlinked into
    Klipper), written the way the user would type it on the Pi."""
    here = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
    root = os.path.dirname(os.path.dirname(here))
    home = os.path.expanduser('~')
    if root == home or root.startswith(home + os.sep):
        root = '~' + root[len(home):]
    return root

def lcd_cycles(t):
    return t[0] + t[1] + 2

def xorshift_pattern(seed, n):
    s = (seed | 1) & 0xffffffff
    out = []
    for _ in range(n):
        s ^= (s << 13) & 0xffffffff
        s ^= s >> 17
        s ^= (s << 5) & 0xffffffff
        out.append(s & 0xffff)
    return out

def rgb_match(p, r, g, b):
    return (r >> 3) == (p >> 11) and (g >> 2) == ((p >> 5) & 63) \
        and (b >> 3) == (p & 31)

def lcd_decoders():
    # ways the ILI9488 may return frame memory on a 16-bit bus; each:
    # (name, words needed for n pixels, decode(words, n) -> list of matchers)
    out = []
    for k in range(3):
        out.append(('rgb565 skip %d' % k, (lambda n, k=k: n + k),
                    (lambda w, n, k=k: [('565', v) for v in w[k:k + n]])))
    for k in range(6):
        for order in ('rgb', 'bgr'):
            def dec(w, n, k=k, order=order):
                b = bytearray()
                for v in w:
                    b += bytes([v >> 8, v & 0xff])
                b = b[k:]
                px = []
                for i in range(n):
                    c = b[3 * i:3 * i + 3]
                    if len(c) < 3:
                        break
                    px.append(('888', tuple(c) if order == 'rgb'
                               else (c[2], c[1], c[0])))
                return px
            out.append(('rgb888 packed %s skip %d bytes' % (order, k),
                        (lambda n, k=k: (3 * n + k + 1) // 2), dec))
    for k in range(3):
        for half in ('hi', 'lo'):
            def dec(w, n, k=k, half=half):
                c = [(v >> 8 if half == 'hi' else v & 0xff) for v in w[k:]]
                return [('888', tuple(c[3 * i:3 * i + 3]))
                        for i in range(n) if len(c) >= 3 * i + 3]
            out.append(('rgb888 one byte per word (%s) skip %d' % (half, k),
                        (lambda n, k=k: 3 * n + k), dec))
    return out

def lcd_compare(expected, got):
    bad = 0
    for i, p in enumerate(expected):
        if i >= len(got):
            bad += 1
            continue
        kind, v = got[i]
        if kind == '565':
            bad += v != p
        else:
            bad += not rgb_match(p, *v)
    return bad

class SP5UI:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.mcu = printer.lookup_object(config.get('mcu', 'mcu'))
        self.mcu.register_config_callback(self._build_config)
        self.screen_timeout = config.getfloat('screen_timeout', 600.,
                                              minval=0.)
        self.home_gcode = config.get('home_gcode', 'G28')
        self.level_gcode = config.get('level_gcode',
                                      'G28\nZ_TILT_ADJUST\nG28 Z')
        self.cal = (config.getint('touch_x_min', 150),
                    config.getint('touch_x_max', 1850),
                    config.getint('touch_y_min', 220),
                    config.getint('touch_y_max', 1830),
                    config.getboolean('touch_flip_x', False),
                    config.getboolean('touch_flip_y', True),
                    config.getboolean('touch_swap_xy', False))
        if self.cal[1] <= self.cal[0] or self.cal[3] <= self.cal[2]:
            raise config.error("sp5ui: touch_x/y_max must be above"
                               " touch_x/y_min")
        self.calib = None
        # touch reading (firmware with sp5ui_touch_config sends raw bits)
        self.touch_cfg = [config.getint('touch_spi_prescaler', 6, minval=0,
                                        maxval=7),
                          config.getint('touch_shift', 4, minval=0,
                                        maxval=12),
                          config.getint('touch_z_min', 40, minval=1,
                                        maxval=4000),
                          0xB0, 0x90, 0xD0]
        self.raw_touch = False
        self.lcd_timing = (config.getint('lcd_write_addset', 15, minval=0,
                                         maxval=15),
                           config.getint('lcd_write_datast', 15, minval=1,
                                         maxval=255))
        self.idle_pace = (config.getint('idle_slice_us', 1000, minval=200,
                                        maxval=1000), 100)
        self.pace = None
        self.lcd_checking = False
        self.lcd_decoder = None
        if hasattr(config, 'getchoice'):
            jog_mode = config.getchoice(
                'jog_mode', {'smooth': 'smooth', 'pulse': 'pulse'}, 'smooth')
        else:
            jog_mode = config.get('jog_mode', 'smooth')
        self.jogger = jogmod.Jogger(printer, jog_mode, config.getboolean(
            'jog_quick_stop', True))
        self.jogger.touch_alive = lambda: self.last_touch_report
        self.hold_timer = None
        self.last_refresh = 0.
        self.wifi = wifimod.WifiWorker(self.reactor)
        self.wifi_timer = None
        self.wifi_last = 0.
        # full-redraw timing: queued -> last op drawn on the board
        self.redraw_t0 = 0.
        self.redraw_target = None
        self.redraw_ops = 0
        self.last_redraw = None
        self.dump_left = 0
        self.dump_timer = None
        presets = []
        for item in config.get('presets', 'PLA 200 60, PETG 240 80, '
                               'ABS 250 100').split(','):
            parts = item.split()
            if len(parts) != 3:
                raise config.error("sp5ui: presets must look like"
                                   " 'PLA 200 60, PETG 240 80, ...'")
            presets.append((parts[0], int(parts[1]), int(parts[2])))
        while len(presets) < 3:
            presets.append(presets[-1])
        self.addon_dir = addon_dir()
        self.ui = uimod.UI(self, presets,
                           config.getboolean('clock_24h', False))
        # link state
        self.epoch = int(time.time()) & 0xff
        self.pending = collections.deque()
        self.sent = self.acked = 0
        self.last_ack = 0.
        self.queue_size = 0
        self.connected = False
        # screen state
        self.awake = True
        self.last_activity = 0.
        self.touching = False
        self.swallow = False
        self.last_touch_report = 0.
        self.last_key_state = None
        # stats
        self.stats_time = 0.
        self.stats_reply = False
        self.ui_load = self.ui_slice = '?'
        self.worst_slice_us = 0.
        self.status_timer = None
        self.disabled = False
        self.objs = {}
        printer.register_event_handler('klippy:ready', self._handle_ready)
        printer.register_event_handler('klippy:shutdown',
                                       self._handle_shutdown)
        printer.register_event_handler('klippy:disconnect',
                                       self._handle_disconnect)
        gcode = printer.lookup_object('gcode')
        gcode.register_command('SCREEN_STATS', self.cmd_SCREEN_STATS,
                               desc="Report sp5ui screen timing on the MCU")
        gcode.register_command('SCREEN_POWER', self.cmd_SCREEN_POWER,
                               desc="Turn the sp5ui screen ON or OFF")
        gcode.register_command('SCREEN_PAGE', self.cmd_SCREEN_PAGE,
                               desc="Show an sp5ui page (home, print, tune,"
                               " preheat, more, move, filament, info)")
        gcode.register_command('SCREEN_CALIBRATE', self.cmd_SCREEN_CALIBRATE,
                               desc="Calibrate the sp5ui touchscreen with"
                               " on-screen targets")
        gcode.register_command('SCREEN_TOUCH_DUMP', self.cmd_SCREEN_TOUCH_DUMP,
                               desc="Print raw touch controller readings")
        gcode.register_command('SCREEN_TOUCH_SETUP',
                               self.cmd_SCREEN_TOUCH_SETUP,
                               desc="Change how the touch controller is read"
                               " (PRESCALER, SHIFT, ZMIN, CMD_Z/X/Y)")
        gcode.register_command('SCREEN_TEST', self.cmd_SCREEN_TEST,
                               desc="Redraw the whole screen nonstop for"
                               " SECONDS, logging MCU timing (stress test)")
        gcode.register_command('SCREEN_LCD_TIMING', self.cmd_SCREEN_LCD_TIMING,
                               desc="Set the LCD bus write timing (ADDSET,"
                               " DATAST)")
        gcode.register_command('SCREEN_LCD_CHECK', self.cmd_SCREEN_LCD_CHECK,
                               desc="Test LCD bus write speeds with test"
                               " patterns read back from the screen")
        gcode.register_command('SCREEN_LCD_READ', self.cmd_SCREEN_LCD_READ,
                               desc="Print raw words read back from the"
                               " screen's memory (X Y W H COUNT)")
        gcode.register_command('SCREEN_JOG_TEST', self.cmd_SCREEN_JOG_TEST,
                               desc="Measure hold-to-move: AXIS DIR HOLD MODE")
        self.test_timer = None
        self.test_until = 0.
        self.test_i = 0

    # ------------------------------------------------------------ setup
    def _build_config(self):
        if self.mcu.try_lookup_command(RECT_FMT) is None:
            # never block printing over the screen: just stay disabled
            logging.warning("sp5ui: the printer board firmware does not"
                            " include the sp5ui screen driver; screen"
                            " disabled. Build and flash it with"
                            " %s/build-firmware.sh", self.addon_dir)
            self.disabled = True
            return
        cq = self.mcu.alloc_command_queue()
        self.cmd_rect = self.mcu.lookup_command(RECT_FMT, cq=cq)
        self.cmd_text = self.mcu.lookup_command(TEXT_FMT, cq=cq)
        self.cmd_reset = self.mcu.lookup_command("sp5ui_reset epoch=%c",
                                                 cq=cq)
        self.cmd_backlight = self.mcu.lookup_command(
            "sp5ui_backlight on=%c", cq=cq)
        self.cmd_query = self.mcu.lookup_command("sp5ui_query", cq=cq)
        self.queue_size = int(self.mcu.get_constants().get('SP5UI_QUEUE', 0))
        self.clock_freq = self.mcu.get_constant_float('CLOCK_FREQ')
        self.mcu.register_serial_response(
            self._bg_done, "sp5ui_done epoch=%c count=%u")
        self.cmd_touch_config = self.mcu.try_lookup_command(TOUCH_CFG_FMT)
        self.raw_touch = self.cmd_touch_config is not None
        if self.raw_touch:
            self.cmd_touch_config = self.mcu.lookup_command(TOUCH_CFG_FMT,
                                                            cq=cq)
            self.cmd_touch_dump = self.mcu.lookup_command(
                "sp5ui_touch_dump", cq=cq)
            self.mcu.register_serial_response(
                self._bg_touch, "sp5ui_touch x=%u y=%u z=%u")
            self.mcu.register_serial_response(self._bg_touch_raw,
                                              TOUCH_RAW_FMT)
        else:
            # older sp5ui firmware decoded touches itself
            self.mcu.register_serial_response(
                self._bg_touch, "sp5ui_touch x=%hu y=%hu z=%hu")
        self.mcu.register_serial_response(
            self._bg_stats, "sp5ui_stats epoch=%c done=%u max_ticks=%u"
            " busy_ticks=%u dropped=%u")
        # newer firmware: pacing, LCD bus timing and the bus check
        self.cmd_pace = self.cmd_lcd_timing = None
        self.q_lcd_pattern = self.q_lcd_read = None
        if self.mcu.try_lookup_command(PACE_FMT) is not None:
            self.cmd_pace = self.mcu.lookup_command(PACE_FMT, cq=cq)
            self.cmd_lcd_timing = self.mcu.lookup_command(LCD_TIMING_FMT,
                                                          cq=cq)
            self.q_lcd_pattern = self.mcu.lookup_query_command(
                LCD_PATTERN_FMT, LCD_DATA_FMT, cq=cq)
            self.q_lcd_read = self.mcu.lookup_query_command(
                LCD_READ_FMT, LCD_DATA_FMT, cq=cq)

    def _handle_ready(self):
        if self.disabled:
            return
        lookup = self.printer.lookup_object
        for name in ('toolhead', 'extruder', 'heater_bed', 'print_stats',
                     'display_status', 'gcode_move', 'fan', 'motion_report'):
            self.objs[name] = lookup(name, None)
        self.gcode = lookup('gcode')
        self._reset_link()
        if self.status_timer is None:
            self.status_timer = self.reactor.register_timer(
                self._status_event, self.reactor.NOW)
        else:
            self.reactor.update_timer(self.status_timer, self.reactor.NOW)

    def _handle_shutdown(self):
        if self.disabled or not self.connected:
            return
        self.calib = None
        self.ui.full = True
        # MCU commands are accepted in shutdown; show the error screen
        self.reactor.register_callback(lambda e: self._refresh(e))

    def _handle_disconnect(self):
        self.connected = False
        if self.status_timer is not None:
            self.reactor.update_timer(self.status_timer, self.reactor.NEVER)

    # ------------------------------------------------------------ link
    def _reset_link(self):
        self.epoch = (self.epoch + 1) & 0xff
        self.pending.clear()
        self.sent = self.acked = 0
        self.last_ack = self.reactor.monotonic()
        self.cmd_reset.send([self.epoch], reqclock=BACKGROUND_PRIORITY_CLOCK)
        self._send_touch_config()
        self.pace = None
        self._update_pace()
        self._send_lcd_timing()
        self.connected = True
        self.ui.full = True
        self._set_backlight(True)
        self.last_activity = self.reactor.monotonic()

    # ------------------------------------------------------------ pacing
    def _update_pace(self, printing=None):
        if self.cmd_pace is None:
            return
        if printing is None:
            printing = self.ui.s.get('pstate') in ('printing', 'paused')
        want = PRINT_PACE if printing else self.idle_pace
        if want != self.pace:
            self.pace = want
            self.cmd_pace.send(list(want), reqclock=BACKGROUND_PRIORITY_CLOCK)

    def _send_lcd_timing(self):
        if self.cmd_lcd_timing is not None:
            self.cmd_lcd_timing.send(list(self.lcd_timing),
                                     reqclock=BACKGROUND_PRIORITY_CLOCK)

    def _queue_ops(self, ops):
        if not ops:
            return
        o = ops[0]
        if o[0] == 'rect' and o[1:5] == (0, 0, uimod.SCREEN_W,
                                         uimod.SCREEN_H):
            # full redraw: anything not yet sent is obsolete
            self.pending.clear()
            self.redraw_t0 = self.reactor.monotonic()
            self.redraw_target = self.sent + len(ops)
            self.redraw_ops = len(ops)
        self.pending.extend(ops)
        self._flush()

    def _flush(self):
        if not self.connected:
            return
        bg = BACKGROUND_PRIORITY_CLOCK
        while self.pending and self.sent - self.acked < self.queue_size:
            op = self.pending.popleft()
            if op[0] == 'rect':
                self.cmd_rect.send(list(op[1:]), reqclock=bg)
            else:
                self.cmd_text.send(list(op[1:8]) + [op[8]], reqclock=bg)
            self.sent += 1

    def _bg_done(self, params):
        epoch, count = params['epoch'], params['count']
        self.reactor.register_async_callback(
            (lambda e, ep=epoch, c=count: self._acked(ep, c, e)))

    def _acked(self, epoch, count, eventtime):
        if epoch != self.epoch or count > self.sent:
            return
        if count > self.acked:
            self.acked = count
        self.last_ack = eventtime
        if self.redraw_target is not None and self.acked >= self.redraw_target:
            self.redraw_target = None
            self.last_redraw = (eventtime - self.redraw_t0, self.redraw_ops)
            logging.info("sp5ui: full redraw %.0fms (%d ops)",
                         1000. * self.last_redraw[0], self.redraw_ops)
        self._flush()

    def _bg_stats(self, params):
        self.reactor.register_async_callback(
            (lambda e, p=dict(params): self._stats(p, e)))

    def _stats(self, p, eventtime):
        self._acked(p['epoch'], p['done'], eventtime)
        elapsed = eventtime - self.stats_time if self.stats_time else 0.
        self.stats_time = eventtime
        slice_us = p['max_ticks'] * 1e6 / self.clock_freq
        self.worst_slice_us = max(self.worst_slice_us, slice_us)
        self.ui_slice = '%d µs' % round(slice_us)
        if elapsed > 0.:
            load = 100. * p['busy_ticks'] / (self.clock_freq * elapsed)
            self.ui_load = '%.2f%%' % load
        else:
            load = None
        if self.test_until:
            logging.info("sp5ui test: longest step %.0fus, busy %s over"
                         " %.1fs, dropped %d", slice_us,
                         ('%.2f%%' % load) if load is not None else '?',
                         elapsed, p['dropped'])
        if self.stats_reply:
            self.stats_reply = False
            redraw = ''
            if self.last_redraw is not None:
                redraw = ', last full redraw %.0fms (%d ops)' % (
                    1000. * self.last_redraw[0], self.last_redraw[1])
            self.gcode.respond_info(
                "sp5ui: longest screen step %.0fus (worst since start"
                " %.0fus), screen busy %s over %.1fs, dropped ops %d%s" % (
                    slice_us, self.worst_slice_us,
                    ('%.2f%%' % load) if load is not None else '?',
                    elapsed, p['dropped'], redraw))

    def query_stats(self):
        self.cmd_query.send([], reqclock=BACKGROUND_PRIORITY_CLOCK)

    # ------------------------------------------------------------ touch
    def _bg_touch(self, params):
        x, y, z = params['x'], params['y'], params['z']
        self.reactor.register_async_callback(
            (lambda e, x=x, y=y, z=z: self._touch(x, y, z, e)))

    def _map(self, rx, ry):
        return calib.map_raw(self.cal, rx, ry)

    def _decode(self, w):
        if not self.raw_touch:
            return w
        return (w >> self.touch_cfg[1]) & 0xFFF

    def _send_touch_config(self):
        if self.raw_touch:
            self.cmd_touch_config.send(list(self.touch_cfg),
                                       reqclock=BACKGROUND_PRIORITY_CLOCK)

    def _bg_touch_raw(self, params):
        p = dict(params)
        self.reactor.register_async_callback(
            (lambda e, p=p: self._touch_raw(p)))

    def _touch_raw(self, p):
        words = [p[k] for k in ('z', 'x1', 'x2', 'y1', 'y2')]
        bits = ' '.join('%s=%06x' % (k, w) for k, w in
                        zip(('z', 'x1', 'x2', 'y1', 'y2'), words))
        dec = ' '.join('%s=%d' % (k, self._decode(w)) for k, w in
                       zip(('z', 'x', 'y'), (words[0], words[2], words[4])))
        msg = "sp5ui: touch raw %s -> %s (shift %d)" % (bits, dec,
                                                        self.touch_cfg[1])
        logging.info(msg)
        self.gcode.respond_info(msg, log=False)

    def _touch(self, wx, wy, z, eventtime):
        if not self.connected:
            return
        rx, ry = self._decode(wx), self._decode(wy)
        self.last_activity = eventtime
        if self.calib is not None:
            self._calib_touch(rx, ry, z, eventtime)
            self._render()
            return
        if z:
            self.last_touch_report = eventtime
            x, y = self._map(rx, ry)
            if not self.touching:
                self.touching = True
                if not self.awake:
                    self._set_backlight(True)
                    self.swallow = True
                elif not self.swallow:
                    self.ui.touch_down(x, y, eventtime)
                    if self.ui.pressed_holds():
                        self._start_hold_timer(eventtime)
                logging.info("sp5ui: touch raw=(%d,%d) z=%d bits=(%06x,%06x)"
                             " -> (%d,%d) %s", rx, ry, self._decode(z), wx,
                             wy, x, y, self.ui.pressed or '-')
            elif not self.swallow:
                self.ui.touch_move(x, y)
        else:
            self.touching = False
            if self.swallow:
                self.swallow = False
            else:
                self.ui.touch_up()
        self._render()

    def _start_hold_timer(self, eventtime):
        if self.hold_timer is None:
            self.hold_timer = self.reactor.register_timer(self._hold_event)
        self.reactor.update_timer(self.hold_timer, eventtime + HOLD_TICK)

    def _hold_event(self, eventtime):
        if not self.connected or not self.ui.pressed_holds():
            return self.reactor.NEVER
        self.ui.tick(eventtime)
        if self.jogger.active and eventtime - self.last_refresh > 0.2:
            self._refresh(eventtime)     # live position in the header
        else:
            self._render()
        return eventtime + HOLD_TICK

    # ------------------------------------------------------------ actions
    # (called by ui.UI)
    def jog_start(self, axis, sign):
        return self.jogger.start(axis, sign, self.reactor.monotonic())

    def jog_stop(self):
        self.jogger.stop(self.reactor.monotonic())

    def calibrate(self):
        self.reactor.register_callback(lambda e: self._start_calibration(e))

    def wifi_refresh(self):
        self._wifi_job('status')

    def wifi_scan(self):
        if self._wifi_job('scan'):
            self.ui.wifi['scanning'] = True

    def wifi_connect(self, ssid, password, security):
        w = self.ui.wifi
        if not self.wifi.submit(
                lambda: wifimod.connect(ssid, password, security),
                lambda res: self._wifi_connected(ssid, res)):
            self.ui.flash('Wi-Fi is busy, try again', uimod.AMBER)
            return
        w['busy'] = 'Connecting to %s\u2026' % (ssid,)

    def _wifi_job(self, kind):
        def job():
            st = wifimod.status()
            res = {'status': st, 'can_change': wifimod.can_change()}
            if kind == 'scan' and st.get('present'):
                nets, err = wifimod.scan(rescan=res['can_change'])
                res['networks'] = nets or []
            return res
        if not self.wifi.submit(job, self._wifi_result):
            return False
        self.wifi_last = self.reactor.monotonic()
        return True

    def _wifi_result(self, res):
        w = self.ui.wifi
        w['scanning'] = False
        if res:
            w.update(res)
        self._render()

    def _wifi_connected(self, ssid, res):
        w = self.ui.wifi
        w['busy'] = None
        ok, msg = res if res else (False, 'Internal error')
        if ok:
            self.ui.flash('Connected to %s' % (ssid,), uimod.GREEN, 4.0)
        else:
            self.ui.flash("Couldn't join: %s" % (msg,), uimod.RED, 6.0)
        self._wifi_job('status')
        self._render()

    def run_gcode(self, script, busy):
        if busy:
            self.ui.busy = busy
        self.reactor.register_callback(
            (lambda e, s=script, b=busy: self._run_gcode(s, b)))

    def _run_gcode(self, script, busy):
        try:
            self.gcode.run_script(script)
        except self.printer.command_error as e:
            self.ui.flash(uimod.short_error(str(e)))
        except Exception:
            logging.exception("sp5ui: error running %r", script)
            self.ui.flash('Internal error, see klippy.log')
        finally:
            if busy:
                self.ui.busy = None
            self._render()

    def set_backlight(self, on):
        self._set_backlight(on)
        if not on:
            # a tap on a dark screen only wakes it
            self.swallow = self.touching

    def _set_backlight(self, on):
        self.awake = bool(on)
        if self.connected:
            self.cmd_backlight.send([1 if on else 0],
                                    reqclock=BACKGROUND_PRIORITY_CLOCK)

    def firmware_restart(self):
        self.reactor.register_callback(
            lambda e: self.printer.request_exit('firmware_restart'))

    def host_restart(self):
        self.reactor.register_callback(
            lambda e: self.printer.request_exit('restart'))

    # ------------------------------------------------------------ status
    def _gather(self, eventtime):
        msg, state = self.printer.get_state_message()
        s = dict(self.ui.s)
        s['kstate'], s['kmsg'] = state, msg
        if state != 'ready':
            return s
        o = self.objs
        def st(name):
            obj = o.get(name)
            return obj.get_status(eventtime) if obj is not None else {}
        ext, bed = st('extruder'), st('heater_bed')
        s['ext'] = (ext.get('temperature', 0.), ext.get('target', 0.))
        s['bed'] = (bed.get('temperature', 0.), bed.get('target', 0.))
        ps = st('print_stats')
        s['pstate'] = ps.get('state', 'standby')
        s['file'] = ps.get('filename', '')
        s['pdur'] = ps.get('print_duration', 0.)
        s['tdur'] = ps.get('total_duration', 0.)
        info = ps.get('info') or {}
        s['layer'] = ((info.get('current_layer'), info.get('total_layer'))
                      if info.get('total_layer') else None)
        s['progress'] = st('display_status').get('progress', 0.)
        gm = st('gcode_move')
        s['speed'] = 100. * gm.get('speed_factor', 1.)
        s['flow'] = 100. * gm.get('extrude_factor', 1.)
        origin = gm.get('homing_origin')
        s['zoff'] = origin[2] if origin is not None else 0.
        s['fan'] = st('fan').get('speed', 0.)
        th = st('toolhead')
        s['homed'] = th.get('homed_axes', '')
        pos = gm.get('gcode_position')
        s['pos'] = tuple(pos[:3]) if pos is not None else (0., 0., 0.)
        mr = o.get('motion_report')
        if self.ui.page == 'move' and mr is not None and pos is not None:
            # where the head is now (queued moves run ~0.3-1s later)
            live = mr.get_status(eventtime).get('live_position')
            cmd = th.get('position')
            if live is not None and cmd is not None:
                s['pos'] = tuple(pos[i] + live[i] - cmd[i] for i in range(3))
        if self.ui.page == 'info':
            s['info'] = self._info(eventtime)
        return s

    def _info(self, eventtime):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect(('10.255.255.255', 1))   # no packet is sent
            ip = sock.getsockname()[0]
            sock.close()
        except Exception:
            ip = 'offline'
        mst = self.mcu.get_status(eventtime)
        version = mst.get('mcu_version', '?')
        load = mst.get('last_stats', {}).get('mcu_awake')
        sw = self.printer.get_start_args().get('software_version', '?')
        return {'ip': ip, 'klipper': sw.split('-g')[0] if sw else '?',
                'mcu': version.split('-g')[0] + (' + screen' if version
                                                 else ''),
                'mcu_load': ('%.1f%%' % (100. * load / 5.)
                             if load is not None else '?'),
                'ui_load': self.ui_load, 'ui_slice': self.ui_slice}

    def _status_event(self, eventtime):
        if not self.connected:
            return self.reactor.NEVER
        self._refresh(eventtime)
        return eventtime + STATUS_INTERVAL

    def _refresh(self, eventtime):
        self.last_refresh = eventtime
        s = self._gather(eventtime)
        key_state = (s.get('kstate'), s.get('pstate'))
        if key_state != self.last_key_state:
            # wake the screen when something important changes
            if self.last_key_state is not None:
                self.last_activity = eventtime
                if not self.awake:
                    self._set_backlight(True)
            self.last_key_state = key_state
        self.ui.update(s)
        # touch report lost: cancel the press without acting on it
        if self.touching and eventtime - self.last_touch_report > 0.4:
            if self.calib is not None:
                self._calib_touch(0, 0, 0, eventtime)
            self.touching = self.swallow = False
            self.ui.cancel_press()
        if (self.calib is not None
                and eventtime - self.calib['t'] > self.calib['timeout']):
            if self.calib['result'] is None:
                self.gcode.respond_info("sp5ui: touch calibration cancelled"
                                        " (no touch for %.0fs)"
                                        % (self.calib['timeout'],))
            self._calib_exit()
        # sleep
        busy_printing = s.get('pstate') in ('printing', 'paused')
        self._update_pace(busy_printing)
        if busy_printing and self.jogger.active:
            self.jogger.stop(eventtime)
        if (self.ui.page == 'wifi' and not self.ui.wifi.get('busy')
                and eventtime - self.wifi_last > WIFI_REFRESH):
            self._wifi_job('status')
        if (self.awake and self.screen_timeout and not busy_printing
                and eventtime - self.last_activity > self.screen_timeout):
            self._set_backlight(False)
        # link watchdog and stats
        if self.sent > self.acked and eventtime - self.last_ack > 2.:
            self.last_ack = eventtime
            self.query_stats()
        elif self.ui.page == 'info' and eventtime - self.stats_time > 2.:
            self.query_stats()
        self._render()

    def _render(self):
        if not self.connected or self.lcd_checking:
            return
        cb = self.calib
        if cb is None:
            self._queue_ops(self.ui.render())
            return
        key = (cb['step'], cb['result'])
        if cb['drawn'] != key:
            cb['drawn'] = key
            self._queue_ops(calib.draw(cb['step'], cb['result']))

    # ------------------------------------------------------------ calibration
    def _calib_touch(self, rx, ry, z, eventtime):
        cb = self.calib
        cb['t'] = eventtime
        if z:
            self.touching = True
            self.last_touch_report = eventtime
            cb['samples'].append((rx, ry))
            return
        self.touching = False
        samples, cb['samples'] = cb['samples'], []
        if not samples:
            return
        if cb['result'] is not None:
            self._calib_exit()
            return
        use = samples[1:] or samples      # first reading may not be settled
        px = sorted(s[0] for s in use)[len(use) // 2]
        py = sorted(s[1] for s in use)[len(use) // 2]
        cb['pts'].append((px, py))
        logging.info("sp5ui: calibration point %d %s: raw (%d,%d) from %s",
                     cb['step'] + 1, calib.TARGETS[cb['step']], px, py,
                     samples)
        cb['step'] += 1
        if cb['step'] == len(calib.TARGETS):
            self._calib_finish()

    def _calib_finish(self):
        cb = self.calib
        pts = ' '.join('(%d,%d)' % p for p in cb['pts'])
        try:
            cal, errs = calib.fit(cb['pts'])
        except ValueError as e:
            cb['result'] = (False, str(e))
            self.gcode.respond_info("sp5ui: touch calibration failed: %s;"
                                    " raw points %s" % (e, pts))
            return
        self.cal = cal
        cb['result'] = (True, errs)
        configfile = self.printer.lookup_object('configfile')
        for name, val in zip(calib.OPTIONS, cal):
            configfile.set('sp5ui', name, val)
        msg = ("sp5ui: touch calibrated: %s. Corner targets within %d px,"
               " centre target off by %d px%s. Raw points %s. Run SAVE_CONFIG"
               " to keep it." % (
                   ', '.join('%s=%s' % kv for kv in zip(calib.OPTIONS, cal)),
                   errs['corners'], errs['centre'],
                   ' (readings look skewed)'
                   if errs['centre'] > calib.SKEWED_PX else '', pts))
        self.gcode.respond_info(msg)

    def _start_calibration(self, now, timeout=calib.TIMEOUT):
        if not self.connected:
            return
        self.test_until = min(self.test_until, now)
        self.ui.cancel_press()
        self.calib = {'step': 0, 'pts': [], 'samples': [], 't': now,
                      'drawn': None, 'result': None, 'timeout': timeout}
        self.touching = self.swallow = False
        self.last_activity = now
        if not self.awake:
            self._set_backlight(True)
        self._render()

    def _calib_exit(self):
        self.calib = None
        self.touching = self.swallow = False
        self.ui.pressed = None
        self.ui.full = True
        self._render()

    # ------------------------------------------------------------ gcode
    def cmd_SCREEN_STATS(self, gcmd):
        if self.disabled:
            raise gcmd.error("sp5ui: board firmware has no screen driver")
        self.stats_reply = True
        self.query_stats()

    def cmd_SCREEN_POWER(self, gcmd):
        if self.disabled:
            raise gcmd.error("sp5ui: board firmware has no screen driver")
        state = gcmd.get('STATE', 'ON').upper()
        self.last_activity = self.reactor.monotonic()
        self._set_backlight(state not in ('OFF', '0'))

    def cmd_SCREEN_PAGE(self, gcmd):
        if self.disabled:
            raise gcmd.error("sp5ui: board firmware has no screen driver")
        page = gcmd.get('PAGE', 'home').lower()
        if page not in uimod.PAGES:
            raise gcmd.error("sp5ui: unknown page '%s'" % (page,))
        self.last_activity = self.reactor.monotonic()
        if not self.awake:
            self._set_backlight(True)
        self.ui.go(page)
        self._render()

    def cmd_SCREEN_CALIBRATE(self, gcmd):
        if self.disabled:
            raise gcmd.error("sp5ui: board firmware has no screen driver")
        if not self.connected:
            raise gcmd.error("sp5ui: screen not connected")
        timeout = gcmd.get_float('TIMEOUT', calib.TIMEOUT, minval=10.,
                                 maxval=3600.)
        self._start_calibration(self.reactor.monotonic(), timeout)
        gcmd.respond_info("sp5ui: tap the centre of each of the %d targets"
                          " on the screen (gives up after %.0fs without a"
                          " tap)" % (len(calib.TARGETS), timeout))

    def cmd_SCREEN_TOUCH_DUMP(self, gcmd):
        if self.disabled or not self.raw_touch:
            raise gcmd.error("sp5ui: board firmware cannot dump raw touches")
        self.dump_left = gcmd.get_int('COUNT', 1, minval=1, maxval=50)
        if self.dump_timer is None:
            self.dump_timer = self.reactor.register_timer(self._dump_event)
        self.reactor.update_timer(self.dump_timer, self.reactor.NOW)

    def _dump_event(self, eventtime):
        if self.dump_left <= 0 or not self.connected:
            return self.reactor.NEVER
        self.dump_left -= 1
        self.cmd_touch_dump.send([], reqclock=BACKGROUND_PRIORITY_CLOCK)
        return eventtime + 0.3

    def cmd_SCREEN_TOUCH_SETUP(self, gcmd):
        if self.disabled or not self.raw_touch:
            raise gcmd.error("sp5ui: board firmware has no touch settings")
        c = self.touch_cfg
        c[0] = gcmd.get_int('PRESCALER', c[0], minval=0, maxval=7)
        c[1] = gcmd.get_int('SHIFT', c[1], minval=0, maxval=12)
        c[2] = gcmd.get_int('ZMIN', c[2], minval=1, maxval=4000)
        for i, name in ((3, 'CMD_Z'), (4, 'CMD_X'), (5, 'CMD_Y')):
            v = gcmd.get(name, None)
            if v is not None:
                try:
                    c[i] = int(v, 0) & 0xff
                except ValueError:
                    raise gcmd.error("sp5ui: %s must be a number" % (name,))
        self._send_touch_config()
        gcmd.respond_info("sp5ui: touch PRESCALER=%d (%.0f kHz) SHIFT=%d"
                          " ZMIN=%d CMD_Z=0x%02X CMD_X=0x%02X CMD_Y=0x%02X"
                          % (c[0], 36000. / (2 << c[0]), c[1], c[2], c[3],
                             c[4], c[5]))

    def cmd_SCREEN_TEST(self, gcmd):
        if self.disabled:
            raise gcmd.error("sp5ui: board firmware has no screen driver")
        secs = gcmd.get_float('SECONDS', 30., minval=1., maxval=3600.)
        now = self.reactor.monotonic()
        self.test_until = now + secs
        self.last_activity = now
        if not self.awake:
            self._set_backlight(True)
        self.query_stats()
        if self.test_timer is None:
            self.test_timer = self.reactor.register_timer(self._test_event)
        self.reactor.update_timer(self.test_timer, now + 0.1)
        gcmd.respond_info("sp5ui: redrawing the screen nonstop for %.0fs"
                          % (secs,))

    def _test_event(self, eventtime):
        if eventtime > self.test_until:
            self.query_stats()
            self.test_until = 0.
            self.ui.go('home')
            self._render()
            return self.reactor.NEVER
        pages = ('home', 'more', 'preheat', 'move', 'filament', 'tune',
                 'print', 'info')
        self.ui.go(pages[self.test_i % len(pages)])
        self.test_i += 1
        self._render()
        if self.test_i % 7 == 0:
            self.query_stats()
        return eventtime + 0.3

    # ------------------------------------------------------------ LCD bus
    def cmd_SCREEN_LCD_TIMING(self, gcmd):
        if self.disabled or self.cmd_lcd_timing is None:
            raise gcmd.error("sp5ui: board firmware has no LCD timing"
                             " setting")
        a = gcmd.get_int('ADDSET', self.lcd_timing[0], minval=0, maxval=15)
        d = gcmd.get_int('DATAST', self.lcd_timing[1], minval=1, maxval=255)
        self._set_lcd_timing((a, d))
        self.ui.full = True
        self._render()
        gcmd.respond_info("sp5ui: LCD write timing ADDSET=%d DATAST=%d (%d"
                          " cycles, %.0f ns per pixel). SAVE_CONFIG keeps"
                          " it." % (a, d, lcd_cycles((a, d)),
                                    lcd_cycles((a, d)) * 1e9 / 72e6))

    def _set_lcd_timing(self, t):
        self.lcd_timing = t
        self._send_lcd_timing()
        configfile = self.printer.lookup_object('configfile')
        configfile.set('sp5ui', 'lcd_write_addset', t[0])
        configfile.set('sp5ui', 'lcd_write_datast', t[1])

    def _lcd_wait_idle(self, gcmd):
        # wait until every queued draw op has been drawn
        self.lcd_checking = True
        end = self.reactor.monotonic() + 5.
        while self.pending or self.acked < self.sent:
            now = self.reactor.monotonic()
            if now > end:
                self.lcd_checking = False
                raise gcmd.error("sp5ui: screen did not finish drawing")
            if self.sent > self.acked:
                self.query_stats()
            self.reactor.pause(now + 0.05)

    def _lcd_query(self, q, args):
        for _ in range(20):
            params = q.send(args)
            if params['ok']:
                d = bytes(params['data'])
                return [(d[i] << 8) | d[i + 1] for i in range(0, len(d) - 1,
                                                              2)]
            self.reactor.pause(self.reactor.monotonic() + 0.02)
        raise self.printer.command_error("sp5ui: screen stayed busy")

    def _lcd_round(self, seed, decoder):
        # write a pattern at the current write timing, read it back slowly;
        # returns the number of wrong pixels
        x, y, w, h = LCD_CHECK_BOX
        self._lcd_query(self.q_lcd_pattern, [x, y, w, h, seed])
        expect = xorshift_pattern(seed, w * h)
        name, need, dec = decoder
        per = 1
        while need(per + 1) <= 24 and per < w:
            per += 1
        bad = 0
        for row in range(h):
            for x0 in range(0, w, per):
                n = min(per, w - x0)
                words = self._lcd_query(self.q_lcd_read,
                                        [x + x0, y + row, n, 1, need(n)])
                start = row * w + x0
                bad += lcd_compare(expect[start:start + n], dec(words, n))
        return bad

    def _lcd_find_decoder(self):
        x, y, w, h = LCD_CHECK_BOX
        found = None
        for seed in (0x1234567, 0x7654321):
            self._lcd_query(self.q_lcd_pattern, [x, y, w, h, seed])
            words = self._lcd_query(self.q_lcd_read, [x, y, 4, 1, 24])
            expect = xorshift_pattern(seed, 4)
            ok = [d for d in lcd_decoders()
                  if lcd_compare(expect, d[2](words, 4)) == 0]
            if not ok:
                return None, words
            if found is None:
                found = ok
            else:
                found = [d for d in found if d[0] in [o[0] for o in ok]]
        return (found[0] if found else None), None

    def cmd_SCREEN_LCD_READ(self, gcmd):
        if self.q_lcd_read is None:
            raise gcmd.error("sp5ui: board firmware cannot read the screen")
        args = [gcmd.get_int('X', 0), gcmd.get_int('Y', 0),
                gcmd.get_int('W', 4), gcmd.get_int('H', 1),
                gcmd.get_int('COUNT', 12, minval=1, maxval=24)]
        self._lcd_wait_idle(gcmd)
        try:
            words = self._lcd_query(self.q_lcd_read, args)
        finally:
            self.lcd_checking = False
        gcmd.respond_info("sp5ui: read %s" % ' '.join('%04x' % v
                                                      for v in words))

    def cmd_SCREEN_LCD_CHECK(self, gcmd):
        if self.q_lcd_read is None:
            raise gcmd.error("sp5ui: board firmware cannot check the bus")
        rounds = gcmd.get_int('ROUNDS', 20, minval=1, maxval=200)
        apply = gcmd.get_int('APPLY', 1, minval=0, maxval=1)
        old = self.lcd_timing
        self._lcd_wait_idle(gcmd)
        results = []
        try:
            self.cmd_lcd_timing.send(list(LCD_TIMINGS[0]),
                                     reqclock=BACKGROUND_PRIORITY_CLOCK)
            dec, raw = self._lcd_find_decoder()
            if dec is None:
                raise gcmd.error(
                    "sp5ui: the screen's memory could not be read back"
                    " (raw %s); check the bus by eye instead with"
                    " SCREEN_LCD_TIMING and SCREEN_TEST"
                    % ' '.join('%04x' % v for v in raw or []))
            self.lcd_decoder = dec[0]
            seed = 1
            for t in LCD_TIMINGS:
                self.cmd_lcd_timing.send(list(t),
                                         reqclock=BACKGROUND_PRIORITY_CLOCK)
                bad = 0
                for i in range(rounds):
                    seed = (seed * 1103515245 + 12345) & 0x7fffffff
                    bad += self._lcd_round(seed, dec)
                results.append((t, bad))
                logging.info("sp5ui: LCD timing %s: %d wrong pixels in %d"
                             " rounds", t, bad, rounds)
        finally:
            self.cmd_lcd_timing.send(list(old),
                                     reqclock=BACKGROUND_PRIORITY_CLOCK)
            self.lcd_checking = False
            self.ui.full = True
            self._render()
        # fastest timing that passes along with everything slower, then
        # back off to at least 1.5x its cycle time for margin
        fastest = None
        for t, bad in results:
            if bad:
                break
            fastest = t
        lines = ["sp5ui: LCD bus check (%s, %d rounds of %d pixels):"
                 % (self.lcd_decoder, rounds, LCD_CHECK_BOX[2]
                    * LCD_CHECK_BOX[3])]
        for t, bad in results:
            lines.append("  ADDSET=%d DATAST=%d (%d cycles): %s" % (
                t[0], t[1], lcd_cycles(t),
                'ok' if not bad else '%d wrong pixels' % bad))
        if fastest is None:
            lines.append("Even the slowest timing failed; keeping %s." % (old,))
        else:
            want = 1.5 * lcd_cycles(fastest)
            pick = min((t for t, bad in results if not bad
                        and lcd_cycles(t) >= want
                        and lcd_cycles(t) >= lcd_cycles(fastest)),
                       key=lcd_cycles, default=LCD_TIMINGS[0])
            if lcd_cycles(pick) < want:
                pick = LCD_TIMINGS[0]
            lines.append("Fastest clean: ADDSET=%d DATAST=%d; with margin:"
                         " ADDSET=%d DATAST=%d" % (fastest + pick))
            if apply:
                self._set_lcd_timing(pick)
                lines.append("Applied; SAVE_CONFIG keeps it.")
        gcmd.respond_info('\n'.join(lines))

    # ------------------------------------------------------------ jog test
    def cmd_SCREEN_JOG_TEST(self, gcmd):
        axis = gcmd.get('AXIS', 'X').upper()
        if axis not in ('X', 'Y', 'Z'):
            raise gcmd.error("sp5ui: AXIS must be X, Y or Z")
        sign = 1 if gcmd.get_int('DIR', 1) >= 0 else -1
        hold = gcmd.get_float('HOLD', 1.0, minval=0.1, maxval=5.)
        mode = gcmd.get('MODE', self.jogger.mode).lower()
        if mode not in ('smooth', 'pulse'):
            raise gcmd.error("sp5ui: MODE must be smooth or pulse")
        th = self.printer.lookup_object('toolhead')
        mr = self.printer.lookup_object('motion_report', None)
        # 'dtrapqs' in Klipper 0.13+, 'trapqs' before
        dq = (getattr(mr, 'dtrapqs', None) or getattr(mr, 'trapqs', None)
              or {}).get('toolhead')
        if dq is None or not hasattr(dq, 'extract_trapq'):
            raise gcmd.error("sp5ui: needs Klipper's motion_report")
        th.wait_moves()
        old_mode, self.jogger.mode = self.jogger.mode, mode
        old_alive, self.jogger.touch_alive = self.jogger.touch_alive, None
        mcu = self.mcu
        try:
            now = self.reactor.monotonic()
            t_start = mcu.estimated_print_time(now)
            err = self.jogger.start(axis, sign, now, gcode_locked=True)
            if err:
                raise gcmd.error("sp5ui: %s" % (err,))
            timing = 'quick' if self.jogger.tune.saved else 'stock'
            self.reactor.pause(now + hold)
            now = self.reactor.monotonic()
            t_rel = mcu.estimated_print_time(now)
            self.jogger.stop(now)
        finally:
            self.jogger.mode = old_mode
            self.jogger.touch_alive = old_alive
        th.wait_moves()
        self.reactor.pause(self.reactor.monotonic() + 0.5)
        moves, _ = dq.extract_trapq(t_start, t_rel + 10.)
        moves = [m for m in moves if m.print_time >= t_start]
        ai = 'XYZ'.index(axis)
        if not moves:
            raise gcmd.error("sp5ui: no motion recorded")
        def pos_at(t):
            p = None
            for m in moves:
                r = (m.x_r, m.y_r, m.z_r)[ai]
                p0 = (m.start_x, m.start_y, m.start_z)[ai]
                if t < m.print_time:
                    return p0 if p is None else p
                dt = min(t - m.print_time, m.move_t)
                p = p0 + r * (m.start_v + .5 * m.accel * dt) * dt
            return p
        first, last = moves[0], moves[-1]
        end = last.print_time + last.move_t
        dips, vmax = 0, 0.
        for a, b in zip(moves, moves[1:]):
            v_end = a.start_v + a.accel * a.move_t
            vmax = max(vmax, a.start_v, v_end)
            if b.print_time < t_rel + 0.05 and v_end < 0.5:
                dips += 1
        p0, pr, pe = pos_at(first.print_time), pos_at(t_rel), pos_at(end)
        logging.info("sp5ui jog test moves (t from start, s; v mm/s): %s",
                     ' '.join('%.3f+%.3f:%.1f>%.1f' % (
                         m.print_time - t_start, m.move_t, m.start_v,
                         m.start_v + m.accel * m.move_t) for m in moves))
        gcmd.respond_info(
            "sp5ui jog test %s%s %s/%s hold %.2fs: motion began %.0fms after"
            " the start, moved %.1fmm while held, coasted %.1fmm for %.0fms"
            " after release, top speed %.0fmm/s, %d stops between moves" % (
                axis, '+' if sign > 0 else '-', mode, timing, hold,
                1000. * (first.print_time - t_start), abs(pr - p0),
                abs(pe - pr), 1000. * (end - t_rel), vmax, dips))

def load_config(config):
    return SP5UI(config)
