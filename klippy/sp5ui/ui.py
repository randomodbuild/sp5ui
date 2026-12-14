# sp5ui screens: layout, state diffing and touch handling.
#
# Pure Python with no Klipper imports so tools/mockups.py can render it.
# The Klipper glue (__init__.py) feeds status dicts and touches in and sends
# the resulting draw ops to the MCU. Only widgets whose state changed are
# redrawn, so a typical status update is a few small text boxes.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import time
from .gfx import Canvas, LEFT, CENTER, RIGHT, fit, wrap, text_width, encode

SCREEN_W, SCREEN_H = 480, 320

# Theme (dark, Bambu-like)
BG = 0x0F1113
CARD = 0x1C1F24
PRESSED = 0x2E333B
BTN = 0x2A2E35          # buttons that sit on a card
BTN_PRESSED = 0x3B414B
DIALOG = 0x23272D
TRACK = 0x30353D
TEXT = 0xF2F3F5
DIM = 0x8B929C
FAINT = 0x5C636D
GREEN = 0x00AE42
AMBER = 0xF5A524
RED = 0xE5484D
BLUE = 0x4AA8FF

M = 12                  # outer margin
GAP = 10
TOP = 52                # content top (below status bar/header)
BOTTOM = SCREEN_H - M

def cols(n, x=M, w=SCREEN_W - 2 * M, gap=GAP):
    """Split a span into n columns: list of (x, w)."""
    avail = w - gap * (n - 1)
    out = []
    for i in range(n):
        cw = avail // n + (1 if i < avail % n else 0)
        out.append((x, cw))
        x += cw + gap
    return out

def fmt_temp(t):
    return '%d°' % int(round(t))

def fmt_pair(t, tgt):
    if int(round(tgt)) <= 0:
        return '%d\u00b0 / Off' % int(round(t))
    return '%d / %d\u00b0' % (int(round(t)), int(round(tgt)))

def fmt_dur(sec):
    sec = int(sec)
    if sec < 60:
        return '<1m'
    h, m = sec // 3600, (sec % 3600) // 60
    return '%dh %02dm' % (h, m) if h else '%dm' % m

def fmt_clock(t, h24=False):
    lt = time.localtime(t)
    if h24:
        return '%d:%02d' % (lt.tm_hour, lt.tm_min)
    h = lt.tm_hour % 12 or 12
    return '%d:%02d %s' % (h, lt.tm_min, 'AM' if lt.tm_hour < 12 else 'PM')

def short_error(msg):
    msg = (msg or '').strip().split('\n')[0]
    if msg.startswith('Must home axis first'):
        return 'Home the printer first'
    if 'below minimum temp' in msg:
        return 'Heat the nozzle first'
    return msg

PAGES = ('home', 'print', 'tune', 'preheat', 'more', 'move', 'filament',
         'info', 'wifi', 'wifi_list', 'wifi_pw')

HOLD_DELAY = 0.25       # a press this long is a hold, not a tap

def _overlap(a, b):
    return (a[0] < b[0] + b[2] and b[0] < a[0] + a[2]
            and a[1] < b[1] + b[3] and b[1] < a[1] + a[3])

class Widget:
    __slots__ = ('key', 'x', 'y', 'w', 'h', 'state', 'draw', 'tap', 'parent',
                 'hold')
    def __init__(self, key, rect, state, draw, tap=None, parent=None,
                 hold=None):
        # parent: key of a tappable widget this one sits on; it is drawn
        # with that widget's pressed state (and redrawn when it changes)
        # hold: called with 'start' once pressed for HOLD_DELAY (the tap is
        # then skipped), 'tick' while still held, and 'stop' on release
        self.key = key
        self.parent = parent
        self.x, self.y, self.w, self.h = rect
        self.state = state
        self.draw = draw
        self.tap = tap
        self.hold = hold
    def hit(self, x, y, pad=4):
        return (self.x - pad <= x < self.x + self.w + pad
                and self.y - pad <= y < self.y + self.h + pad)

######################################################################
# Reusable drawing helpers
######################################################################

