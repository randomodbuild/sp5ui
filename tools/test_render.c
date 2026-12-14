// Host-side test harness: runs the real sp5ui.c rasterizer against a fake
// LCD and prints the framebuffer, to compare with tools/simulate.py.
// Ops on stdin: "R x y w h r split c1 c2 bg" or "T x y w h fa fg bg hexdata"
//
// This file may be distributed under the terms of the GNU GPLv3 license.
#define SP5UI_TEST
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

static struct { uint8_t is_cmd; uint16_t v; } *lcdlog;
static size_t nlog, caplog;
static uint16_t *slot(uint8_t is_cmd)
{
    if (nlog == caplog) {
        caplog = caplog ? caplog * 2 : 1 << 20;
        lcdlog = realloc(lcdlog, caplog * sizeof(*lcdlog));
    }
    lcdlog[nlog].is_cmd = is_cmd;
    return &lcdlog[nlog++].v;
}
#define LCD_REG (*slot(1))
#define LCD_RAM (*slot(0))

static uint32_t fake_time, tick_step = 3000;
uint32_t timer_read_time(void) { return fake_time += tick_step; }
static uint8_t textbuf[64];
void *command_decode_ptr(uint32_t v) { (void)v; return textbuf; }

#include "sp5ui_regs.h"
static uint8_t spi2_xfer(uint8_t v) { (void)v; return 0; }

#include "../src/sp5ui.c"

static uint16_t fb[320][480];

int main(int argc, char **argv)
{
    if (argc > 1)
        tick_step = atoi(argv[1]);
    S.lcd_state = LCD_READY;
    S.slice_us = SLICE_US;
    S.gap_us = GAP_US;
    char line[512];
    unsigned long slices = 0;
    uint32_t sent = 0;
    while (fgets(line, sizeof(line), stdin)) {
        uint32_t a[9];
        char hex[200];
        if (line[0] == 'R') {
            sscanf(line + 1, "%u %u %u %u %u %u %u %u %u", &a[0], &a[1],
                   &a[2], &a[3], &a[4], &a[5], &a[6], &a[7], &a[8]);
            command_sp5ui_rect(a);
        } else if (line[0] == 'T') {
            hex[0] = 0;
            sscanf(line + 1, "%u %u %u %u %u %u %u %199s", &a[0], &a[1],
                   &a[2], &a[3], &a[4], &a[5], &a[6], hex);
            size_t n = strlen(hex) / 2;
            for (size_t i = 0; i < n; i++)
                sscanf(hex + 2 * i, "%2hhx", &textbuf[i]);
            uint32_t b[9] = { a[0], a[1], a[2], a[3], a[4], a[5], a[6], n, 0 };
            command_sp5ui_text(b);
        } else {
            continue;
        }
        sent++;
        // flow control exactly like the host: at most SP5UI_QUEUE (QCAP)
        // ops sent and not yet done
        while (sent - S.done >= QCAP) {
            draw_slice(timer_read_time());
            slices++;
        }
    }
    while (!Q_EMPTY()) {
        draw_slice(timer_read_time());
        slices++;
    }
    // replay the LCD log
    int cmd = -1, nd = 0;
    uint16_t x0 = 0, x1 = 0, y0 = 0, y1 = 0, cx = 0, cy = 0, d[4];
    for (size_t i = 0; i < nlog; i++) {
        uint16_t v = lcdlog[i].v;
        if (lcdlog[i].is_cmd) {
            cmd = v; nd = 0;
            if (cmd == 0x2C) { cx = x0; cy = y0; }
            continue;
        }
        if (cmd == 0x2A || cmd == 0x2B) {
            d[nd++ & 3] = v;
            if (nd == 4) {
                if (cmd == 0x2A) { x0 = d[0] << 8 | d[1]; x1 = d[2] << 8 | d[3]; }
                else { y0 = d[0] << 8 | d[1]; y1 = d[2] << 8 | d[3]; }
            }
        } else if (cmd == 0x2C) {
            if (cy <= y1 && cy < 320 && cx < 480)
                fb[cy][cx] = v;
            if (++cx > x1) { cx = x0; cy++; }
        }
    }
    fprintf(stderr, "slices=%lu writes=%zu dropped=%u\n", slices, nlog, S.dropped);
    fwrite(fb, sizeof(fb), 1, stdout);
    return S.dropped ? 2 : 0;
}
