#!/usr/bin/env python3
# Exercise klippy/sp5ui/__init__.py against fake Klipper objects: link flow
# control, touch handling, gcode actions, sleep and the error screen.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'klippy'))
sys.path.insert(0, HERE)
import sp5ui                                   # noqa: E402
from simulate import Sim                       # noqa: E402

class CommandError(Exception):
    pass

class FakeReactor:
    NOW, NEVER = 0., 9e99
    def __init__(self):
        self.t = 100.
        self.timers = []
        self.callbacks = []
    def monotonic(self):
        return self.t
    def register_timer(self, cb, when=9e99):   # Klipper default: NEVER
        tm = [cb, when]
        self.timers.append(tm)
        return tm
    def update_timer(self, tm, when):
        tm[1] = when
    def register_callback(self, cb):
        self.callbacks.append(cb)
    def register_async_callback(self, cb):
        cb(self.t)
    def pause(self, waketime):
        if waketime > self.t:
            self.advance(waketime - self.t)
        hook = getattr(self, 'on_pause', None)
        if hook is not None:
            hook()                  # e.g. the fake board acks its ops
        return self.t
    def mutex(self):
        return FakeMutex()
    def advance(self, dt):
        end = self.t + dt
        while True:
            while self.callbacks:
                self.callbacks.pop(0)(self.t)
            due = [tm for tm in self.timers if tm[1] <= end]
            if not due:
                break
            tm = min(due, key=lambda x: x[1])
            self.t = max(self.t, tm[1])
            tm[1] = tm[0](self.t)
        self.t = end

class FakeMutex:
    def __init__(self):
        self.locked = False
    def test(self):
        return self.locked
    def lock(self):
        assert not self.locked
        self.locked = True
    def unlock(self):
        self.locked = False

