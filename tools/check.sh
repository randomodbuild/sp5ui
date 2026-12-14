#!/bin/sh
# Run every offline test: the Pi module against fake Klipper objects, the
# incremental-vs-full redraw check, and the real firmware C code (touch
# reading, and drawing compared pixel by pixel with the simulator).
# Needs python3 with Pillow and a C compiler (cc). No printer required.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
set -e
cd "$(dirname "$0")/.."
BIN=$(mktemp -d)
trap 'rm -rf "$BIN"' EXIT
CC=${CC:-cc}
fail=0
step() {
    name=$1; shift
    if "$@" > "$BIN/log" 2>&1; then
        echo "ok    $name"
    else
        echo "FAIL  $name"; grep -E "FAIL|Error|error" "$BIN/log" | head -20
        fail=1
    fi
}
step "Pi module (tools/test_host.py)" python3 tools/test_host.py
step "redraws (tools/test_ui_redraw.py)" python3 tools/test_ui_redraw.py
step "build test_touch" $CC -O2 -Wall -Itools/teststub -o "$BIN/test_touch" tools/test_touch.c
step "firmware touch (tools/test_touch.c)" "$BIN/test_touch"
step "build test_render" $CC -O2 -Wall -Itools/teststub -o "$BIN/test_render" tools/test_render.c
step "firmware drawing (tools/test_firmware_render.py)" python3 tools/test_firmware_render.py "$BIN/test_render"
[ $fail = 0 ] && echo "All tests passed." || echo "Some tests failed."
exit $fail
