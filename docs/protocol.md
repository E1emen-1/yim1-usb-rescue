# Xiaoyi M1 (Xacti EV9x) — BOOT USB rescue protocol (English summary)

Technical summary of the protocol implemented by `m1_rescue.py` (repository root).
Full evidence archive (Chinese, with addresses and disassembly excerpts) is in
[`protocol.zh-CN.md`](./protocol.zh-CN.md). For operating instructions see
[`../README.md`](../README.md).

Facts below are marked in the archive as `[实测]` (verified on real hardware),
`[静态·已复核]` (static, independently reviewed) or `[用户确认]` (user-confirmed).
This tool writes the **MAIN** partition only. It never writes BOOT or IPL.

## 1. Device and transport

- SoC: Xacti EV9x (ARM926). The camera boots `PureNAND IPL ev9x-v1.8t`; the rescue
  path below uses the BOOT firmware only.
- BOOT USB mode enumerates as `VID:PID 296b:0001`, product string
  `XACTI DSC (for BOOT)`, High Speed.
- Endpoints: `0x01` Bulk OUT (512 bytes), `0x82` Bulk IN (512 bytes),
  `bInterfaceNumber` 0, `bNumEndpoints` 2 — **there is no EP3 in the configuration
  descriptor**.
- No kernel driver is bound to interface `1.0`; libusb can claim it directly.
  Windows needs WinUSB bound to `296b:0001` (Zadig), macOS needs libusb.
- Linux access needs a udev rule (device node default `root:root 0664`).
  **Never run the rescue tool with `sudo`.**

## 2. Event `0x12` trigger

- The host sends **one complete bulk OUT packet** on EP `0x01` (at least 4 bytes).
- OUT completion sets the low 8 bits of USB controller status register `0x21000148`.
- Event poller `0x22e3c` (`0x22f08 ldr r0,[r5,#0x28]` / `0x22f0c tst r0,#0xff` /
  `0x22f10 movne r0,#0x12`) returns event `0x12`; the event loop `0x1e1e4` →
  `0x1e1a8` → `0x1e1b8 bl 0x1ddf4` enters the hostcomm session.
- **No wake-up sequence, no control request, no magic bytes are required.**
- Never send ZLP, class or vendor control requests.

## 3. Frame formats

Host → device (command frame):

```text
1B 43 <u16 L little-endian> <cmd> <sub> <params...> <u16 sum16(payload) little-endian>
```

- Total length is `L + 6`; `L` = payload length including `cmd`/`sub`, range `[2, 0x8000]`.
- `sum16(payload)` is the byte-wise 16-bit sum of the payload (`cmd`..last param).
- The whole frame **must be written in a single `dev.write()` on EP `0x01`**.
  Splitting it into "4-byte header + rest" makes the firmware answer bare `0x11`.

Device → host (response frame):

```text
03 <seq> <u16 L little-endian> <payload...> <u16 sum16 little-endian>
```

- After reading the response frame, send **one bare byte `0x06`** on EP `0x01`
  to close the session. The next command must be a new bulk OUT packet (which
  re-triggers event `0x12`).

Bare single bytes:

| Byte | Meaning |
|---|---|
| `0x06` | ACK |
| `0x15` | retry / NAK — resend the same frame, at most 6 times |
| `0x11` | command error — most often caused by splitting the frame |
| `0x18` | data / state error — stop immediately |

Continuation frames (`0x02 …`) and the final frame (`0x03 …`) use the same
length/checksum rules but carry raw firmware bytes as payload.

## 4. Command whitelist

Allowed `(cmd, sub)` pairs — the only frames the tool can ever emit:

| Step | cmd/sub | Purpose | Response handling |
|---|---|---|---|
| probe | `(0x04,0x1A)` | read BOOT version | response frame `Ver-BOOTa\0`, then `0x06` |
| probe | `(0x01,0x12)` | read constant `1` | `u32 = 1`, then `0x06` |
| unlock | `(0x00,0x20)` | write `u32 0x0FEDBEBE` into RAM `[0xC0107B44]` (rehearse/flash only) | bare `0x06` — do **not** append `0x06` |
| readback | `(0x01,0x20)` | read back unlock value | `BE BE ED 0F`, then `0x06` |
| first | `(0x03,0x1D)` | append `fw[0x0:0x4000]` to RAM buffer `0x4554500C` | bare `0x06` |

Two verified read-only frames (hex, sent as one packet each):

```text
1b 43 02 00 04 1a 1e 00   -> 03 00 0a 00 56 65 72 2d 42 4f 4f 54 61 00 ef 02  (Ver-BOOTa\0)
1b 43 02 00 01 12 13 00   -> 03 00 04 00 01 00 00 00 01 00                    (u32 LE = 1)
```

**Permanently forbidden — never sent by any code path:**

- `cmd 0x02` (continuation command used as a command), `cmd 0x05`, `cmd 0x06`
- `cmd 0x64` — writes **IPL**
- `cmd 0x66` — writes **BOOT**

The gate is hard-coded: command code is `frame[4]`, subcommand is `frame[5]`;
length and `sum16` are re-verified for every outgoing frame.

## 5. Upgrade sequence (7 conceptual steps; step 7 is not sent by this tool)

Firmware layout of the official `3.2-cn` package (11,704,832 bytes):

