# Linux setup — udev rule and permissions

> ✅ **Verification status:** the Linux route (BOOT USB `296b:0001` → write MAIN
> with the official `3.2-cn` firmware) is **verified on real hardware**. The new
> guided console and state machine pass offline fake-device tests; on your first
> run still follow the on-screen prompts.

## Why a rule is needed

The device node `/dev/bus/usb/BBB/DDD` is owned by `root:root` with mode `0664`,
so a normal user cannot open the device (the tool exits `5`). No kernel driver
is bound to interface `1.0`, so libusb can claim it directly — only permissions
are missing.

**Never run `m1_rescue.py` with `sudo`.** Install one udev rule once instead.

| Item | Value |
|---|---|
| System | Linux |
| Window | Terminal |
| Folder | the extracted release folder (contains `99-xacti-296b.rules`) |
| Permission | admin password **only** for the two `sudo` commands below |

## 1. Install the rule

```bash
sudo install -m 0644 99-xacti-296b.rules /etc/udev/rules.d/99-xacti-296b.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
```

The rule itself is one line:

```text
SUBSYSTEM=="usb", ATTR{idVendor}=="296b", ATTR{idProduct}=="0001", MODE="0666"
```

## 2. Re-enter BOOT mode

Unplug the cable, power-cycle the camera and put it back into BOOT USB mode
(power switch ON → hold **▷** and **○** → insert a charged battery → keep
holding 1–2 s → release). The rule applies to newly plugged devices.

## 3. Verify permissions

```bash
lsusb -d 296b:0001
ls -l /dev/bus/usb/*/   # find the node whose lsusb entry is 296b:0001
```

The node should now show `crw-rw-rw-` (mode `0666`). Then:

```bash
python3 m1_rescue.py doctor
```

`doctor` should report the device as enumerated and openable. If you still get
exit code `5`, re-check that the rule file name ends in `.rules`, that
`udevadm trigger` ran, and that you re-plugged the camera afterwards.

## Temporary alternative (lost on replug)

```bash
sudo chmod 0666 /dev/bus/usb/BBB/DDD
```

Use the real bus/device numbers from `lsusb`. This is a one-off and must be
repeated after every replug or BOOT re-entry; the udev rule is the durable fix.

## Uninstall the rule

```bash
sudo rm /etc/udev/rules.d/99-xacti-296b.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
```

## Dependencies

- Python 3.8+ and `pyusb`: `python3 -m pip install pyusb`
  (optionally `libusb-package`, which ships its own `libusb-1.0`).
- The system needs `libusb-1.0.so.0`. On Debian/Ubuntu:
  `sudo apt install libusb-1.0-0`; Fedora: `sudo dnf install libusb1`;
  Arch: `sudo pacman -S libusb`.
- The releaser ships `wheels/` for offline installs; the launcher `start-rescue.sh`
  prefers system libusb and falls back to `libusb_package`.

## Rules that never change on Linux

- Never `sudo python3 m1_rescue.py ...`.
- Only MAIN is written; BOOT (`0x66`) and IPL (`0x64`) have no code path.
- Firmware must be exactly 11,704,832 bytes, SHA-256
  `92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4`.
