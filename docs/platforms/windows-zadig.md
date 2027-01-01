# Windows setup — bind WinUSB to `296b:0001` with Zadig

> ⚠️ **Verification status: code implemented, NOT verified on a real camera.**
> The Linux route (BOOT USB → write MAIN) is verified on real hardware. The
> Windows route uses the same protocol and the same code, but nobody has
> completed a real rescue on Windows yet. If it fails, use a Linux machine
> and/or ask for help with the troubleshooting card.

## ⚠️ Red warning — read before clicking anything

Zadig replaces a device driver. If you pick the wrong entry you will replace the
driver of **your mouse, keyboard or another working device**.

- Only bind **`296b:0001` / `XACTI DSC (for BOOT)`** — device instance path
  `USB\VID_296B&PID_0001`.
- **Never** select a mouse, keyboard, hub, webcam, or any other device.
- A yellow exclamation mark with Code 28 on `XACTI DSC (for BOOT)` in Device
  Manager is **normal** — it only means no driver is bound yet.

## 1. Put the camera into BOOT USB mode

1. Turn the power switch to **ON**.
2. Press and hold the **▷** and **○** buttons on the back of the camera.
3. Insert a fully charged battery while holding both buttons.
4. Keep holding for 1–2 seconds, then release.

A black screen with no LED is **normal**. Connect the USB cable.

## 2. Confirm Windows sees the device

Open Device Manager (right-click the Start menu → **Device Manager**). Look
under **Other devices** (or **Universal Serial Bus controllers**) for
`XACTI DSC (for BOOT)`, or an unknown device `USB\VID_296B&PID_0001`.

- Found, with a yellow mark → continue, Zadig will bind WinUSB.
- Nothing at all → repeat step 1 with another charged battery. If `296b:0001`
  still never appears, the BOOT partition itself is broken: software cannot
  rescue it, the camera needs service.

## 3. Download and start Zadig

1. Download from the official site `https://zadig.akeo.ie/` (single `Zadig-*.exe`).
2. Right-click the exe → **Run as administrator** (UAC prompt → Yes).

## 4. Point Zadig at the right device

1. Menu **Options** → tick **List All Devices**. Without this, the camera is
   hidden.
2. In the big drop-down list at the top, select exactly
   **`XACTI DSC (for BOOT)`** and check the USB ID line under it reads
   **`296B 0001`**. If the ID shows anything else, you have selected the wrong
   entry — stop, re-open the list, and pick again.
3. The target driver box to the right of the green arrow must read **`WinUSB`**
   (use the up/down arrows next to it to change it if needed).
4. Click **Replace Driver** (older versions: **Install Driver**). Accept the
   driver-signing prompt.
5. Wait for "The driver was installed successfully". Close Zadig.

## 5. Verify

- Device Manager → the camera entry should now appear under
  **Universal Serial Bus devices** as `XACTI DSC (for BOOT)` (or as a WinUSB
  device) **without** the yellow mark.
- Unplug and replug the cable, or power-cycle and re-enter BOOT mode, so the
  new driver binding takes effect.
- Then run `python m1_rescue.py doctor` from the extracted folder. It should
  report the device as enumerated and openable.

## If you bound WinUSB to the wrong device

Symptoms: the mouse/keyboard stops working, or a device shows "This device
cannot start (Code 10)".

1. Open Device Manager (if the mouse is dead, use keyboard: `Win` → type
   `devmgmt.msc` → Enter).
2. Find the affected device, right-click → **Properties** → **Driver** tab →
   **Roll Back Driver** (preferred). If that is greyed out, use
   **Uninstall Device** and tick **Attempt to remove the driver for this device**.
3. Unplug and replug the device (or reboot). Windows re-installs the original
   driver automatically.
4. Then repeat Zadig, this time selecting only `296b:0001`.

## SmartScreen and antivirus notes

- The release is a plain zip with `.bat` launchers and a `.py` file, unsigned.
  SmartScreen may show "Windows protected your PC" for the launcher:
  click **More info** → **Run anyway** only if you downloaded the zip from the
  official GitHub release page and the SHA-256 in `SHA256SUMS.txt` matches.
- If your browser or archiver blocks `.bat` extraction, extract the whole zip
  first (right-click → **Extract All**) instead of running it from inside the
  archive viewer.
- Python is not required if the package contains `runtime\python.exe`
  (embeddable runtime). Otherwise install Python 3.10+ from `https://www.python.org/downloads/windows/`
  and tick **Add python.exe to PATH** on the first installer screen.

## Rules that never change on Windows

- Only write **MAIN**. The tool has no code path for BOOT (`0x66`) or IPL (`0x64`).
- The firmware must be exactly 11,704,832 bytes with SHA-256
  `92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4`.
- Do not run the tool as administrator "just in case"; it is not needed and
  hides permission problems that the tool is designed to report (exit code 5).
