# sp5ui hold-to-jog: keep the toolhead moving while a Move-page arrow is
# held, and stop feeding moves when it is released.
#
# Klipper cannot cancel moves once they are queued, so how far the head
# coasts after release is the motion still queued ahead. Two ways to feed:
#  - 'smooth': short segments joined by the look-ahead planner, kept a
#    little ahead of the motors; the head coasts about that long after
#    release, then Klipper's planner decelerates it to a stop;
#  - 'pulse': one short move at a time, each queued when the previous is
#    nearly done; the head briefly slows between moves.
#
# Stock Klipper generates steps ~0.7s ahead and decelerates to a stop if
# less than that is queued, and starts new motion 0.25s ahead. While a jog
# runs (never during a print: the jog holds the G-code lock and refuses to
# start while printing) BufferTune shortens those two to QUICK_SG_HIGH and
# QUICK_START, so the head starts ~0.1s after the hold begins and coasts
# ~0.3s instead of ~0.9s. The stock values come back on release, on any
# error and on shutdown. If Klipper's internals ever differ from what this
# expects, nothing is changed and the jog uses the stock timing.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, math, sys
# The speed starts low for fine positioning and ramps up the longer the
# arrow is held. X/Y stay inside the axis limits, Z-down holds stop at
# Z_FLOOR (taps can still go lower).
#
# Only runs when the printer is idle (not printing, no other G-code running);
# the G-code lock is held while jogging so nothing else interleaves moves.
SEG = 0.05                  # seconds of motion per segment ('smooth')
SMOOTH_LEAD = 0.8           # seconds committed ahead ('smooth', stock timing)
QUICK_SG_HIGH = 0.20        # step generation lead while jogging (stock 0.7)
QUICK_SG_LOW = 0.12         # (stock 0.45)
QUICK_START = 0.10          # new motion starts this far ahead (stock 0.25)
QUICK_LEAD = QUICK_SG_HIGH + 0.05   # seconds committed ahead with BufferTune
# (committed: handed to step generation; the planner keeps one more SEG)
PULSE_MOVE = 0.12           # seconds per move ('pulse')
PULSE_LEAD = 0.30           # queue the next move when less is left (the
                            # toolhead starts new motion >= 0.25s ahead)
TICK = 0.02
TOUCH_TIMEOUT = 0.3         # stop if touch reports stop arriving
XY_SPEEDS = (10., 40., 0.5, 1.5)    # start, max mm/s; hold s before ramp, ramp s
Z_SPEEDS = (3., 6., 1.0, 2.0)
Z_FLOOR = 1.0

class BufferTune:
    """Temporarily shortens Klipper's motion buffering (module settings
    read on every use) while a jog runs. Only ever lowers them, and only
    if they exist with sane values; restore() puts back what was there."""
    WANT = (('motion_queuing', 'BGFLUSH_SG_HIGH_TIME', QUICK_SG_HIGH),
            ('motion_queuing', 'BGFLUSH_SG_LOW_TIME', QUICK_SG_LOW),
            ('toolhead', 'BUFFER_TIME_START', QUICK_START))

    def __init__(self):
        self.saved = []

    def apply(self, printer):
        if self.saved:
            return True
        mods = {}
        for obj in ('motion_queuing', 'toolhead'):
            o = printer.lookup_object(obj, None)
            mods[obj] = sys.modules.get(type(o).__module__) if o else None
        plan = []
        for obj, name, new in self.WANT:
            old = getattr(mods[obj], name, None)
            if not isinstance(old, float) or not new <= old <= 5.:
                logging.info("sp5ui jog: %s.%s is %r; using stock timing",
                             obj, name, old)
                return False
            plan.append((mods[obj], name, old, new))
        if plan[1][2] >= plan[0][2]:          # LOW must stay below HIGH
            return False
        for mod, name, old, new in plan:
            setattr(mod, name, new)
        self.saved = plan
        return True

    def restore(self):
        saved, self.saved = self.saved, []
        for mod, name, old, new in saved:
            if getattr(mod, name, None) == new:
                setattr(mod, name, old)

def speed_at(axis, held):
    v0, v1, wait, ramp = Z_SPEEDS if axis == 'Z' else XY_SPEEDS
    if held <= wait:
        return v0
    return v0 + (v1 - v0) * min(1., (held - wait) / ramp)

