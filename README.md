[English](README.md) | [简体中文](README.zh-CN.md)

# Xiaoyi M1 USB Rescue

A bricked Xiaoyi M1 (shutter dead, black screen, no LED) can usually still enter its
built-in **BOOT USB mode**, where it enumerates as `296b:0001` `XACTI DSC (for BOOT)`.
This tool writes the official **3.2-cn** firmware back to **MAIN** over that channel.
SoC is the Xacti EV9x; the write goes through hostcomm mode=1, and only MAIN is touched.
**The Linux route is verified on a real camera. Windows and macOS builds are code-complete
but untested on hardware.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.8+](https://img.shields.io/badge/Python-3.8%2B-blue.svg)](https://www.python.org/downloads/)
[![Linux tested](https://img.shields.io/badge/Linux-tested%20on%20hardware-brightgreen.svg)](#supported--verified-platforms)
[![Windows macOS untested](https://img.shields.io/badge/Windows%20%2F%20macOS-untested%20on%20hardware-yellow.svg)](#supported--verified-platforms)

> This project belongs to the GitHub account `E1emen-1`:
> <https://github.com/E1emen-1/yim1-usb-rescue>. If you fork it to your own
> account, replace the owner in every link.

> **Credits & references**: This tool evolved from the BOOT USB rescue suite and reverse-engineering notes, and also references the rescue walkthrough document and minimal reference scripts written by group member **ر番茄君ر** ([*Complete YI M1 Rescue Guide / YI_M1_救砖完整文档.md*](https://github.com/XiaoyiM1-reverse/yim1-m1-repro/blob/main/rescue/YI_M1_救砖完整文档.md)). Special thanks to **ر番茄君ر** (credited by the group nickname ر番茄君ر) for that work.

## Supported & Verified Platforms

| Platform | Status | Notes |
|---|---|---|
| **Linux** | ✅ verified on hardware | The low-level USB route (official 3.2-cn over BOOT USB into MAIN) rescued a real camera. The new guided UI and state machine pass offline fake-device tests; on your first run, still follow the on-screen prompts. |
| **Windows** | ⚠️ code-ready, untested on device | Needs Zadig to bind WinUSB to `296b:0001` only. Nobody has completed a real rescue on Windows yet. |
| **macOS** | ⚠️ code-ready, untested on device | Needs `brew install libusb` or the `libusb-package` wheel. No driver binding required. |

## 1. Can it be rescued? (Check first)

1. Put the camera into BOOT USB mode: power switch **ON** → hold **▷** and **○** on the
   back → insert a charged battery → keep holding 1–2 s → release. A black screen with
   no LED is normal.
2. Connect USB and check the host:

| OS | How to check |
|---|---|
| Windows | Device Manager → look for `XACTI DSC (for BOOT)` (a yellow mark / Code 28 is fine, it only means no driver yet) |
| Linux | `lsusb -d 296b:0001` |
| macOS | About This Mac → System Information → USB |

- Device enumerated → rescuable, continue.
- Nothing at all after retrying with a charged battery → the BOOT partition itself is
  broken. Software cannot fix it; the camera needs service.
- Red/green/blue screen loop after a successful rescue → broken screen extension flex
  cable (a hardware fault). Do not re-flash.
- The old SD-card route `\BOOTFIRM\FIRMWARE.BIN` failed on a real camera with two cards
  and different filesystems. Do not retry it.

## 2. 30-Second Quickstart

1. Download the zip for your OS from the Releases page:
   `yim1-usb-rescue-v1.1.0-windows-x86_64.zip`,
   `yim1-usb-rescue-v1.1.0-linux-x86_64.zip`,
   `yim1-usb-rescue-v1.1.0-macos.zip`.
2. **Right-click → Extract All** (Windows) or unzip into a plain folder (Linux / macOS).
   Never run a launcher from inside the archive viewer.
3. Start the launcher:

| OS | Double-click / run |
|---|---|
| Windows | `start-rescue.bat` (Release zip bundles Python runtime & offline wheels: no Python install, no Internet; source zips use system Python 3.10+) |
| Linux | `bash start-rescue.sh` (Release zip unpacks bundled offline wheels locally without pip/Internet; needs system `python3`) |
| macOS | `start-rescue.command` (or `bash start-rescue.sh`); bundles offline wheels; right-click → Open if Gatekeeper blocks it |

- A **black terminal window** opens and the default browser opens the rescue page
  automatically. The page is a big-button 1–7 checklist; just follow it.
- If the browser does not open: read the short URL printed in the black window
  (for example `http://127.0.0.1:18633`, also copied to the clipboard at startup) and paste
  it into any browser. No token to type.
- **The black window is the engine: minimize it, never close it.** During the write
  phase the page shows a red banner: do not unplug, do not remove the battery, do not
  close the computer.

```text
1 ✓ camera seen as 296b:0001 (BOOT: ON + hold ▷ and ○ + insert battery)
2 ✓ official firmware selected (3.2-cn.zip or firmware.bin, SHA-256 verified locally)
3 ✓ no-write rehearsal (RAM only, all 713 continuation packets ACKed; flash untouched)
4 ✓ physical power-cycle and fresh BOOT entry (mandatory; the wizard will not chain into a flash)
5 ✓ human confirmation (checkbox + second dialog in the page; type uppercase YES in the terminal)
6 ✓ real write: final packet 0x03 sent, bare 0x06 = CheckFirm passed, MAIN write started
7 ✓ camera powers itself off and USB detaches (~240 s, order of 4 minutes) = success
```

### Web console preview (rendered in offline preview mode)

![Yi M1 USB Rescue web console](https://raw.githubusercontent.com/E1emen-1/yim1-usb-rescue/main/docs/assets/ui_en.png)

## Firmware Requirement (Not Included)

- Official source: <https://www.xiaoyi.com/weidan_download.html>. If that link ever
  moves, use another Xiaoyi official channel; the hash guarantees byte-identical content.
- Must be the official **3.2-cn**: exactly **11,704,832** bytes, SHA-256
  `92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4`.
- `3.2-f3` (SHA-256 prefix `c3fbfc88…`) and any modified package are refused. There is no
  `--force` switch.
- Passing the official `3.2-cn.zip` directly to `--firmware` works; the tool reads and
  verifies the `firmware.bin` member without manual extraction. Dropping it into the
  working directory lets the wizard find it automatically.
- The official firmware and proprietary images such as `BOOT.BIN` are **never distributed**
  with this project. Firmware copyright belongs to Xiaoyi / Xacti.

## Own-AI Multi-Turn Assistant (`m1_rescue.py ai`)

Bring your own OpenAI-compatible endpoint and run `python m1_rescue.py ai`.

- Each turn the model may request one tool; the request is shown locally first and runs
  only after you type `y`.
- Hard tool whitelist: `doctor`, `probe`, `bundle`, `rehearse` (`rehearse` needs its own
  confirmation because it sends 713 packets, RAM only).
- **`flash` is never available to the AI.** The AI explains state and suggests next steps;
  the human confirms the write in the browser page or the terminal wizard.
- Key resolution: `--api-key`, then `OPENAI_API_KEY` / `YI_M1_AI_API_KEY`, else a hidden
  `getpass` prompt. `--save-config` stores only `api_base` / `model`, never the key. Keys
  are redacted in logs and in the troubleshooting card.

Free, zero-key path: copy the Chinese prompt at the top of
[`README.zh-CN.md`](README.zh-CN.md) into any free AI chat, or use the "copy
troubleshooting card for AI" button on the error page. A condensed English prompt:

<details>
<summary>English prompt for a free AI chat (copy the block below)</summary>

```text
You are the troubleshooting assistant for the Xiaoyi M1 USB Rescue project. The user has a
bricked Xiaoyi M1 (Xacti EV9x) that can enter BOOT USB mode and enumerates as 296b:0001
"XACTI DSC (for BOOT)". Give exactly one step at a time and help judge the result.

Hard rules: only suggest the bundled tool's sub-commands (doctor, selftest, probe, rehearse,
flash, bundle, wizard, serve, ai). Never give raw USB/hex scripts, pyusb snippets or
instructions to modify the tool. Never bypass firmware validation: exactly 11,704,832 bytes
and SHA-256 92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4; 3.2-f3 and
modified packages are refused and there is no --force. Never write BOOT or IPL; only MAIN.
flash requires human confirmation (--confirm-write; uppercase YES in the terminal; checkbox
plus second dialog in the page) - never suggest automatic flashing. A rehearsal only writes
RAM; afterwards the user must power-cycle and re-enter BOOT before flashing. The final packet
is irreversible: after it the tool sends nothing, and the camera powering itself off with
USB detaching after roughly 240 seconds (order of 4 minutes) means success - never treat that
as a fault and never suggest re-flashing. A red/green/blue screen loop is a broken screen
flex cable, not firmware; do not re-flash. Never run the tool with sudo. For Zadig, only
bind WinUSB to 296b:0001 "XACTI DSC (for BOOT)", never a mouse or keyboard; a Code 28 mark
is normal.

Exit codes: 0 success; 1 general failure; 2 usage/non-official firmware/missing dependency/
gate refusal (including flash without --confirm-write); 3 device 296b:0001 not found;
4 communication or protocol error; 5 cannot open device (permissions or driver not bound).

First round: ask only (1) whether the computer sees 296b:0001 and (2) which OS. Then ask for
the full output of `python m1_rescue.py bundle` (use `py -3` on Windows). Give no commands
until that output arrives. Order: enter BOOT -> doctor -> probe -> rehearse -> power-cycle
and re-enter BOOT -> human-confirmed flash -> wait for self power-off. If the final packet
returns 0x15 (a following byte may be 0x18), CheckFirm failed, nothing was written: power-cycle
and never resend the final packet. Say "not sure" instead of inventing addresses or bytes.
```
</details>

Full condensed prompt: [`docs/ai-troubleshooting.md`](docs/ai-troubleshooting.md).

## CLI Reference & Exit Codes

Run these in the extracted folder. Every command is plain ASCII: `python m1_rescue.py ...`
(Windows may use `py -3 m1_rescue.py ...`; Linux / macOS may use `python3 m1_rescue.py ...`).
`--lang zh` or `--lang en` forces the interface language on any sub-command; by default it
follows the system locale. `--cli` starts the terminal wizard instead of the browser page.

```bash
python m1_rescue.py doctor
python m1_rescue.py probe
python m1_rescue.py rehearse --firmware firmware.bin
python m1_rescue.py flash --firmware firmware.bin --confirm-write
python m1_rescue.py bundle
python m1_rescue.py selftest
python m1_rescue.py wizard
python m1_rescue.py serve
python m1_rescue.py ai
python m1_rescue.py --cli
```

| OS | Window | Where to run | Admin needed? |
|---|---|---|---|
| Windows | `cmd` or PowerShell | the extracted folder (type `cmd` in the Explorer address bar) | normal user; admin only for Zadig |
| Linux | terminal | the extracted folder | normal user; `sudo` only to install the udev rule |
| macOS | terminal | the extracted folder | normal user |

The old guide's `python 救砖工具.py <sub-command>` still applies: rename the script to
`m1_rescue.py` and keep every sub-command and parameter unchanged.

| Sub-command | Sends USB data? | Purpose |
|---|---|---|
| `doctor` | no | environment self-check; returns 0 even when the device is absent |
| `selftest` | no | gate and frame self-test, no device needed |
| `probe` | read-only frames | expect `Ver-BOOTa`; `cmd 1/0x20` returning 0 is normal |
| `rehearse` | RAM only | steps 1–5, 713 `0x02` packets, never the final packet |
| `flash` | step 6 writes MAIN | requires `--confirm-write`, otherwise exit 2 with zero bytes sent |
| `bundle` | no | structured status report (text + JSON) for AI help |
| `wizard` | after asking | terminal step-by-step wizard |
| `serve` | after in-page confirm | localhost browser console, default port 18633 |
| `ai` | indirectly | multi-turn assistant with your own OpenAI-compatible endpoint |

`--firmware` accepts a `firmware.bin` or the official `3.2-cn.zip`, and may be omitted to
auto-discover the package. `--preview-state {ready,progress,writing,success,error}` exists only
for UI screenshots of `serve` and never touches USB.

Exit codes table:

| Code | Meaning |
|---|---|
| `0` | success |
| `1` | general failure |
| `2` | usage error, non-official firmware package, missing dependency, or gate refusal (including `flash` without `--confirm-write`) |
| `3` | device `296b:0001` not found |
| `4` | communication / protocol error (flash not written) |
| `5` | cannot open the device (permissions, or WinUSB not bound) |

Full reference: [`docs/cli.md`](docs/cli.md).

<details>
<summary>Troubleshooting, Zadig warnings, udev rules, safety guard, protocol links</summary>

### Zadig (Windows) — big warning

Only bind **`296b:0001` / `XACTI DSC (for BOOT)`** to **WinUSB** (Zadig from
<https://zadig.akeo.ie/>, run as administrator, Options → List All Devices). **Never pick a
mouse, keyboard or any other device** — you would replace a working driver. A yellow mark
(Code 28) is normal. If you bound the wrong device: Device Manager → roll back the driver,
or uninstall the device with "delete the driver", then replug. Full steps:
[`docs/platforms/windows-zadig.md`](docs/platforms/windows-zadig.md).

### Linux udev rule

```bash
sudo install -m 0644 99-xacti-296b.rules /etc/udev/rules.d/99-xacti-296b.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
```

Replug the camera or re-enter BOOT mode, then check that the node is `crw-rw-rw-`.
**Never run the rescue tool with sudo.** Details and uninstall:
[`docs/platforms/linux-udev.md`](docs/platforms/linux-udev.md).

### macOS

`brew install libusb` plus `python3 -m pip install pyusb`, or
`python3 -m pip install pyusb libusb-package`. No driver binding. Gatekeeper: right-click
`start-rescue.command` → Open, or `bash start-rescue.sh`. See
[`docs/platforms/macos-notes.md`](docs/platforms/macos-notes.md).

### Safety guard (hard-coded, no override)

- MAIN only. `cmd 0x66` (write BOOT) and `cmd 0x64` (write IPL) are permanently blocked;
  ND1/IPL return `SKIP!` in mode 1.
- Exact size and SHA-256 required; `3.2-f3` and modified packages refused.
- `flash` needs human confirmation (`--confirm-write`, page checkbox plus second dialog,
  or uppercase `YES` in the terminal). Nothing flashes when a camera is plugged in.
- After the final packet the tool sends 0 bytes and only waits for USB detach.
- A rehearsal writes RAM only; you must power-cycle and re-enter BOOT before flashing.
- If the final packet returns `0x15`, CheckFirm failed and nothing was written: power-cycle,
  never resend `0x03`.

### Protocol archive

[English summary](https://github.com/E1emen-1/yim1-usb-rescue/blob/main/docs/protocol.md),
[full Chinese archive](https://github.com/E1emen-1/yim1-usb-rescue/blob/main/docs/protocol.zh-CN.md).
These two files are not shipped in the release zip, so they are linked with absolute GitHub
URLs. AI helper: [`docs/ai-troubleshooting.md`](docs/ai-troubleshooting.md).

</details>

## Firmware copyright and disclaimer

Firmware belongs to Xiaoyi / Xacti. This is an unofficial tool and ships no firmware or
proprietary image. Code is MIT licensed, see [`LICENSE`](LICENSE). Rescue is irreversible:
once the final packet is sent, cutting power mid-write bricks the camera permanently.

### Credits / Acknowledgments

- **ر番茄君ر** (credited by the group nickname ر番茄君ر): author of the rescue walkthrough document and minimal reference scripts (`YI_M1_救砖完整文档.md` — Windows + Zadig rescue procedure and minimal `hostcomm_send.py` reference implementation) in the community repository [XiaoyiM1-reverse/yim1-m1-repro](https://github.com/XiaoyiM1-reverse/yim1-m1-repro) ([original document](https://github.com/XiaoyiM1-reverse/yim1-m1-repro/blob/main/rescue/YI_M1_救砖完整文档.md)). Our rescue-flow write-up and Windows preparation/troubleshooting notes reference and cross-check this guide; we gratefully acknowledge cross-checked references to ر番茄君ر's guide, and credit for the original document remains with **ر番茄君ر**.
- Our core implementation evolved from the rescue suite kit (`kit/救砖工具.py`) and the BOOT reverse-engineering notes (*小蚁M1 BOOT固件USB救砖通道与MAIN侧逆向成果*), archived in our [full Chinese protocol archive](https://github.com/E1emen-1/yim1-usb-rescue/blob/main/docs/protocol.zh-CN.md) ([English summary](https://github.com/E1emen-1/yim1-usb-rescue/blob/main/docs/protocol.md)). Where early external descriptions differ from our re-verified findings, the protocol facts verified on real hardware and by static review in this repository prevail.
- Copyright: official firmware belongs to Xiaoyi / Xacti; the rescue reference document `YI_M1_救砖完整文档.md` remains copyrighted by its original author **ر番茄君ر** and is cited here with attribution; this tool's own code is MIT licensed.
