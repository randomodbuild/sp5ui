// sp5ui: renderer for the MKS TFT35 touch screen (ILI9488 on FSMC,
// XPT2046 touch on SPI2) of an MKS Robin Nano v1.2 (STM32F103VE).
// Built into stock Klipper as an add-on (see build-firmware.sh).
//
// The host module (klippy/extras/sp5ui) decides what to show and sends
// small draw ops; this file only rasterizes them and reports touches.
//
// Rule #1: never get in the way of printing.
//  - Step timing is done by timer interrupts, which this code never
//    disables or delays.
//  - Drawing runs in the lowest-priority task, in slices of at most
//    SLICE_US (200us), started by a timer every SLICE_US + GAP_US, so the
//    task loop goes idle between slices and serial commands are processed
//    with at most ~SLICE_US of extra latency. The host may allow longer
//    slices (sp5ui_pace, at most SLICE_MAX_US) while no print is running.
//  - The worst slice and total busy time are measured and reported to the
//    host (sp5ui_query) so this can be verified on the running printer.
//  - Touch is read one conversion per task run (at most ~0.23ms even at the
//    slowest bus speed), raw; the host decodes it (sp5ui_touch_config).
//
// Copyright (C) 2026  SP5 add-on
// This file may be distributed under the terms of the GNU GPLv3 license.
#include <stdint.h>
#include "autoconf.h"
#include "board/irq.h"    // irq_save
#include "board/misc.h"   // timer_read_time, timer_from_us, timer_is_before
#include "command.h"      // DECL_COMMAND_FLAGS, sendf, DECL_CONSTANT
#include "sched.h"        // DECL_TASK, DECL_INIT, struct timer

struct sp5ui_glyph { uint16_t off; uint8_t adv, x0, y0, w, h; };
struct sp5ui_font {
    const uint8_t *bits;
    const struct sp5ui_glyph *glyphs;
    uint8_t cell_h;
};
#include "sp5ui_assets.h"

#define SCREEN_W 480
#define SCREEN_H 320
#define QSIZE 32              // ring slots (power of two)
#define QCAP (QSIZE - 1)      // usable: one slot stays empty to tell full from empty
#define MAX_TEXT 36
#define SLICE_US 200          // longest drawing slice (until sp5ui_pace)
#define GAP_US 100            // idle time between slices
#define SLICE_MAX_US 1000     // longest slice sp5ui_pace accepts
#define IDLE_PERIOD_US 20000  // wake rate when nothing to draw (touch poll)
#define TOUCH_PERIOD_US 20000
#define TOUCH_ACTIVE_US 10000 // poll rate while a finger is down
#define TOUCH_EARLY_US 2000
#define LCD_READ_MAX 24       // words per sp5ui_lcd_read reply
#define LCD_PATTERN_MAX 64    // pixels per sp5ui_lcd_pattern
// FSMC timing in HCLK cycles. Reads (only the bus check uses them) stay
// slow enough for the ILI9488's frame-memory reads; writes start at the
// timing every earlier build used and the host may change them.
#define LCD_READ_ADDSET 15
#define LCD_READ_DATAST 60
#define LCD_WRITE_ADDSET 15
#define LCD_WRITE_DATAST 15
// touch defaults until the host sends sp5ui_touch_config: SPI2 at
// 36MHz/128 with the 12-bit result at bit 4 of the 24 clocked-out bits
// (what this panel gave the earlier hbtft driver)
#define TOUCH_PRESCALER 6
#define TOUCH_SHIFT 4
#define TOUCH_Z_MIN 40
#define CHUNK 32              // pixels between clock checks

DECL_CONSTANT("SP5UI_QUEUE", QCAP); // host keeps at most this many ops unacked
DECL_CONSTANT("SP5UI_MAX_TEXT", MAX_TEXT);

/****************************************************************
 * Minimal STM32F1 register access
 ****************************************************************/
#define RCC_BASE    0x40021000U
#define RCC_APB1ENR (*(volatile uint32_t *)(RCC_BASE + 0x1C))
#define RCC_APB2ENR (*(volatile uint32_t *)(RCC_BASE + 0x18))
#define RCC_AHBENR  (*(volatile uint32_t *)(RCC_BASE + 0x14))

#ifndef SP5UI_TEST   // tools/teststub/sp5ui_regs.h has fakes for these
typedef struct { volatile uint32_t CRL, CRH, IDR, ODR, BSRR, BRR, LCKR; } sp5_gpio_t;
#define SP5_GPIOA ((sp5_gpio_t *)0x40010800U)
#define SP5_GPIOB ((sp5_gpio_t *)0x40010C00U)
#define SP5_GPIOD ((sp5_gpio_t *)0x40011400U)
#define SP5_GPIOE ((sp5_gpio_t *)0x40011800U)
// AFIO_MAPR2 is plain read/write. (A read-modify-write of AFIO_MAPR would
// clear its write-only SWJ_CFG bits and re-enable JTAG on PA15/PB3/PB4.)
#define AFIO_MAPR2 (*(volatile uint32_t *)(0x40010000U + 0x1C))
#define FSMC_BCR1  (*(volatile uint32_t *)0xA0000000U)
#define FSMC_BTR1  (*(volatile uint32_t *)0xA0000004U)
#define FSMC_BWTR1 (*(volatile uint32_t *)0xA0000104U)
#define SPI2_CR1  (*(volatile uint32_t *)0x40003800U)
#define SPI2_SR    (*(volatile uint32_t *)0x40003808U)
#define SPI2_DR    (*(volatile uint32_t *)0x4000380CU)
#endif
#define SPI2_ON ((1 << 9) | (1 << 8) | (1 << 2) | (1 << 6)) // SSM SSI MSTR SPE

