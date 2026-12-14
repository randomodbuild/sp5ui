#!/bin/bash
# Link the [sp5ui] Klipper module into ~/klipper/klippy/extras and hide it
# from git, so Mainsail/Moonraker still sees a clean Klipper install and
# updates keep working. Safe to re-run (e.g. after a Klipper reinstall).
set -euo pipefail
ADDON="$(cd "$(dirname "$0")" && pwd)"
KLIPPER="${KLIPPER:-$HOME/klipper}"
EXCL="$KLIPPER/.git/info/exclude"

ln -sfn "$ADDON/klippy/sp5ui" "$KLIPPER/klippy/extras/sp5ui"
grep -qxF 'klippy/extras/sp5ui' "$EXCL" || echo 'klippy/extras/sp5ui' >> "$EXCL"

echo "Linked $KLIPPER/klippy/extras/sp5ui -> $ADDON/klippy/sp5ui"
echo "git status of $KLIPPER (should print nothing):"
git -C "$KLIPPER" status --porcelain
