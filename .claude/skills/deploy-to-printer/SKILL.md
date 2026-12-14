---
name: deploy-to-printer
description: Copy sp5ui changes to the real printer's Raspberry Pi, restart Klipper, and (for firmware changes) rebuild and flash the board. Only when the user asks to deploy or test on the printer.
disable-model-invocation: true
---

# Deploy sp5ui to the printer

The printer's address, SSH key, folder and serial port are in `CLAUDE.local.md`. If that file
doesn't exist, ask the user for them; never guess an address.

1. Run `tools/check.sh` first. Don't deploy failing code.
2. Ask before doing anything that interrupts the printer: check it is not printing
   (`curl -s http://localhost:7125/printer/objects/query?print_stats` on the Pi, `state` must
   not be `printing` or `paused`). Restarting Klipper during a print ruins it.
3. Copy the files with the rsync command from `CLAUDE.local.md` (never `--delete`; it must
   not copy `.git`, `build`, `mockups` or `CLAUDE.local.md`).
4. **Host-only change** (`klippy/sp5ui/`): restart the Klipper service through Moonraker
   (`/machine/services/restart?service=klipper`). `RESTART` does not reload Python.
5. **Firmware change** (`src/`, `firmware.config`, `build-firmware.sh`, assets):
   1. run `build-firmware.sh` on the Pi;
   2. stop the Klipper service, run `flash-sdcard.sh … mks-robin-v12`, start the service;
   3. ask the user to power-cycle the printer (the bootloader only flashes at power-on) and
      wait for them to say it's done;
   4. send `FIRMWARE_RESTART`.
6. Verify: wait until `/printer/info` says `ready`, then check `~/printer_data/logs/klippy.log`
   for `sp5ui` errors and tracebacks since the restart, run `SCREEN_STATS`, and ask the user to
   look at the screen.
7. Anything that moves the printer (`SCREEN_JOG_TEST`, homing) needs the user to confirm the
   bed is clear first, every time.