static void
pin_mode(sp5_gpio_t *g, uint8_t pin, uint8_t mode)
{
    volatile uint32_t *cr = (pin < 8) ? &g->CRL : &g->CRH;
    uint8_t pos = (pin & 7) * 4;
    *cr = (*cr & ~(0xFU << pos)) | ((uint32_t)mode << pos);
}
#define MODE_AF_PP 0xB   // alternate function push-pull, 50MHz
#define MODE_OUT_PP 0x3  // GPIO push-pull, 50MHz
#define MODE_IN_FLOAT 0x4

// FSMC bank 1: RS = A16 (PD11). Command at A16=0, data at A16=1.
#ifndef SP5UI_TEST
#define LCD_REG (*(volatile uint16_t *)0x6001FFFEU)
#define LCD_RAM (*(volatile uint16_t *)0x60020000U)
#endif

static inline void lcd_cmd(uint8_t c) { LCD_REG = c; }
static inline void lcd_dat(uint16_t d) { LCD_RAM = d; }

static void
lcd_area(uint16_t x, uint16_t y, uint16_t w, uint16_t h)
{
    uint16_t x1 = x + w - 1, y1 = y + h - 1;
    lcd_cmd(0x2A);
    lcd_dat(x >> 8); lcd_dat(x & 0xFF); lcd_dat(x1 >> 8); lcd_dat(x1 & 0xFF);
    lcd_cmd(0x2B);
    lcd_dat(y >> 8); lcd_dat(y & 0xFF); lcd_dat(y1 >> 8); lcd_dat(y1 & 0xFF);
}

static void
lcd_window(uint16_t x, uint16_t y, uint16_t w, uint16_t h)
{
    lcd_area(x, y, w, h);
    lcd_cmd(0x2C);                  // memory write
}

static inline void
fill(uint16_t c, int32_t n)
{
    for (; n >= 4; n -= 4) {
        LCD_RAM = c; LCD_RAM = c; LCD_RAM = c; LCD_RAM = c;
    }
    for (; n > 0; n--)
        LCD_RAM = c;
}

// ILI9488 init sequence (as used by Marlin for this panel)
static void
lcd_config(void)
{
    static const uint8_t pg[15] = { 0x00,0x03,0x09,0x08,0x16,0x0A,0x3F
                                   ,0x78,0x4C,0x09,0x0A,0x08,0x16,0x1A,0x0F };
    static const uint8_t ng[15] = { 0x00,0x16,0x19,0x03,0x0F,0x05,0x32
                                   ,0x45,0x46,0x04,0x0E,0x0D,0x35,0x37,0x0F };
    lcd_cmd(0xB1); lcd_dat(0xA0);
    lcd_cmd(0xB4); lcd_dat(0x02);
    lcd_cmd(0xB6); lcd_dat(0x02); lcd_dat(0x02);
    lcd_cmd(0xC0); lcd_dat(0x15); lcd_dat(0x17);
    lcd_cmd(0xC1); lcd_dat(0x41);
    lcd_cmd(0xC5); lcd_dat(0x00); lcd_dat(0x12); lcd_dat(0x80);
    lcd_cmd(0xE9); lcd_dat(0x00);
    lcd_cmd(0xF7); lcd_dat(0xA9); lcd_dat(0x51); lcd_dat(0x2C); lcd_dat(0x82);
    lcd_cmd(0x36); lcd_dat(0xE8);   // MADCTL: 480x320 landscape
    lcd_cmd(0x3A); lcd_dat(0x55);   // COLMOD: RGB565
    lcd_cmd(0xE0);
    for (int i = 0; i < 15; i++) lcd_dat(pg[i]);
    lcd_cmd(0xE1);
    for (int i = 0; i < 15; i++) lcd_dat(ng[i]);
    lcd_cmd(0x20);                  // INVOFF
    lcd_cmd(0x13);                  // NORON
    lcd_cmd(0x29);                  // DISON
}

static void
backlight(uint8_t on)
{
    SP5_GPIOD->BSRR = on ? (1 << 13) : (1 << (13 + 16));
}

/****************************************************************
 * XPT2046 touch controller (hardware SPI2, CS on PA7)
 ****************************************************************/
#ifndef SP5UI_TEST
static uint8_t
spi2_xfer(uint8_t v)
{
    while (!(SPI2_SR & (1 << 1)))
        ;
    SPI2_DR = v;
    while (!(SPI2_SR & 1))
        ;
    return SPI2_DR;
}
#endif