class FakeLCD:
    """Screen memory behind the bus check: returns a dummy word then
    RGB888 bytes, and corrupts pixels written faster than min_cycles."""
    def __init__(self, min_cycles=6):
        self.fb, self.timing, self.min_cycles = {}, (15, 15), min_cycles
        self.busy_next = 1
    def query(self, name, data):
        if self.busy_next:          # first answer: still drawing
            self.busy_next -= 1
            return {'ok': 0, 'data': b''}
        x, y, w, h = data[:4]
        if name == 'sp5ui_lcd_pattern':
            fast = sum(self.timing) + 2 < self.min_cycles
            for i, v in enumerate(sp5ui.xorshift_pattern(data[4], w * h)):
                if fast and i % 7 == 3:
                    v ^= 0x0820
                self.fb[(x + i % w, y + i // w)] = v
            return {'ok': 1, 'data': b''}
        b = bytearray([0xAB, 0xCD])
        n = 0
        while len(b) < 2 * data[4]:
            v = self.fb.get((x + n % w, y + (n // w) % h), 0)
            r, g, bl = (v >> 11) << 3, ((v >> 5) & 63) << 2, (v & 31) << 3
            b += bytes([r | 4, g | 1, bl | 2])
            n += 1
        return {'ok': 1, 'data': bytes(b[:2 * data[4]])}

class FakeQuery:
    def __init__(self, mcu, name):
        self.mcu, self.name = mcu, name
    def send(self, data=(), minclock=0, reqclock=0):
        return self.mcu.lcd.query(self.name, list(data))

class FakeCmd:
    def __init__(self, mcu, name):
        self.mcu, self.name = mcu, name
    def send(self, data=(), minclock=0, reqclock=0):
        assert reqclock == sp5ui.BACKGROUND_PRIORITY_CLOCK, 'priority'
        self.mcu.sent.append((self.name, list(data)))
        if not hasattr(self.mcu, 'all_sent'):
            self.mcu.all_sent = []
        self.mcu.all_sent.append((self.name, list(data)))
        if self.name == 'sp5ui_lcd_timing':
            self.mcu.lcd.timing = tuple(data)

class FakeMCU:
    def __init__(self, has_fw=True, legacy_touch=False, old_fw=False):
        self.has_fw, self.legacy_touch = has_fw, legacy_touch
        self.old_fw = old_fw
        self.cbs, self.resp, self.sent = [], {}, []
        self.lcd = FakeLCD()
    def lookup_query_command(self, fmt, resp, oid=None, cq=None,
                             is_async=False):
        assert resp == sp5ui.LCD_DATA_FMT
        return FakeQuery(self, fmt.split()[0])
    def estimated_print_time(self, eventtime):
        return eventtime
    def register_config_callback(self, cb):
        self.cbs.append(cb)
    def try_lookup_command(self, fmt):
        if self.legacy_touch and fmt.startswith('sp5ui_touch_config'):
            return None
        if self.old_fw and fmt.startswith(('sp5ui_pace', 'sp5ui_lcd')):
            return None
        return FakeCmd(self, fmt.split()[0]) if self.has_fw else None
    def lookup_command(self, fmt, cq=None):
        assert cq is not None
        return FakeCmd(self, fmt.split()[0])
    def alloc_command_queue(self):
        return object()
    def get_constants(self):
        return {'SP5UI_QUEUE': 31}
    def get_constant_float(self, name):
        return 72000000.
    def register_serial_response(self, cb, fmt, oid=None):
        self.resp[fmt.split()[0]] = cb
        self.resp_fmt = getattr(self, 'resp_fmt', {})
        self.resp_fmt[fmt.split()[0]] = fmt
    def get_status(self, eventtime=None):
        return {'mcu_version': 'v0.14.0-17-gabc', 'last_stats':
                {'mcu_awake': 0.05}}

class Obj:
    def __init__(self, **st):
        self.st = st
    def get_status(self, eventtime):
        return dict(self.st)

class FakeGcode:
    def __init__(self):
        self.cmds, self.ran, self.replies = {}, [], []
        self.fail = None
        self.mutex = FakeMutex()
    def get_mutex(self):
        return self.mutex
    def register_command(self, name, fn, desc=None):
        self.cmds[name] = fn
    def run_script(self, script):
        self.ran.append(script)
        if self.fail:
            raise CommandError(self.fail)
    def respond_info(self, msg, log=True):
        self.replies.append(msg)

class FakeConfigfile:
    def __init__(self):
        self.values = {}
    def set(self, section, option, value):
        self.values[(section, option)] = str(value)

class FakeGcmd:
    def __init__(self, gcode, params=None):
        self.gcode, self.params = gcode, params or {}
    def respond_info(self, msg, log=True):
        self.gcode.replies.append(msg)
    def error(self, msg):
        return CommandError(msg)
    def get(self, k, default=None):
        return self.params.get(k, default)
    def get_float(self, k, default=None, **kw):
        return float(self.params.get(k, default))
    def get_int(self, k, default=None, **kw):
        return int(self.params.get(k, default))

class FakePrinter:
    command_error = CommandError
    class config_error(Exception):
        pass
    def __init__(self, mcu):
        self.reactor = FakeReactor()
        self.gcode = FakeGcode()
        self.handlers = {}
        self.state = ('Printer is ready', 'ready')
        self.exit = None
        self.objs = {
            'mcu': mcu, 'gcode': self.gcode, 'configfile': FakeConfigfile(),
            'toolhead': Obj(homed_axes='', position=(0, 0, 0, 0)),
            'extruder': Obj(temperature=24.6, target=0.),
            'heater_bed': Obj(temperature=23.1, target=0.),
            'print_stats': Obj(state='standby', filename='',
                               print_duration=0., total_duration=0.,
                               info={'total_layer': None,
                                     'current_layer': None}),
            'display_status': Obj(progress=0.),
            'gcode_move': Obj(speed_factor=1., extrude_factor=1.,
                              homing_origin=(0., 0., 0., 0.),
                              gcode_position=(0., 0., 0., 0.)),
            'fan': Obj(speed=0.)}
    def get_reactor(self):
        return self.reactor
    def lookup_object(self, name, default=None):
        return self.objs.get(name, default)
    def register_event_handler(self, ev, cb):
        self.handlers.setdefault(ev, []).append(cb)
    def send_event(self, ev):
        for cb in self.handlers.get(ev, []):
            cb()
    def get_state_message(self):
        return self.state
    def get_start_args(self):
        return {'software_version': 'v0.14.0-17-g9ef7a5b01'}
    def request_exit(self, why):
        self.exit = why

class FakeConfig:
    error = Exception
    def __init__(self, printer, opts=None):
        self.printer, self.opts = printer, opts or {}
    def get_printer(self):
        return self.printer
    def get(self, k, default=None):
        return self.opts.get(k, default)
    def getint(self, k, default=None, **kw):
        return int(self.opts.get(k, default))
    def getfloat(self, k, default=None, **kw):
        return float(self.opts.get(k, default))
    def getboolean(self, k, default=None):
        return self.opts.get(k, default)

class Board:
    """Plays the MCU: executes received ops on the simulator, acks them."""
    def __init__(self, mcu, ui_obj):
        self.mcu, self.ui = mcu, ui_obj
        self.sim = Sim()
        self.epoch = None
        self.done = 0
        self.max_outstanding = 0
        self.received = 0
    def pump(self, ack=True):
        msgs, self.mcu.sent[:] = list(self.mcu.sent), []
        for name, data in msgs:
            if name == 'sp5ui_touch_config':
                self.touch_config = data
            if name == 'sp5ui_reset':
                self.epoch, self.done, self.received = data[0], 0, 0
            elif name in ('sp5ui_rect', 'sp5ui_text'):
                self.received += 1
                self.max_outstanding = max(self.max_outstanding,
                                           self.received - self.done)
                if name == 'sp5ui_rect':
                    self.sim.op_rect(*data)
                else:
                    self.sim.op_text(*data)
        if ack and self.received != self.done:
            self.done = self.received
            self.mcu.resp['sp5ui_done']({'epoch': self.epoch,
                                         'count': self.done})
        return msgs

def raw_for(x, y, cal=(150, 1850, 220, 1830), shift=4):
    # the raw 24-bit words the firmware sends for a touch at (x, y)
    x0, x1, y0, y1 = cal
    return ((x0 + (x * (x1 - x0) + 479) // 480) << shift,
            (y0 + ((320 - y) * (y1 - y0) + 319) // 320) << shift)

def check(cond, what):
    print('%-58s %s' % (what, 'ok' if cond else 'FAIL'))
    if not cond:
        check.failed = True
check.failed = False

def main():
    mcu = FakeMCU()
    pr = FakePrinter(mcu)
    m = sp5ui.load_config(FakeConfig(pr))
    for cb in mcu.cbs:
        cb()
    pr.send_event('klippy:ready')
    r = pr.reactor
    board = Board(mcu, m)
    r.advance(0.01)
    first = list(mcu.sent)
    check(first[0][0] == 'sp5ui_backlight' or first[0][0] == 'sp5ui_reset',
          'link reset sent first')
    nops = sum(1 for n, d in first if n in ('sp5ui_rect', 'sp5ui_text'))
    check(nops <= 31, 'at most SP5UI_QUEUE (31) ops in flight before acks (got %d)' % nops)
    for _ in range(10):
        board.pump()
    check(board.max_outstanding <= 31, 'never more than SP5UI_QUEUE (31) outstanding')
    check(not m.pending, 'all ops delivered after acks')
    board.sim.image().save('/tmp/sp5ui_test_home.png') if False else None
    # touch the Preheat tile (home tile row, first column)
    tile = m.ui._find('home.preheat')
    cx, cy = tile.x + tile.w // 2, tile.y + tile.h // 2
    rx, ry = raw_for(cx, cy)
    mcu.resp['sp5ui_touch']({'x': rx, 'y': ry, 'z': 300})
    board.pump()
    check(m.ui.pressed == 'home.preheat', 'press highlights the tile')
    mcu.resp['sp5ui_touch']({'x': 0, 'y': 0, 'z': 0})
    board.pump()
    check(m.ui.page == 'preheat', 'release opens Preheat')
    for _ in range(5):
        board.pump()
    # tap PLA preset
    t = m.ui._find('ph.0')
    rx, ry = raw_for(t.x + t.w // 2, t.y + t.h // 2)
    mcu.resp['sp5ui_touch']({'x': rx, 'y': ry, 'z': 300})
    mcu.resp['sp5ui_touch']({'x': 0, 'y': 0, 'z': 0})
    r.advance(0.01)
    check(pr.gcode.ran[-1:] == ['M104 S200\nM140 S60'], 'PLA preheat gcode')
    check(m.ui.page == 'home', 'back on home after preset')
    # home button runs G28 and shows busy; error is flashed
    pr.gcode.fail = 'Must home axis first: 0.000 0.000 0.000 [0.000]'
    m.ui.act_home()
    check(m.ui.busy and m.ui.busy.startswith('Homing'), 'busy label set')
    r.advance(0.01)
    check(m.ui.busy is None and m.ui.msg and
          m.ui.msg[0] == 'Home the printer first', 'error flashed, busy cleared')
    pr.gcode.fail = None
    # a drag off a button cancels it
    t = m.ui._find('home.more')
    rx, ry = raw_for(t.x + t.w // 2, t.y + t.h // 2)
    mcu.resp['sp5ui_touch']({'x': rx, 'y': ry, 'z': 300})
    rx2, ry2 = raw_for(20, 20)
    mcu.resp['sp5ui_touch']({'x': rx2, 'y': ry2, 'z': 300})
    mcu.resp['sp5ui_touch']({'x': 0, 'y': 0, 'z': 0})
    check(m.ui.page == 'home', 'drag away cancels the tap')
    board.pump()
    # print starts -> print page; stall watchdog query
    pr.objs['print_stats'].st.update(state='printing', filename='a.gcode',
                                     print_duration=600.)
    pr.objs['display_status'].st.update(progress=0.25)
    r.advance(0.6)
    check(m.ui.page == 'print', 'print start switches to print page')
    mcu.sent[:] = [x for x in mcu.sent]       # leave unacked
    board.pump(ack=False)
    r.advance(2.6)
    q = [n for n, d in mcu.sent if n == 'sp5ui_query']
    check(len(q) >= 1, 'stalled acks trigger a query')
    mcu.resp['sp5ui_stats']({'epoch': board.epoch, 'done': board.received,
                             'max_ticks': 15264, 'busy_ticks': 72000,
                             'dropped': 0})
    check(m.acked == board.received, 'query reply restores credits')
    board.pump()
    # sleep: not while printing
    r.advance(700)
    board.pump()
    check(m.awake, 'screen stays on while printing')
    pr.objs['print_stats'].st.update(state='complete')
    r.advance(1)
    board.pump()
    check(m.ui.page == 'print', 'finished print stays on print page')
    r.advance(700)
    board.pump()
    check(not m.awake, 'screen sleeps when idle')
    mcu.resp['sp5ui_touch']({'x': rx, 'y': ry, 'z': 300})
    mcu.resp['sp5ui_touch']({'x': 0, 'y': 0, 'z': 0})
    check(m.awake and m.ui.page == 'print', 'first tap only wakes')
    # stats command
    pr.gcode.cmds['SCREEN_STATS'](None)
    r.advance(1)
    mcu.resp['sp5ui_stats']({'epoch': board.epoch, 'done': board.received,
                             'max_ticks': 15264, 'busy_ticks': 36000,
                             'dropped': 0})
    check(pr.gcode.replies and '212us' in pr.gcode.replies[-1],
          'SCREEN_STATS reports %r' % (pr.gcode.replies[-1:],))
    # shutdown -> error screen, restart button
    pr.state = ("MCU 'mcu' shutdown: Timer too close", 'shutdown')
    pr.send_event('klippy:shutdown')
    r.advance(0.01)
    board.pump()
    check(m.ui.page == 'error', 'shutdown shows the error page')
    b = m.ui._find('err.fw')
    rx, ry = raw_for(b.x + b.w // 2, b.y + b.h // 2)
    mcu.resp['sp5ui_touch']({'x': rx, 'y': ry, 'z': 300})
    mcu.resp['sp5ui_touch']({'x': 0, 'y': 0, 'z': 0})
    r.advance(0.01)
    check(pr.exit == 'firmware_restart', 'Restart firmware button works')
    board.sim.image(2).save(os.path.join(HERE, '..', 'mockups',
                                         'test_host_last.png'))
    # firmware without the driver: module disables itself, no exception
    mcu2 = FakeMCU(has_fw=False)
    pr2 = FakePrinter(mcu2)
    m2 = sp5ui.load_config(FakeConfig(pr2))
    for cb in mcu2.cbs:
        cb()
    pr2.send_event('klippy:ready')
    pr2.reactor.advance(1)
    check(m2.disabled and not mcu2.sent, 'plain firmware: screen disabled,'
          ' Klipper unaffected')
    test_calibration()
    test_touch_firmware_versions()
    test_pace_and_lcd_check()
    test_jogger()
    test_jog_quick_timing()
    test_addon_dir()
    test_hold_to_jog_ui()
    test_wifi_parsing()
    test_wifi_ui()
    sys.exit(1 if check.failed else 0)

def start(opts=None, mcu=None, toolhead=None):
    mcu = mcu or FakeMCU()
    pr = FakePrinter(mcu)
    if toolhead is not None:
        pr.objs['toolhead'] = toolhead(pr.reactor)
    m = sp5ui.load_config(FakeConfig(pr, opts))
    for cb in mcu.cbs:
        cb()
    pr.send_event('klippy:ready')
    board = Board(mcu, m)
    pr.reactor.advance(0.01)
    for _ in range(5):
        board.pump()
    return mcu, pr, m, board

def tap_widget(m, mcu, key, hold=0.):
    wd = m.ui._find(key)
    assert wd is not None, key
    rx, ry = raw_for(wd.x + wd.w // 2, wd.y + wd.h // 2)
    mcu.resp['sp5ui_touch']({'x': rx, 'y': ry, 'z': 300})
    t = 0.
    while t < hold:                 # reports keep coming while held
        m.reactor.advance(0.04)
        t += 0.04
        mcu.resp['sp5ui_touch']({'x': rx, 'y': ry, 'z': 300})
    mcu.resp['sp5ui_touch']({'x': 0, 'y': 0, 'z': 0})

def test_pace_and_lcd_check():
    mcu, pr, m, board = start()
    paces = [d for n, d in board.pump() + mcu.sent if n == 'sp5ui_pace']
    sent = [d for n, d in mcu_log(mcu) if n == 'sp5ui_pace']
    check(sent and sent[0] == [1000, 100], 'idle drawing pace sent on'
          ' connect (%r)' % (sent[:1],))
    check(any(n == 'sp5ui_lcd_timing' and d == [15, 15]
              for n, d in mcu_log(mcu)), 'LCD write timing sent on connect')
    pr.objs['print_stats'].st.update(state='printing')
    pr.reactor.advance(0.6)
    sent = [d for n, d in mcu_log(mcu) if n == 'sp5ui_pace']
    check(sent[-1] == [200, 100], 'printing switches to 200us slices')
    pr.objs['print_stats'].st.update(state='complete')
    pr.reactor.advance(0.6)
    sent = [d for n, d in mcu_log(mcu) if n == 'sp5ui_pace']
    check(sent[-1] == [1000, 100], 'back to the idle pace after the print')
    # bus check: pixels written faster than 6 cycles come back wrong
    board.pump()
    pr.reactor.on_pause = board.pump
    pr.gcode.cmds['SCREEN_LCD_CHECK'](FakeGcmd(pr.gcode, {'ROUNDS': '3',
                                                          'APPLY': '1'}))
    rep_ = pr.gcode.replies[-1]
    check('rgb888 packed rgb skip 2 bytes' in rep_,
          'bus check works out the read-back format')
    check('Fastest clean: ADDSET=1 DATAST=3; with margin: ADDSET=3'
          ' DATAST=5' in rep_, 'bus check finds the edge and backs off'
          ' (%s)' % rep_.split('\n')[-2:])
    check(mcu.lcd.timing == (3, 5) and m.lcd_timing == (3, 5)
          and pr.objs['configfile'].values.get(('sp5ui',
                                                'lcd_write_datast')) == '5',
          'chosen timing applied and staged for SAVE_CONFIG')
    check(m.ui.full or not m.lcd_checking, 'screen redrawn after the check')
    # a screen that cannot be read back: clear error, timing unchanged
    mcu.lcd.fb = {}
    orig = mcu.lcd.query
    mcu.lcd.query = lambda name, data: (
        {'ok': 1, 'data': b''} if name == 'sp5ui_lcd_pattern'
        else {'ok': 1, 'data': b'\xff\xff' * data[4]})
    try:
        pr.gcode.cmds['SCREEN_LCD_CHECK'](FakeGcmd(pr.gcode, {}))
        raised = None
    except CommandError as e:
        raised = str(e)
    mcu.lcd.query = orig
    check(raised and 'could not be read back' in raised
          and mcu.lcd.timing == (3, 5) and not m.lcd_checking,
          'unreadable screen: error, timing restored')
    # older firmware: no pacing/LCD commands, nothing breaks
    mcu2, pr2, m2, b2 = start(mcu=FakeMCU(old_fw=True))
    check(not any(n in ('sp5ui_pace', 'sp5ui_lcd_timing')
                  for n, d in mcu_log(mcu2)), 'older firmware: no new'
          ' commands sent')
    try:
        pr2.gcode.cmds['SCREEN_LCD_CHECK'](FakeGcmd(pr2.gcode, {}))
        ok = False
    except CommandError:
        ok = True
    check(ok, 'older firmware: SCREEN_LCD_CHECK refuses cleanly')

def mcu_log(mcu):
    log = getattr(mcu, 'all_sent', None)
    return list(log or [])

class FakeLookahead:
    def __init__(self):
        self.flush_time = 1.0
    def set_flush_time(self, t):
        self.flush_time = t

class FakeToolhead(Obj):
    def __init__(self, reactor):
        Obj.__init__(self, homed_axes='xyz',
                     axis_minimum=(0., 0., -2., 0.),
                     axis_maximum=(305., 305., 340., 0.))
        self.reactor = reactor
        self.pos = [150., 150., 10., 0.]
        self.lookahead = FakeLookahead()
        self.moves = []
        self.print_time = 0.
        self.flushes = 0
    def get_position(self):
        return list(self.pos)
    def manual_move(self, coord, speed):
        dist = 0.
        for i, c in enumerate(coord):
            if c is not None:
                dist = abs(c - self.pos[i])
                self.pos[i] = c
        self.moves.append((self.reactor.t, list(self.pos), speed))
        # motion starts >= 0.25s ahead, like Klipper's BUFFER_TIME_START
        self.print_time = max(self.print_time, self.reactor.t + 0.25) \
            + dist / speed
    def check_busy(self, eventtime):
        return self.print_time, eventtime, True
    def get_last_move_time(self):
        self.flushes += 1
        return self.print_time
    def get_status(self, eventtime):
        st = dict(self.st)
        st['position'] = tuple(self.pos)
        return st

def test_jogger():
    from sp5ui import jog as jogmod
    mcu = FakeMCU()
    pr = FakePrinter(mcu)
    r = pr.reactor
    th = FakeToolhead(r)
    pr.objs['toolhead'] = th
    j = jogmod.Jogger(pr)
    alive = [r.t]
    j.touch_alive = lambda: alive[0]
    th.st['homed_axes'] = 'z'
    check(j.start('X', 1, r.t) == 'Home the printer first',
          'jog refused before homing')
    th.st['homed_axes'] = 'xyz'
    pr.objs['print_stats'].st['state'] = 'printing'
    check(j.start('X', 1, r.t) == 'Not while printing',
          'jog refused while printing')
    pr.objs['print_stats'].st['state'] = 'standby'
    pr.gcode.mutex.locked = True
    check(j.start('X', 1, r.t) == 'Printer busy',
          'jog refused while other G-code runs')
    pr.gcode.mutex.locked = False
    check(j.start('X', 1, r.t) is None and pr.gcode.mutex.locked,
          'jog starts and holds the G-code lock')
    for _ in range(25):                 # hold 1s with touch reports
        r.advance(0.04)
        alive[0] = r.t
    ahead = th.print_time - r.t
    speeds = [v for t, p, v in th.moves]
    check(th.lookahead.flush_time == 0., 'look-ahead released after the'
          ' first move')
    check(speeds[0] == 10. and max(speeds) > 10. and speeds == sorted(speeds),
          'speed starts at 10mm/s and ramps up (%.0f..%.0f)'
          % (speeds[0], speeds[-1]))
    check(0.5 < ahead <= jogmod.SMOOTH_LEAD + 0.3,
          'about %.1fs of motion queued ahead (%.2fs)' % (jogmod.SMOOTH_LEAD,
                                                         ahead))
    n = len(th.moves)
    j.stop(r.t)
    r.advance(0.5)
    check(not j.active and not pr.gcode.mutex.locked and len(th.moves) == n,
          'release stops feeding and frees the G-code lock')
    # touch reports stop arriving: jog ends on its own
    j.start('Y', -1, r.t)
    r.advance(0.6)
    check(not j.active and not pr.gcode.mutex.locked,
          'lost touch stops the jog')
    # limits: X stops exactly at its maximum
    th.pos[0] = 304.
    alive[0] = 1e9
    j.start('X', 1, r.t)
    r.advance(1.0)
    j.stop(r.t)
    check(th.pos[0] == 305. and all(p[0] <= 305. for t, p, v in th.moves),
          'X stops at its maximum (%.2f)' % th.pos[0])
    check(j.start('X', 1, r.t) == 'At the end of travel',
          'no jog past the end')
    th.pos[2] = 3.
    j.start('Z', -1, r.t)
    r.advance(3.0)
    j.stop(r.t)
    check(abs(th.pos[2] - jogmod.Z_FLOOR) < 1e-9,
          'Z-down hold stops at Z=%.1f' % jogmod.Z_FLOOR)
    # pulse mode: one move at a time, each sent right away
    j.mode = 'pulse'
    th.moves, th.flushes = [], 0
    j.start('Y', 1, r.t)
    r.advance(1.0)
    j.stop(r.t)
    gaps = [b[0] - a[0] for a, b in zip(th.moves, th.moves[1:])]
    check(th.moves and th.flushes == len(th.moves) and min(gaps) >= 0.05,
          'pulse mode: %d moves, each flushed at once (gaps >= %.2fs)'
          % (len(th.moves), min(gaps)))

def test_addon_dir():
    root = os.path.realpath(os.path.join(HERE, '..'))
    home = os.path.expanduser('~')
    want = ('~' + root[len(home):] if root.startswith(home + os.sep)
            else root)
    check(sp5ui.addon_dir() == want, 'add-on folder found from the module'
          ' path')

def test_jog_quick_timing():
    # BufferTune shortens Klipper's motion buffer only while jogging
    import types
    from sp5ui import jog as jogmod
    thm = types.ModuleType('fake_toolhead')
    thm.BUFFER_TIME_START = 0.25
    mqm = types.ModuleType('fake_motion_queuing')
    mqm.BGFLUSH_SG_HIGH_TIME, mqm.BGFLUSH_SG_LOW_TIME = 0.7, 0.45
    sys.modules['fake_toolhead'] = thm
    sys.modules['fake_motion_queuing'] = mqm
    class TH(FakeToolhead):
        __module__ = 'fake_toolhead'
    class MQ(Obj):
        __module__ = 'fake_motion_queuing'
    mcu = FakeMCU()
    pr = FakePrinter(mcu)
    r = pr.reactor
    th = TH(r)
    pr.objs['toolhead'] = th
    pr.objs['motion_queuing'] = MQ()
    j = jogmod.Jogger(pr)
    alive = [r.t]
    j.touch_alive = lambda: alive[0]
    stock = lambda: (thm.BUFFER_TIME_START, mqm.BGFLUSH_SG_HIGH_TIME,
                     mqm.BGFLUSH_SG_LOW_TIME) == (0.25, 0.7, 0.45)
    j.start('X', 1, r.t)
    check((thm.BUFFER_TIME_START, mqm.BGFLUSH_SG_HIGH_TIME,
           mqm.BGFLUSH_SG_LOW_TIME) == (jogmod.QUICK_START,
                                        jogmod.QUICK_SG_HIGH,
                                        jogmod.QUICK_SG_LOW)
          and j.lead == jogmod.QUICK_LEAD,
          'quick timing applied while jogging')
    for _ in range(25):
        r.advance(0.04)
        alive[0] = r.t
    ahead = th.print_time - r.t
    check(jogmod.QUICK_SG_HIGH < ahead <= jogmod.QUICK_LEAD + jogmod.SEG
          + 0.02, 'committed lead stays just above step generation'
          ' (%.2fs)' % ahead)
    j.stop(r.t)
    check(stock(), 'stock timing back on release')
    j.start('Y', 1, r.t)                     # touch reports stop arriving
    r.advance(0.6)
    check(not j.active and stock(), 'stock timing back after lost touch')
    alive[0] = 1e9
    j.start('Y', 1, r.t)
    pr.send_event('klippy:shutdown')
    check(not j.active and stock(), 'stock timing back on shutdown')
    # unexpected values: leave Klipper alone and use the stock lead
    j.tune.saved = []
    mqm.BGFLUSH_SG_HIGH_TIME = 0.1
    j.start('Y', -1, r.t)
    check(mqm.BGFLUSH_SG_HIGH_TIME == 0.1 and thm.BUFFER_TIME_START == 0.25
          and j.lead == jogmod.SMOOTH_LEAD, 'odd values: nothing changed,'
          ' stock lead')
    j.stop(r.t)
    mqm.BGFLUSH_SG_HIGH_TIME = 0.7
    j.quick = False
    j.start('Y', -1, r.t)
    check(stock() and j.lead == jogmod.SMOOTH_LEAD,
          'jog_quick_stop off: stock timing')
    j.stop(r.t)
    del sys.modules['fake_toolhead'], sys.modules['fake_motion_queuing']

def test_hold_to_jog_ui():
    mcu, pr, m, board = start(toolhead=FakeToolhead)
    m.ui.go('move')
    m._refresh(pr.reactor.t)
    board.pump()
    tap_widget(m, mcu, 'mv.X1')
    pr.reactor.advance(0.01)
    check(pr.gcode.ran[-1:] == ['G91\nG1 X10 F6000\nG90'],
          'tapping an arrow still moves one step')
    check(m.ui.msg and 'hold' in m.ui.msg[0], 'first tap shows the hold tip')
    th = pr.objs['toolhead']
    ran = len(pr.gcode.ran)
    tap_widget(m, mcu, 'mv.Y1', hold=1.0)
    check(th.moves and th.pos[1] > 150. and not m.jogger.active
          and len(pr.gcode.ran) == ran,
          'holding an arrow jogs, release stops it, no extra step')
    n = len(th.moves)
    pr.reactor.advance(1.0)
    check(len(th.moves) == n, 'nothing queued after release')
    # slide off the button while holding: stops too
    wd = m.ui._find('mv.z+')
    rx, ry = raw_for(wd.x + 10, wd.y + 10)
    mcu.resp['sp5ui_touch']({'x': rx, 'y': ry, 'z': 300})
    for _ in range(12):
        pr.reactor.advance(0.04)
        mcu.resp['sp5ui_touch']({'x': rx, 'y': ry, 'z': 300})
    active = m.jogger.active
    rx, ry = raw_for(470, 300)
    mcu.resp['sp5ui_touch']({'x': rx, 'y': ry, 'z': 300})
    check(active and not m.jogger.active, 'sliding off the arrow stops'
          ' the jog')
    mcu.resp['sp5ui_touch']({'x': 0, 'y': 0, 'z': 0})

def test_wifi_parsing():
    from sp5ui import wifi as w
    check(w.split_terse('a\\:b:c\\\\d:') == ['a:b', 'c\\d', ''],
          'nmcli terse escaping')
    outputs = {
        ('-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION', 'device'):
            'eth0:ethernet:unavailable:\nwlan0:wifi:connected:Home Net\n',
        ('-t', '-f', 'IN-USE,SIGNAL', ): '',
        ('-t', '-f', 'IP4.ADDRESS', 'device', 'show', 'wlan0'):
            'IP4.ADDRESS[1]:192.168.1.50/24\n',
        ('-t', '-f', 'PERMISSION,VALUE', 'general', 'permissions'):
            'org.freedesktop.NetworkManager.network-control:auth\n',
    }
    listing = (' :Cafe\\:5G:40:WPA2\n*:Home Net:72:WPA2\n :Home Net:80:WPA2\n'
               ' ::90:WPA2\n :Open Spot:30:\n :Old:20:WEP\n')
    calls = []
    def fake_run(args, timeout=15):
        calls.append(list(args))
        a = tuple(args)
        if 'list' in a:
            return True, listing, ''
        return (True, outputs[a], '') if a in outputs else (False, '', 'no')
    real = w._run
    w._run = fake_run
    try:
        st = w.status()
        check(st['present'] and st['ssid'] == 'Home Net' and st['signal'] == 80
              and st['ip'] == '192.168.1.50' and st['state'] == 'connected',
              'Wi-Fi status parsed (%r)' % ({k: st[k] for k in
                                            ('ssid', 'signal', 'ip')},))
        check(not w.can_change(), 'missing permission detected')
        nets, err = w.scan(rescan=False)
        names = [n['ssid'] for n in nets]
        check(names == ['Home Net', 'Cafe:5G', 'Open Spot', 'Old'],
              'networks merged, hidden ones dropped, sorted (%r)' % (names,))
        check(nets[2]['security'] == '' and nets[1]['security'] == 'WPA2',
              'open vs secured networks')
        # connect: success keeps the new profile, removes the old one
        import logging, io
        buf = io.StringIO()
        h = logging.StreamHandler(buf)
        logging.getLogger().addHandler(h)
        logging.getLogger().setLevel(logging.INFO)
        state = {'up_ok': True}
        def run2(args, timeout=15):
            calls.append(list(args))
            a = tuple(args)
            if a[:1] == ('-t',) and 'device' in a and 'DEVICE' in a[2]:
                return True, 'wlan0:wifi:connected:Home Net\n', ''
            if 'UUID,TYPE,DEVICE' in a:
                return True, 'uuid-old-0000:802-11-wireless:wlan0\n', ''
            if a[:2] == ('connection', 'add'):
                return True, ("Connection 'sp5ui-new Home Net' (1234abcd-"
                              "0000-1111-2222-333344445555) successfully"
                              " added.\n"), ''
            if 'up' in a and '1234abcd-0000-1111-2222-333344445555' in a:
                return (True, '', '') if state['up_ok'] else (
                    False, '', 'Error: Connection activation failed:'
                    ' Secrets were required, but not provided')
            if 'UUID,TYPE' in a:
                return True, ('uuid-old-0000:802-11-wireless\n1234abcd-0000-'
                              '1111-2222-333344445555:802-11-wireless\n'), ''
            if '802-11-wireless.ssid' in a:
                return True, 'Home Net\n', ''
            return True, '', ''
        w._run = run2
        del calls[:]
        ok, msg = w.connect('Home Net', 'hunter2-secret', 'WPA2')
        dels = [c for c in calls if c[:2] == ['connection', 'delete']]
        check(ok and dels == [['connection', 'delete', 'uuid',
                               'uuid-old-0000']],
              'connect keeps the new profile and drops the old one')
        check(any('wpa-psk' in c for c in calls), 'WPA2 uses wpa-psk')
        state['up_ok'] = False
        del calls[:]
        ok, msg = w.connect('Home Net', 'wrong-pass-1', 'WPA2')
        dels = [c for c in calls if c[:2] == ['connection', 'delete']]
        ups = [c for c in calls if 'up' in c]
        check(not ok and msg == 'Wrong password?' and len(dels) == 1
              and '1234abcd-0000-1111-2222-333344445555' in dels[0]
              and ups[-1][-1] == 'uuid-old-0000',
              'failed join: new profile deleted, old network back up')
        logging.getLogger().removeHandler(h)
        check('hunter2-secret' not in buf.getvalue()
              and 'wrong-pass-1' not in buf.getvalue(),
              'passwords never reach the log')
    finally:
        w._run = real

def test_wifi_ui():
    from sp5ui import wifi as w
    mcu, pr, m, board = start()
    jobs = []
    def submit(fn, done):
        jobs.append(fn)
        return True
    m.wifi.submit = submit
    m.ui.go('more')
    m._render()
    board.pump()
    tap_widget(m, mcu, 'more.wifi')
    check(m.ui.page == 'wifi' and jobs, 'More > Wi-Fi opens the page and'
          ' asks for the status')
    m._wifi_result({'status': {'present': True, 'state': 'connected',
                               'ssid': 'Home Net', 'signal': 72,
                               'security': 'WPA2', 'ip': '192.168.1.50',
                               'enabled': True},
                    'can_change': True})
    board.pump()
    board.sim.image(2).save(os.path.join(HERE, '..', 'mockups',
                                         'test_wifi_status.png'))
    tap_widget(m, mcu, 'wf.list')
    check(m.ui.page == 'wifi_list' and m.ui.wifi['scanning'],
          'Networks starts a scan')
    nets = [{'ssid': 'Home Net', 'signal': 72, 'security': 'WPA2',
             'active': True},
            {'ssid': 'Neighbour', 'signal': 40, 'security': 'WPA2 WPA3',
             'active': False},
            {'ssid': 'Cafe', 'signal': 20, 'security': '', 'active': False}]
    m._wifi_result({'networks': nets})
    board.pump()
    tap_widget(m, mcu, 'wl.1')
    check(m.ui.page == 'wifi_pw' and m.ui.kb['ssid'] == 'Neighbour',
          'tapping a secured network opens the keyboard')
    board.pump()
    connects = []
    m.wifi_connect = lambda ssid, pw, sec: connects.append((ssid, pw, sec))
    m.ui.host = m
    for key in ['kb.shift', 'kb.r0.4', 'kb.r1.1', 'kb.r2.2', 'kb.layer',
                'kb.r0.0', 'kb.r0.1', 'kb.r0.2', 'kb.r1.8', 'kb.layer',
                'kb.r0.2', 'kb.r1.0']:
        tap_widget(m, mcu, key)
        board.pump()
    check(m.ui.kb['text'] == 'Tsc123@ea', 'typed with shift and the 123'
          ' layer (%r)' % m.ui.kb['text'])
    board.sim.image(2).save(os.path.join(HERE, '..', 'mockups',
                                         'test_wifi_keyboard.png'))
    tap_widget(m, mcu, 'kb.bksp')
    check(m.ui.kb['text'] == 'Tsc123@e', 'backspace deletes one')
    tap_widget(m, mcu, 'kb.bksp', hold=0.6)
    check(len(m.ui.kb['text']) <= 5, 'holding backspace keeps deleting'
          ' (%r)' % m.ui.kb['text'])
    m.ui.kb['text'] = 'Abcdefg'
    m._render()
    board.pump()
    tap_widget(m, mcu, 'kb.join')
    check(not connects, 'Join stays off below 8 characters')
    tap_widget(m, mcu, 'kb.r1.0')
    board.pump()
    tap_widget(m, mcu, 'kb.join')
    check(connects == [('Neighbour', 'Abcdefga', 'WPA2 WPA3')]
          and m.ui.page == 'wifi', 'Join connects with the typed password')
    # without the permission rule: explain instead of asking for a password
    m.ui.wifi['can_change'] = False
    m.ui.go('wifi_list')
    m._render()
    board.pump()
    tap_widget(m, mcu, 'wl.1')
    check(m.ui.dialog is not None and m.ui.page == 'wifi_list',
          'missing permission: setup notice instead of the keyboard')


def test_touch_firmware_versions():
    # new firmware: touch settings sent on connect, raw dump, live setup
    mcu = FakeMCU()
    pr = FakePrinter(mcu)
    m = sp5ui.load_config(FakeConfig(pr, {'touch_spi_prescaler': 5}))
    for cb in mcu.cbs:
        cb()
    pr.send_event('klippy:ready')
    board = Board(mcu, m)
    pr.reactor.advance(0.01)
    board.pump()
    check(getattr(board, 'touch_config', None) == [5, 4, 40, 0xB0, 0x90,
                                                   0xD0],
          'touch settings sent to the board on connect')
    check(mcu.resp_fmt['sp5ui_touch'] == 'sp5ui_touch x=%u y=%u z=%u',
          'raw touch format registered for new firmware')
    pr.gcode.cmds['SCREEN_TOUCH_SETUP'](FakeGcmd(pr.gcode, {
        'SHIFT': '11', 'CMD_X': '0x93'}))
    board.pump()
    check(board.touch_config == [5, 11, 40, 0xB0, 0x93, 0xD0]
          and 'SHIFT=11' in pr.gcode.replies[-1],
          'SCREEN_TOUCH_SETUP changes settings live')
    pr.gcode.cmds['SCREEN_TOUCH_DUMP'](FakeGcmd(pr.gcode, {'COUNT': '2'}))
    pr.reactor.advance(1)
    dumps = [n for n, d in board.pump() if n == 'sp5ui_touch_dump']
    check(len(dumps) == 2, 'SCREEN_TOUCH_DUMP COUNT=2 asks twice')
    mcu.resp['sp5ui_touch_raw']({'z': 0x1234 << 11, 'x1': 0, 'x2': 1000 << 11,
                                 'y1': 0, 'y2': 2000 << 11})
    check('x=1000 y=2000' in pr.gcode.replies[-1],
          'dump decoded with the current shift: %r' % pr.gcode.replies[-1:])
    # older firmware: touches arrive decoded, old format registered
    mcu2 = FakeMCU(legacy_touch=True)
    pr2 = FakePrinter(mcu2)
    m2 = sp5ui.load_config(FakeConfig(pr2))
    for cb in mcu2.cbs:
        cb()
    pr2.send_event('klippy:ready')
    board2 = Board(mcu2, m2)
    pr2.reactor.advance(0.01)
    for _ in range(5):
        board2.pump()
    check(mcu2.resp_fmt['sp5ui_touch'] == 'sp5ui_touch x=%hu y=%hu z=%hu'
          and not hasattr(board2, 'touch_config'),
          'older firmware keeps the old touch format')
    t = m2.ui._find('home.more')
    rx, ry = raw_for(t.x + t.w // 2, t.y + t.h // 2, shift=0)
    mcu2.resp['sp5ui_touch']({'x': rx, 'y': ry, 'z': 300})
    mcu2.resp['sp5ui_touch']({'x': 0, 'y': 0, 'z': 0})
    check(m2.ui.page == 'more', 'older firmware touches still work')

def test_calibration():
    # a panel wired unlike the configured calibration: axes swapped,
    # screen X runs high->low, different raw range
    def panel(x, y):
        return (int(300 + y * 3300 / 320.) << 4,
                int(3700 - x * 3400 / 480.) << 4)
    mcu = FakeMCU()
    pr = FakePrinter(mcu)
    m = sp5ui.load_config(FakeConfig(pr))
    for cb in mcu.cbs:
        cb()
    pr.send_event('klippy:ready')
    r = pr.reactor
    board = Board(mcu, m)
    r.advance(0.01)
    for _ in range(5):
        board.pump()
    def tap(x, y, junk_first=True):
        rx, ry = panel(x, y)
        if junk_first:          # unsettled first reading, must be ignored
            mcu.resp['sp5ui_touch']({'x': 4000, 'y': 50, 'z': 300})
        for d in (-3, 0, 2):
            mcu.resp['sp5ui_touch']({'x': rx + (d << 4), 'y': ry - (d << 4),
                                     'z': 300 << 4})
        mcu.resp['sp5ui_touch']({'x': 0, 'y': 0, 'z': 0})
        board.pump()
    gcmd = FakeGcmd(pr.gcode)
    pr.gcode.cmds['SCREEN_CALIBRATE'](gcmd)
    first = board.pump()
    check(m.calib is not None and first and first[0][0] == 'sp5ui_rect'
          and first[0][1][:4] == [0, 0, 480, 320],
          'SCREEN_CALIBRATE draws the first target')
    board.sim.image(2).save(os.path.join(HERE, '..', 'mockups',
                                         'calibrate_target.png'))
    for (x, y) in sp5ui.calib.TARGETS:
        tap(x, y)
    check(m.ui.page == 'home', 'taps during calibration do not reach the UI')
    x0, x1, y0, y1, fx, fy, sw = m.cal
    check(sw and fx and not fy, 'calibration finds swapped axes and flip'
          ' (%r)' % (m.cal,))
    check(abs(x0 - 300) <= 4 and abs(x1 - 3700) <= 4 and abs(y0 - 300) <= 4
          and abs(y1 - 3600) <= 4, 'calibration finds the raw ranges')
    res = m.calib['result']
    check(res[0] and res[1]['centre'] <= 2 and res[1]['corners'] <= 2,
          'centre check within 2 px (%r)' % (res,))
    cf = pr.objs['configfile'].values
    check(cf.get(('sp5ui', 'touch_swap_xy')) == 'True'
          and cf.get(('sp5ui', 'touch_x_min')) == str(x0),
          'calibration staged for SAVE_CONFIG')
    check(any('touch calibrated' in t for t in pr.gcode.replies),
          'console gets the calibration result')
    board.sim.image(2).save(os.path.join(HERE, '..', 'mockups',
                                         'calibrate_done.png'))
    tap(240, 160, junk_first=False)
    check(m.calib is None, 'tap on the result screen returns to the UI')
    for _ in range(5):
        board.pump()
    t = m.ui._find('home.more')
    tap(t.x + t.w // 2, t.y + t.h // 2, junk_first=False)
    check(m.ui.page == 'more', 'More opens with the new calibration')
    # all taps in one spot: fails and keeps the calibration
    good = m.cal
    pr.gcode.cmds['SCREEN_CALIBRATE'](gcmd)
    for _ in sp5ui.calib.TARGETS:
        tap(240, 160)
    check(m.calib['result'][0] is False and m.cal == good,
          'bad taps fail and keep the old calibration')
    tap(10, 10)
    # no taps: times out
    pr.gcode.cmds['SCREEN_CALIBRATE'](gcmd)
    r.advance(61)
    board.pump()
    check(m.calib is None and 'cancelled' in pr.gcode.replies[-1],
          'calibration times out without taps')

if __name__ == '__main__':
    main()