class Jogger:
    def __init__(self, printer, mode='smooth', quick=True):
        self.printer = printer
        self.reactor = printer.get_reactor()
        self.mode = mode
        self.quick = quick
        self.tune = BufferTune()
        self.lead = SMOOTH_LEAD
        for ev in ('klippy:shutdown', 'klippy:disconnect'):
            printer.register_event_handler(ev, self._handle_shutdown)
        self.timer = None
        self.active = False
        self.mutex = None
        self.touch_alive = None     # callable -> time of last touch report
        self.log = []               # (time, event) for SCREEN_JOG_TEST

    # -------------------------------------------------------------- checks
    def _internals_ok(self, th):
        lk = getattr(th, 'lookahead', None)
        return (hasattr(th, 'check_busy') and hasattr(th, 'manual_move')
                and lk is not None and hasattr(lk, 'set_flush_time'))

    def start(self, axis, sign, eventtime, gcode_locked=False):
        """Begin jogging; returns an error message or None.
        gcode_locked: called from a G-code command (holds the lock already)"""
        if self.active:
            self.stop(eventtime)
        p = self.printer
        msg, state = p.get_state_message()
        if state != 'ready':
            return 'Printer not ready'
        th = p.lookup_object('toolhead', None)
        if th is None or not self._internals_ok(th):
            return 'Hold-to-move needs a newer Klipper'
        ps = p.lookup_object('print_stats', None)
        if ps is not None and ps.get_status(eventtime).get('state') in (
                'printing', 'paused'):
            return 'Not while printing'
        gcode = p.lookup_object('gcode')
        mutex = gcode.get_mutex()
        if mutex.test() and not gcode_locked:
            return 'Printer busy'
        st = th.get_status(eventtime)
        ai = 'xyz'.index(axis.lower())
        if axis.lower() not in st.get('homed_axes', ''):
            return 'Home the printer first'
        lo, hi = st['axis_minimum'][ai], st['axis_maximum'][ai]
        if axis == 'Z':
            lo = max(lo, Z_FLOOR)
        self.limit = hi if sign > 0 else lo
        pos = th.get_position()
        if (pos[ai] - self.limit) * sign >= -0.01:
            return 'At the end of travel'
        if not gcode_locked:
            mutex.lock()                 # free, so this does not wait
            self.mutex = mutex
        self.th, self.axis, self.ai, self.sign = th, axis, ai, sign
        self.lead = SMOOTH_LEAD
        if self.quick and self.tune.apply(p):
            self.lead = QUICK_LEAD
        self.t0 = eventtime
        self.queued = 0.                 # seconds of motion queued so far
        self.first = True
        self.at_limit = False
        self.active = True
        self.log = [(eventtime, 'start', pos[ai])]
        if self.timer is None:
            self.timer = self.reactor.register_timer(self._tick)
        self.reactor.update_timer(self.timer, self.reactor.NOW)
        return None

    def stop(self, eventtime=None):
        if not self.active:
            return
        self.active = False
        if eventtime is None:
            eventtime = self.reactor.monotonic()
        self.log.append((eventtime, 'release',
                         self.th.get_position()[self.ai]))
        if self.timer is not None:
            self.reactor.update_timer(self.timer, self.reactor.NEVER)
        # back to stock timing: with nothing more queued, Klipper now
        # decelerates the head to a stop at the end of what is queued
        self.tune.restore()
        if self.mutex is not None:
            self.mutex.unlock()
            self.mutex = None

    def _handle_shutdown(self):
        try:
            self.stop()
        finally:
            self.active = False
            self.tune.restore()

    # -------------------------------------------------------------- feeding
    def _add(self, dur, eventtime, how='commit'):
        # how: 'commit' hands the queued segments to step generation as
        # this one arrives (the planner keeps this last one back to plan
        # the stop); 'hold' leaves them in the planner; 'pulse' sends this
        # move to the board right away, ending at a stop
        held = eventtime - self.t0
        v = speed_at(self.axis, held)
        pos = self.th.get_position()
        cur = pos[self.ai]
        d = min(v * dur, (self.limit - cur) * self.sign)
        if d <= 0.001:
            self.at_limit = True
            return False
        pos[self.ai] = cur + d * self.sign
        coord = [None, None, None]
        coord[self.ai] = pos[self.ai]
        if how == 'commit':
            self.th.lookahead.set_flush_time(0.)
        self.th.manual_move(coord, v)
        if how == 'pulse':
            # instead of after the toolhead's 0.1s wait for more moves
            self.th.get_last_move_time()
        self.queued += d / v
        return True

    def _tick(self, eventtime):
        if not self.active:
            return self.reactor.NEVER
        alive = self.touch_alive() if self.touch_alive else eventtime
        if eventtime - alive > TOUCH_TIMEOUT:
            self.stop(eventtime)
            return self.reactor.NEVER
        try:
            if self.mode == 'pulse':
                pt, est, lk_empty = self.th.check_busy(eventtime)
                lead = PULSE_LEAD - (0.15 if self.tune.saved else 0.)
                if lk_empty and pt - est < lead and not self.at_limit:
                    self._add(PULSE_MOVE, eventtime, 'pulse')
            elif self.first:
                # Queue the whole starting lead in the planner, then commit
                # it at once: committing piecemeal lets step generation run
                # (the toolhead yields on each commit) while less than its
                # lead is committed, and Klipper would stop and restart.
                self.first = False
                n0 = int(math.ceil(self.lead / SEG)) + 1
                for i in range(n0):
                    how = 'commit' if i == n0 - 1 else 'hold'
                    if not self._add(SEG, eventtime, how):
                        break
            else:
                for n in range(40):
                    # committed motion must stay ahead of step generation,
                    # or Klipper decelerates to a stop
                    pt, est, lk_empty = self.th.check_busy(eventtime)
                    if pt - est >= self.lead or self.at_limit:
                        break
                    if not self._add(SEG, eventtime):
                        break
        except Exception as e:
            self.log.append((eventtime, 'error', str(e)))
            if not isinstance(e, self.printer.command_error):
                logging.exception("sp5ui jog: stopped")
            self.stop(eventtime)
            return self.reactor.NEVER
        return eventtime + TICK