// One conversion: the command byte, then 24 clocks. Returns those 24 bits
// raw (b1 << 16 | b2 << 8 | b3). Where the 12-bit result sits in them
// depends on the panel and bus speed, so the host picks (touch shift).
static uint32_t
xpt_read(uint8_t cmd)
{
    SP5_GPIOA->BSRR = 1 << (7 + 16);   // CS low
    spi2_xfer(cmd);
    uint32_t w = spi2_xfer(0);
    w = (w << 8) | spi2_xfer(0);
    w = (w << 8) | spi2_xfer(0);
    SP5_GPIOA->BSRR = 1 << 7;          // CS high
    return w;
}

/****************************************************************
 * State
 ****************************************************************/
enum { OP_RECT = 1, OP_TEXT = 2 };

struct op {
    uint8_t type, arg, len, pad;    // arg: radius (rect) or font|align<<4
    uint16_t x, y, w, h;
    uint16_t c1, c2, bg, split;
    uint8_t text[MAX_TEXT];
};

enum { LCD_START, LCD_WAIT_RESET, LCD_WAIT_SLEEP, LCD_WAIT_POWER, LCD_READY };

static struct {
    struct timer timer;
    struct task_wake wake;
    uint8_t timer_active, fast, lcd_state, backlight_pending;
    uint32_t lcd_deadline;
    uint16_t slice_us, gap_us;
    // op queue (filled by command handlers, drained by the task)
    struct op q[QSIZE];
    uint8_t q_head, q_tail;
    uint8_t epoch;
    uint32_t done, reported;
    uint32_t dropped;
    // current op progress
    uint8_t active;
    uint16_t px, py;
    uint16_t lut1[16], lut2[16];
    const struct sp5ui_font *font;
    int16_t xs, voff;
    uint16_t tw;
    uint8_t ng, gi;
    int16_t gx;
    uint8_t gidx[MAX_TEXT];
    // touch
    uint32_t touch_next;
    uint8_t touch_cnt, touch_rel, touch_down, touch_skip;
    uint8_t t_phase, t_dump, t_shift;
    uint8_t t_cmd[3];               // conversion commands: z, x, y
    uint16_t t_zmin;
    uint32_t t_w[5];                // raw: z, x (settle), x, y (settle), y
    // measurements
    uint32_t max_ticks, busy_ticks;
} S;

#define Q_EMPTY() (S.q_head == S.q_tail)
#define Q_NEXT(i) ((uint8_t)(((i) + 1) & (QSIZE - 1)))

/****************************************************************
 * Pixel helpers (the host simulator in tools/simulate.py mirrors these)
 ****************************************************************/
static void
make_lut(uint16_t *lut, uint16_t fg, uint16_t bg)
{
    uint32_t fr = fg >> 11, fgg = (fg >> 5) & 0x3f, fb = fg & 0x1f;
    uint32_t br = bg >> 11, bgg = (bg >> 5) & 0x3f, bb = bg & 0x1f;
    for (uint32_t a = 0; a < 16; a++) {
        uint32_t r = (br * (15 - a) + fr * a + 7) / 15;
        uint32_t g = (bgg * (15 - a) + fgg * a + 7) / 15;
        uint32_t b = (bb * (15 - a) + fb * a + 7) / 15;
        lut[a] = (r << 11) | (g << 5) | b;
    }
}

static uint32_t
isqrt32(uint32_t n)
{
    uint32_t res = 0, bit = 1UL << 30;
    while (bit > n)
        bit >>= 2;
    while (bit) {
        if (n >= res + bit) {
            n -= res + bit;
            res = (res >> 1) + bit;
        } else {
            res >>= 1;
        }
        bit >>= 2;
    }
    return res;
}

// Coverage (0..15) of a corner pixel of a box with corner radius r, given
// dx and dy (twice its distance from the corner circle's centre, as odd
// numbers): cov = 16r + 8 - isqrt(64 (dx^2 + dy^2)), clamped. lo2/hi2 are
// (16r - 6)^2 and (16r + 8)^2: below lo2 cov is >= 15 and from hi2 up it is
// <= 0, so isqrt is only needed on the anti-aliased edge.
static uint8_t
corner_alpha(uint32_t dx, uint32_t dy, uint32_t r, uint32_t lo2,
             uint32_t hi2)
{
    uint32_t n = 64 * (dx * dx + dy * dy);
    if (n < lo2)
        return 15;
    if (n >= hi2)
        return 0;
    int32_t cov = 16 * (int32_t)r + 8 - (int32_t)isqrt32(n);
    return cov <= 0 ? 0 : (cov >= 15 ? 15 : cov);
}

/****************************************************************
 * Op execution
 ****************************************************************/
