# sp5ui

**A modern touch interface for the stock 3.5" screen of MKS Robin Nano V1.x printers, running
on official Klipper. No Klipper fork needed.**

Printers like the Two Trees Sapphire Plus / Sapphire Pro ship with an MKS Robin Nano V1.x board
and an MKS Robin TFT35 touchscreen. Once the printer runs Klipper, that screen usually goes dark:
it is wired to the printer board, not to the Raspberry Pi, so KlipperScreen can't use it.
sp5ui brings it back as a dark, Bambu-style touch UI:

![Every sp5ui screen](mockups/all_screens.png)

- **Home:** nozzle and bed temperatures, Preheat, Home, Level, More.
- **Printing:** progress, time left, layer, Pause / Resume / Stop (with a confirm step), and
  Tune for speed, flow, fan and Z offset.
- **Move:** tap an arrow for one step, or **hold it to keep moving until you let go**.
- **Filament** (heat, extrude, retract), **Preheat** presets, and **Info** (IP address,
  versions, board load, screen timing).
- **Wi-Fi:** see the connection, pick a network and type its password on the screen.
- An error screen with restart buttons, screen sleep, and touch calibration on the screen.

Your Klipper stays the official one and keeps updating from Mainsail or Fluidd like before.
sp5ui is a small add-on: a screen driver compiled into the board firmware, and a Klipper module
on the Pi.

## Contents

