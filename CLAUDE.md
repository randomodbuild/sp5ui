# sp5ui: notes for Claude Code

Touch UI for the stock MKS Robin TFT35 screen (480×320 ILI9488 on FSMC, XPT2046 touch on SPI2)
of MKS Robin Nano V1.x printers (STM32F103VE), running on **official, unmodified Klipper**.
User-facing docs are in `README.md`. Details of the maintainer's own printer (IP, SSH, serial
port) live in `CLAUDE.local.md`, which is gitignored. Never copy them into tracked files.

## Architecture

Two halves that talk over Klipper's normal MCU protocol:

- **Board firmware add-on:** `src/sp5ui.c` plus the generated `src/sp5ui_assets.h`.
  `build-firmware.sh` clones `~/klipper` into `build/klipper`, copies these into
  `src/stm32/`, appends them to the Makefile, raises `FLASH_SIZE` to 0x80000 and `RAM_SIZE` to
  0xC000 in Kconfig, and builds with `firmware.config`. It draws rounded rects and text from a
  queue in time slices and polls the touch chip.
- **Klipper host module:** `klippy/sp5ui/`, symlinked to `~/klipper/klippy/extras/sp5ui` by
  `install-host-module.sh` (hidden through `.git/info/exclude`).
  - `__init__.py`: config, G-code commands, MCU command setup, Klipper status polling, the
    hold-to-move driver, LCD timing check. It sends ops as `sp5ui_rect` / `sp5ui_text`.
  - `ui.py`: pages, layout, state diffing, touch hit-testing. **No Klipper imports**, so
    `tools/mockups.py` and the tests can run it on a laptop.
  - `gfx.py`: turns widgets into the two MCU op kinds; `metrics.py` is generated glyph data.
  - `jog.py`: hold-to-move logic and `BufferTune` (see the rules below).
  - `wifi.py`: nmcli wrapper. It runs in a worker thread; results come back through
    `reactor.register_async_callback`.
  - `calib.py`: five-point touch calibration math.

Flow: Klipper status → `ui.py` builds the page → `gfx` ops → only changed ops are sent → MCU
queue → renderer. Touch: MCU reports → calibration mapping → `ui.touch()` → G-code or a page
change.

## Rules that keep printing safe (do not break these)

The owner's requirement: the screen must never affect print quality or speed.

1. MCU drawing happens only in the time-sliced background task: at most 200 µs per slice with
   100 µs gaps while printing (`PRINT_PACE`), and at most `idle_slice_us` (≤1000) when idle.
   Never disable interrupts, never busy-wait past a slice, never touch timers or stepper code.
2. Host → MCU screen commands always use `BACKGROUND_PRIORITY_CLOCK`. Never block Klipper's
   reactor: anything slow (nmcli, file I/O) goes in a worker thread.
3. Never modify `~/klipper`. Firmware patches happen only in the throwaway `build/klipper`.
4. If the MCU firmware lacks the driver, the module disables itself and Klipper runs normally.
   Keep that path working.
5. `jog.BufferTune` is the only code that touches Klipper internals:
   `motion_queuing.BGFLUSH_SG_HIGH_TIME` / `BGFLUSH_SG_LOW_TIME`, `toolhead.BUFFER_TIME_START`
   and `motion_report.dtrapqs`. The values change only while a hold-to-move runs, and are
   restored on release, on error and on shutdown. If an attribute is missing (a Klipper
   update), fall back to stock timing; never crash.
6. Hold-to-move runs only when not printing, with the axis homed, while holding the G-code
   mutex, inside the axis limits, and never below Z = 1 mm.
7. Never log Wi-Fi passwords. They reach NetworkManager as an nmcli argument (briefly visible
   in the Pi's process list); don't add any other path for them.

## UI rules

- A text op carries at most `MAX_TEXT` = 36 bytes (it must match `SP5UI_MAX_TEXT` in
  `src/sp5ui.c`). `gfx.fit` cuts longer text with "…". Design layouts so normal text fits;
  `tools/mockups.py` prints any text it had to cut.
- Incremental redraw must always equal a full redraw. When a widget moves or disappears, clear
  its old box, and repaint anything overlapping a cleared or redrawn box.
  `tools/test_ui_redraw.py` enforces this. Run it after any layout change.
- Only glyphs in `metrics.py` exist: ASCII 32-126 plus `… ° · – × µ •`. Adding a glyph or icon
  means `tools/gen_assets.py`, which also changes the firmware (rebuild and flash).
- Colors are RGB565.

## Commands

```bash
tools/check.sh                      # all offline tests (~30 s): host module, redraw, firmware C code
python3 tools/mockups.py mockups    # regenerate mockups/*.png (look at them after UI changes)
python3 tools/gen_assets.py         # regenerate src/sp5ui_assets.h, klippy/sp5ui/metrics.py, tools/sim_assets.json
```

Needs Python 3 with Pillow and a C compiler. `build-firmware.sh` uses GNU sed and the ARM
toolchain, so it runs on the Pi or Linux (and in CI), not on macOS.

Don't hand-edit the generated files (`metrics.py`, `sp5ui_assets.h`, `sim_assets.json`).
`test_host.py` writes `mockups/test_*.png`; those are test output and are gitignored.

## Testing checklist

1. `tools/check.sh` passes.
2. After UI changes: regenerate the mockups and look at the changed screens.
3. On a printer (only when the owner asks): deploy, check `klippy.log` for `sp5ui` errors,
   run `SCREEN_STATS` (longest step should stay ≈200-250 µs while printing), and try the
   changed screens.

## Deploying to a printer

Use the `/deploy-to-printer` skill. In short:
- **Host-only changes** (`klippy/sp5ui/`): copy the files to the Pi, then restart the Klipper
  *service*. `RESTART` / `FIRMWARE_RESTART` don't reload Python modules.
- **Firmware changes** (`src/`, assets): run `build-firmware.sh` on the Pi, flash with
  `~/klipper/scripts/flash-sdcard.sh … mks-robin-v12` with the Klipper service stopped, then a
  human must **power-cycle** the printer (the Robin Nano bootloader only flashes at power-on),
  then `FIRMWARE_RESTART`.

## Gotchas

- **Before anything that moves the printer** (`SCREEN_JOG_TEST`, homing, jogging, test prints),
  ask the human to confirm the bed is clear, every time.
- Klipper 0.14 renamed the trapq dict to `motion_report.dtrapqs`.
- Touch reads need `touch_spi_prescaler` ≥ 6 on the TFT35; faster makes every tap read as the
  bottom-right corner.
- LCD reads use slow fixed timings; only write timings are tunable (`SCREEN_LCD_CHECK`).
- `SAVE_CONFIG` writes `lcd_write_*` and `touch_*` into the `#*#` block of `printer.cfg`.
- Joining Wi-Fi needs the polkit rule from `install-wifi-permission.sh`, which the human
  installs with sudo. Don't run sudo for them.