static void
op_begin(struct op *o)
{
    // clamp to the screen (the host never sends out-of-range boxes)
    if (o->x >= SCREEN_W || o->y >= SCREEN_H)
        o->w = o->h = 0;
    if (o->x + o->w > SCREEN_W)
        o->w = SCREEN_W - o->x;
    if (o->y + o->h > SCREEN_H)
        o->h = SCREEN_H - o->y;
    S.px = S.py = 0;
    S.active = 1;
    if (!o->w || !o->h)
        return;
    if (o->type == OP_RECT) {
        uint16_t rmax = (o->w < o->h ? o->w : o->h) / 2;
        if (o->arg > rmax)
            o->arg = rmax;
        make_lut(S.lut1, o->c1, o->bg);
        make_lut(S.lut2, o->c2, o->bg);
    } else {
        uint8_t fid = o->arg & 0x0f, align = o->arg >> 4;
        if (fid >= SP5UI_NUM_FONTS)
            fid = 0;
        const struct sp5ui_font *f = &sp5ui_fonts[fid];
        S.font = f;
        S.ng = 0;
        S.tw = 0;
        for (uint8_t i = 0; i < o->len; i++) {
            int c = (int)o->text[i] - SP5UI_FIRST_CODE;
            if (c < 0 || c >= SP5UI_NUM_CODES || !f->glyphs[c].adv)
                continue;
            S.gidx[S.ng++] = c;
            S.tw += f->glyphs[c].adv;
        }
        int16_t w = o->w, h = o->h, tw = S.tw;
        S.xs = align == 1 ? (int16_t)(w - tw) >> 1 : (align == 2 ? w - tw : 0);
        S.voff = (int16_t)(h - (int16_t)f->cell_h) >> 1;
        S.gi = 0;
        S.gx = 0;
        make_lut(S.lut1, o->c1, o->bg);
    }
    lcd_window(o->x, o->y, o->w, o->h);
}

// Each run function emits pixels until the op is complete (returns 1) or
// the time limit passes (returns 0; progress is kept in S.px/S.py).
static int
rect_run(struct op *o, uint32_t limit)
{
    uint32_t w = o->w, h = o->h, r = o->arg, split = o->split;
    uint32_t lo2 = 0, hi2 = 0;
    if (r) {
        lo2 = (16 * r - 6) * (16 * r - 6);
        hi2 = (16 * r + 8) * (16 * r + 8);
    }
    while (S.py < h) {
        // in corner rows, columns [0,cl) and [cr,w) are corner pixels
        uint32_t py = S.py, dy = 0, cl = 0, cr = w;
        if (r && (py < r || py >= h - r)) {
            dy = py < r ? 2 * r - 2 * py - 1 : 2 * py + 1 - 2 * (h - r);
            cl = r;
            cr = w - r;
        }
        while (S.px < w) {
            uint32_t x = S.px, end = x + CHUNK;
            if (end > w)
                end = w;
            while (x < end) {
                if (x < cl || x >= cr) {
                    uint32_t dx = x < cl ? 2 * r - 2 * x - 1
                        : 2 * x + 1 - 2 * cr;
                    uint8_t a = corner_alpha(dx, dy, r, lo2, hi2);
                    LCD_RAM = x < split ? S.lut1[a] : S.lut2[a];
                    x++;
                    continue;
                }
                uint32_t stop = end < cr ? end : cr;
                if (x < split) {
                    uint32_t s = stop < split ? stop : split;
                    fill(S.lut1[15], s - x);
                    x = s;
                }
                if (x < stop) {
                    fill(S.lut2[15], stop - x);
                    x = stop;
                }
            }
            S.px = end;
            if (S.px < w && timer_is_before(limit, timer_read_time()))
                return 0;
        }
        S.px = 0;
        S.py++;
        if (S.py < h && timer_is_before(limit, timer_read_time()))
            return 0;
    }
    return 1;
}

// Pixels [x, end) of text row ty (cell coordinates): background up to the
// text, then per glyph its advance cell (bitmap columns, background around
// them), then background. A glyph is clipped to its own advance.
static void
text_span(int32_t x, int32_t end, int32_t ty)
{
    const struct sp5ui_font *f = S.font;
    const uint16_t *lut = S.lut1;
    int32_t ts = S.xs, te = S.xs + S.tw;
    while (x < end) {
        if (x < ts) {
            int32_t stop = ts < end ? ts : end;
            fill(lut[0], stop - x);
            x = stop;
            continue;
        }
        if (x >= te) {
            fill(lut[0], end - x);
            return;
        }
        int32_t tx = x - ts;
        const struct sp5ui_glyph *g = &f->glyphs[S.gidx[S.gi]];
        while (tx >= S.gx + g->adv) {
            S.gx += g->adv;
            S.gi++;
            g = &f->glyphs[S.gidx[S.gi]];
        }
        int32_t cell = ts + S.gx;
        int32_t stop = cell + g->adv;
        if (stop > end)
            stop = end;
        int32_t ly = ty - g->y0;
        int32_t b0 = cell + g->x0, b1 = b0 + g->w;  // bitmap columns
        if (b1 > stop)
            b1 = stop;
        if (ly >= 0 && ly < g->h && b1 > x && b0 < stop) {
            if (x < b0) {
                fill(lut[0], b0 - x);
                x = b0;
            }
            uint32_t idx = ly * g->w + (x - b0);
            int32_t n = b1 - x;
            const uint8_t *p = f->bits + g->off + (idx >> 1);
            if (idx & 1) {
                LCD_RAM = lut[*p++ & 0x0f];
                n--;
            }
            for (; n >= 2; n -= 2) {
                uint8_t b = *p++;
                LCD_RAM = lut[b >> 4];
                LCD_RAM = lut[b & 0x0f];
            }
            if (n > 0)
                LCD_RAM = lut[*p >> 4];
            x = b1;
        }
        if (x < stop)
            fill(lut[0], stop - x);
        x = stop;
    }
}