| Segment | Offset |
|---|---|
| MAIN | `0x0` |
| ND1 | `0x707900` |
| IPL | `0xB08800` |
| PTBL | `0xB28900` |

| # | Frame | Data | Notes |
|---|---|---|---|
| 1 | `cmd 4/0x1A` probe | — | expect `Ver-BOOTa\0`, append `0x06` |
| 2 | `cmd 0/0x20` unlock | `u32 0x0FEDBEBE` | RAM only, bare `0x06`, no appended `0x06` |
| 3 | `cmd 1/0x20` readback | — | expect `BE BE ED 0F`, append `0x06` |
| 4 | `cmd 3/0x1D` first packet | `fw[0x0:0x4000]` | appends to RAM `0x4554500C` only |
| 5 | `0x02` continuation ×713 | `fw[0x4000:0xB28000)`, `CHUNK = 0x4000` | `seq` starts at 0, wraps `0xFF`→`0x00`, last `seq = 0xC8` |
| 6 | `0x03` final packet | `fw[0xB28000:0xB29A00]`, 6656 bytes | `seq = 0xC9` (= 713 mod 256), frame 6662 bytes, **irreversible** |

Step 6 triggers `CheckFirm(1)` (`0xd4e4`) and then `TransFirm(1)` (`0xce7c`),
which starts writing MAIN. A bare `0x06` after the final packet means
CheckFirm(1) passed and TransFirm(1) started. There is **no abort window**.

Boundary case: if CheckFirm fails, the device answers `0x15` (a following byte
may be `0x18`), **flash is not written**, flag `[0xC01084E7]` is left set, and
a power-cycle is mandatory. **Never resend the `0x03` final packet.**

## 6. Flash scope

- Writing MAIN is `cmd 0x69` → PTBL area 5 (base sector `0x10200`,
  `0x23600` sectors). It does not overlap BOOT (area 4, `0x200`) or IPL.
- BOOT is written only by `cmd 0x66`; IPL only by `cmd 0x64`. Both are
  permanently blocked in the tool and in the AI tool whitelist.
- ND1 (id 1) and IPL (id 5) in mode 1 reach `0xbe5c`, print
  `Error Param %d` / `SKIP!` and return 1 — **they are not written**.
  A camera with damaged ND1/IPL cannot be repaired over this channel.
- PTBL is written conditionally (id 0xa, `0x2083` verify then `0x2082` write).

## 7. Post-write behaviour and success criteria

- After the final bare `0x06` the firmware loops in `TransFirm` / enters
  `0xd354` and the camera **powers itself off, so USB detaches**.
- Measured on real hardware: the device was gone after ~240 s
  (order of 4 minutes). The tool sends **0 bytes** after the final packet and
  only passively waits for USB detach. A USB detach is **success**, never an
  error, and the tool never re-flashes automatically.
- The host cannot prove the write was complete: there is no NAND read command
  among host commands 0..6, and `TransFirm` in mode 1 discards the `0xce04`
  result at `0xd2e8`. Re-flashing does not prove anything. The only
  confirmation is a manual power-cycle and observing the camera booting.

## 8. Facts that are easy to get wrong

- Red/green/blue screen loop after a successful rescue was a **hardware fault**:
  a broken screen extension flex cable (user-confirmed). Static analysis could
  not find the RGB producer because it does not exist in firmware. If the
  screen misbehaves after rescue, check the cable — do not re-flash.
- The SD-card route (`\BOOTFIRM\FIRMWARE.BIN` at BOOT stage) **failed on real
  hardware** with two cards and different filesystems. Do not retry it.
- The MAIN-side SD update check never runs at boot (its only entry is a
  message-id `0x54` event chain with no producer in MAIN). "Inserting a card
  does nothing" is expected, not a card-compatibility problem.
- Writing starts by erasing the first 12 sectors to `0xFF`; interrupting the
  write bricks the camera. Battery must be full and the cable untouched.

## 9. Firmware identity

| Property | Value |
|---|---|
| Official package | Xiaoyi M1 `3.2-cn` |
| Size | `11,704,832` bytes (`0xB29A00`) |
| SHA-256 | `92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4` |
| Header | `LENGTH=7370752 C59Y1 VER=M1CN DVR=Ver1.42 SUM=937552776 ND1 IPL PTBL` |

`3.2-f3` (SHA-256 prefix `c3fbfc88…`), `3.1-cn` and any modified package are
rejected. There is no override switch. The official firmware and proprietary
images such as `BOOT.BIN` are never distributed with this project.

## Acknowledgments

We gratefully acknowledge group member **ر番茄君ر** (credited by the group nickname ر番茄君ر) for the rescue walkthrough document and minimal reference scripts (`YI_M1_救砖完整文档.md`, Windows + Zadig rescue procedure and minimal reference scripts) in the community repository [XiaoyiM1-reverse/yim1-m1-repro](https://github.com/XiaoyiM1-reverse/yim1-m1-repro): [original document](https://github.com/XiaoyiM1-reverse/yim1-m1-repro/blob/main/rescue/YI_M1_救砖完整文档.md). Our protocol notes and rescue flow cross-checked references to this guide; where early external descriptions differ from our re-verified results, the hardware-verified and statically reviewed facts in this archive prevail. Copyright of the original document remains with its author **ر番茄君ر**.