def draw_icon_label(c, x, y, w, h, icon, label, fg, bg, icon_fg=None,
                    font='body'):
    """Icon + label centered as a group inside a box."""
    data = fit(label, font, w - 44) if label else b''
    tw = text_width(data, font)
    gw = 22 + (8 + tw if label else 0)
    gx = x + (w - gw) // 2
    c.icon(gx, y + (h - 22) // 2, 22, 22, icon, 'icon_s',
           icon_fg if icon_fg is not None else fg, bg)
    if label:
        c.text(gx + 30, y + (h - 26) // 2, tw + 1, 26, data, font, fg, bg)

def button(key, rect, icon, label, tap, fg=TEXT, base=CARD,
           pressed=PRESSED, icon_fg=None, r=14, enabled=True, behind=BG,
           hold=None, font='body'):
    x, y, w, h = rect
    if not enabled:
        fg = icon_fg = FAINT
        tap = hold = None
    def draw(c, wd, down):
        col = pressed if down else base
        c.rect(x, y, w, h, col, behind, r=r)
        if icon is None:
            c.text(x + 2, y, w - 4, h, label, font, fg, col, CENTER)
        else:
            draw_icon_label(c, x, y, w, h, icon, label, fg, col, icon_fg,
                            font)
    return Widget(key, rect, (icon, label, fg, base, icon_fg, enabled),
                  draw, tap, hold=hold)

def signal_icon(signal):
    if signal is None or signal <= 0:
        return 'wifi_0'
    return 'wifi_%d' % (1 + min(3, int(signal) // 25))

def tile(key, rect, icon, label, tap, icon_fg=TEXT, sub=None):
    """Big square-ish tile: large icon above a label."""
    x, y, w, h = rect
    def draw(c, wd, down):
        col = PRESSED if down else CARD
        c.rect(x, y, w, h, col, BG, r=16)
        top = y + (h - (34 + 12 + 24 + (20 if sub else 0))) // 2
        c.icon(x, top, w, 34, icon, 'icon_l', icon_fg, col)
        c.text(x + 6, top + 46, w - 12, 24, label, 'body', TEXT, col, CENTER)
        if sub:
            c.text(x + 6, top + 70, w - 12, 20, sub, 'small', DIM, col,
                   CENTER)
    return Widget(key, rect, (icon, label, icon_fg, sub), draw, tap)

def label(key, rect, text, font, fg, bg, align=LEFT):
    x, y, w, h = rect
    def draw(c, wd, down):
        c.text(x, y, w, h, text, font, fg, bg, align)
    return Widget(key, rect, (text, font, fg, bg, align), draw)

def card(key, rect, color=CARD, r=16):
    x, y, w, h = rect
    def draw(c, wd, down):
        c.rect(x, y, w, h, color, BG, r=r)
    return Widget(key, rect, (color, r), draw)

def segmented(key, rect, options, selected, on_select):
    """Segmented control; returns one widget per option."""
    x, y, w, h = rect
    out = []
    for i, ((sx, sw), (val, text)) in enumerate(zip(cols(len(options), x, w, 6),
                                                    options)):
        sel = (val == selected)
        def draw(c, wd, down, sx=sx, sw=sw, text=text, sel=sel):
            col = GREEN if sel else (PRESSED if down else CARD)
            c.rect(sx, y, sw, h, col, BG, r=12)
            c.text(sx + 4, y, sw - 8, h, text, 'body',
                   TEXT if sel else DIM, col, CENTER)
        out.append(Widget('%s.%d' % (key, i), (sx, y, sw, h), (text, sel),
                          draw, (lambda v=val: on_select(v))))
    return out

######################################################################
# UI
######################################################################

class UI:
    def __init__(self, host, presets=None, clock_24h=False):
        # host: object with run_gcode(script, busy_label), set_backlight(on),
        #       firmware_restart(), host_restart()
        self.host = host
        self.presets = presets or [('PLA', 200, 60), ('PETG', 240, 80),
                                   ('ABS', 250, 100)]
        self.clock_24h = clock_24h
        self.s = {}
        self.page = 'home'
        self.dialog = None
        self.full = True
        self.drawn = {}
        self.widgets = []
        self.pressed = None
        self.msg = None                 # (text, color, until)
        self.busy = None                # label while a gcode command runs
        self.jog_step = 10
        self.fil_len = 50
        self.last_pstate = None
        self.press_t = 0.
        self.holding = False
        self.jog_tip = True
        # Wi-Fi (filled in by the host): status/networks dicts from wifi.py
        self.wifi = {'status': None, 'networks': None, 'scanning': False,
                     'busy': None, 'can_change': None}
        self.wifi_page = 0
        self.kb = None

    # ------------------------------------------------------------ status
    def update(self, status):
        self.s = status
        ks = status.get('kstate')
        ps = status.get('pstate')
        if ks in ('shutdown', 'error'):
            if self.page != 'error':
                self.go('error')
        elif self.page == 'error':
            self.go('home')
        elif ps in ('printing', 'paused'):
            if (self.last_pstate not in ('printing', 'paused')
                    and self.page not in ('print', 'tune')):
                self.go('print')
        elif ps in ('complete', 'cancelled', 'error'):
            if (self.last_pstate in ('printing', 'paused')
                    and self.page in ('home', 'tune')):
                self.go('print')
        self.last_pstate = ps

    def flash(self, text, color=RED, secs=5.0):
        self.msg = (text, color, time.time() + secs)

    def go(self, page):
        self.cancel_press()
        self.page = page
        self.dialog = None
        self.full = True

    def open_dialog(self, dlg):
        self.cancel_press()
        self.dialog = dlg
        self.full = True

    def close_dialog(self):
        self.dialog = None
        self.full = True

    def run(self, script, busy):
        if self.busy:
            self.flash('Busy: %s' % self.busy, AMBER, 2.0)
            return
        self.host.run_gcode(script, busy)

    # ------------------------------------------------------------ render
    def render(self, now=None):
        now = time.time() if now is None else now
        if self.msg and now > self.msg[2]:
            self.msg = None
        widgets = self.build(now)
        c = Canvas()
        if self.full:
            c.rect(0, 0, SCREEN_W, SCREEN_H, BG, BG)
            self.drawn = {}
            self.full = False
        # A widget that moved or went away leaves its old pixels behind:
        # clear that box. Anything painted over a cleared or redrawn box
        # is then repainted too, in list order, so overlaps stay right.
        boxes = dict((wd.key, (wd.x, wd.y, wd.w, wd.h)) for wd in widgets)
        dirty = []
        for key, (st, box) in list(self.drawn.items()):
            if boxes.get(key) != box:
                c.rect(box[0], box[1], box[2], box[3], BG, BG)
                dirty.append(box)
                del self.drawn[key]
        for wd in widgets:
            if wd.parent is not None:
                down = (wd.parent == self.pressed)
            else:
                down = (wd.key == self.pressed
                        and (wd.tap is not None or wd.hold is not None))
            st = (wd.state, down)
            box = boxes[wd.key]
            old = self.drawn.get(wd.key)
            if (old is None or old[0] != st
                    or any(_overlap(box, d) for d in dirty)):
                wd.draw(c, wd, down)
                self.drawn[wd.key] = (st, box)
                dirty.append(box)
        self.widgets = widgets
        return c.ops

    # ------------------------------------------------------------ touch
    # now: the host's clock (only differences are used, for holds)
    def touch_down(self, x, y, now=0.):
        self.cancel_press()
        for wd in reversed(self.widgets):
            if (wd.tap is not None or wd.hold is not None) and wd.hit(x, y):
                self.pressed = wd.key
                self.press_t = now
                return

    def pressed_holds(self):
        wd = self._find(self.pressed) if self.pressed else None
        return wd is not None and wd.hold is not None

    def tick(self, now):
        # called by the host while a widget with a hold action is pressed
        wd = self._find(self.pressed) if self.pressed else None
        if wd is None or wd.hold is None:
            return
        if self.holding:
            wd.hold('tick')
        elif now - self.press_t >= HOLD_DELAY:
            self.holding = True
            wd.hold('start')

    def cancel_press(self):
        # finger slid off, touch lost, or the page changed: no tap
        key, self.pressed = self.pressed, None
        if self.holding:
            self.holding = False
            wd = self._find(key) if key else None
            if wd is not None and wd.hold is not None:
                wd.hold('stop')

    def touch_move(self, x, y):
        if self.pressed is None:
            return
        wd = self._find(self.pressed)
        if wd is None or not wd.hit(x, y, pad=20):
            self.cancel_press()

    def touch_up(self):
        key = self.pressed
        wd = self._find(key) if key else None
        if self.holding:
            self.cancel_press()
            return
        self.pressed = None
        if wd is not None and wd.tap is not None:
            wd.tap()

    def _find(self, key):
        for wd in self.widgets:
            if wd.key == key:
                return wd
        return None

    # ------------------------------------------------------------ pages
    def build(self, now):
        if self.dialog is not None:
            return self.status_bar(now) + self.dialog()
        fn = getattr(self, 'page_' + self.page)
        return fn(now)

    # Status bar / header -------------------------------------------
    def state_text(self):
        s = self.s
        if self.msg:
            return self.msg[0], self.msg[1]
        if s.get('kstate') in ('shutdown', 'error'):
            return 'Error', RED
        if s.get('kstate') == 'startup':
            return 'Starting…', AMBER
        if self.busy:
            return self.busy, AMBER
        ps = s.get('pstate')
        if ps == 'printing':
            return 'Printing', GREEN
        if ps == 'paused':
            return 'Paused', AMBER
        for k in ('ext', 'bed'):
            t, tgt = s.get(k, (0, 0))
            if tgt > 0 and abs(t - tgt) > 3:
                return 'Heating', AMBER
        return 'Ready', GREEN

    def clock(self, now):
        return label('sb.clock', (340, 0, 128, 44),
                     fmt_clock(now, self.clock_24h), 'body', DIM, BG, RIGHT)

    def status_bar(self, now):
        text, color = self.state_text()
        def draw(c, wd, down):
            c.rect(18, 17, 10, 10, color, BG, r=5)
            c.text(36, 0, 300, 44, text, 'body', TEXT, BG)
        return [Widget('sb.state', (0, 0, 336, 44), (text, color), draw),
                self.clock(now)]

    def header(self, title, back, now, right=None, right_w=168):
        text, color = title, TEXT
        if self.msg:
            text, color = self.msg[0], self.msg[1]
        elif self.busy:
            text, color = self.busy, AMBER
        out = [button('hdr.back', (8, 6, 52, 36), 'back', None, back, r=12),
               label('hdr.title', (72, 0, SCREEN_W - M - right_w - 80, 48),
                     text, 'title', color, BG)]
        if right is None:
            out.append(self.clock(now))
        else:
            out.append(label('hdr.right', (SCREEN_W - M - right_w, 0, right_w,
                                           48), right, 'small', DIM, BG,
                             RIGHT))
        return out

    # Home -------------------------------------------------------------
    def temp_card(self, key, rect, name, icon, temp, target, tap):
        x, y, w, h = rect
        t, tg = int(round(temp)), int(round(target))
        heating = tg > 0
        reached = heating and abs(temp - target) <= 3
        if not heating:
            sub, sub_col = 'Heater off', FAINT
        elif reached:
            sub, sub_col = 'At %d°' % tg, GREEN
        else:
            sub, sub_col = 'Heating to %d°' % tg, AMBER
        icol = AMBER if heating else DIM
        def draw(c, wd, down):
            col = PRESSED if down else CARD
            c.rect(x, y, w, h, col, BG, r=16)
            c.icon(x + 14, y + 13, 24, 24, icon, 'icon_s', icol, col)
            c.text(x + 44, y + 13, w - 60, 24, name, 'small', DIM, col)
        def draw_val(c, wd, down):
            col = PRESSED if down else CARD
            c.text(x + 14, y + 44, w - 28, 42, fmt_temp(t), 'big', TEXT, col)
        def draw_sub(c, wd, down):
            col = PRESSED if down else CARD
            c.text(x + 16, y + h - 32, w - 32, 22, sub, 'small', sub_col, col)
        return [Widget(key, rect, (name, icol), draw, tap),
                Widget(key + '.v', (x + 14, y + 44, w - 28, 42), (t,),
                       draw_val, parent=key),
                Widget(key + '.s', (x + 16, y + h - 32, w - 32, 22),
                       (sub, sub_col), draw_sub, parent=key)]

    def page_home(self, now):
        s = self.s
        out = self.status_bar(now)
        (x1, w1), (x2, w2) = cols(2)
        et, etg = s.get('ext', (0, 0))
        bt, btg = s.get('bed', (0, 0))
        out.extend(self.temp_card('home.ext', (x1, TOP, w1, 118), 'Nozzle',
                                  'nozzle', et, etg,
                                  lambda: self.go('preheat')))
        out.extend(self.temp_card('home.bed', (x2, TOP, w2, 118), 'Bed',
                                  'bed', bt, btg, lambda: self.go('preheat')))
        ty = TOP + 118 + GAP
        th = BOTTOM - ty
        items = [('preheat', 'heat', 'Preheat', lambda: self.go('preheat')),
                 ('home', 'home', 'Home', self.act_home),
                 ('level', 'level', 'Level', self.act_level),
                 ('more', 'more', 'More', lambda: self.go('more'))]
        for (x, w), (k, icon, text, tap) in zip(cols(4), items):
            out.append(tile('home.' + k, (x, ty, w, th), icon, text, tap))
        return out

    def act_home(self):
        self.run(getattr(self.host, 'home_gcode', 'G28'), 'Homing\u2026')

    def act_level(self):
        self.run(getattr(self.host, 'level_gcode', 'Z_TILT_ADJUST'),
                 'Leveling\u2026')

    # Printing -----------------------------------------------------------
    def page_print(self, now):
        s = self.s
        out = self.status_bar(now)
        ps = s.get('pstate', 'standby')
        x, y, w, h = M, TOP, SCREEN_W - 2 * M, 150
        out.append(card('pr.card', (x, y, w, h)))
        fname = (s.get('file') or 'No file').rsplit('/', 1)[-1]
        if fname.lower().endswith('.gcode'):
            fname = fname[:-6]
        out.append(Widget('pr.icon', (x + 14, y + 12, 24, 26), ('file',),
                          lambda c, wd, d: c.icon(x + 14, y + 12, 24, 26,
                                                  'file', 'icon_s', DIM,
                                                  CARD)))
        out.append(label('pr.name', (x + 44, y + 12, w - 60, 26), fname,
                         'body', TEXT, CARD))
        prog = s.get('progress', 0.0)
        if ps == 'complete':
            prog = 1.0
        pct = '%d%%' % int(prog * 100)
        out.append(label('pr.pct', (x + 14, y + 44, 170, 52), pct, 'big',
                         TEXT, CARD))
        pdur = s.get('pdur', 0.0)
        if ps == 'complete':
            big, small, scol = 'Done', 'in ' + fmt_dur(s.get('tdur', pdur)), GREEN
        elif ps == 'cancelled':
            big, small, scol = 'Stopped', 'print cancelled', RED
        elif ps == 'error':
            big, small, scol = 'Failed', 'print error', RED
        elif prog > 0.005 and pdur > 30:
            rem = pdur / prog - pdur
            big, small, scol = fmt_dur(rem), 'remaining', TEXT
        else:
            big, small, scol = '--', 'estimating', TEXT
        def draw_time(c, wd, d):
            c.text(x + 190, y + 46, w - 206, 30, big, 'title', scol, CARD,
                   RIGHT)
            c.text(x + 190, y + 76, w - 206, 20, small, 'small', DIM, CARD,
                   RIGHT)
        out.append(Widget('pr.time', (x + 190, y + 46, w - 206, 50),
                          (big, small, scol), draw_time))
        bw = w - 32
        split = int(bw * max(0.0, min(1.0, prog)))
        bar_col = AMBER if ps == 'paused' else (RED if ps in ('cancelled', 'error') else GREEN)
        out.append(Widget('pr.bar', (x + 16, y + 106, bw, 10),
                          (split, bar_col),
                          lambda c, wd, d: c.rect(x + 16, y + 106, bw, 10,
                                                  bar_col, CARD, r=5,
                                                  split=split, color2=TRACK)))
        layer = s.get('layer')
        if layer and layer[1]:
            left = 'Layer %d / %d' % (layer[0] or 0, layer[1])
        else:
            left = 'Elapsed ' + fmt_dur(pdur)
        right = ''
        if ps in ('printing', 'paused') and prog > 0.005 and pdur > 30:
            right = 'ETA ' + fmt_clock(now + pdur / prog - pdur,
                                       self.clock_24h)
        def draw_info(c, wd, d):
            c.text(x + 16, y + 124, 220, 20, left, 'small', DIM, CARD)
            c.text(x + 236, y + 124, w - 252, 20, right, 'small', DIM, CARD,
                   RIGHT)
        out.append(Widget('pr.info', (x + 16, y + 124, w - 32, 20),
                          (left, right), draw_info))
        # chips
        cy, ch = y + h + GAP, 44
        et, etg = s.get('ext', (0, 0))
        bt, btg = s.get('bed', (0, 0))
        chips = [('ext', 'nozzle', fmt_pair(et, etg)),
                 ('bed', 'bed', fmt_pair(bt, btg)),
                 ('fan', 'fan', 'Fan %d%%' % round(100 * s.get('fan', 0.0)))]
        for (cx, cw), (k, icon, text) in zip(cols(3), chips):
            out.extend(self.chip('pr.chip.' + k, (cx, cy, cw, ch), icon, text))
        # buttons
        by = cy + ch + GAP
        bh = BOTTOM - by
        bc = cols(3)
        if ps in ('printing', 'paused'):
            if ps == 'paused':
                out.append(button('pr.pause', (bc[0][0], by, bc[0][1], bh),
                                  'play', 'Resume', self.act_resume,
                                  icon_fg=GREEN))
            else:
                out.append(button('pr.pause', (bc[0][0], by, bc[0][1], bh),
                                  'pause', 'Pause', self.act_pause))
            out.append(button('pr.stop', (bc[1][0], by, bc[1][1], bh), 'stop',
                              'Stop', self.ask_stop, fg=RED))
            out.append(button('pr.tune', (bc[2][0], by, bc[2][1], bh), 'tune',
                              'Tune', lambda: self.go('tune')))
        else:
            out.append(button('pr.done', (M, by, SCREEN_W - 2 * M, bh),
                              'check', 'Done', lambda: self.go('home'),
                              icon_fg=GREEN))
        return out

    def chip(self, key, rect, icon, text):
        x, y, w, h = rect
        def draw(c, wd, d):
            c.rect(x, y, w, h, CARD, BG, r=12)
            c.icon(x + 12, y + (h - 22) // 2, 22, 22, icon, 'icon_s', DIM,
                   CARD)
        def draw_text(c, wd, d):
            c.text(x + 42, y + 4, w - 52, h - 8, text, 'body', TEXT, CARD)
        return [Widget(key, rect, (icon,), draw),
                Widget(key + '.t', (x + 42, y + 4, w - 52, h - 8), (text,),
                       draw_text)]

    def act_pause(self):
        self.run('PAUSE', 'Pausing…')

    def act_resume(self):
        self.run('RESUME', 'Resuming…')

    def ask_stop(self):
        self.open_dialog(lambda: self.confirm(
            'Stop printing?', 'The current print will be cancelled.',
            'Stop', RED, self.act_stop))

    def act_stop(self):
        self.close_dialog()
        self.run('CANCEL_PRINT', 'Stopping…')

    def confirm(self, title, body, ok_label, ok_color, ok_action):
        x, y, w, h = 60, 72, 360, 196
        out = [card('dlg.card', (x, y, w, h), DIALOG, r=20),
               label('dlg.title', (x + 20, y + 22, w - 40, 32), title,
                     'title', TEXT, DIALOG, CENTER)]
        for i, line in enumerate(wrap(body, 'small', w - 48, 2)):
            out.append(label('dlg.body%d' % i, (x + 24, y + 60 + 22 * i,
                                                w - 48, 22),
                             line, 'small', DIM, DIALOG, CENTER))
        (b1x, b1w), (b2x, b2w) = cols(2, x + 20, w - 40, 12)
        out.append(button('dlg.cancel', (b1x, y + h - 70, b1w, 50), 'close',
                          'Cancel', self.close_dialog, base=BTN,
                          pressed=BTN_PRESSED, behind=DIALOG))
        out.append(button('dlg.ok', (b2x, y + h - 70, b2w, 50), 'check',
                          ok_label, ok_action, base=ok_color,
                          pressed=0xB8383C if ok_color == RED else 0x008A35,
                          behind=DIALOG))
        return out

    # Tune ---------------------------------------------------------------
    def page_tune(self, now):
        s = self.s
        out = self.header('Tune', lambda: self.go('print'), now)
        rows = [('speed', 'speed', 'Speed', '%d%%' % round(s.get('speed', 100)),
                 self.adj_speed),
                ('flow', 'flow', 'Flow', '%d%%' % round(s.get('flow', 100)),
                 self.adj_flow),
                ('fan', 'fan', 'Fan', '%d%%' % round(100 * s.get('fan', 0)),
                 self.adj_fan),
                ('z', 'zoffset', 'Z offset', '%+.3f' % s.get('zoff', 0.0),
                 self.adj_z)]
        rh, rg = 58, 6
        for i, (k, icon, name, val, fn) in enumerate(rows):
            y = TOP + i * (rh + rg)
            out.extend(self.adjust_row('tune.' + k, y, rh, icon, name, val,
                                       fn))
        return out

    def adjust_row(self, key, y, h, icon, name, value, fn):
        x, w = M, SCREEN_W - 2 * M
        def draw(c, wd, d):
            c.rect(x, y, w, h, CARD, BG, r=14)
            c.icon(x + 14, y + (h - 22) // 2, 22, 22, icon, 'icon_s', DIM,
                   CARD)
            c.text(x + 46, y, 140, h, name, 'body', TEXT, CARD)
        def draw_val(c, wd, d):
            c.text(x + 186, y + 4, w - 186 - 140, h - 8, value, 'title', TEXT,
                   CARD, RIGHT)
        bw = 56
        return [Widget(key, (x, y, w, h), (icon, name), draw),
                Widget(key + '.val', (x + 186, y, w - 326, h), (value,),
                       draw_val),
                button(key + '.dn', (x + w - 2 * bw - 14, y + 7, bw, h - 14),
                       'minus', None, lambda: fn(-1), base=BTN,
                       pressed=BTN_PRESSED, r=12, behind=CARD),
                button(key + '.up', (x + w - bw - 8, y + 7, bw, h - 14),
                       'plus', None, lambda: fn(1), base=BTN,
                       pressed=BTN_PRESSED, r=12, behind=CARD)]

    # values are updated locally right away so quick repeated taps add up
    def adj_speed(self, d):
        v = max(10, min(300, round(self.s.get('speed', 100)) + 10 * d))
        self.s['speed'] = v
        self.run('M220 S%d' % v, None)

    def adj_flow(self, d):
        v = max(50, min(150, round(self.s.get('flow', 100)) + 5 * d))
        self.s['flow'] = v
        self.run('M221 S%d' % v, None)

    def adj_fan(self, d):
        v = max(0, min(100, round(100 * self.s.get('fan', 0)) + 10 * d))
        self.s['fan'] = v / 100.0
        self.run('M106 S%d' % round(v * 255 / 100.0), None)

    def adj_z(self, d):
        self.s['zoff'] = self.s.get('zoff', 0.0) + 0.01 * d
        self.run('SET_GCODE_OFFSET Z_ADJUST=%.3f MOVE=1' % (0.01 * d), None)

    # Preheat ------------------------------------------------------------
    def page_preheat(self, now):
        s = self.s
        out = self.header('Preheat', lambda: self.go('home'), now)
        et, etg = s.get('ext', (0, 0))
        bt, btg = s.get('bed', (0, 0))
        (x1, w1), (x2, w2) = cols(2)
        out.extend(self.chip('ph.ext', (x1, TOP, w1, 44), 'nozzle',
                             fmt_pair(et, etg)))
        out.extend(self.chip('ph.bed', (x2, TOP, w2, 44), 'bed',
                             fmt_pair(bt, btg)))
        y1 = TOP + 44 + GAP
        th = (BOTTOM - y1 - GAP) // 2
        spots = [(x1, y1, w1), (x2, y1, w2), (x1, y1 + th + GAP, w1),
                 (x2, y1 + th + GAP, w2)]
        for i, (name, ext, bed) in enumerate(self.presets[:3]):
            x, y, w = spots[i]
            out.append(self.preset_tile('ph.%d' % i, (x, y, w, th), name,
                                        'Nozzle %d° · Bed %d°'
                                        % (ext, bed), 'heat', AMBER,
                                        (lambda n=name, e=ext, b=bed:
                                         self.act_preheat(n, e, b))))
        x, y, w = spots[3]
        out.append(self.preset_tile('ph.cool', (x, y, w, th), 'Cool down',
                                    'Turn heaters off', 'cool', BLUE,
                                    self.act_cool))
        return out

    def preset_tile(self, key, rect, name, sub, icon, icol, tap):
        x, y, w, h = rect
        def draw(c, wd, d):
            col = PRESSED if d else CARD
            c.rect(x, y, w, h, col, BG, r=16)
            c.text(x + 18, y + 16, w - 70, 32, name, 'title', TEXT, col)
            c.icon(x + w - 46, y + 18, 28, 28, icon, 'icon_s', icol, col)
            c.text(x + 18, y + h - 38, w - 36, 22, sub, 'small', DIM, col)
        return Widget(key, rect, (name, sub, icon, icol), draw, tap)

    def act_preheat(self, name, ext, bed):
        self.run('M104 S%d\nM140 S%d' % (ext, bed), None)
        self.flash('Heating for %s' % name, AMBER, 3.0)
        self.go('home')

    def act_cool(self):
        self.run('TURN_OFF_HEATERS', None)
        self.flash('Heaters off', BLUE, 3.0)
        self.go('home')

    # More ---------------------------------------------------------------
    def page_more(self, now):
        out = self.header('More', lambda: self.go('home'), now)
        items = [('move', 'move', 'Move', lambda: self.go('move')),
                 ('fil', 'spool', 'Filament', lambda: self.go('filament')),
                 ('wifi', 'wifi', 'Wi-Fi', self.open_wifi),
                 ('info', 'info', 'Info', lambda: self.go('info')),
                 ('motors', 'motors', 'Motors off', self.act_motors_off),
                 ('screen', 'screen_off', 'Screen off',
                  lambda: self.host.set_backlight(False)),
                 ('touch', 'touch', 'Touch', self.ask_calibrate),
                 ('restart', 'restart', 'Restart', self.ask_restart)]
        th = (BOTTOM - TOP - GAP) // 2
        c4 = cols(4)
        for i, (k, icon, text, tap) in enumerate(items):
            x, w = c4[i % 4]
            y = TOP + (i // 4) * (th + GAP)
            out.append(tile('more.' + k, (x, y, w, th), icon, text, tap))
        return out

    def ask_calibrate(self):
        self.open_dialog(lambda: self.confirm(
            'Calibrate touch?', 'Tap the centre of each of the 5 targets'
            ' that follow.', 'Start', GREEN, self.act_calibrate))

    def act_calibrate(self):
        self.close_dialog()
        self.host.calibrate()

    def act_motors_off(self):
        self.run('M84', None)
        self.flash('Motors off', GREEN, 3.0)

    def ask_restart(self):
        self.open_dialog(lambda: self.confirm(
            'Restart firmware?', 'Klipper and the printer board will restart.'
            ' Heaters turn off.', 'Restart', RED, self.act_fw_restart))

    def act_fw_restart(self):
        self.close_dialog()
        self.host.firmware_restart()

    # Move ---------------------------------------------------------------
    def page_move(self, now):
        s = self.s
        x_, y_, z_ = s.get('pos', (0.0, 0.0, 0.0))[:3]
        homed = s.get('homed', '')
        pos = 'X %.1f  Y %.1f  Z %.2f' % (x_, y_, z_) if homed else 'Not homed'
        out = self.header('Move', lambda: self.go('more'), now, right=pos,
                          right_w=250)
        cell, g = 80, 8
        px, py = M, TOP
        pad = [((1, 0), 'up', 'Y', 1), ((0, 1), 'left', 'X', -1),
               ((2, 1), 'right', 'X', 1), ((1, 2), 'down', 'Y', -1)]
        can_hold = hasattr(self.host, 'jog_start')
        def hold(axis, sign):
            if not can_hold:
                return None
            return lambda phase: self.jog_hold(phase, axis, sign)
        for (cx, cy), icon, axis, sign in pad:
            out.append(button('mv.%s%d' % (axis, sign),
                              (px + cx * (cell + g), py + cy * (cell + g),
                               cell, cell), icon, None,
                              (lambda a=axis, sg=sign: self.jog(a, sg)),
                              hold=hold(axis, sign)))
        out.append(button('mv.home', (px + cell + g, py + cell + g, cell,
                                      cell), 'home', None, self.act_home,
                          icon_fg=GREEN))
        rx = px + 3 * cell + 2 * g + 16
        rw = SCREEN_W - M - rx
        (z1x, z1w), (z2x, z2w) = cols(2, rx, rw, 8)
        out.append(button('mv.z+', (z1x, py, z1w, cell), 'up', 'Z',
                          lambda: self.jog('Z', 1), hold=hold('Z', 1)))
        out.append(button('mv.z-', (z2x, py, z2w, cell), 'down', 'Z',
                          lambda: self.jog('Z', -1), hold=hold('Z', -1)))
        out.extend(segmented('mv.step', (rx, py + cell + g, rw, 52),
                             [(0.1, '0.1'), (1, '1'), (10, '10')],
                             self.jog_step, self.set_step))
        y2 = py + cell + g + 52 + g
        h2 = (BOTTOM - y2 - g) // 2
        out.append(button('mv.homeall', (rx, y2, rw, h2), 'home', 'Home all',
                          self.act_home))
        out.append(button('mv.off', (rx, y2 + h2 + g, rw, BOTTOM - y2 - h2 - g),
                          'motors', 'Motors off', self.act_motors_off))
        return out

    def set_step(self, v):
        self.jog_step = v

    def jog(self, axis, sign):
        d = self.jog_step * sign
        f = 600 if axis == 'Z' else 6000
        self.run('G91\nG1 %s%g F%d\nG90' % (axis, d, f), None)
        if self.jog_tip and hasattr(self.host, 'jog_start'):
            self.jog_tip = False
            self.flash('Tip: hold an arrow to keep moving', BLUE, 4.0)

    def jog_hold(self, phase, axis, sign):
        if phase == 'start':
            err = self.host.jog_start(axis, sign)
            if err:
                self.flash(err, AMBER, 3.0)
        elif phase == 'stop':
            self.host.jog_stop()

    # Filament ----------------------------------------------------------
    def page_filament(self, now):
        s = self.s
        et, etg = s.get('ext', (0, 0))
        out = self.header('Filament', lambda: self.go('more'), now)
        out.extend(self.chip('fil.ext', (M, TOP, SCREEN_W - 2 * M, 44),
                             'nozzle', 'Nozzle ' + fmt_pair(et, etg)))
        y = TOP + 44 + GAP
        heats = [('pla', 'PLA %d°' % self.presets[0][1],
                  'M104 S%d' % self.presets[0][1]),
                 ('petg', 'PETG %d°' % self.presets[1][1],
                  'M104 S%d' % self.presets[1][1]),
                 ('off', 'Off', 'M104 S0')]
        for (x, w), (k, text, gc) in zip(cols(3), heats):
            out.append(button('fil.h.' + k, (x, y, w, 50),
                              'cool' if k == 'off' else 'heat', text,
                              (lambda g=gc: self.run(g, None)),
                              icon_fg=BLUE if k == 'off' else AMBER))
        y += 50 + GAP
        out.extend(segmented('fil.len', (M, y, SCREEN_W - 2 * M, 48),
                             [(10, '10 mm'), (50, '50 mm'), (100, '100 mm')],
                             self.fil_len, self.set_len))
        y += 48 + GAP
        (x1, w1), (x2, w2) = cols(2)
        out.append(button('fil.ret', (x1, y, w1, BOTTOM - y), 'unload',
                          'Retract', lambda: self.extrude(-1)))
        out.append(button('fil.ext.btn', (x2, y, w2, BOTTOM - y), 'load',
                          'Extrude', lambda: self.extrude(1), icon_fg=GREEN))
        return out

    def set_len(self, v):
        self.fil_len = v

    def extrude(self, sign):
        f = 300 if sign > 0 else 1800
        self.run('M83\nG1 E%d F%d' % (sign * self.fil_len, f),
                 'Extruding…' if sign > 0 else 'Retracting…')

    # Info ---------------------------------------------------------------
    def page_info(self, now):
        info = self.s.get('info', {})
        out = self.header('Info', lambda: self.go('more'), now)
        rows = [('Address', info.get('ip', '?')),
                ('Klipper', info.get('klipper', '?')),
                ('Board firmware', info.get('mcu', '?')),
                ('Board load', info.get('mcu_load', '?')),
                ('Screen share', info.get('ui_load', '?')),
                ('Longest screen step', info.get('ui_slice', '?'))]
        x, w = M, SCREEN_W - 2 * M
        out.append(card('info.card', (x, TOP, w, BOTTOM - TOP)))
        rh = (BOTTOM - TOP - 16) // len(rows)
        for i, (k, v) in enumerate(rows):
            y = TOP + 8 + i * rh
            out.append(label('info.k%d' % i, (x + 18, y, 170, rh), k,
                             'small', DIM, CARD))
            out.append(label('info.v%d' % i, (x + 190, y, w - 208, rh), v,
                             'body', TEXT, CARD, RIGHT))
        return out

    # Wi-Fi ---------------------------------------------------------------
    def addon_path(self, name):
        # a file in this add-on's folder, as typed on the Pi (~/...)
        base = getattr(self.host, 'addon_dir', None) or '~/sp5ui'
        return base.rstrip('/') + '/' + name

    def open_wifi(self):
        self.go('wifi')
        self.host.wifi_refresh()

    def wifi_status_text(self):
        w = self.wifi
        st = w.get('status')
        if st is None:
            return 'Checking Wi-Fi…', '', 'wifi_0', DIM
        if not st.get('present'):
            return 'No Wi-Fi adapter', st.get('error', ''), 'wifi_0', DIM
        if not st.get('enabled', True):
            return 'Wi-Fi is off', '', 'wifi_0', DIM
        if st.get('ssid') and st.get('state') == 'connected':
            ip = st.get('ip') or 'no address yet'
            return st['ssid'], 'Connected · ' + ip, \
                signal_icon(st.get('signal')), GREEN
        if st.get('state') == 'connecting':
            return 'Connecting…', st.get('ssid') or '', 'wifi_0', AMBER
        return 'Not connected', 'Choose a network', 'wifi_0', DIM

    def page_wifi(self, now):
        w = self.wifi
        st = w.get('status') or {}
        out = self.header('Wi-Fi', lambda: self.go('more'), now)
        x, y, cw, ch = M, TOP, SCREEN_W - 2 * M, 118
        title, sub, icon, icol = self.wifi_status_text()
        if w.get('busy'):
            sub, subcol = w['busy'], AMBER
        else:
            subcol = DIM
        out.append(card('wf.card', (x, y, cw, ch)))
        out.append(Widget('wf.icon', (x + 16, y + 18, 44, 44), (icon, icol),
                          lambda c, wd, d: c.icon(x + 16, y + 18, 44, 44,
                                                  icon, 'icon_l', icol,
                                                  CARD)))
        out.append(label('wf.title', (x + 74, y + 14, cw - 90, 32), title,
                         'title', TEXT, CARD))
        out.append(label('wf.sub', (x + 74, y + 46, cw - 90, 22), sub,
                         'small', subcol, CARD))
        details = []
        if st.get('state') == 'connected' and st.get('signal') is not None:
            details.append('Signal %d%%' % st['signal'])
        if st.get('state') == 'connected' and st.get('security'):
            details.append(st['security'])
        out.append(label('wf.det', (x + 18, y + 84, cw - 36, 22),
                         '  ·  '.join(details), 'small', DIM, CARD))
        if w.get('can_change') is False:
            script = self.addon_path('install-wifi-permission.sh')
            # each line at most MAX_TEXT (36) bytes
            if len(encode(script)) <= 36:
                lines = ['To change Wi-Fi from this screen,',
                         'run this once on the Pi (over SSH):', script]
            else:
                head, _, tail = script.rpartition('/')
                lines = ['To change Wi-Fi here, run on the Pi:',
                         head + '/', tail]
            for i, line in enumerate(lines):
                out.append(label('wf.note%d' % i, (x + 4, y + ch + 8 + 20 * i,
                                                   cw - 8, 20),
                                 line, 'small', AMBER, BG))
        by = BOTTOM - 64
        (x1, w1), (x2, w2) = cols(2)
        busy = bool(w.get('busy'))
        out.append(button('wf.list', (x1, by, w1, 64), 'wifi',
                          'Networks', self.open_wifi_list,
                          enabled=not busy and bool(st.get('present'))))
        out.append(button('wf.refresh', (x2, by, w2, 64), 'restart',
                          'Refresh', self.host.wifi_refresh,
                          enabled=not busy))
        return out

    def open_wifi_list(self):
        self.wifi_page = 0
        self.go('wifi_list')
        self.host.wifi_scan()

    WIFI_ROWS = 4

    def page_wifi_list(self, now):
        w = self.wifi
        out = self.header('Networks', lambda: self.go('wifi'), now)
        nets = w.get('networks')
        bw = 64
        lx, lw = M, SCREEN_W - 2 * M - bw - GAP
        rh, rg = 58, 6
        rows = self.WIFI_ROWS
        pages = max(1, (len(nets or []) + rows - 1) // rows)
        self.wifi_page = max(0, min(self.wifi_page, pages - 1))
        if not nets:
            text = ('Scanning…' if w.get('scanning') or nets is None
                    else 'No networks found')
            out.append(label('wl.empty', (lx, TOP, lw, rows * (rh + rg) - rg),
                             text, 'body', DIM, BG, CENTER))
        else:
            for i, net in enumerate(nets[self.wifi_page * rows:
                                         (self.wifi_page + 1) * rows]):
                out.extend(self.network_row('wl.%d' % i, (lx, TOP + i * (rh + rg),
                                                          lw, rh), net))
        rx = SCREEN_W - M - bw
        bh = (BOTTOM - TOP - 2 * GAP) // 3
        out.append(button('wl.up', (rx, TOP, bw, bh), 'up', None,
                          lambda: self.wifi_scroll(-1),
                          enabled=self.wifi_page > 0))
        out.append(button('wl.down', (rx, TOP + bh + GAP, bw, bh), 'down',
                          None, lambda: self.wifi_scroll(1),
                          enabled=self.wifi_page < pages - 1))
        out.append(button('wl.scan', (rx, TOP + 2 * (bh + GAP), bw,
                                      BOTTOM - TOP - 2 * (bh + GAP)),
                          'restart', None, self.host.wifi_scan,
                          enabled=not w.get('scanning')))
        return out

    def wifi_scroll(self, d):
        self.wifi_page += d

    def network_row(self, key, rect, net):
        x, y, w, h = rect
        ssid = net.get('ssid', '')
        secured = bool(net.get('security'))
        active = bool(net.get('active'))
        icon = signal_icon(net.get('signal'))
        def draw(c, wd, down):
            col = PRESSED if down else CARD
            c.rect(x, y, w, h, col, BG, r=14)
            c.icon(x + 12, y + (h - 24) // 2, 26, 24, icon, 'icon_s',
                   GREEN if active else TEXT, col)
            c.text(x + 48, y, w - 48 - 70, h, ssid, 'body', TEXT, col)
            if active:
                c.icon(x + w - 66, y + (h - 24) // 2, 26, 24, 'check',
                       'icon_s', GREEN, col)
            if secured:
                c.icon(x + w - 36, y + (h - 24) // 2, 26, 24, 'lock',
                       'icon_s', DIM, col)
        return [Widget(key, rect, (ssid, secured, active, icon), draw,
                       lambda n=net: self.pick_network(n))]

    def pick_network(self, net):
        sec = net.get('security') or ''
        if self.wifi.get('can_change') is False:
            self.open_dialog(lambda: self.notice(
                'One-time setup needed', 'Run this once on the Pi: '
                + self.addon_path('install-wifi-permission.sh')))
            return
        if 'WEP' in sec or '802.1X' in sec:
            self.flash('%s security is not supported here'
                       % ('WEP' if 'WEP' in sec else 'Enterprise'), AMBER)
            return
        ssid = net.get('ssid', '')
        if not sec:
            self.open_dialog(lambda: self.confirm(
                'Join %s?' % ssid, 'This network has no password.', 'Join',
                GREEN, lambda: self.wifi_connect(ssid, '', '')))
            return
        self.kb = {'ssid': ssid, 'security': sec, 'text': '', 'layer': 'abc',
                   'shift': 0, 'show': False}
        self.go('wifi_pw')

    def wifi_connect(self, ssid, password, security):
        self.kb = None
        self.go('wifi')
        self.host.wifi_connect(ssid, password, security)

    def notice(self, title, body):
        x, y, w, h = 60, 72, 360, 196
        out = [card('dlg.card', (x, y, w, h), DIALOG, r=20),
               label('dlg.title', (x + 20, y + 22, w - 40, 32), title,
                     'title', TEXT, DIALOG, CENTER)]
        for i, line in enumerate(wrap(body, 'small', w - 48, 3)):
            out.append(label('dlg.body%d' % i, (x + 24, y + 60 + 22 * i,
                                                w - 48, 22),
                             line, 'small', DIM, DIALOG, CENTER))
        out.append(button('dlg.ok', (x + 20, y + h - 70, w - 40, 50),
                          'check', 'OK', self.close_dialog, base=BTN,
                          pressed=BTN_PRESSED, behind=DIALOG))
        return out

    # Password keyboard -------------------------------------------------
    PW_MIN, PW_MAX = 8, 63
    KB_ROWS = {
        'abc': ('qwertyuiop', 'asdfghjkl', 'zxcvbnm'),
        '123': ('1234567890', '-/:;()$&@"', ".,?!'+="),
        '#+=': ('[]{}#%^*<>', '_\\|~`', ".,?!'+="),
    }

    def page_wifi_pw(self, now):
        kb = self.kb
        if kb is None:
            self.page = 'wifi'
            return self.page_wifi(now)
        out = self.header('Password', lambda: self.go('wifi_list'), now,
                          right=kb['ssid'], right_w=200)
        # text field and show/hide button
        fx, fy, fh = M, TOP - 2, 44
        fw = SCREEN_W - 2 * M - 52 - 8
        text = kb['text']
        shown = text if kb['show'] else '•' * len(text)
        data = encode(shown)
        avail = fw - 34
        cut = False
        while data and text_width(data, 'body') > avail:
            data, cut = data[1:], True
        if cut:
            data = encode('…') + data[1:]
        tw = text_width(data, 'body')
        def draw_field(c, wd, d):
            c.rect(fx, fy, fw, fh, CARD, BG, r=12)
        out.append(Widget('kb.field', (fx, fy, fw, fh), (), draw_field))
        if text:
            out.append(label('kb.text', (fx + 14, fy + 6, fw - 28, fh - 12),
                             data, 'body', TEXT, CARD))
        else:
            out.append(label('kb.text', (fx + 14, fy + 6, fw - 28, fh - 12),
                             '%d to %d characters' % (self.PW_MIN,
                                                      self.PW_MAX),
                             'body', FAINT, CARD))
        cx = fx + 14 + (tw if text else 0) + 1
        out.append(Widget('kb.caret', (cx, fy + 10, 2, fh - 20), (cx,),
                          lambda c, wd, d: c.rect(cx, fy + 10, 2, fh - 20,
                                                  GREEN, CARD)))
        out.append(button('kb.eye', (SCREEN_W - M - 52, fy, 52, fh),
                          'eye_off' if kb['show'] else 'eye', None,
                          self.kb_toggle_show, r=12))
        # keys
        layer = kb['layer']
        upper = layer == 'abc' and kb['shift']
        rows = self.KB_ROWS[layer]
        kx, kw, kg = 6, SCREEN_W - 12, 5
        unit = (kw - 9 * kg) / 10.
        ky, kh, kvg = TOP + fh + 6, 47, 6
        def span(u0, units):
            x0 = kx + int(round(u0 * (unit + kg)))
            x1 = kx + int(round((u0 + units) * (unit + kg) - kg))
            return x0, x1 - x0
        def key(name, rect, text, tap, icon=None, base=CARD, fg=TEXT,
                hold=None, enabled=True):
            out.append(button('kb.' + name, rect, icon, text, tap, base=base,
                              fg=fg, r=10, hold=hold, font='title',
                              enabled=enabled))
        # letter/symbol rows, centred
        for ri, chars in enumerate(rows):
            if ri == 2:
                continue
            u0 = (10 - len(chars)) / 2.
            for ci, ch in enumerate(chars):
                c = ch.upper() if upper else ch
                x0, w0 = span(u0 + ci, 1)
                key('r%d.%d' % (ri, ci), (x0, ky + ri * (kh + kvg), w0, kh),
                    c, (lambda c=c: self.kb_type(c)))
        # third row: modifier, 7 keys, backspace
        y3 = ky + 2 * (kh + kvg)
        if layer == 'abc':
            sh = kb['shift']
            x0, w0 = span(0, 1.5)
            key('shift', (x0, y3, w0, kh), None, self.kb_shift,
                icon='shift_on' if sh else 'shift',
                base=GREEN if sh == 2 else CARD)
        else:
            x0, w0 = span(0, 1.5)
            other = '#+=' if layer == '123' else '123'
            key('shift', (x0, y3, w0, kh), other,
                (lambda o=other: self.kb_layer(o)))
        chars = rows[2]
        for ci, ch in enumerate(chars):
            c = ch.upper() if upper else ch
            x0, w0 = span(1.5 + ci, 1)
            key('r2.%d' % ci, (x0, y3, w0, kh), c,
                (lambda c=c: self.kb_type(c)))
        x0, w0 = span(8.5, 1.5)
        key('bksp', (x0, y3, w0, kh), None, self.kb_backspace,
            icon='backspace', hold=self.kb_backspace_hold)
        # bottom row
        y4 = ky + 3 * (kh + kvg)
        x0, w0 = span(0, 2)
        if layer == 'abc':
            key('layer', (x0, y4, w0, kh), '123',
                lambda: self.kb_layer('123'))
        else:
            key('layer', (x0, y4, w0, kh), 'ABC',
                lambda: self.kb_layer('abc'))
        x0, w0 = span(2, 5)
        key('space', (x0, y4, w0, kh), 'space', lambda: self.kb_type(' '))
        x0, w0 = span(7, 3)
        ok = self.PW_MIN <= len(text) <= self.PW_MAX
        key('join', (x0, y4, w0, kh), 'Join', self.kb_join,
            base=GREEN if ok else CARD, fg=TEXT, enabled=ok)
        return out

    def kb_type(self, c):
        kb = self.kb
        if len(kb['text']) >= self.PW_MAX:
            self.flash('At most %d characters' % self.PW_MAX, AMBER, 2.0)
            return
        kb['text'] += c
        if kb['layer'] == 'abc' and kb['shift'] == 1:
            kb['shift'] = 0

    def kb_backspace(self):
        self.kb['text'] = self.kb['text'][:-1]

    def kb_backspace_hold(self, phase, now=None):
        # held: delete one character per tick (the host ticks every 50ms;
        # every other tick is ~10 per second)
        if phase == 'start':
            self.kb['rep'] = 0
            self.kb_backspace()
        elif phase == 'tick':
            self.kb['rep'] = self.kb.get('rep', 0) + 1
            if self.kb['rep'] % 2 == 0:
                self.kb_backspace()

    def kb_shift(self):
        self.kb['shift'] = (self.kb['shift'] + 1) % 3

    def kb_layer(self, layer):
        self.kb['layer'] = layer
        self.kb['shift'] = 0

    def kb_toggle_show(self):
        self.kb['show'] = not self.kb['show']

    def kb_join(self):
        kb = self.kb
        self.wifi_connect(kb['ssid'], kb['text'], kb['security'])

    # Error ---------------------------------------------------------------
    def page_error(self, now):
        s = self.s
        out = self.status_bar(now)
        out.append(Widget('err.icon', (0, 50, SCREEN_W, 64), ('w',),
                          lambda c, wd, d: c.icon(0, 50, SCREEN_W, 64,
                                                  'warning', 'icon_xl', RED,
                                                  BG)))
        out.append(label('err.title', (20, 118, SCREEN_W - 40, 34),
                         'Printer stopped', 'title', TEXT, BG, CENTER))
        msg = s.get('kmsg', '') or 'Klipper reported an error.'
        msg = msg.strip().split('\n')[0]
        if msg.startswith("MCU '") and ' shutdown: ' in msg:
            msg = msg.split(' shutdown: ', 1)[1]
        for i, line in enumerate(wrap(msg, 'small', SCREEN_W - 80, 3)):
            out.append(label('err.l%d' % i, (40, 156 + 21 * i,
                                             SCREEN_W - 80, 21),
                             line, 'small', DIM, BG, CENTER))
        by, bh = 236, BOTTOM - 236
        (x1, w1), (x2, w2) = cols(2)
        out.append(button('err.fw', (x1, by, w1, bh), 'restart',
                          'Restart firmware', self.host.firmware_restart,
                          base=GREEN, pressed=0x008A35))
        out.append(button('err.host', (x2, by, w2, bh), 'restart',
                          'Restart Klipper', self.host.host_restart))
        return out