static int
text_run(struct op *o, uint32_t limit)
{
    int32_t w = o->w, h = o->h, cell_h = S.font->cell_h;
    while (S.py < h) {
        int32_t ty = (int32_t)S.py - S.voff;
        int text_row = ty >= 0 && ty < cell_h && S.ng;
        while (S.px < w) {
            int32_t x = S.px, end = x + CHUNK;
            if (end > w)
                end = w;
            if (text_row)
                text_span(x, end, ty);
            else
                fill(S.lut1[0], end - x);
            S.px = end;
            if (S.px < w && timer_is_before(limit, timer_read_time()))
                return 0;
        }
        S.px = 0;
        S.py++;
        S.gi = 0;
        S.gx = 0;
        if (S.py < h && timer_is_before(limit, timer_read_time()))
            return 0;
    }
    return 1;
}

static void
report_done(void)
{
    sendf("sp5ui_done epoch=%c count=%u", S.epoch, S.done);
    S.reported = S.done;
}

static void
draw_slice(uint32_t start)
{
    uint32_t limit = start + timer_from_us(S.slice_us);
    while (!Q_EMPTY()) {
        struct op *o = &S.q[S.q_head];
        if (!S.active)
            op_begin(o);
        int fin = 1;
        if (o->w && o->h)
            fin = o->type == OP_RECT ? rect_run(o, limit) : text_run(o, limit);
        if (!fin)
            break;
        S.active = 0;
        S.q_head = Q_NEXT(S.q_head);
        S.done++;
        if (S.backlight_pending) {
            S.backlight_pending = 0;
            backlight(1);
        }
        if (timer_is_before(limit, timer_read_time()))
            break;
    }
    if (S.done != S.reported && (Q_EMPTY() || S.done - S.reported >= 8))
        report_done();
}

/****************************************************************
 * Touch polling
 ****************************************************************/
static uint16_t
touch_val(uint32_t w)
{
    return (w >> S.t_shift) & 0xFFF;
}

static void
touch_sample(uint8_t pressed)
{
    if (pressed) {
        S.touch_rel = 0;
        if (S.touch_cnt < 255)
            S.touch_cnt++;
        if (S.touch_cnt >= 2) {
            // report on press and then every 4th poll (~44ms) while held
            if (!S.touch_down || !(S.touch_skip++ & 3))
                sendf("sp5ui_touch x=%u y=%u z=%u", S.t_w[2], S.t_w[4],
                      S.t_w[0]);
            S.touch_down = 1;
        }
    } else {
        S.touch_cnt = 0;
        if (S.touch_down && ++S.touch_rel >= 2) {
            S.touch_down = 0;
            S.touch_skip = 0;
            sendf("sp5ui_touch x=%u y=%u z=%u", 0, 0, 0);
        }
    }
}

// One conversion per call. Phase 0 reads pressure, every TOUCH_PERIOD_US,
// or TOUCH_ACTIVE_US while a finger is (or was just) down; only when
// pressed (or a dump was asked for) do phases 1-4 read X and Y, on the
// following task runs.
static void
touch_step(uint32_t now)
{
    uint8_t ph = S.t_phase;
    if (ph == 0) {
        S.t_w[0] = xpt_read(S.t_cmd[0]);
        if (touch_val(S.t_w[0]) > S.t_zmin || S.t_dump) {
            S.t_phase = 1;
        } else {
            touch_sample(0);
            S.touch_next = now + timer_from_us(
                S.touch_down ? TOUCH_ACTIVE_US : TOUCH_PERIOD_US);
        }
        return;
    }
    S.t_w[ph] = xpt_read(S.t_cmd[ph <= 2 ? 1 : 2]);
    if (ph < 4) {
        S.t_phase = ph + 1;
        return;
    }
    S.t_phase = 0;
    if (S.t_dump) {
        S.t_dump = 0;
        sendf("sp5ui_touch_raw z=%u x1=%u x2=%u y1=%u y2=%u", S.t_w[0],
              S.t_w[1], S.t_w[2], S.t_w[3], S.t_w[4]);
    }
    uint8_t pressed = touch_val(S.t_w[0]) > S.t_zmin;
    touch_sample(pressed);
    S.touch_next = now + timer_from_us(pressed ? TOUCH_ACTIVE_US
                                       : TOUCH_PERIOD_US);
}

/****************************************************************
 * Timer and task
 ****************************************************************/