- [Compatibility](#compatibility)
- [How it stays out of the way of printing](#how-it-stays-out-of-the-way-of-printing)
- [Installation](#installation)
- [Updating](#updating)
- [Configuration](#configuration)
- [G-code commands](#g-code-commands)
- [Hold to move](#hold-to-move)
- [Wi-Fi](#wi-fi)
- [Uninstalling](#uninstalling)
- [Development](#development)
- [Related projects](#related-projects)
- [Credits and license](#credits-and-license)

## Compatibility

| | |
|---|---|
| **Tested on** | Two Trees Sapphire Plus (SP5) v1: MKS Robin Nano v1.2 + MKS Robin TFT35, Klipper v0.14, MainsailOS (Debian 13), Raspberry Pi 4 |
| **Should work, untested** | Other printers with an MKS Robin Nano **V1.1 / V1.2** (STM32F103VE) and the 3.5" **MKS Robin TFT35** (ILI9488 + XPT2046) on the board's 28 KiB bootloader, for example the Sapphire Pro or the Flying Bear Ghost 5. Reports welcome. |
| **Not supported** | Robin Nano **V1.3 / S / V2 / V3** (STM32F407 and other F4 chips), 2.4" and 2.8" screens, and the MKS TFT35 V1.0 that plugs into the EXP headers |

The screen pins are fixed to the Robin Nano V1.x wiring (the same as Marlin's
`MKS_ROBIN_NANO`): LCD on FSMC, backlight on PD13, touch on SPI2. If your board and screen
match that, the firmware side is the same for every printer. Touch calibration, the Level
G-code and presets are set per printer in `printer.cfg`.

## How it stays out of the way of printing

Printing always has priority over the screen:

- The Pi decides what to show and sends small draw commands (a rounded rectangle, a line of
  text). The board only draws them, and only what changed is redrawn. A temperature tick is
  one small text box.
- Drawing runs in Klipper's lowest-priority board task, in short slices with a pause after
  each one so Klipper's own work always gets in. While a print is running (or paused) a slice
  is at most **0.2 ms, then 0.1 ms off**. With no print running, slices grow to 1 ms so menus
  draw faster.
- Step pulses come from timer interrupts, which sp5ui never disables or delays.
- Screen commands go to the board at Klipper's "background" priority, so motion commands are
  always sent first.
- The board measures its own longest drawing step and how busy the screen keeps it.
  `SCREEN_STATS` in the console, or More → Info on the screen, shows them at any time.
- If the board firmware doesn't have the driver (for example after flashing plain Klipper),
  the Pi module turns itself off and Klipper runs normally.

Measured on the SP5: a full screen redraw takes 69-110 ms when idle and 94-128 ms at print
pacing, and the longest single drawing step during a print was 0.24 ms.

## Installation

You need SSH access to the Pi and about 15 minutes. The printer's board must already run
Klipper (the usual Robin Nano V1.x setup: STM32F103, 28 KiB bootloader, USART3, 250000 baud).

> Before you start, keep a copy of your `printer.cfg` and of the `Robin_nano35.bin` you
> flashed last, so you can go back.

**1. Get sp5ui and the ARM compiler.** On the Pi:

```bash
sudo apt install gcc-arm-none-eabi binutils-arm-none-eabi libnewlib-arm-none-eabi
```

```bash
git clone https://github.com/randomodbuild/sp5ui.git ~/sp5ui
```

**2. Build the board firmware.** This copies your `~/klipper` (whatever version it is on)
into a throwaway folder, adds the screen driver, and builds `Robin_nano35.bin`. Your
`~/klipper` is never changed.

```bash
~/sp5ui/build-firmware.sh
```

**3. Flash it.** Either over USB, without touching the board's microSD card, using Klipper's
own tool (find your serial port with `ls /dev/serial/by-id/`):

```bash
sudo systemctl stop klipper
~/klipper/scripts/flash-sdcard.sh -f ~/sp5ui/build/klipper/out/klipper.bin \
    -d ~/sp5ui/build/klipper/out/klipper.dict \
    /dev/serial/by-id/usb-1a86_USB_Serial-if00-port0 mks-robin-v12
sudo systemctl start klipper
```

or copy `~/printer_data/config/sp5ui-firmware/Robin_nano35.bin` to the microSD card by hand
(Mainsail can download it under Machine). Then **power-cycle the printer**: the Robin Nano
bootloader only installs new firmware at power-on.

**4. Link the Klipper module.** This symlinks it into `~/klipper/klippy/extras` and hides the
link from git, so Klipper updates keep working:

```bash
~/sp5ui/install-host-module.sh
```

Klipper will now report its version with `-dirty` added (and `Untracked files:
klippy/extras/sp5ui` in `klippy.log`). That's expected: Klipper marks every add-on module this
way so bug reports show it. Mainsail's update manager still sees a clean Klipper and updates
normally.

**5. Add `[sp5ui]` to `printer.cfg`.** Also remove (or comment out) anything that uses the
screen's pins. Many Robin Nano configs hold the screen off like this:

```ini
#[static_digital_output reset_display]
#pins: !PC6, !PD13
```

A starting `[sp5ui]` section (every option is listed under [Configuration](#configuration)):

```ini
[sp5ui]
presets: PLA 200 60, PETG 240 80, ABS 250 100
home_gcode: G28
# what the Level button runs: change it for your printer
level_gcode:
    G28
    Z_TILT_ADJUST
    G28 Z
```

**6. Restart and calibrate.** Restart the Klipper *service* (Mainsail power menu → Klipper,
or `sudo systemctl restart klipper`), and the screen lights up. Then, in the console:

- `SCREEN_CALIBRATE`: tap the five targets on the screen, then run `SAVE_CONFIG`.
- Optional: `SCREEN_LCD_CHECK`, then `SAVE_CONFIG`. This finds the fastest screen bus timing
  your panel handles reliably, which makes redraws faster.

**7. Optional, Wi-Fi from the screen:** see [Wi-Fi](#wi-fi).

## Updating

- **Klipper updates:** install them from Mainsail/Fluidd as usual; the module link survives.
  When Klipper then says the MCU firmware is outdated, or the board stops connecting after an
  update, run `~/sp5ui/build-firmware.sh` again and repeat step 3.
- **sp5ui updates:** `git -C ~/sp5ui pull`, then restart the Klipper service. If the update
  touched `src/`, rebuild and flash the firmware too (steps 2-3).

To see sp5ui updates in Mainsail's or Fluidd's update manager, add this to `moonraker.conf`:

```ini
[update_manager sp5ui]
type: git_repo
path: ~/sp5ui
origin: https://github.com/randomodbuild/sp5ui.git
primary_branch: main
managed_services: klipper
```

## Configuration

All options go in `[sp5ui]` in `printer.cfg`. After changing them, run `RESTART`. After
changing the Python code itself, restart the Klipper service instead: `RESTART` doesn't reload
Python modules.

| Option | Default | What it does |
|---|---|---|
| `screen_timeout` | `600` | Seconds without a touch before the screen sleeps (never while printing). `0` = never |
| `clock_24h` | `False` | 24-hour clock on the screen |
| `presets` | `PLA 200 60, PETG 240 80, ABS 250 100` | Preheat presets: name, nozzle °C, bed °C |
| `home_gcode` | `G28` | What the Home button runs |
| `level_gcode` | `G28` / `Z_TILT_ADJUST` / `G28 Z` | What the Level button runs. **Change it** if your printer has no `[z_tilt]` (for example to `BED_MESH_CALIBRATE`) |
| `touch_x_min`, `touch_x_max`, `touch_y_min`, `touch_y_max` | `150`, `1850`, `220`, `1830` | Touch calibration, set by `SCREEN_CALIBRATE` |
| `touch_flip_x`, `touch_flip_y`, `touch_swap_xy` | `False`, `True`, `False` | Touch orientation, set by `SCREEN_CALIBRATE` |
| `touch_spi_prescaler` | `6` | Touch chip bus speed, 36 MHz / 2^(n+1). Faster settings made the TFT35's touch read wrong |
| `touch_shift`, `touch_z_min` | `4`, `40` | Where the reading sits in the raw bits, and the pressure that counts as a touch |
| `lcd_write_addset`, `lcd_write_datast` | `15`, `15` | Screen bus write timing in 72 MHz cycles (smaller is faster). `SCREEN_LCD_CHECK` finds safe values |
| `idle_slice_us` | `1000` | Drawing slice when no print is running (50-1000). During a print it is always 200 |
| `jog_mode` | `smooth` | Hold to move: `smooth` streams short moves without slowing between them; `pulse` sends one short move at a time (fallback) |
| `jog_quick_stop` | `True` | Shorten Klipper's motion buffer while a hold-to-move runs, so the head stops ~0.3 s after release instead of ~0.9 s (see [Hold to move](#hold-to-move)) |
| `mcu` | `mcu` | Which MCU the screen is connected to |

## G-code commands

| Command | What it does |
|---|---|
| `SCREEN_STATS` | Board timing report: longest drawing step, screen busy share, dropped commands, last full redraw time |
| `SCREEN_CALIBRATE [TIMEOUT=]` | Five targets to tap; sets and checks the touch calibration. `SAVE_CONFIG` keeps it |
| `SCREEN_LCD_CHECK [ROUNDS=20] [APPLY=1]` | Writes test patterns to a hidden corner of the screen at faster and faster bus timings, reads them back, and picks the fastest that passed, with a 1.5× safety margin. `APPLY=0` only reports. `SAVE_CONFIG` keeps it |
| `SCREEN_LCD_TIMING ADDSET= DATAST=` | Set the screen bus timing by hand, live |
| `SCREEN_LCD_READ X= Y= W= H= COUNT=` | Print raw pixel words read back from the screen |
| `SCREEN_PAGE PAGE=` | Show a page: `home`, `print`, `tune`, `preheat`, `more`, `move`, `filament`, `info`, `wifi`, `wifi_list` |
| `SCREEN_POWER STATE=ON\|OFF` | Wake the screen or put it to sleep |
| `SCREEN_TEST SECONDS=30` | Stress test: flips through every page nonstop and logs board timing to `klippy.log` |
| `SCREEN_TOUCH_DUMP COUNT=5` | Print the raw bits the touch chip returns |
| `SCREEN_TOUCH_SETUP PRESCALER= SHIFT= ZMIN= CMD_Z= CMD_X= CMD_Y=` | Change how the touch chip is read, live, without reflashing |
| `SCREEN_JOG_TEST AXIS=X DIR=1 HOLD=1.0 [MODE=]` | **Moves the printer** as if an arrow were held for `HOLD` seconds, and reports start delay, coast after release, top speed and any stops. The axis must be homed |

Every tap is logged in `klippy.log` as `sp5ui: touch raw=... -> (x,y) widget`.

## Hold to move

On the Move page, holding an arrow (or Z up/down) for 0.25 s starts a continuous move. XY
starts at 10 mm/s and speeds up to 40 mm/s after 0.5-2 s; Z moves at 3-6 mm/s. It stops when
you let go, when your finger slides off the button, or if the screen stops reporting the touch
for 0.3 s. It only works when nothing is printing, the axis is homed and no other G-code is
running. Moves stay inside the axis limits from `printer.cfg`, and Z never goes below 1 mm this
way.

Klipper can't cancel motion it has already queued, and stock Klipper keeps about 0.7 s queued
while moving continuously (with less, it slows to a stop). That alone would make the head
coast almost a second after you let go. So while a hold runs, and only then, sp5ui shortens
two Klipper timing settings: step generation lead 0.7 → 0.2 s, and start delay 0.25 → 0.1 s.
It puts them back the moment you let go, on any error, and on shutdown. Klipper's own planner
still plans every move and the final slow-down. A print can't start meanwhile, because the jog
holds the G-code lock. If a future Klipper renames these internals, sp5ui leaves them alone and
falls back to stock timing (`jog_quick_stop: False` does that on purpose).

Measured on the SP5 with `SCREEN_JOG_TEST`: motion starts 0.10 s after the hold is recognised,
there are no slowdowns while held, and the head stops 0.31 s after release (12 mm at 40 mm/s,
3 mm at the 10 mm/s starting speed). With stock timing it coasted 0.9-1.1 s (35 mm).

## Wi-Fi

More → Wi-Fi shows the network, signal strength and IP address. Networks lists what is nearby;
tap one and type its password (8 to 63 characters; the eye button shows what you typed).

Viewing works out of the box (it uses NetworkManager's `nmcli`, as on MainsailOS and Raspberry
Pi OS). Joining a network needs a one-time permission, because NetworkManager only lets
logged-in desktop users change Wi-Fi and Klipper is a background service. Over SSH, run:

```bash
~/sp5ui/install-wifi-permission.sh
```

It asks for your sudo password and installs `/etc/polkit-1/rules.d/50-sp5ui-wifi.rules`. That
rule lets programs running as the Klipper user (normally `pi`: Klipper, Moonraker, your SSH
sessions) scan for networks and add, change or switch network connections without a password.
Nothing else changes. Undo it with `~/sp5ui/install-wifi-permission.sh --remove`.

When you join a network, the new connection is kept only if it connects within 45 s. Otherwise
it is deleted and the previous network comes back. The password goes only to NetworkManager
(which stores it in a root-only file, as usual) and is never logged. WEP and enterprise
(802.1X) networks can't be joined from the screen.

## Uninstalling

1. Flash plain Klipper firmware: the `Robin_nano35.bin` you kept, or build one in `~/klipper`
   with `make menuconfig` (STM32F103, 28 KiB bootloader, 8 MHz crystal, USART3, 250000 baud),
   then `make` and `./scripts/update_mks_robin.py out/klipper.bin out/Robin_nano35.bin`.
   Power-cycle.
2. Remove `[sp5ui]` from `printer.cfg`, and put back anything you commented out in step 5.
3. Remove the module link with `rm ~/klipper/klippy/extras/sp5ui`, and delete the
   `klippy/extras/sp5ui` line from `~/klipper/.git/info/exclude`.
4. If you installed the Wi-Fi permission: `~/sp5ui/install-wifi-permission.sh --remove`.
5. `rm -rf ~/sp5ui ~/printer_data/config/sp5ui-firmware`, remove the `[update_manager sp5ui]`
   section from `moonraker.conf` if you added it, and restart the Klipper service.

## Development

```
src/sp5ui.c                 board side: time-sliced renderer, touch reader, LCD bus test
src/sp5ui_assets.h          fonts (Inter) and icons (Material Icons) as 4-bit bitmaps, generated
klippy/sp5ui/               Pi side, the [sp5ui] Klipper module:
  __init__.py                 config, G-code commands, board link, Klipper status
  ui.py                       screens, layout, touch handling, incremental redraw
  gfx.py, metrics.py          drawing helpers and generated font metrics
  jog.py                      hold to move, and the temporary Klipper buffer tuning
  wifi.py                     nmcli wrapper (status, scan, join with rollback)
  calib.py                    touch calibration math
build-firmware.sh           builds Robin_nano35.bin from official Klipper + the driver
install-host-module.sh      links the module into ~/klipper/klippy/extras
install-wifi-permission.sh  the optional polkit rule
firmware.config             board settings for the build
tools/                      asset generator, screen simulator, mockups and tests
fonts/                      Inter (SIL OFL 1.1) and Material Icons (Apache 2.0), with licenses
```

The build patches three things in its throwaway Klipper copy. It adds `sp5ui.c` to the board
Makefile. It sets the flash size to the real 512 KiB of the STM32F103VE (Klipper assumes 64 KiB
for every F103, and the fonts need more). And it sets the RAM size to 48 KiB (the chip has
64 KiB; Klipper assumes 20 KiB), which keeps the board's move queue at Klipper's full 1024
entries next to the driver's variables.

Everything can be tested on a computer, without a printer. You need Python 3 with Pillow and a
C compiler:

```bash
tools/check.sh                      # all offline tests
python3 tools/mockups.py mockups    # regenerate the screen previews in mockups/
python3 tools/gen_assets.py         # after changing fonts or icons
```

`tools/check.sh` runs the Pi module against fake Klipper objects (`test_host.py`), checks that
redrawing only what changed always matches a full redraw (`test_ui_redraw.py`), and compiles
the real firmware C code on your computer to test touch reading (`test_touch.c`) and to compare
its drawing pixel by pixel with the Python simulator (`test_firmware_render.py`). GitHub
Actions runs the same tests, and builds the firmware against official Klipper, on every push.

The repo is set up for [Claude Code](https://claude.com/claude-code): `CLAUDE.md` describes the
architecture, the rules that keep printing safe, and the test and deploy steps, and
`.claude/skills/` has `/check` and `/deploy-to-printer`. Put details of your own printer (IP
address, SSH user, serial port) in `CLAUDE.local.md`, which git ignores.

## Related projects

Other people have worked on the same problem for other boards and screens. They are worth
knowing about:

- [arybashov/fbg5-native-panel](https://github.com/arybashov/fbg5-native-panel): a native panel
  for the Flying Bear Ghost 5 (also a Robin Nano V1.2 with a 480×320 screen), with a firmware
  FSMC driver, Klipper extras and a panel service; focused on filament handling, docs in
  Russian.
- [Aregus393/FB5-klipperscreen-for-native-display](https://github.com/Aregus393/FB5-klipperscreen-for-native-display):
  mirrors KlipperScreen onto the Ghost 5's screen over a fast serial link, with custom firmware.
- [dqkhanh2000/kp3s-klipper-tft](https://github.com/dqkhanh2000/kp3s-klipper-tft): a Klipper
  screen UI for the Kingroon KP3S Pro's MKS TFT24 (ST7789V, 320×240), with the same
  board-driver + Klipper-module split.
- [Mrjansen5/neptune2s-klipper-touchscreen](https://github.com/Mrjansen5/neptune2s-klipper-touchscreen):
  touch screen pages for the Elegoo Neptune 2S (ZNP Robin Nano V1.3, STM32F407).
- [adrianeb2015/klipper.on.hellbot.magna.2.300](https://github.com/adrianeb2015/klipper.on.hellbot.magna.2.300):
  a Klipper fork with a six-button driver for the same screen. It first worked out the panel
  init sequence and the FSMC and touch wiring.
- [rodpl/klipper-sapphire-tft](https://github.com/rodpl/klipper-sapphire-tft): a planned
  approach for the same Sapphire printers, through register access from stock Klipper firmware
  (no code published yet).

## Credits and license

- The panel init sequence, FSMC wiring and touch wiring were first worked out in the
  `[hbtft_buttons]` driver of adrianeb2015's Klipper fork (linked above); its JTAG pin fix
  carries over here.
- Built on [Klipper](https://github.com/Klipper3d/klipper) by Kevin O'Connor and contributors.
- Fonts: [Inter](https://rsms.me/inter/) (SIL Open Font License 1.1). Icons:
  [Material Icons](https://github.com/google/material-design-icons) (Apache License 2.0).
  Both licenses are in `fonts/`.
- Developed with [Claude Code](https://claude.com/claude-code).

sp5ui is licensed under the [GNU GPLv3](LICENSE), like Klipper, since its driver is compiled
into Klipper's firmware.

Not affiliated with Two Trees, Makerbase (MKS), Flying Bear or the Klipper project. Flashing
firmware is at your own risk; keep your previous firmware file so you can go back.
