#!/bin/bash
# Build Klipper MCU firmware for an MKS Robin Nano V1.x (STM32F103VE):
#   official Klipper (whatever ~/klipper is on) + the sp5ui screen driver.
# ~/klipper is never modified: the build happens in a throwaway clone.
#
# Run it after installing sp5ui and whenever Klipper says the MCU firmware
# is outdated. Then flash Robin_nano35.bin (see README) and power-cycle.
#
# Environment: KLIPPER (Klipper checkout, default ~/klipper), OUTDIR (where
# Robin_nano35.bin goes, default ~/printer_data/config/sp5ui-firmware).
set -euo pipefail

ADDON="$(cd "$(dirname "$0")" && pwd)"
KLIPPER="${KLIPPER:-$HOME/klipper}"
BUILD="$ADDON/build/klipper"
OUTDIR="${OUTDIR:-$HOME/printer_data/config/sp5ui-firmware}"

echo "== Cloning $KLIPPER ($(git -C "$KLIPPER" describe --tags)) into a build folder"
rm -rf "$ADDON/build"
git clone -q --shared "$KLIPPER" "$BUILD"
git -C "$BUILD" checkout -q "$(git -C "$KLIPPER" rev-parse HEAD)"

echo "== Adding the sp5ui screen driver"
cp "$ADDON/src/sp5ui.c" "$ADDON/src/sp5ui_assets.h" "$BUILD/src/stm32/"
printf '\n# Robin Nano stock TFT35 screen add-on (sp5ui)\nsrc-y += stm32/sp5ui.c\n' \
    >> "$BUILD/src/stm32/Makefile"

# Klipper assumes the small STM32F103x8 (64KiB flash, 20KiB RAM) for every
# F103. The Robin Nano's STM32F103VE has 512KiB flash / 64KiB RAM. The screen
# fonts need the flash; telling Klipper about 48KiB of the RAM keeps the MCU
# move queue at its full 1024 entries despite the driver's own variables
# (48KiB is also safe on the 256KiB/48KiB STM32F103VC some boards use).
sed -i '/^config FLASH_SIZE$/,/^$/ s/^    hex$/    hex\n    default 0x80000 if MACH_STM32F103 \&\& !MACH_STM32F103x6 # sp5ui: STM32F103VE/' \
    "$BUILD/src/stm32/Kconfig"
sed -i '/^config RAM_SIZE$/,/^$/ s/^    hex$/    hex\n    default 0xc000 if MACH_STM32F103 \&\& !MACH_STM32F103x6 # sp5ui: STM32F103VE/' \
    "$BUILD/src/stm32/Kconfig"

echo "== Building"
cp "$ADDON/firmware.config" "$BUILD/.config"
make -C "$BUILD" olddefconfig >/dev/null
grep -qx 'CONFIG_FLASH_SIZE=0x80000' "$BUILD/.config" \
    || { echo "ERROR: could not set the 512KiB flash size"; exit 1; }
grep -qx 'CONFIG_RAM_SIZE=0xc000' "$BUILD/.config" \
    || { echo "ERROR: could not set the 48KiB RAM size"; exit 1; }
make -C "$BUILD" -j"${JOBS:-4}"
arm-none-eabi-size "$BUILD/out/klipper.elf"
python3 "$BUILD/scripts/update_mks_robin.py" \
    "$BUILD/out/klipper.bin" "$BUILD/out/Robin_nano35.bin"

mkdir -p "$OUTDIR"
cp "$BUILD/out/Robin_nano35.bin" "$OUTDIR/Robin_nano35.bin"
echo "== Done: $OUTDIR/Robin_nano35.bin"
case "$OUTDIR" in
    "$HOME/printer_data/config/"*)
        echo "   (also downloadable in Mainsail: Machine > ${OUTDIR##*/})" ;;
esac