static uint32_t
wake_period_us(void)
{
    if (S.fast)
        return S.slice_us + S.gap_us;
    return S.touch_down || S.touch_cnt ? TOUCH_ACTIVE_US : IDLE_PERIOD_US;
}

static uint_fast8_t
sp5ui_event(struct timer *t)
{
    sched_wake_task(&S.wake);
    uint32_t next = t->waketime + timer_from_us(wake_period_us());
    // if this timer ever ran late, never reschedule into the past
    uint32_t soonest = timer_read_time() + timer_from_us(50);
    if (timer_is_before(next, soonest))
        next = soonest;
    t->waketime = next;
    return SF_RESCHEDULE;
}

static void
timer_start(uint32_t delay_us)
{
    // irqs off so nothing can delay us between reading the clock and
    // inserting the timer (a timer in the past would be a shutdown)
    irqstatus_t flag = irq_save();
    if (S.timer_active)
        sched_del_timer(&S.timer);
    S.timer.func = sp5ui_event;
    S.timer.waketime = timer_read_time() + timer_from_us(delay_us);
    S.timer_active = 1;
    sched_add_timer(&S.timer);
    irq_restore(flag);
}

static void
lcd_step(uint32_t now)
{
    switch (S.lcd_state) {
    case LCD_START:
        lcd_cmd(0x01);                       // software reset
        S.lcd_deadline = now + timer_from_us(150000);
        S.lcd_state = LCD_WAIT_RESET;
        break;
    case LCD_WAIT_RESET:
        if (timer_is_before(now, S.lcd_deadline))
            break;
        lcd_cmd(0x11);                       // sleep out
        S.lcd_deadline = now + timer_from_us(150000);
        S.lcd_state = LCD_WAIT_SLEEP;
        break;
    case LCD_WAIT_SLEEP:
        if (timer_is_before(now, S.lcd_deadline))
            break;
        lcd_config();
        S.lcd_deadline = now + timer_from_us(20000);
        S.lcd_state = LCD_WAIT_POWER;
        break;
    case LCD_WAIT_POWER:
        if (timer_is_before(now, S.lcd_deadline))
            break;
        S.touch_next = now;
        S.lcd_state = LCD_READY;
        break;
    }
}

void
sp5ui_task(void)
{
    if (!S.timer_active)
        // first run, or timers were cleared by a shutdown
        timer_start(1000);
    if (!sched_check_wake(&S.wake))
        return;
    uint32_t start = timer_read_time();
    if (S.lcd_state != LCD_READY) {
        lcd_step(start);
    } else if (S.t_phase || !timer_is_before(start + timer_from_us(
                   TOUCH_EARLY_US), S.touch_next)) {
        // (a wake slightly before touch_next counts; the timer's period is
        // the poll period, so waiting for the next wake would double it)
        touch_step(start);
    } else if (!Q_EMPTY()) {
        draw_slice(start);
    }
    // switch the wake rate between drawing (or reading a touch) and idle
    uint8_t want_fast = (!Q_EMPTY() || S.t_phase)
        && S.lcd_state == LCD_READY;
    if (want_fast && !S.fast) {
        S.fast = 1;
        timer_start(S.gap_us);
    } else if (!want_fast) {
        S.fast = 0;
    }
    uint32_t dt = timer_read_time() - start;
    S.busy_ticks += dt;
    if (dt > S.max_ticks)
        S.max_ticks = dt;
}
DECL_TASK(sp5ui_task);

void
sp5ui_shutdown(void)
{
    // the scheduler removed all timers; sp5ui_task re-adds ours
    S.timer_active = 0;
    S.fast = 0;
}
DECL_SHUTDOWN(sp5ui_shutdown);

/****************************************************************
 * Commands from the host
 ****************************************************************/
static struct op *
q_alloc(void)
{
    uint8_t next = Q_NEXT(S.q_tail);
    if (next == S.q_head) {
        // never happens with the host's flow control; keep counts in sync
        S.dropped++;
        S.done++;
        return NULL;
    }
    return &S.q[S.q_tail];
}

static void
q_push(void)
{
    S.q_tail = Q_NEXT(S.q_tail);
    sched_wake_task(&S.wake);
}

void
command_sp5ui_rect(uint32_t *args)
{
    struct op *o = q_alloc();
    if (!o)
        return;
    o->type = OP_RECT;
    o->x = args[0]; o->y = args[1]; o->w = args[2]; o->h = args[3];
    o->arg = args[4];
    o->split = args[5];
    o->c1 = args[6]; o->c2 = args[7]; o->bg = args[8];
    o->len = 0;
    q_push();
}
DECL_COMMAND_FLAGS(command_sp5ui_rect, HF_IN_SHUTDOWN,
                   "sp5ui_rect x=%hu y=%hu w=%hu h=%hu r=%c split=%hu"
                   " c1=%hu c2=%hu bg=%hu");

