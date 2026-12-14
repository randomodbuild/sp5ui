---
name: check
description: Run every offline sp5ui test (host module, incremental redraw, firmware C code vs. simulator) and, after UI changes, regenerate and review the screen mockups. Use before committing or after changing anything in klippy/sp5ui, src or tools.
---

# Check sp5ui

1. Run `tools/check.sh` from the repo root. It needs Python 3 with Pillow and a C compiler,
   and takes about 30 seconds. Every line must say `ok` and it must end with
   `All tests passed.`
2. If a step fails, rerun that step alone for the full output:
   - `python3 tools/test_host.py`
   - `python3 tools/test_ui_redraw.py` (on failure it writes `mockups/redraw_fail_*.png`
     showing the incremental and full redraw side by side; look at them)
   - the C tests: `cc -O2 -Wall -Itools/teststub -o /tmp/test_touch tools/test_touch.c && /tmp/test_touch`,
     and `cc -O2 -Wall -Itools/teststub -o /tmp/test_render tools/test_render.c && python3 tools/test_firmware_render.py /tmp/test_render`
3. If `klippy/sp5ui/ui.py`, `gfx.py` or the assets changed: run
   `python3 tools/mockups.py mockups`, read its output for any text it had to cut, and look at
   the PNGs of the screens you changed (`mockups/all_screens.png` shows them all).
4. Report what passed and failed. Don't call a failure flaky without rerunning it.
