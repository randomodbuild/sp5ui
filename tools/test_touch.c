// Runs the real sp5ui.c touch code against a simulated XPT2046 on SPI2:
// press/release reporting, raw words, the dump command, and the longest
// time any single task run spends on touch at each bus speed.
// Build: cc -Itools/teststub -o test_touch tools/test_touch.c
//
// This file may be distributed under the terms of the GNU GPLv3 license.
#define SP5UI_TEST
#define SP5UI_TEST_SENDF
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

#include "sp5ui_regs.h"
static volatile uint16_t lcd_sink;
#define LCD_REG lcd_sink
#define LCD_RAM lcd_sink

static uint32_t fake_time;
uint32_t timer_read_time(void) { return fake_time; }
void *command_decode_ptr(uint32_t v) { (void)v; return NULL; }

// --- simulated touch controller -------------------------------------
static int touched, model_shift = 4;
static uint16_t val_x = 1234, val_y = 2345, val_z = 600;
static uint32_t frame;
static int pos;
static uint8_t
spi2_xfer(uint8_t v)
{
    // SPI2 runs at 36MHz / 2^(BR+1); 2 CPU ticks per bus tick
    uint32_t br = (fake_cr1 >> 3) & 7;
    fake_time += 8 * (2u << br) * 2;
    if (v & 0x80) {              // start bit: a conversion command
        uint16_t val = 0;
        switch ((v >> 4) & 7) {
        case 1: val = touched ? val_x : 4095; break;
        case 5: val = touched ? val_y : 0; break;
        case 3: val = touched ? val_z : 0; break;
        }
        frame = (uint32_t)val << model_shift;
        pos = 0;
        return 0;
    }
    pos++;
    return (frame >> (8 * (3 - pos))) & 0xFF;
}

#include "../src/sp5ui.c"

// --- captured MCU messages -------------------------------------------
static char msgs[64][96];
static uint32_t msg_time[64];
static int nmsg;
void sendf_stub(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    if (nmsg < 64) {
        msg_time[nmsg] = fake_time;
        vsnprintf(msgs[nmsg++], sizeof(msgs[0]), fmt, ap);
    }
    va_end(ap);
}

static int failed;
static void check(int ok, const char *what)
{
    printf("%-60s %s\n", what, ok ? "ok" : "FAIL");
    if (!ok)
        failed = 1;
}

// Emulate the timer waking the task; returns the longest single run.
static uint32_t next_wake, longest;
static void run_for_us(uint32_t us)
{
    uint32_t end = fake_time + us * 72;
    while (timer_is_before(fake_time, end)) {
        if (timer_is_before(fake_time, next_wake))
            fake_time = next_wake;
        uint32_t t0 = fake_time;
        S.wake.wake = 1;
        sp5ui_task();
        uint32_t dt = fake_time - t0;
        if (dt > longest)
            longest = dt;
        // the real timer fires a little after its waketime; the task reads
        // the clock later still, so its next wake is slightly early
        next_wake = t0 - 20 + timer_from_us(wake_period_us());
    }
}

static void configure(uint32_t prescaler, uint32_t shift)
{
    uint32_t a[6] = { prescaler, shift, 40, 0xB0, 0x90, 0xD0 };
    command_sp5ui_touch_config(a);
}

int main(void)
{
    char buf[128];
    S.lcd_state = LCD_READY;
    S.slice_us = SLICE_US;
    S.gap_us = GAP_US;
    for (uint32_t br = 4; br <= 7; br++) {
        S.touch_next = 0;
        S.touch_cnt = S.touch_rel = S.touch_down = S.touch_skip = 0;
        S.t_phase = S.t_dump = S.fast = 0;
        configure(br, 4);
        nmsg = 0; longest = 0; touched = 0;
        run_for_us(100000);
        snprintf(buf, sizeof(buf), "prescaler %u: no reports without a touch",
                 br);
        check(nmsg == 0, buf);
        touched = 1;
        uint32_t t_press = fake_time;
        run_for_us(200000);
        int presses = 0, good = 1;
        for (int i = 0; i < nmsg; i++) {
            unsigned x, y, z;
            if (sscanf(msgs[i], "sp5ui_touch x=%u y=%u z=%u", &x, &y, &z) != 3)
                good = 0;
            else if (((x >> 4) & 0xFFF) != val_x || ((y >> 4) & 0xFFF) != val_y
                     || ((z >> 4) & 0xFFF) != val_z)
                good = 0;
            presses++;
        }
        snprintf(buf, sizeof(buf), "prescaler %u: held 200ms -> %d reports,"
                 " raw words decode", br, presses);
        check(good && presses >= 4 && presses <= 6, buf);
        double press_ms = nmsg ? (msg_time[0] - t_press) / 72000. : 999;
        snprintf(buf, sizeof(buf), "  first report %.0fms after the press",
                 press_ms);
        check(press_ms <= 35, buf);
        touched = 0; nmsg = 0;
        uint32_t t_rel = fake_time;
        run_for_us(100000);
        check(nmsg == 1 && !strcmp(msgs[0], "sp5ui_touch x=0 y=0 z=0"),
              "  release reported once");
        double rel_ms = nmsg ? (msg_time[0] - t_rel) / 72000. : 999;
        snprintf(buf, sizeof(buf), "  release reported %.0fms after lifting",
                 rel_ms);
        check(rel_ms <= 22, buf);
        double worst_us = longest / 72.0, conv_us = 4 * 8 * (2 << br) / 36.0;
        snprintf(buf, sizeof(buf), "  longest task run %.0fus (one conversion"
                 " is %.0fus)", worst_us, conv_us);
        check(worst_us <= conv_us + 1, buf);
    }
    // dump without a touch: one raw report of all five conversions
    configure(6, 4);
    nmsg = 0; touched = 0;
    command_sp5ui_touch_dump(NULL);
    run_for_us(60000);
    unsigned z, x1, x2, y1, y2;
    check(nmsg == 1 && sscanf(msgs[0], "sp5ui_touch_raw z=%u x1=%u x2=%u"
                              " y1=%u y2=%u", &z, &x1, &x2, &y1, &y2) == 5
          && x2 == (4095u << 4) && z == 0, "dump reports raw words untouched");
    // a panel whose result sits elsewhere: host-chosen shift follows it
    model_shift = 11;
    configure(4, 11);
    nmsg = 0; touched = 1;
    run_for_us(100000);
    unsigned x, y;
    check(nmsg >= 2 && sscanf(msgs[0], "sp5ui_touch x=%u y=%u z=%u", &x, &y,
                              &z) == 3 && ((x >> 11) & 0xFFF) == val_x,
          "shift 11 framing detected with shift=11");
    return failed;
}