void
command_sp5ui_text(uint32_t *args)
{
    struct op *o = q_alloc();
    if (!o)
        return;
    o->type = OP_TEXT;
    o->x = args[0]; o->y = args[1]; o->w = args[2]; o->h = args[3];
    o->arg = args[4];
    o->c1 = args[5]; o->bg = args[6];
    uint8_t len = args[7];
    if (len > MAX_TEXT)
        len = MAX_TEXT;
    uint8_t *data = command_decode_ptr(args[8]);
    for (uint8_t i = 0; i < len; i++)
        o->text[i] = data[i];
    o->len = len;
    q_push();
}
DECL_COMMAND_FLAGS(command_sp5ui_text, HF_IN_SHUTDOWN,
                   "sp5ui_text x=%hu y=%hu w=%hu h=%hu fa=%c fg=%hu bg=%hu"
                   " text=%*s");

void
command_sp5ui_reset(uint32_t *args)
{
    S.q_head = S.q_tail = 0;
    S.active = 0;
    S.epoch = args[0];
    S.done = 0;
    report_done();
}
DECL_COMMAND_FLAGS(command_sp5ui_reset, HF_IN_SHUTDOWN, "sp5ui_reset epoch=%c");

void
command_sp5ui_backlight(uint32_t *args)
{
    S.backlight_pending = 0;
    backlight(args[0]);
}
DECL_COMMAND_FLAGS(command_sp5ui_backlight, HF_IN_SHUTDOWN,
                   "sp5ui_backlight on=%c");

void
command_sp5ui_query(uint32_t *args)
{
    sendf("sp5ui_stats epoch=%c done=%u max_ticks=%u busy_ticks=%u"
          " dropped=%u", S.epoch, S.done, S.max_ticks, S.busy_ticks,
          S.dropped);
    S.max_ticks = S.busy_ticks = 0;
}
DECL_COMMAND_FLAGS(command_sp5ui_query, HF_IN_SHUTDOWN, "sp5ui_query");

void
command_sp5ui_touch_config(uint32_t *args)
{
    SPI2_CR1 = SPI2_ON | ((args[0] & 7) << 3);   // fPCLK1 / 2^(n+1)
    S.t_shift = args[1] > 12 ? 12 : args[1];
    S.t_zmin = args[2];
    S.t_cmd[0] = args[3];
    S.t_cmd[1] = args[4];
    S.t_cmd[2] = args[5];
}
DECL_COMMAND_FLAGS(command_sp5ui_touch_config, HF_IN_SHUTDOWN,
                   "sp5ui_touch_config prescaler=%c shift=%c zmin=%hu"
                   " cmd_z=%c cmd_x=%c cmd_y=%c");

void
command_sp5ui_touch_dump(uint32_t *args)
{
    S.t_dump = 1;      // the next poll reads everything and reports it raw
}
DECL_COMMAND_FLAGS(command_sp5ui_touch_dump, HF_IN_SHUTDOWN,
                   "sp5ui_touch_dump");

// Drawing pace: slice length and the idle gap between slices. The host
// keeps SLICE_US/GAP_US while printing and may allow longer slices when
// idle (stepping is all done in timer interrupts either way).
void
command_sp5ui_pace(uint32_t *args)
{
    uint32_t sl = args[0], gap = args[1];
    S.slice_us = sl < 50 ? 50 : (sl > SLICE_MAX_US ? SLICE_MAX_US : sl);
    S.gap_us = gap < 50 ? 50 : (gap > 20000 ? 20000 : gap);
}
DECL_COMMAND_FLAGS(command_sp5ui_pace, HF_IN_SHUTDOWN,
                   "sp5ui_pace slice_us=%hu gap_us=%hu");

// Bus speed for LCD writes (FSMC write timing in HCLK cycles)
void
command_sp5ui_lcd_timing(uint32_t *args)
{
    uint32_t addset = args[0] > 15 ? 15 : args[0];
    uint32_t datast = args[1] < 1 ? 1 : args[1];
    FSMC_BWTR1 = (datast << 8) | addset;
}
DECL_COMMAND_FLAGS(command_sp5ui_lcd_timing, HF_IN_SHUTDOWN,
                   "sp5ui_lcd_timing addset=%c datast=%c");

// The bus check (host: SCREEN_LCD_CHECK) writes a pseudo-random pattern at
// the current write timing and reads it back at the slow read timing.
// Both only run between draw ops and take well under 0.1ms.
static int
lcd_idle(void)
{
    return Q_EMPTY() && !S.active && S.lcd_state == LCD_READY;
}

static int
lcd_box_ok(uint32_t *args)
{
    return args[2] && args[3] && args[0] + args[2] <= SCREEN_W
        && args[1] + args[3] <= SCREEN_H;
}

void
command_sp5ui_lcd_pattern(uint32_t *args)
{
    static const uint8_t none[1];
    uint8_t ok = lcd_idle() && lcd_box_ok(args)
        && args[2] * args[3] <= LCD_PATTERN_MAX;
    if (ok) {
        uint32_t n = args[2] * args[3], s = args[4] | 1;
        lcd_window(args[0], args[1], args[2], args[3]);
        while (n--) {
            s ^= s << 13;
            s ^= s >> 17;
            s ^= s << 5;
            LCD_RAM = s;
        }
    }
    sendf("sp5ui_lcd_data ok=%c data=%*s", ok, 0, none);
}
DECL_COMMAND_FLAGS(command_sp5ui_lcd_pattern, HF_IN_SHUTDOWN,
                   "sp5ui_lcd_pattern x=%hu y=%hu w=%hu h=%hu seed=%u");

