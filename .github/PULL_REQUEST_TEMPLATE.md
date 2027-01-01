## What changed

<!-- One or two sentences. Which file(s)? -->

## Checklist

- [ ] If `README.md` changed, `README.zh-CN.md` was updated too (and vice versa). Both files stay in sync.
- [ ] If a sub-command, parameter or exit code changed, `docs/cli.md`, both READMEs and `m1_rescue.py` agree.
- [ ] `python -I tools/check_docs_sync.py` passes locally (exit code 0).
- [ ] `python -I -m unittest discover -s tests -p "test_*.py"` passes locally (offline, no camera).
- [ ] No firmware, proprietary image (`BOOT.BIN`, `firmware.bin`, any `*.bin`) or `_extract/` file is added.
- [ ] No personal absolute paths (`/home/...`, `C:\Users\...`, or a private analysis-directory marker) were introduced in any text file.
- [ ] Nothing new writes to BOOT (`0x66`) or IPL (`0x64`), and no automatic flashing path was added.

## How was this tested?

<!-- Offline only? Real camera on Linux? Which OS? Do not attach firmware files. -->
