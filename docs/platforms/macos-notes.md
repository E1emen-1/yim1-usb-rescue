# macOS notes

> ⚠️ **Verification status: code implemented, NOT verified on a real camera.**
> No rescue has been completed on macOS yet. The protocol and code are the same
> as the Linux route, which is verified on real hardware.

## libusb is the only system requirement

macOS needs **no Zadig** and **no driver binding**: the camera interface has no
kernel driver, so libusb claims it directly. That is also why macOS cannot read
the camera as a normal camera while it is in BOOT mode — it enumerates only as
`296b:0001 XACTI DSC (for BOOT)`.

Two equivalent ways to get libusb:

### Option A — Homebrew

```bash
brew install libusb
python3 -m pip install pyusb
```

### Option B — pip wheel (no Homebrew needed)

```bash
python3 -m pip install pyusb libusb-package
```

`m1_rescue.py` loads the backend in this order: system `libusb-1.0` first, then
the `libusb_package` fallback. Either option satisfies the tool.

| Item | Value |
|---|---|
| System | macOS |
| Window | Terminal (or the `.command` launcher, which opens one) |
| Folder | the extracted release folder |
| Permission | normal user; **no `sudo`, ever** |

## Start the guided console

```bash
bash start-rescue.sh
```

or double-click `start-rescue.command`. The launcher creates a local `.venv`,
installs `pyusb` (from bundled `wheels/` when present, otherwise via pip) and
then opens the browser console. The black terminal window is the rescue engine:
minimize it, never close it.

### Gatekeeper blocks the `.command` on first run

macOS quarantines scripts downloaded from the internet. Two ways out:

1. Right-click `start-rescue.command` → **Open** → **Open** again in the dialog.
2. Or open Terminal, `cd` into the folder and run `bash start-rescue.sh`.

`xattr -d com.apple.quarantine start-rescue.command` also works if you prefer
the command line. Only do this for a zip whose SHA-256 matches `SHA256SUMS.txt`
from the official release page.

## Check that the camera is seen

Camera in BOOT mode (power ON → hold **▷** and **○** → insert a charged battery
→ hold 1–2 s → release), cable connected, then:

- Apple menu → **About This Mac** → **System Information** → **USB**: the tree
  should contain `XACTI DSC (for BOOT)`.
- Then `python3 m1_rescue.py doctor` should report the device as enumerated.

Exit code `5` on macOS usually means libusb is missing (install one of the two
options above) or another process holds the device.

## Rules that never change on macOS

- Only MAIN is written; BOOT (`0x66`) and IPL (`0x64`) have no code path.
- Firmware must be exactly 11,704,832 bytes, SHA-256
  `92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4`.
- After the final packet the camera **powers itself off and USB detaches after
  roughly 240 seconds (order of 4 minutes)** — that is success, do not re-flash.