// Raw frame-memory read of a box: the first `count` words after the read
// command (the controller sends a dummy first; the host decodes).
void
command_sp5ui_lcd_read(uint32_t *args)
{
    uint8_t buf[2 * LCD_READ_MAX];
    uint8_t n = args[4] > LCD_READ_MAX ? LCD_READ_MAX : args[4];
    uint8_t ok = lcd_idle() && lcd_box_ok(args);
    if (!ok) {
        n = 0;
    } else {
        lcd_area(args[0], args[1], args[2], args[3]);
        lcd_cmd(0x2E);              // memory read
        for (uint8_t i = 0; i < n; i++) {
            uint16_t v = LCD_RAM;
            buf[2 * i] = v >> 8;
            buf[2 * i + 1] = v;
        }
        lcd_cmd(0x00);              // nop: end the read
    }
    sendf("sp5ui_lcd_data ok=%c data=%*s", ok, 2 * n, buf);
}
DECL_COMMAND_FLAGS(command_sp5ui_lcd_read, HF_IN_SHUTDOWN,
                   "sp5ui_lcd_read x=%hu y=%hu w=%hu h=%hu count=%c");

/****************************************************************
 * Init
 ****************************************************************/
static void
boot_text(uint16_t y, uint16_t h, uint8_t font, uint16_t fg, const char *s)
{
    struct op *o = q_alloc();
    if (!o)
        return;
    o->type = OP_TEXT;
    o->x = 0; o->y = y; o->w = SCREEN_W; o->h = h;
    o->arg = font | (1 << 4);
    o->c1 = fg; o->bg = 0x0882;              // #0F1113
    uint8_t n = 0;
    while (s[n] && n < MAX_TEXT) {
        o->text[n] = s[n];
        n++;
    }
    o->len = n;
    q_push();
}

void
sp5ui_init(void)
{
    // clocks: AFIO, GPIOA..E, FSMC, SPI2
    RCC_APB2ENR |= (1 << 0) | (1 << 2) | (1 << 3) | (1 << 4) | (1 << 5)
        | (1 << 6);
    RCC_AHBENR |= (1 << 8);
    RCC_APB1ENR |= (1 << 14);

    pin_mode(SP5_GPIOD, 13, MODE_OUT_PP);    // backlight off until drawn
    backlight(0);
    static const uint8_t dpins[] = { 0, 1, 4, 5, 7, 8, 9, 10, 11, 14, 15 };
    for (uint8_t i = 0; i < sizeof(dpins); i++)
        pin_mode(SP5_GPIOD, dpins[i], MODE_AF_PP);
    for (uint8_t p = 7; p <= 15; p++)
        pin_mode(SP5_GPIOE, p, MODE_AF_PP);
    AFIO_MAPR2 |= (1 << 10);                 // FSMC_NADV not on PB7
    // EXTMOD: reads use BTR1, writes BWTR1
    FSMC_BTR1 = (LCD_READ_DATAST << 8) | LCD_READ_ADDSET;
    FSMC_BWTR1 = (LCD_WRITE_DATAST << 8) | LCD_WRITE_ADDSET;
    FSMC_BCR1 = (1 << 14) | (1 << 12) | (1 << 4) | (1 << 0);
    S.slice_us = SLICE_US;
    S.gap_us = GAP_US;

    // touch: CS PA7, SCK PB13, MISO PB14, MOSI PB15 on SPI2
    pin_mode(SP5_GPIOA, 7, MODE_OUT_PP);
    SP5_GPIOA->BSRR = 1 << 7;
    pin_mode(SP5_GPIOB, 13, MODE_AF_PP);
    pin_mode(SP5_GPIOB, 14, MODE_IN_FLOAT);
    pin_mode(SP5_GPIOB, 15, MODE_AF_PP);
    SPI2_CR1 = SPI2_ON | (TOUCH_PRESCALER << 3);
    S.t_shift = TOUCH_SHIFT;
    S.t_zmin = TOUCH_Z_MIN;
    S.t_cmd[0] = 0xB0;      // Z1
    S.t_cmd[1] = 0x90;      // this panel's X (XPT2046 "Y" channel)
    S.t_cmd[2] = 0xD0;

    // boot screen, drawn once the panel is up
    struct op *o = q_alloc();
    o->type = OP_RECT;
    o->x = 0; o->y = 0; o->w = SCREEN_W; o->h = SCREEN_H;
    o->arg = 0; o->split = SCREEN_W;
    o->c1 = o->c2 = o->bg = 0x0882;
    q_push();
    boot_text(128, 36, 2, 0xF79E, "Sapphire Plus");
    boot_text(166, 24, 0, 0x8C93, "Connecting to Klipper\x7f");
    S.backlight_pending = 1;
}
DECL_INIT(sp5ui_init);
