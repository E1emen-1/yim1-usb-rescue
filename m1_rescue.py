#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""小蚁 M1 USB 救砖工具 m1_rescue.py（v1.1.0，单文件，Python 3.8+，只依赖标准库；仅实际操作 USB 时延迟 import pyusb，libusb-package 可选）。

三种使用方式
============
1. 网页控制台（默认入口，推荐小白）：直接运行 `python m1_rescue.py`（或 `serve` 子命令），
   只绑定 127.0.0.1，自动打开浏览器。7 步打卡 + 人工确认门，黑色终端窗口是后台发动机，请最小化勿关。
   视觉/界面离线预览：`python m1_rescue.py serve --preview-state {ready,progress,writing,success,error}`（绝不碰 USB）。
2. 终端分步打卡向导：`python m1_rescue.py wizard`（或 `python m1_rescue.py --cli`），与网页共用 RescueFlow 状态机。
3. 兼容旧子命令（子命令/参数名/退出码 0..5 与旧版一致）：
   `doctor`（只读环境自检，不发 USB 帧）、`selftest`（纯内存守门自检，不碰 USB）、
   `probe`（只读探测，profile="probe"）、`rehearse`（无写盘演练，--firmware 可选自动查找，profile="rehearse"）、
   `flash --confirm-write`（正式写 MAIN；无 --confirm-write 退出码 2 拒绝且不碰设备，profile="flash"）、
   `bundle [--ai]`（结构化 JSON 状态报告，--ai 只打印建议不执行）。
   另有 `ai` 子命令：AI-2 多轮对话助手（白名单仅 doctor/probe/bundle/rehearse，每次人类输 y 才执行，flash 结构上不可达）。

全部界面/状态文案支持 `--lang zh` / `--lang en`（或跟随系统语言），`--json` 输出机器 JSON；退出码永不随语言变化。

协议事实（全部来自真机实测与已复核文档；仓库内整理见 docs/protocol.zh-CN.md 与 docs/protocol.md）
====================================================================================================
- 设备：BOOT USB 模式枚举为 296b:0001「XACTI DSC (for BOOT)」，High Speed；
  EP 0x01 Bulk OUT 512、EP 0x82 Bulk IN 512，接口 bNumEndpoints=2，配置描述符里没有 EP3。
- 事件 0x12 触发：主机往 EP 0x01 发一个整包 bulk OUT，OUT 完成置位 USB 控制器状态寄存器 0x21000148 低 8 位；
  事件轮询 0x22e3c 返回 0x12，事件循环跳 0x1ddf4。不需要任何唤醒序列 / 控制请求 / 魔法字节。
- 主机→设备帧：`1B 43 <u16 L LE> <payload> <u16 sum16 LE>`，总长 L+6。
  **必须整包一次 dev.write 写出**——拆成「4 字节头 + L+2」两次写，固件回裸 0x11。
- 设备→主机应答帧：`03 <seq> <u16 L LE> <payload> <u16 sum16 LE>`；读完应答帧向 EP 0x01 补发 1 字节 0x06。
- 裸单字节：0x06=ACK、0x15=重试/NAK、0x11=命令错误、0x18=数据/状态错误。
- 已实测只读帧：cmd 4/0x1A -> `1b430200041a1e00` -> `Ver-BOOTa\0`；cmd 1/0x12 -> u32 1。
- 升级 6 步协议序列（前 5 步只碰 RAM，第 6 步不可逆写 MAIN）：
    1 只读探针 cmd 4/0x1A -> Ver-BOOTa\0（补发 06）
    2 解锁 cmd 0/0x20 u32 0x0FEDBEBE -> 裸 0x06（只写 RAM [0xC0107B44]，不补发）
    3 回读 cmd 1/0x20 -> BE BE ED 0F（补发 06）
    4 首包 cmd 3/0x1D + firmware[0:0x4000] -> 裸 0x06（追加到 RAM 0x4554500C）
    5 0x02 续包 ×713（seq 0..0xC8，255→0 回绕）-> 每帧裸 0x06；0x15 原帧重发最多 6 次，0x18/0x11/超时立即停
    6 0x03 末包 seq 0xC9 + firmware[0xB28000:0xB29A00]（6656B）-> **不可逆**
      裸 0x06 = CheckFirm(1) 通过、TransFirm(1) 已开始写 MAIN（实测约 4 分钟量级后相机自关、USB 断开）；
      0x15(+0x18) = CheckFirm 失败、未写闪存、必须断电复位；收到末包裸 0x06 后主机绝不再发任何帧/字节。
- 写闪存只写 MAIN（cmd 0x69 → PTBL area 5），与 BOOT（area 4）/ IPL 不重叠；ND1/IPL 在 BOOT 的 TransFirm 里 SKIP 不写。
  永不发送 cmd 0x64（写 IPL）或 0x66（写 BOOT）。
- 红绿蓝屏幕循环是硬件问题（屏幕延长排线断裂），不是固件问题 —— 千万不要因此重刷！

硬守门（任何参数/语言/AI 都无法绕过）
======================================
- guard_frame 是所有 Bulk OUT 帧的唯一出口，命令帧白名单 (00,20)(01,20)(01,12)(04,1A)(03,1D)；
  cmd 0x02/0x05/0x06/0x64/0x66 永久拒绝；sum16、长度字段 L、整包长度、单帧上限 0x8000 逐项核对。
- per-mode 叠加收窄（只收不宽）：doctor 全拒、probe 仅 (04,1A)/(01,20)、rehearse 拒绝一切首字节 0x03、
  flash 也仅放行 WriteAuthorization 封存的那一帧末包，且单进程只签发一次、只发送一次（在 dev.write 前置位）。
- 固件硬编码 11,704,832 字节 + SHA-256 92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4；
  支持直接读官方 3.2-cn.zip（内存校验不落盘）；没有任何 --force 或覆盖开关。
- 裸字节仅允许应答帧后 1 字节 0x06 收尾；末包后连 0x06 收尾也不发。

详细协议与逆向出处整理：`docs/protocol.zh-CN.md`、`docs/protocol.md`。
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import locale
import os
import platform
import re
import secrets
import shutil
import struct
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
import zipfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

TOOL_NAME = "m1_rescue.py"
TOOL_VERSION = "1.1.0"

UDEV_RULE_LINE = 'SUBSYSTEM=="usb", ATTR{idVendor}=="296b", ATTR{idProduct}=="0001", MODE="0666"'
UDEV_INSTALL_CMD = "sudo install -m 0644 99-xacti-296b.rules /etc/udev/rules.d/99-xacti-296b.rules && sudo udevadm control --reload-rules && sudo udevadm trigger"

# ---------------------------------------------------------------------------
# 常量（全部来自真机实测 / 已复核笔记）
# ---------------------------------------------------------------------------

# 设备与端点（HANDOFF.md:63,70-73；event12.md:104-108；usb_desc.md）
VID = 0x296B
PID = 0x0001
EP_OUT = 0x01          # EP1 Bulk OUT，wMaxPacketSize=512
EP_IN = 0x82           # EP2 Bulk IN，wMaxPacketSize=512
READ_MAX = 512
INTERFACE = 0

# 官方 3.2-cn firmware.bin（HANDOFF.md:21,108,141；README.md:70-71）
EXPECT_SIZE = 11704832
EXPECT_SHA256 = "92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4"
FW_HEADER_HINT = "LENGTH=7370752 C59Y1 VER=M1CN DVR=Ver1.42 SUM=937552776 ND1 IPL PTBL"
FW_DO_NOT_USE = "3.2-f3（SHA c3fbfc88…）或任何改版 / 修改版包"

# 升级布局（upgrade_plan.md:62-107；flash_main.py:33-39；rehearse_no_write.py:33-39）
CHUNK = 0x4000                    # 单帧数据 16384 字节（保守值，上限 0x8000）
FIRST_OFFSET = 0
CONT_OFFSET = 0x4000
CONT_END = 0xB28000               # 续包覆盖 [0x4000, 0xB28000)
TOTAL_CONT = 713                  # (CONT_END - CONT_OFFSET) // CHUNK（字面量便于 AST 核对）
FINAL_OFFSET = 0xB28000           # 0xB28000
FINAL_LEN = 6656                  # EXPECT_SIZE - FINAL_OFFSET = 6656
FINAL_SEQ = 0xC9                  # TOTAL_CONT % 256 = 0xC9 = 201
MAX_PAYLOAD = 0x8000              # 单帧 L 上限（upgrade_plan.md:73,156；0x1db08-0x1db2c 钳 0x8002）
MAX_RETRIES = 6                   # 同一帧 0x15 最多原帧重发 6 次（upgrade_plan.md:87；flash_main.py:224）
UNLOCK_MAGIC = 0x0FEDBEBE

FIRST_BYTE_COMMAND = 0x1B
FIRST_BYTE_CONT = 0x02
FIRST_BYTE_FINAL = 0x03


def _check_layout() -> None:
    """布局常量一旦被改错，import 就失败（不给错位刷写留机会）。"""
    problems: List[str] = []
    if FIRST_OFFSET + CHUNK != CONT_OFFSET:
        problems.append("FIRST_OFFSET + CHUNK != CONT_OFFSET")
    if CONT_OFFSET + TOTAL_CONT * CHUNK != FINAL_OFFSET:
        problems.append("CONT_OFFSET + TOTAL_CONT*CHUNK != FINAL_OFFSET")
    if FINAL_OFFSET + FINAL_LEN != EXPECT_SIZE:
        problems.append("FINAL_OFFSET + FINAL_LEN != EXPECT_SIZE")
    if TOTAL_CONT != 713 or FINAL_SEQ != 0xC9 or FINAL_LEN != 6656 or EXPECT_SIZE != 0xB29A00:
        problems.append("固定值不对：TOTAL_CONT=%d FINAL_SEQ=0x%02X FINAL_LEN=%d EXPECT_SIZE=0x%X（应为 713 / 0xC9 / 6656 / 0xB29A00）"
                        % (TOTAL_CONT, FINAL_SEQ, FINAL_LEN, EXPECT_SIZE))
    if problems:
        raise RuntimeError("升级布局常量自检失败：" + "；".join(problems))


_check_layout()

# 超时（毫秒，沿用真机脚本：flash_main.py:172-174,238,248；probe_296b_linux.py:192）
SEND_TIMEOUT_MS = 2000
ACK_TIMEOUT_MS = 1500
RESPONSE_TIMEOUT_MS = 1500
FINAL_FIRST_TIMEOUT_MS = 5000
FINAL_SECOND_TIMEOUT_MS = 5000
CLOSE_TIMEOUT_MS = 1000

# 退出码
EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2        # 用法 / 固件校验失败 / 依赖缺失 / 守门拒绝
EXIT_NO_DEVICE = 3    # 找不到 296b:0001
EXIT_PROTOCOL = 4     # 通信超时、意外应答、协议不符
EXIT_OPEN = 5         # 打不开设备（权限/驱动）或 claim 接口失败

EXIT_CODE_EPILOG = (
    "退出码：0 成功；1 一般失败；2 用法/固件校验失败/依赖缺失/守门拒绝；"
    "3 未找到 296b:0001；4 通信异常/意外应答/协议不符；5 打不开设备（权限/驱动）或 claim 失败。"
)


# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------

class GuardError(PermissionError):
    """硬守门拒绝。继承 PermissionError，调用方一眼能看出「这是守门，不是 bug」。"""


class FirmwareError(ValueError):
    """固件校验失败（大小或 SHA-256 不符）。"""


# ---------------------------------------------------------------------------
# 帧构造与校验和
# ---------------------------------------------------------------------------

def sum16(data: bytes) -> int:
    """payload 逐字节 16 位和（event12.md:121）。"""
    return sum(data) & 0xFFFF


def build_cmd_frame(payload: bytes) -> bytes:
    """命令帧：1B 43 <u16 L LE> <payload> <u16 sum16 LE>，总长 L+6（event12.md:118-119）。"""
    payload = bytes(payload)
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("payload 太长：%d > 0x%X" % (len(payload), MAX_PAYLOAD))
    return (bytes([FIRST_BYTE_COMMAND, 0x43]) + struct.pack("<H", len(payload)) + payload
            + struct.pack("<H", sum16(payload)))


def build_cont_frame(seq: int, data: bytes) -> bytes:
    """0x02 续帧：02 <seq> <u16 L LE> <data> <u16 sum16 LE>，总长 L+6（upgrade_plan.md:79-81）。"""
    data = bytes(data)
    if len(data) > MAX_PAYLOAD:
        raise ValueError("续帧数据太长：%d > 0x%X" % (len(data), MAX_PAYLOAD))
    return (bytes([FIRST_BYTE_CONT, seq & 0xFF]) + struct.pack("<H", len(data)) + data
            + struct.pack("<H", sum16(data)))


def _build_final_frame_raw(seq: int, data: bytes) -> bytes:
    """内部构造 0x03 末包（upgrade_plan.md:92-96）。

    **不对外**：外部拿不到未授权末包——flash 只能通过 authorize_write() 拿到授权里封存的期望帧，
    再由 send_frame(auth=...) 放行。
    """
    data = bytes(data)
    if len(data) > MAX_PAYLOAD:
        raise ValueError("末包数据太长：%d > 0x%X" % (len(data), MAX_PAYLOAD))
    return (bytes([FIRST_BYTE_FINAL, seq & 0xFF]) + struct.pack("<H", len(data)) + data
            + struct.pack("<H", sum16(data)))


# ---------------------------------------------------------------------------
# 硬守门：白名单 + 写授权 + 唯一发送出口
# ---------------------------------------------------------------------------

# 命令帧白名单：(cmd, sub) —— cmd=frame[4]，sub=frame[5]（event12.md:136）。
ALLOWED_COMMAND_FRAMES = frozenset({
    (0x00, 0x20),   # 解锁：写 RAM [0xC0107B44] = u32 0x0FEDBEBE
    (0x01, 0x20),   # 回读 [0xC0107B44]（解锁验证）
    (0x01, 0x12),   # 只读常量 1（实测）
    (0x04, 0x1A),   # 版本 Ver-BOOTa\0（实测）
    (0x03, 0x1D),   # 首包：只把数据追加到 RAM 缓冲 0x4554500C
})

# 永久禁止的命令码：
#  0x02/0x05 不在白名单（0x05 会置 [0xC01084E4]=1，且与 cmd 3 同跳 0x1d974，不需要）；
#  0x06 查询也不在；
#  0x64 / 0x66 是写 IPL / 写 BOOT 的命令（HANDOFF.md:104-105；flash_attempt.md:36-37），任何路径都不许发。
PERMANENTLY_FORBIDDEN_CMDS = frozenset({0x02, 0x05, 0x06, 0x64, 0x66})

# 主机→设备唯一允许的裸字节：应答帧后的会话收尾 0x06（event12.md:127,150,154）。
ALLOWED_BARE_BYTES = frozenset({b"\x06"})

# 写授权：模块私有 seal；_AUTH_ISSUED 保证每进程最多签发一次；
# _final_state["sent"] 保证每进程最多发一帧末包。
_WRITE_SEAL = object()
_AUTH_ISSUED = False
_final_state: Dict[str, bool] = {"sent": False}


class WriteAuthorization:
    """0x03 末包的一次性写授权。只有 authorize_write() 能创建。

    说明：这是防误用、防参数绕过的硬守门，不是防同进程恶意代码（同进程 Python 无法真正私有）。
    """

    __slots__ = ("_seal", "frame", "seq", "data_len")

    def __init__(self, seal: Any, frame: bytes) -> None:
        if seal is not _WRITE_SEAL:
            raise TypeError("WriteAuthorization 只能由 authorize_write() 创建")
        self._seal = seal
        self.frame = bytes(frame)
        self.seq = self.frame[1]
        self.data_len = len(self.frame) - 6

    @property
    def sealed(self) -> bool:
        # 用 getattr 而不是 self._seal：object.__new__(WriteAuthorization) 伪造出来的对象没有 _seal
        # （__slots__），这里必须安全地返回 False，让守门抛 GuardError 而不是 AttributeError。
        return getattr(self, "_seal", None) is _WRITE_SEAL


def authorize_write(confirm_write: bool, firmware: bytes) -> WriteAuthorization:
    """签发 0x03 末包写授权（flash --confirm-write 的唯一入口）。

    不满足任一条件就抛 GuardError / FirmwareError：
    - confirm_write 不是 True（缺 --confirm-write）：拒绝构造末包；
    - 固件大小或 SHA-256 不符：拒绝（没有覆盖开关）；
    - 本进程已签发过授权；
    - 算出的末包不符合布局（seq 必须 = 续包数 mod 256 = 0xC9、数据必须是固件尾部 6656 字节）。
    """
    global _AUTH_ISSUED
    if confirm_write is not True:
        raise GuardError("没有 --confirm-write：拒绝构造 0x03 末包（不会触发 CheckFirm/TransFirm 写闪存）")
    validate_firmware_bytes(firmware)
    data = bytes(firmware[FINAL_OFFSET:FINAL_OFFSET + FINAL_LEN])
    if len(data) != FINAL_LEN:
        raise GuardError("固件尾部长度不是 %d 字节" % FINAL_LEN)
    frame = _build_final_frame_raw(FINAL_SEQ, data)
    if frame[0] != FIRST_BYTE_FINAL or frame[1] != FINAL_SEQ:
        raise GuardError("末包布局自检失败（首字节/seq）")
    if struct.unpack_from("<H", frame, 2)[0] != FINAL_LEN or len(frame) != FINAL_LEN + 6:
        raise GuardError("末包布局自检失败（长度）")
    if _AUTH_ISSUED:
        raise GuardError("本进程已签发过一次写授权：末包只允许发恰好一帧")
    _AUTH_ISSUED = True
    return WriteAuthorization(_WRITE_SEAL, frame)


def _guard_frame_base(frame: bytes, auth: Optional[WriteAuthorization] = None) -> str:
    """所有要发往 EP 0x01 的帧都必须先过这里（唯一守门）。返回 "command" / "cont" / "final"。

    被拒抛 GuardError。这里的检查是硬编码的：没有任何命令行参数或环境变量能改变白名单、
    跳过 sum16/长度校验、或在没有授权时放行 0x03。
    """
    if not isinstance(frame, (bytes, bytearray)):
        raise GuardError("帧必须是 bytes/bytearray，收到 %r" % (type(frame),))
    frame = bytes(frame)
    n = len(frame)
    if n < 6:
        raise GuardError("帧太短（%d 字节）：最短是 6 字节的 0x02 续帧，命令帧至少 8 字节" % n)
    first = frame[0]

    # ---- 0x03 末包：不可逆，只允许「授权里封存的那一帧」，且全进程只放行一次 ----
    if first == FIRST_BYTE_FINAL:
        if auth is None:
            raise GuardError(
                "拒绝发送首字节 0x03 的帧：这是末包，会触发 CheckFirm(1)→TransFirm(1) 写闪存（不可逆）；"
                "只有 flash --confirm-write 才能构造和发送它")
        if not isinstance(auth, WriteAuthorization) or not auth.sealed:
            raise GuardError("拒绝发送 0x03 末包：授权对象无效（必须来自 authorize_write()）")
        if _final_state["sent"]:
            raise GuardError("拒绝再次发送 0x03 末包：整个流程只允许恰好一帧末包")
        if n != FINAL_LEN + 6:
            raise GuardError("拒绝发送 0x03 末包：帧长 %d，必须是 %d（%d 字节固件尾部 + 6）"
                             % (n, FINAL_LEN + 6, FINAL_LEN))
        if frame[1] != FINAL_SEQ:
            raise GuardError("拒绝发送 0x03 末包：seq=0x%02X，必须是续包数 mod 256 = 0x%02X"
                             % (frame[1], FINAL_SEQ))
        if not hmac.compare_digest(frame, auth.frame):
            raise GuardError(
                "拒绝发送 0x03 末包：帧内容与授权时按官方固件尾部构造的期望帧不一致"
                "（数据必须是 firmware.bin[0x%X:0x%X]，seq 0x%02X）"
                % (FINAL_OFFSET, FINAL_OFFSET + FINAL_LEN, FINAL_SEQ))
        return "final"

    # ---- 0x1B 命令帧 ----
    if first == FIRST_BYTE_COMMAND:
        if n < 8:
            raise GuardError("命令帧太短（%d 字节）：负载至少要有 cmd + sub 2 字节" % n)
        if frame[1] != 0x43:
            raise GuardError("拒绝发送非命令帧 0x%02X 0x%02X（命令帧头必须是 1B 43）" % (first, frame[1]))
        plen = struct.unpack_from("<H", frame, 2)[0]
        if plen < 2:
            raise GuardError("命令帧长度字段 L=%d 非法（至少为 2：cmd + sub）" % plen)
        if plen > MAX_PAYLOAD:
            raise GuardError("命令帧长度字段 L=%d 超过单帧上限 0x%X" % (plen, MAX_PAYLOAD))
        if n != plen + 6:
            raise GuardError("命令帧长度字段 L=%d 与实际总长 %d 不符（应为 L+6=%d）" % (plen, n, plen + 6))
        # 命令码在 frame[4]、子命令/tag 在 frame[5]。
        # frame[0]=0x1B / frame[1]=0x43 是帧头，不是命令码——这里曾经写成 frame[0]，
        # 导致任何帧都被拒（event12.md:136；HANDOFF.md:47）。别再改回去（selftest B7 守着）。
        cmd = frame[4]
        sub = frame[5]
        if cmd in PERMANENTLY_FORBIDDEN_CMDS:
            raise GuardError(
                "拒绝发送命令 0x%02X/0x%02X：cmd 0x%02X 被永久禁止"
                "（0x64=写 IPL、0x66=写 BOOT 永不发送；0x02/0x05/0x06 不在允许清单内）" % (cmd, sub, cmd))
        if (cmd, sub) not in ALLOWED_COMMAND_FRAMES:
            raise GuardError(
                "拒绝发送命令 0x%02X/0x%02X：不在白名单 {00/20, 01/20, 01/12, 04/1A, 03/1D} 内" % (cmd, sub))
        if struct.unpack_from("<H", frame, 4 + plen)[0] != sum16(frame[4:4 + plen]):
            raise GuardError("拒绝发送命令 0x%02X/0x%02X：帧尾 sum16 与 payload 重算不符" % (cmd, sub))
        return "command"

    # ---- 0x02 续帧 ----
    if first == FIRST_BYTE_CONT:
        plen = struct.unpack_from("<H", frame, 2)[0]
        if plen < 1:
            raise GuardError("续帧长度字段 L=%d 非法（至少 1 字节数据）" % plen)
        if plen > MAX_PAYLOAD:
            raise GuardError("续帧长度字段 L=%d 超过单帧上限 0x%X" % (plen, MAX_PAYLOAD))
        if n != plen + 6:
            raise GuardError("续帧长度字段 L=%d 与实际总长 %d 不符（应为 L+6=%d）" % (plen, n, plen + 6))
        if struct.unpack_from("<H", frame, 4 + plen)[0] != sum16(frame[4:4 + plen]):
            raise GuardError("拒绝发送续帧 seq=0x%02X：帧尾 sum16 与数据重算不符" % frame[1])
        return "cont"

    raise GuardError(
        "拒绝发送首字节 0x%02X 的帧：只允许 0x1B 命令帧、0x02 续帧，以及 flash --confirm-write 下唯一一帧 0x03 末包"
        % first)


def guard_frame(frame: bytes, auth: Optional[WriteAuthorization] = None,
                profile: Optional[str] = None) -> str:
    """所有要发往 EP 0x01 的帧的唯一守门入口。

    profile=None 时行为与原版 100% 一致；传入 profile 时在原检查全过之后叠加 per-mode 收窄（只收不宽）：
    - doctor：任何帧一律抛 GuardError（doctor 本就不该发帧）。
    - probe：只放行命令帧 (04,1A) 与 (01,20)；解锁/首包/0x02 续帧/末包全拒。
    - rehearse：只放行第 1–5 步命令帧与 0x02 续帧；首字节 0x03 末包无条件拒绝（即使有 auth 也拒）。
    - flash：原白名单 + WriteAuthorization 严格校验（末包仍受单次封印约束）。
    """
    kind = _guard_frame_base(frame, auth=auth)
    if profile is None:
        return kind
    p = str(profile)
    b = bytes(frame)
    if p == "doctor":
        raise GuardError("守门 profile='doctor'：自检模式禁止向设备发送任何 USB 帧")
    if p == "probe":
        if kind == "command" and len(b) >= 6 and b[0] == 0x1B and b[1] == 0x43 and (b[4], b[5]) in ((0x04, 0x1A), (0x01, 0x20)):
            return kind
        raise GuardError("守门 profile='probe'：只允许只读命令帧 cmd 4/0x1A（Ver-BOOTa）与 cmd 1/0x20（回读），"
                         "禁止解锁 00/20、首包 03/1D、0x02 续帧与 0x03 末包")
    if p == "rehearse":
        if kind == "final" or (b and b[0] == FIRST_BYTE_FINAL):
            raise GuardError("守门 profile='rehearse'：无写盘演练永不放行首字节 0x03 末包（即使携带写授权也拒绝）")
        if kind == "cont":
            return kind
        if kind == "command" and (b[4], b[5]) in ((0x04, 0x1A), (0x00, 0x20), (0x01, 0x20), (0x03, 0x1D)):
            return kind
        raise GuardError("守门 profile='rehearse'：只允许协议第 1–5 步命令帧 (04,1A)/(00,20)/(01,20)/(03,1D) 与 0x02 续帧")
    if p == "flash":
        return kind
    raise GuardError("未知的守门 profile=%r：拒绝发送（默认拒绝未知模式）" % (profile,))


def guard_bare_byte(data: bytes) -> None:
    """主机→设备的裸字节只允许 1 字节 0x06（应答帧后的会话收尾，event12.md:127）。

    0x1B 续帧（沿用旧长度，风险高）、0x00/0xFF 轮询（无固件依据）、0x15 等一律不发。
    """
    if not isinstance(data, (bytes, bytearray)) or bytes(data) not in ALLOWED_BARE_BYTES:
        raise GuardError(
            "拒绝发送裸字节 %s：主机→设备只允许 1 字节 0x06（应答帧后的会话收尾）；"
            "0x1B 续帧、0x00/0xFF 轮询、0x15 等永不发送"
            % (bytes(data).hex(" ") if isinstance(data, (bytes, bytearray)) and len(data) else repr(data)))


def send_frame(dev: Any, frame: bytes, auth: Optional[WriteAuthorization] = None,
               timeout: int = SEND_TIMEOUT_MS, profile: Optional[str] = None) -> str:
    """唯一把 frame 写到 EP 0x01 的入口：先过 guard_frame，再**整包一次** dev.write。

    为什么必须整包一次写：实测把帧拆成「4 字节头 + L+2」两次 bulk 写，固件回裸 0x11
    （命令错误），拿不到应答帧（event12.md:133；HANDOFF.md:80）。所以这里只调用一次 dev.write，
    绝不拆分、绝不循环写。
    """
    kind = guard_frame(frame, auth=auth, profile=profile)
    if kind == "final":
        if _final_state["sent"]:
            raise GuardError("拒绝再次发送 0x03 末包：整个流程只允许恰好一帧末包")
        # 在 dev.write 之前就置位：即使 write 抛错（字节可能已发出），也不允许再试第二帧末包。
        _final_state["sent"] = True
    written = dev.write(EP_OUT, frame, timeout=timeout)
    if written is not None and int(written) != len(frame):
        raise IOError("dev.write 只写出 %d/%d 字节（不重试；若这是末包请按『已发出』处理）"
                      % (int(written), len(frame)))
    return kind


def send_session_close(dev: Any) -> None:
    """应答帧之后的会话收尾：向 EP 0x01 发 1 字节 0x06（event12.md:127,150,154）。"""
    guard_bare_byte(b"\x06")
    written = dev.write(EP_OUT, b"\x06", timeout=CLOSE_TIMEOUT_MS)
    # 和 send_frame 一样检查返回值：1 字节短写（0 字节）必须报错，不能让调用方以为收尾已发出。
    if written is not None and int(written) != 1:
        raise IOError("dev.write 只写出 %s/1 字节（1 字节 0x06 收尾未写完）" % (written,))


# ---------------------------------------------------------------------------
# 应答解析
# ---------------------------------------------------------------------------

def parse_reply_frame(raw: bytes) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """解析设备→主机应答帧：03 <seq> <u16 L LE> <payload> <u16 sum16 LE>（event12.md:120-121）。

    返回 (info, error)。info = {flag, seq, len, payload, sum_field, sum_calc, sum_ok}。
    """
    if len(raw) < 6:
        return None, "应答帧太短（%d 字节）" % len(raw)
    flag = raw[0]
    if flag != 0x03:
        return None, "首字节不是 0x03（收到 0x%02X）" % flag
    seq = raw[1]
    plen = struct.unpack_from("<H", raw, 2)[0]
    if len(raw) != plen + 6:
        return None, "长度字段 L=%d 与实际总长 %d 不符（应为 %d）" % (plen, len(raw), plen + 6)
    payload = raw[4:4 + plen]
    sum_field = struct.unpack_from("<H", raw, 4 + plen)[0]
    sum_calc = sum16(payload)
    return {"flag": flag, "seq": seq, "len": plen, "payload": payload,
            "sum_field": sum_field, "sum_calc": sum_calc, "sum_ok": sum_field == sum_calc}, None


def describe_bare_byte(b: int) -> str:
    if b == 0x06:
        return "0x06 = ACK/成功"
    if b == 0x15:
        return "0x15 = 重试/NAK（请原帧重发；同一帧最多 6 次，第 7 次回 0x18）"
    if b == 0x11:
        return "0x11 = 命令错误（未知命令/参数）"
    if b == 0x18:
        return "0x18 = 数据/状态错误（seq 错/子命令错/状态非法/重试耗尽）"
    return "0x%02X = 未知裸字节" % b


def describe_raw_reply(raw: bytes) -> str:
    if len(raw) == 1:
        return describe_bare_byte(raw[0])
    return "非单字节应答（帧头 0x%02X）" % raw[0] if raw else "空应答"


def _format_hex(data: bytes, limit: int = 48) -> str:
    if len(data) <= limit:
        return data.hex(" ")
    return data[:limit].hex(" ") + " …（共 %d 字节）" % len(data)


def _format_exc(e: BaseException) -> str:
    text = "%s: %s" % (type(e).__name__, e)
    errno = getattr(e, "errno", None)
    if errno is not None and ("[Errno %s]" % errno) not in text:
        text = "[Errno %s] %s" % (errno, text)
    return text


# ---------------------------------------------------------------------------
# 固件硬校验（大小 + SHA-256；没有覆盖开关）
# ---------------------------------------------------------------------------

def validate_firmware_bytes(data: bytes) -> str:
    """硬校验官方 3.2-cn 包（HANDOFF.md:21,141；README.md:70-71）。

    大小必须 11,704,832 字节，SHA-256 必须匹配；不匹配抛 FirmwareError。
    **不提供覆盖开关**：没有任何参数/环境变量能绕过（任务要求：默认且唯一行为是拒绝）。
    """
    if len(data) != EXPECT_SIZE:
        raise FirmwareError("固件大小不对：%d 字节，必须是 %d 字节（官方 3.2-cn firmware.bin）"
                            % (len(data), EXPECT_SIZE))
    digest = hashlib.sha256(data).hexdigest()
    if not hmac.compare_digest(digest, EXPECT_SHA256):
        raise FirmwareError(
            "固件 SHA-256 不匹配：\n    实际 %s\n    期望 %s\n"
            "  必须是官方 3.2-cn firmware.bin；不要用 %s。" % (digest, EXPECT_SHA256, FW_DO_NOT_USE))
    return digest


def _firmware_header_summary(data: bytes) -> str:
    """只读地摘出包内文本头（仅展示，不参与守门）。"""
    try:
        head = data[:0x80].split(b"\r\n", 1)[0].split(b"\n", 1)[0].split(b"\x00", 1)[0]
        return head.decode("ascii", "replace").strip()
    except Exception:
        return ""


def _zip_firmware_candidates(zpath: str) -> List[Tuple[str, int]]:
    """只读列出 zip 中 basename 为 firmware.bin（大小写不敏感）的文件条目（不解压落盘）。"""
    out: List[Tuple[str, int]] = []
    try:
        with zipfile.ZipFile(zpath, "r") as zf:
            for zi in zf.infolist():
                fn = zi.filename or ""
                if fn.endswith("/"):
                    continue
                base = fn.replace("\\", "/").rsplit("/", 1)[-1]
                if base.lower() == "firmware.bin":
                    out.append((fn, int(zi.file_size)))
    except Exception as e:
        raise FirmwareError("无法读取 ZIP 文件 %s：%s" % (zpath, _format_exc(e)))
    return out


def load_and_validate_firmware(path: str) -> Tuple[bytes, Dict[str, Any]]:
    """读固件并校验（支持官方 3.2-cn.zip 原包直接读取，内存解压不落盘）；返回 (bytes, info)。

    硬校验不变：大小 11,704,832 且 SHA-256 必须等于 EXPECT_SHA256，否则抛 FirmwareError。
    """
    if not path:
        raise FirmwareError("没有给固件路径（--firmware），自动查找也未找到官方固件")
    path = os.fspath(path)
    if not os.path.isfile(path):
        raise FirmwareError("找不到固件文件：%s" % path)
    is_zip = False
    try:
        is_zip = zipfile.is_zipfile(path)
    except Exception:
        is_zip = False
    if is_zip:
        entries = _zip_firmware_candidates(path)
        size_matched = [(fn, sz) for fn, sz in entries if sz == EXPECT_SIZE]
        digests_seen: List[str] = []
        for fn, _sz in size_matched:
            try:
                with zipfile.ZipFile(path, "r") as zf:
                    data = zf.read(fn)
            except Exception as e:
                raise FirmwareError("读取 ZIP 内条目 %s 失败：%s" % (fn, _format_exc(e)))
            if len(data) != EXPECT_SIZE:
                continue
            digest = hashlib.sha256(data).hexdigest()
            digests_seen.append(digest)
            if hmac.compare_digest(digest, EXPECT_SHA256):
                info = {
                    "path": os.path.abspath(path),
                    "source": os.path.abspath(path) + "!" + fn,
                    "zip_path": os.path.abspath(path),
                    "entry": fn,
                    "container": "zip",
                    "size": len(data),
                    "sha256": digest,
                    "header": _firmware_header_summary(data),
                }
                return data, info
        detail_bits = []
        if not entries:
            detail_bits.append("压缩包内没有找到 firmware.bin 条目")
        else:
            detail_bits.append("包内 firmware.bin 条目及大小：" + ", ".join(
                "%s(%d 字节)" % (fn, sz) for fn, sz in entries[:8]))
        if digests_seen:
            detail_bits.append("大小匹配条目的实际 SHA-256：" + ", ".join(digests_seen[:4]))
        raise FirmwareError(
            "ZIP 包不是官方 3.2-cn 包或含 3.2-f3/修改版，已拒绝：%s\n  %s\n"
            "  期望大小：%d 字节；期望 SHA-256：%s\n  禁止使用：%s"
            % (path, "；".join(detail_bits), EXPECT_SIZE, EXPECT_SHA256, FW_DO_NOT_USE))
    size = os.path.getsize(path)
    if size != EXPECT_SIZE:
        raise FirmwareError(
            "固件大小不对：%s 是 %d 字节，必须是 %d 字节（官方 3.2-cn firmware.bin；"
            "也支持直接给官方 3.2-cn.zip 路径）。不是官方 3.2-cn 包或含 3.2-f3/修改版，已拒绝。"
            % (path, size, EXPECT_SIZE))
    with open(path, "rb") as f:
        data = f.read()
    digest = validate_firmware_bytes(data)
    info = {
        "path": os.path.abspath(path),
        "source": os.path.abspath(path),
        "container": "file",
        "size": len(data),
        "sha256": digest,
        "header": _firmware_header_summary(data),
    }
    return data, info


def find_candidate_firmwares(extra_dirs: Optional[Sequence[str]] = None) -> List[str]:
    """在常见目录顶层查找能通过官方 3.2-cn 大小+SHA-256 校验的 firmware.bin 或 .zip。

    扫描目录：脚本所在目录、当前工作目录、~/Downloads、~/下载，外加 extra_dirs。
    每个目录最多检查 30 个 zip（仅查文件大小在 EXPECT_SIZE..30MiB 之间且条目大小匹配的 zip）。
    返回去重并保持顺序的完整路径字符串列表（zip 原样返回 zip 路径，可直接传给
    load_and_validate_firmware）。只读校验，不碰 USB、不解压落盘。
    """
    raw_dirs: List[str] = []
    try:
        raw_dirs.append(str(Path(__file__).resolve().parent))
    except Exception:
        pass
    raw_dirs.extend([os.getcwd(), os.path.join(os.path.expanduser("~"), "Downloads"),
                     os.path.join(os.path.expanduser("~"), "下载")])
    for d in (extra_dirs or []):
        if d:
            raw_dirs.append(os.fspath(d))
    dirs: List[str] = []
    seen_dirs = set()
    for d in raw_dirs:
        try:
            key = os.path.normcase(os.path.abspath(d))
        except Exception:
            continue
        if key not in seen_dirs:
            seen_dirs.add(key)
            dirs.append(d)

    found: List[str] = []
    seen_found = set()

    def _consider(p: str) -> bool:
        try:
            load_and_validate_firmware(p)
        except Exception:
            return False
        key = os.path.normcase(os.path.abspath(p))
        if key not in seen_found:
            seen_found.add(key)
            found.append(os.path.abspath(p))
            return True
        return False

    for d in dirs:
        try:
            if not os.path.isdir(d):
                continue
            names = sorted(os.listdir(d))
        except OSError:
            continue
        # 先查顶层 firmware.bin（大小写不敏感）
        for name in names:
            if name.lower() == "firmware.bin":
                p = os.path.join(d, name)
                try:
                    if os.path.isfile(p):
                        _consider(p)
                except OSError:
                    pass
        # 再查顶层 zip（每目录最多 30 个，大小 EXPECT_SIZE..30MiB）
        zip_count = 0
        max_zip_size = 30 * 1024 * 1024
        for name in names:
            if not name.lower().endswith(".zip"):
                continue
            p = os.path.join(d, name)
            try:
                if not os.path.isfile(p):
                    continue
                st_size = os.path.getsize(p)
            except OSError:
                continue
            if st_size < EXPECT_SIZE or st_size > max_zip_size:
                continue
            zip_count += 1
            if zip_count > 30:
                break
            _consider(p)
    return found


def _resolve_firmware_path(firmware_arg: Optional[str], say: Callable[[str], None],
                           finder: Optional[Callable[[], List[str]]] = None) -> str:
    """--firmware 给了就用；没给自动 find_candidate_firmwares()，找不到抛 FirmwareError。"""
    if firmware_arg:
        return firmware_arg
    cands = (finder or find_candidate_firmwares)()
    if cands:
        say("未指定 --firmware，自动找到已验证的官方 3.2-cn 固件：%s" % cands[0])
        if len(cands) > 1:
            say("（另有 %d 个候选：%s）" % (len(cands) - 1, ", ".join(cands[1:3])))
        return cands[0]
    raise FirmwareError(
        "未指定 --firmware，且在脚本目录、当前目录、~/Downloads、~/下载 中自动查找官方 3.2-cn 固件"
        "（firmware.bin 或 3.2-cn.zip）均未找到通过大小+SHA-256 校验的文件。请用 --firmware PATH 指定。"
    )


# ---------------------------------------------------------------------------
# 运行记录（bundle 的「最近一次命令与输出」从这里读）
# ---------------------------------------------------------------------------

STATE_ENV = "YI_M1_RESCUE_STATE_DIR"
STATE_FILE = "last_run.json"


def state_dir() -> str:
    """最近一次运行记录的位置。优先环境变量 YI_M1_RESCUE_STATE_DIR，否则用户在系统里的缓存目录。"""
    override = os.environ.get(STATE_ENV)
    if override:
        return override
    sysname = platform.system()
    if sysname == "Windows":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "yi-m1-rescue")
    if sysname == "Darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Caches", "yi-m1-rescue")
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "yi-m1-rescue")


def state_path() -> str:
    return os.path.join(state_dir(), STATE_FILE)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _redact_argv(argv: List[str]) -> List[str]:
    """把 --api-key 的值从 argv 里抹掉（不写进运行记录）。"""
    out: List[str] = []
    skip_next = False
    for item in argv:
        if skip_next:
            out.append("<已隐去>")
            skip_next = False
            continue
        if item in ("--api-key", "--api_key"):
            out.append(item)
            skip_next = True
            continue
        if item.startswith("--api-key=") or item.startswith("--api_key="):
            out.append(item.split("=", 1)[0] + "=<已隐去>")
            continue
        out.append(item)
    return out


class RunLog:
    """一次子命令运行的记录；结束时写进状态文件（写失败不影响退出码）。bundle 自己不写。"""

    def __init__(self, command: str, argv: Optional[Sequence[str]] = None) -> None:
        self.command = command
        self.argv = _redact_argv(list(argv if argv is not None else sys.argv))
        self.steps: List[Dict[str, Any]] = []
        self.lines: List[str] = []
        self.device: Dict[str, Any] = {}
        self.permission_error: Optional[str] = None
        self.extra: Dict[str, Any] = {}
        self.started = _now_iso()

    def say(self, text: str = "") -> None:
        text = redact_secrets(text)
        if not getattr(self, "quiet", False):
            print(text)
        self.lines.append(text)
        if len(self.lines) > 400:
            self.lines = self.lines[-400:]

    def step(self, name: str, ok: bool, detail: str = "") -> None:
        self.steps.append({"name": name, "ok": bool(ok), "detail": detail})
        self.say("  %s %s%s" % ("✓" if ok else "✗", name, (" —— " + detail) if detail else ""))

    def save(self, exit_code: int) -> None:
        entry = {
            "time": self.started,
            "command": self.command,
            "argv": self.argv,
            "exit_code": int(exit_code),
            "device": self.device,
            "permission_error": self.permission_error,
            "steps": self.steps,
            "output_tail": self.lines[-80:],
            "extra": self.extra,
        }
        try:
            d = state_dir()
            os.makedirs(d, exist_ok=True)
            p = state_path()
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(redact_secrets(json.dumps(entry, ensure_ascii=False, indent=2)))
            os.replace(tmp, p)
        except OSError:
            pass
        except Exception:
            pass


def read_last_run() -> Optional[Dict[str, Any]]:
    try:
        with open(state_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 跨平台后端与设备枚举
# ---------------------------------------------------------------------------

def load_backend() -> Tuple[Any, Optional[str], List[str]]:
    """加载 libusb 后端：先系统 libusb-1.0，失败再 libusb-package。

    返回 (backend|None, source|None, errors)。不接触设备。
    """
    errors: List[str] = []
    try:
        import usb.backend.libusb1 as libusb1
    except Exception as e:
        return None, None, ["无法 import pyusb（%s）" % _format_exc(e)]
    try:
        backend = libusb1.get_backend()
        if backend is not None:
            return backend, "系统 libusb-1.0（usb.backend.libusb1.get_backend()）", errors
        errors.append("usb.backend.libusb1.get_backend() 返回 None：系统找不到 libusb-1.0")
    except Exception as e:
        errors.append("usb.backend.libusb1.get_backend() 异常：%s" % _format_exc(e))
    try:
        import libusb_package
    except ImportError:
        errors.append("未安装 libusb-package（可选回退）")
    except Exception as e:
        errors.append("import libusb_package 异常：%s" % _format_exc(e))
    else:
        try:
            backend = libusb_package.get_libusb1_backend()
            if backend is not None:
                return backend, "libusb-package（自带 libusb；版本 %s）" % getattr(libusb_package, "__version__", "未知"), errors
            errors.append("libusb_package.get_libusb1_backend() 返回 None")
        except Exception as e:
            errors.append("libusb_package.get_libusb1_backend() 异常：%s" % _format_exc(e))
    return None, None, errors


def backend_install_hints(sysname: str) -> List[str]:
    py = sys.executable or "python3"
    if sysname == "Linux":
        return [
            "安装 pyusb：%s -m pip install pyusb" % py,
            "系统需要 libusb-1.0：Debian/Ubuntu `sudo apt install libusb-1.0-0`；Fedora `sudo dnf install libusb1`；Arch `sudo pacman -S libusb`",
            "或装自带 libusb 的轮子：%s -m pip install libusb-package（本工具优先系统 libusb，找不到再用它）" % py,
        ]
    if sysname == "Windows":
        return [
            "安装 pyusb：%s -m pip install pyusb libusb-package" % py,
            "Windows 上建议一起装 libusb-package（自带 libusb-1.0.dll，不用自己找 dll）",
        ]
    if sysname == "Darwin":
        return [
            "安装 pyusb：%s -m pip install pyusb" % py,
            "系统需要 libusb：brew install libusb（或 %s -m pip install libusb-package 自带 dylib）" % py,
        ]
    return ["安装 pyusb，并确保系统有 libusb-1.0"]


def _read_sysfs_text(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def _read_sysfs_bytes(path: str) -> Optional[bytes]:
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _u16(buf: bytes, off: int) -> int:
    return buf[off] | (buf[off + 1] << 8)


def parse_descriptors(raw: bytes) -> Dict[str, Any]:
    """解析 Linux sysfs `descriptors` 原始字节（设备描述符 + 配置描述符树）。纯本地解析。"""
    out: Dict[str, Any] = {"device": {}, "configs": [], "endpoints": []}
    i = 0
    n = len(raw)
    cur_cfg: Optional[Dict[str, Any]] = None
    while i + 2 <= n:
        blen = raw[i]
        btype = raw[i + 1]
        if blen < 2 or i + blen > n:
            out["parse_error"] = "描述符在偏移 %d 处长度异常（bLength=%d）" % (i, blen)
            break
        chunk = raw[i:i + blen]
        if btype == 0x01 and blen >= 18:
            out["device"] = {
                "bLength": blen, "bcdUSB": _u16(chunk, 2), "bDeviceClass": chunk[4],
                "bDeviceSubClass": chunk[5], "bDeviceProtocol": chunk[6],
                "bMaxPacketSize0": chunk[7], "idVendor": _u16(chunk, 8), "idProduct": _u16(chunk, 10),
                "bcdDevice": _u16(chunk, 12), "iManufacturer": chunk[14], "iProduct": chunk[15],
                "iSerialNumber": chunk[16], "bNumConfigurations": chunk[17],
            }
        elif btype == 0x02 and blen >= 9:
            cur_cfg = {
                "wTotalLength": _u16(chunk, 2), "bNumInterfaces": chunk[4],
                "bConfigurationValue": chunk[5], "iConfiguration": chunk[6],
                "bmAttributes": chunk[7], "bMaxPower": chunk[8], "interfaces": [],
            }
            out["configs"].append(cur_cfg)
        elif btype == 0x04 and blen >= 9 and cur_cfg is not None:
            cur_cfg["interfaces"].append({
                "bInterfaceNumber": chunk[2], "bAlternateSetting": chunk[3],
                "bNumEndpoints": chunk[4], "bInterfaceClass": chunk[5],
                "bInterfaceSubClass": chunk[6], "bInterfaceProtocol": chunk[7], "endpoints": [],
            })
        elif btype == 0x05 and blen >= 7 and cur_cfg is not None and cur_cfg["interfaces"]:
            ep = {"bEndpointAddress": chunk[2], "bmAttributes": chunk[3],
                  "wMaxPacketSize": _u16(chunk, 4), "bInterval": chunk[6]}
            cur_cfg["interfaces"][-1]["endpoints"].append(ep)
            out["endpoints"].append(ep)
        i += blen
    return out


def _linux_sysfs_device(dev: Any) -> Optional[str]:
    """在 /sys/bus/usb/devices 下按 busnum/devnum 找到设备目录（判断 sysfs 属主用 uid/gid 属主会变）。"""
    base = "/sys/bus/usb/devices"
    try:
        names = os.listdir(base)
    except OSError:
        return None
    for name in names:
        d = os.path.join(base, name)
        bus_txt = _read_sysfs_text(os.path.join(d, "busnum"))
        dev_txt = _read_sysfs_text(os.path.join(d, "devnum"))
        try:
            if int(bus_txt or "") == dev.bus and int(dev_txt or "") == dev.address:
                return d
        except (TypeError, ValueError):
            continue
    return None


def _linux_permission_check(dev: Any) -> Dict[str, Any]:
    """检查 /dev/bus/usb/BBB/DDD 的权限（只 stat + open 节点，不传输任何 USB 数据）。"""
    out: Dict[str, Any] = {
        "node": None, "exists": False, "mode": None, "owner": None, "group": None,
        "readable": None, "writable": None, "os_open_ok": None, "error_text": None,
        "udev_rule_installed": None, "udev_rule_paths_checked": [], "ok": False,
    }
    rule_paths = [
        "/etc/udev/rules.d/99-xacti-296b.rules",
        "/run/udev/rules.d/99-xacti-296b.rules",
        "/usr/lib/udev/rules.d/99-xacti-296b.rules",
        "/lib/udev/rules.d/99-xacti-296b.rules",
    ]
    out["udev_rule_paths_checked"] = rule_paths
    out["udev_rule_installed"] = any(os.path.isfile(p) for p in rule_paths)
    if dev.bus is None or dev.address is None:
        out["error_text"] = "无法从 pyusb 得到 bus/address，不能定位 /dev/bus/usb 节点"
        return out
    node = "/dev/bus/usb/%03d/%03d" % (dev.bus, dev.address)
    out["node"] = node
    try:
        st = os.stat(node)
    except OSError as e:
        out["error_text"] = "%s" % e
        return out
    out["exists"] = True
    out["mode"] = "0%o" % (st.st_mode & 0o7777)
    try:
        import pwd
        out["owner"] = "%s(uid=%d)" % (pwd.getpwuid(st.st_uid).pw_name, st.st_uid)
    except Exception:
        out["owner"] = "uid=%d" % st.st_uid
    try:
        import grp
        out["group"] = "%s(gid=%d)" % (grp.getgrgid(st.st_gid).gr_name, st.st_gid)
    except Exception:
        out["group"] = "gid=%d" % st.st_gid
    out["readable"] = os.access(node, os.R_OK)
    out["writable"] = os.access(node, os.W_OK)
    try:
        fd = os.open(node, os.O_RDWR)
        os.close(fd)
        out["os_open_ok"] = True
        out["ok"] = True
    except OSError as e:
        out["os_open_ok"] = False
        out["ok"] = False
        out["error_text"] = "%s" % e    # 权限错误原文，例如 [Errno 13] Permission denied: '/dev/bus/usb/003/004'
    return out


def _pyusb_basic_report(dev: Any) -> Dict[str, Any]:
    """非 Linux：只用 pyusb 已缓存的设备描述符字段（不调用 get_string / get_active_configuration，不发控制请求）。"""
    return {
        "bLength": getattr(dev, "bLength", None),
        "bcdUSB": getattr(dev, "bcdUSB", None),
        "bDeviceClass": getattr(dev, "bDeviceClass", None),
        "bDeviceSubClass": getattr(dev, "bDeviceSubClass", None),
        "bDeviceProtocol": getattr(dev, "bDeviceProtocol", None),
        "bMaxPacketSize0": getattr(dev, "bMaxPacketSize0", None),
        "idVendor": getattr(dev, "idVendor", None),
        "idProduct": getattr(dev, "idProduct", None),
        "bcdDevice": getattr(dev, "bcdDevice", None),
        "bNumConfigurations": getattr(dev, "bNumConfigurations", None),
    }


def collect_device_status(usb_mod: Any, backend: Any) -> Dict[str, Any]:
    """只做只读枚举 + 只读系统文件检查；**不发送任何 USB 数据**、不 claim 接口。

    - Linux：读 /sys 拿描述符（纯文件），再 stat + open /dev/bus/usb 节点测权限（open 不传输数据）。
    - Windows / macOS：只用 pyusb 缓存的设备描述符字段；不尝试打开设备。
    返回 dict（doctor 打印 + bundle JSON 共用）。
    """
    sysname = platform.system()
    info: Dict[str, Any] = {
        "vid": "0x%04X" % VID, "pid": "0x%04X" % PID, "enumerated": False, "error": None,
        "bus": None, "address": None, "speed": None, "speed_text": None,
        "source": None, "descriptors": None, "sysfs": None, "sysfs_fields": None,
        "permission": None, "skipped": False,
    }
    try:
        dev = usb_mod.core.find(idVendor=VID, idProduct=PID, backend=backend)
    except Exception as e:
        info["error"] = _format_exc(e)
        return info
    if dev is None:
        return info
    info["enumerated"] = True
    info["bus"] = dev.bus
    info["address"] = dev.address
    info["speed"] = getattr(dev, "speed", None)
    info["speed_text"] = _speed_text(info["speed"])
    if sysname == "Linux":
        sysdir = _linux_sysfs_device(dev)
        info["sysfs"] = sysdir
        if sysdir:
            fields: Dict[str, Any] = {}
            for key in ("idVendor", "idProduct", "bcdDevice", "bDeviceClass", "manufacturer",
                        "product", "serial", "speed", "bConfigurationValue", "bNumInterfaces",
                        "busnum", "devnum"):
                val = _read_sysfs_text(os.path.join(sysdir, key))
                if val is not None:
                    fields[key] = val
            info["sysfs_fields"] = fields
            raw = _read_sysfs_bytes(os.path.join(sysdir, "descriptors"))
            if raw:
                info["descriptors"] = parse_descriptors(raw)
                info["source"] = "Linux sysfs %s/descriptors（纯文件读取，未访问设备）" % sysdir
        info["permission"] = _linux_permission_check(dev)
    else:
        info["descriptors"] = _pyusb_basic_report(dev)
        info["source"] = "pyusb 设备描述符缓存（未发控制请求）"
        if sysname == "Windows":
            note = ("Windows 没有 /dev 节点权限概念；能否打开取决于 296b:0001 是否绑了 WinUSB/libusb 驱动"
                    "（probe 打开失败时用 Zadig 重新绑定）")
        elif sysname == "Darwin":
            note = "macOS 不需要绑驱动；能否打开只取决于系统里是否有 libusb"
        else:
            note = "非 Linux 系统：不检查文件权限"
        info["permission"] = {"applicable": False, "ok": None, "note": note}
    return info


def _speed_text(speed: Any) -> str:
    mapping = {0: "未知", 1: "Low (1.5 Mbps)", 2: "Full (12 Mbps)", 3: "High (480 Mbps)",
               4: "Super (5 Gbps)", 5: "Super+ (10 Gbps)"}
    if isinstance(speed, int):
        return mapping.get(speed, "枚举值 %d" % speed)
    return str(speed)


def _ep_type(attr: int) -> str:
    t = attr & 0x03
    return {0: "control", 1: "isochronous", 2: "bulk", 3: "interrupt"}.get(t, "?")


# ---------------------------------------------------------------------------
# 打开设备（probe / rehearse / flash 用）
# ---------------------------------------------------------------------------

def _permission_denied(e: BaseException) -> bool:
    errno = getattr(e, "errno", None)
    text = str(e)
    return (errno in (13, 1) or "Access denied" in text or "Permission denied" in text
            or "Insufficient permissions" in text)


def _not_configured_error(e: BaseException) -> bool:
    """是否为「设备尚未配置」错误。

    pyusb 的 Device.get_active_configuration() 在设备未配置时抛 USBError('Configuration not set')
    （.venv .../usb/core.py:262）；只有这种错误才应该兜底调标准 SET_CONFIGURATION(1)，
    设备掉线/权限被拒等其它错误必须原样上抛，不能被掩盖。
    """
    text = str(e).lower()
    return "configuration not set" in text or "not configured" in text


def no_device_sentence(sysname: str) -> str:
    extra = ""
    if sysname == "Linux":
        extra = "（`lsusb -d 296b:0001` 应显示 XACTI DSC (for BOOT)）"
    elif sysname == "Windows":
        extra = "（设备管理器里应出现 XACTI DSC (for BOOT) / USB\\VID_296B&PID_0001；Code 28 无驱动属预期，需用 Zadig 绑 WinUSB）"
    return ("未找到 296b:0001（XACTI DSC (for BOOT)）。相机开机运行 MAIN 时不会枚举这个 ID —— "
            "这是正常的，只有 BOOT USB 模式才枚举。请让相机进入 BOOT USB 模式：电源开关 ON，按住背面 ▷ 和 ○，"
            "装入充满电的电池，保持 1–2 秒再松手，然后重试%s。" % extra)


def open_failure_sentence(sysname: str, raw_text: str) -> str:
    if sysname == "Windows":
        return ("无法打开 296b:0001 设备（原文：%s）。Windows 上最常见的原因是 296b:0001 还没绑定 WinUSB/libusb 驱动："
                "用 Zadig（管理员）选 XACTI DSC (for BOOT) → 目标驱动 WinUSB → Install，再重插相机/重新进 BOOT 模式；"
                "若已绑好，请确认没有其它程序占用设备。" % raw_text)
    if sysname == "Darwin":
        return ("无法打开 296b:0001 设备（原文：%s）。请确认已安装 libusb（brew install libusb，或 pip install libusb-package "
                "自带 dylib），并确认没有其它程序占用设备。" % raw_text)
    if sysname == "Linux":
        return ("无法打开 296b:0001 设备（原文：%s）。当前用户对 /dev/bus/usb 节点没有读写权限："
                "请按 doctor 的提示安装 udev 规则（99-xacti-296b.rules）或临时 chmod 0666 后重插相机；"
                "不要用 sudo 跑本脚本。" % raw_text)
    return ("无法打开 296b:0001 设备（原文：%s）。请检查权限（Linux 需 udev 规则，Windows 需 WinUSB 驱动，"
            "macOS 需 libusb）。" % raw_text)


def cleanup_device(dev: Any, usb_mod: Any) -> None:
    try:
        usb_mod.util.release_interface(dev, INTERFACE)
    except Exception:
        pass
    try:
        usb_mod.util.dispose_resources(dev)
    except Exception:
        pass


def open_rescue_device(usb_mod: Any, backend: Any, say: Callable[[str], None],
                       rec: Optional[RunLog] = None) -> Tuple[Any, int, str]:
    """打开 296b:0001 并 claim 接口 0；失败返回 (None, 退出码, 一句话原因)。

    只做 open + claim + 读配置描述符（仅当设备未配置时按 HANDOFF.md:115 调标准 SET_CONFIGURATION(1)），
    不发任何 hostcomm 帧。打开后校验端点确实是 EP 0x01 Bulk OUT / EP 0x82 Bulk IN（实测描述符），
    不符就拒绝发任何帧。
    """
    sysname = platform.system()
    try:
        dev = usb_mod.core.find(idVendor=VID, idProduct=PID, backend=backend)
    except Exception as e:
        text = _format_exc(e)
        if _permission_denied(e):
            if rec is not None:
                rec.permission_error = text
            return None, EXIT_OPEN, open_failure_sentence(sysname, text)
        return None, EXIT_NO_DEVICE, "查找 296b:0001 时出错：%s" % text
    if dev is None:
        return None, EXIT_NO_DEVICE, no_device_sentence(sysname)
    if rec is not None:
        rec.device.update({"found": True, "bus": dev.bus, "address": dev.address,
                           "speed": getattr(dev, "speed", None)})
    try:
        # 只 open 设备句柄，不传输数据（probe_296b_linux.py:120-129 同做法）；先显式打开是为了
        # 在最早处给出清楚的权限/驱动错误，否则会在后面读描述符时变成模糊异常。
        managed_open = getattr(getattr(dev, "_ctx", None), "managed_open", None)
        if managed_open is not None:
            managed_open()
    except Exception as e:
        text = _format_exc(e)
        if rec is not None:
            rec.permission_error = text
        return None, EXIT_OPEN, open_failure_sentence(sysname, text)

    claim_err: Optional[BaseException] = None
    try:
        usb_mod.util.claim_interface(dev, INTERFACE)
    except Exception as e:
        claim_err = e
        if sysname in ("Linux", "Darwin"):
            # 本设备在 Linux 上接口 0 无内核驱动（HANDOFF.md:17）；万一被别的驱动占着，尝试 detach 后再 claim。
            try:
                usb_mod.util.detach_kernel_driver(dev, INTERFACE)
                usb_mod.util.claim_interface(dev, INTERFACE)
                claim_err = None
            except Exception as e2:
                claim_err = e2
    if claim_err is not None:
        text = _format_exc(claim_err)
        if rec is not None:
            rec.permission_error = text
        cleanup_device(dev, usb_mod)
        return None, EXIT_OPEN, open_failure_sentence(sysname, "claim 接口 0 失败：" + text)

    # 读配置描述符并校验端点（读描述符是只读的；未配置时按 HANDOFF.md:115 调标准 SET_CONFIGURATION(1)）
    try:
        try:
            cfg = dev.get_active_configuration()
        except Exception as e:
            # 只对「设备未配置」兜底 SET_CONFIGURATION(1)；其它错误（掉线、权限、I/O 失败）不掩盖。
            if not _not_configured_error(e):
                raise
            dev.set_configuration(1)
            cfg = dev.get_active_configuration()
    except Exception as e:
        text = _format_exc(e)
        cleanup_device(dev, usb_mod)
        if _permission_denied(e) and rec is not None:
            rec.permission_error = text
        return None, EXIT_PROTOCOL, "读配置描述符失败（%s）；没有发送任何 hostcomm 帧。请先用 doctor 查看设备状态。" % text

    eps: List[Tuple[int, int, int]] = []
    try:
        for intf in cfg:
            for ep in intf:
                eps.append((int(ep.bEndpointAddress), int(ep.bmAttributes), int(ep.wMaxPacketSize)))
    except Exception as e:
        cleanup_device(dev, usb_mod)
        return None, EXIT_PROTOCOL, "遍历配置描述符失败（%s）；没有发送任何 hostcomm 帧。" % _format_exc(e)

    has_out = any(a == EP_OUT and (attr & 0x03) == 0x02 for a, attr, _ in eps)
    has_in = any(a == EP_IN and (attr & 0x03) == 0x02 for a, attr, _ in eps)
    if not (has_out and has_in):
        desc = ", ".join("0x%02X(attr=0x%02X,maxPacket=%d)" % e for e in eps) or "无"
        cleanup_device(dev, usb_mod)
        return None, EXIT_PROTOCOL, (
            "设备的端点与已知 296b:0001 BOOT 设备不符（找不到 EP 0x01 Bulk OUT 或 EP 0x82 Bulk IN；实际端点：%s）。"
            "拒绝发送任何帧。" % desc)
    if rec is not None:
        rec.device["endpoints"] = ["0x%02X" % a for a, _, _ in eps]
    say("设备已打开并 claim 接口 0：bus=%s address=%s；端点 0x01 Bulk OUT / 0x82 Bulk IN 校验通过" % (dev.bus, dev.address))
    return dev, EXIT_OK, ""


# ---------------------------------------------------------------------------
# 会话与帧交换
# ---------------------------------------------------------------------------

class DeviceSession:
    """一个已打开并 claim 的设备会话。所有发送都经过 send_frame / send_session_close 守门。"""

    def __init__(self, dev: Any, usb_mod: Any, auth: Optional[WriteAuthorization] = None,
                 profile: Optional[str] = None) -> None:
        self.dev = dev
        self.usb_mod = usb_mod
        self.auth = auth
        self.profile = profile

    def send(self, frame: bytes) -> str:
        return send_frame(self.dev, frame, profile=self.profile)

    def send_final(self) -> str:
        if self.profile == "rehearse" or self.profile == "probe" or self.profile == "doctor":
            raise GuardError("当前会话 profile=%r 永不发送 0x03 末包" % self.profile)
        if self.auth is None:
            raise GuardError("没有写授权：拒绝发送 0x03 末包")
        return send_frame(self.dev, self.auth.frame, auth=self.auth, profile=self.profile)

    def close_session(self) -> Optional[str]:
        if self.profile == "doctor":
            return "doctor profile 禁止发送任何字节"
        try:
            send_session_close(self.dev)
            return None
        except Exception as e:
            return _format_exc(e)

    def read_raw(self, timeout: int) -> Tuple[Optional[bytes], Optional[str]]:
        try:
            return bytes(self.dev.read(EP_IN, READ_MAX, timeout=timeout)), None
        except Exception as e:
            return None, _format_exc(e)


def exchange_bare_ack(sess: DeviceSession, frame: bytes, name: str,
                      say: Callable[[str], None], allow_retry: bool = True) -> Dict[str, Any]:
    """发一帧、等裸 0x06 ACK；0x15 原帧重发最多 MAX_RETRIES(6) 次；其它字节/超时立即失败。"""
    resend = 0
    while True:
        try:
            sess.send(frame)
        except GuardError:
            raise
        except Exception as e:
            return {"ok": False, "detail": "%s：发送失败（%s）" % (name, _format_exc(e)),
                    "retries": resend, "raw": None}
        raw, err = sess.read_raw(ACK_TIMEOUT_MS)
        if err is not None:
            return {"ok": False, "detail": "%s：等待 ACK 超时/读取失败（%s）" % (name, err),
                    "retries": resend, "raw": None}
        if raw == b"\x06":
            return {"ok": True, "detail": "收到裸 0x06（ACK）", "retries": resend, "raw": raw}
        if raw == b"\x15":
            if allow_retry and resend < MAX_RETRIES:
                resend += 1
                say("    [%s] 收到 0x15（重试/NAK）→ 原帧重发第 %d/%d 次" % (name, resend, MAX_RETRIES))
                continue
            return {"ok": False,
                    "detail": "%s：连续 %d 次 0x15（重试耗尽：每帧最多原帧重发 %d 次）"
                              % (name, resend + 1, MAX_RETRIES),
                    "retries": resend, "raw": raw}
        return {"ok": False,
                "detail": "%s：收到意外应答 %s ⇒ %s" % (name, _format_hex(raw), describe_raw_reply(raw)),
                "retries": resend, "raw": raw}


def exchange_response_frame(sess: DeviceSession, frame: bytes, expected_payload: Optional[bytes],
                            name: str, say: Callable[[str], None]) -> Dict[str, Any]:
    """发一帧、等设备应答帧 `03 <seq> <L> <payload> <sum16>`；0x15 原帧重发最多 6 次。"""
    resend = 0
    while True:
        try:
            sess.send(frame)
        except GuardError:
            raise
        except Exception as e:
            return {"ok": False, "detail": "%s：发送失败（%s）" % (name, _format_exc(e)),
                    "retries": resend, "raw": None, "payload": None}
        raw, err = sess.read_raw(RESPONSE_TIMEOUT_MS)
        if err is not None:
            return {"ok": False, "detail": "%s：等待应答帧超时/读取失败（%s）" % (name, err),
                    "retries": resend, "raw": None, "payload": None}
        if raw == b"\x15":
            if resend < MAX_RETRIES:
                resend += 1
                say("    [%s] 收到 0x15（重试/NAK）→ 原帧重发第 %d/%d 次" % (name, resend, MAX_RETRIES))
                continue
            return {"ok": False, "detail": "%s：连续 %d 次 0x15（重试耗尽）" % (name, resend + 1),
                    "retries": resend, "raw": raw, "payload": None}
        if len(raw) == 1:
            return {"ok": False,
                    "detail": "%s：收到裸字节 %s ⇒ %s" % (name, raw.hex(" "), describe_bare_byte(raw[0])),
                    "retries": resend, "raw": raw, "payload": None}
        info, perr = parse_reply_frame(raw)
        if perr is not None or info is None:
            return {"ok": False,
                    "detail": "%s：应答帧解析失败（%s）；原始字节 %s" % (name, perr, _format_hex(raw)),
                    "retries": resend, "raw": raw, "payload": None}
        if not info["sum_ok"]:
            return {"ok": False,
                    "detail": "%s：应答帧 sum16 不符（帧尾 0x%04X，重算 0x%04X）；原始字节 %s"
                              % (name, info["sum_field"], info["sum_calc"], _format_hex(raw)),
                    "retries": resend, "raw": raw, "payload": info["payload"]}
        if expected_payload is not None and info["payload"] != expected_payload:
            return {"ok": False,
                    "detail": "%s：应答 payload 不符（期望 %s，收到 %s）；原始字节 %s"
                              % (name, expected_payload.hex(" "), info["payload"].hex(" "), _format_hex(raw)),
                    "retries": resend, "raw": raw, "payload": info["payload"]}
        return {"ok": True,
                "detail": "应答帧正确（seq=%d，L=%d，sum16=0x%04X）"
                          % (info["seq"], info["len"], info["sum_calc"]),
                "retries": resend, "raw": raw, "payload": info["payload"]}


# ---------------------------------------------------------------------------
# 升级计划（所有帧在一次构建里守门校验；rehearse/flash 的帧都从这里来）
# ---------------------------------------------------------------------------

def build_upgrade_frames(fw: bytes, cont_count: int, profile: Optional[str] = None) -> Dict[str, Any]:
    """构造并守门校验第 1–5 步的全部帧（**不构造 0x03 末包**）。

    末包只能由 authorize_write() 生成（flash --confirm-write 专用）。
    """
    if not 0 <= cont_count <= TOTAL_CONT:
        raise ValueError("cont_count 必须在 0..%d" % TOTAL_CONT)
    if len(fw) != EXPECT_SIZE:
        raise FirmwareError("固件长度不是 %d 字节" % EXPECT_SIZE)
    probe = build_cmd_frame(bytes([0x04, 0x1A]))
    unlock = build_cmd_frame(bytes([0x00, 0x20]) + struct.pack("<I", UNLOCK_MAGIC))
    readback = build_cmd_frame(bytes([0x01, 0x20]))
    first = build_cmd_frame(bytes([0x03, 0x1D]) + fw[FIRST_OFFSET:FIRST_OFFSET + CHUNK])
    conts = [build_cont_frame(k % 256, fw[CONT_OFFSET + k * CHUNK:CONT_OFFSET + (k + 1) * CHUNK])
             for k in range(cont_count)]
    for fr in [probe, unlock, readback, first]:
        guard_frame(fr, profile=profile)
    for fr in conts:
        guard_frame(fr, profile=profile)
    return {"probe": probe, "unlock": unlock, "readback": readback, "first": first, "conts": conts}


# ---------------------------------------------------------------------------
# 各步骤（第 1–5 步只碰 RAM；第 6 步不可逆）
# ---------------------------------------------------------------------------

def step_1_probe(sess: DeviceSession, frame: bytes, say: Callable[[str], None], tag: str) -> Tuple[bool, str]:
    say("步骤 %s：只读探针 cmd 4/0x1A（期望应答帧 payload 'Ver-BOOTa\\0'）" % tag)
    say("    发 %d 字节（整包一次写出）：%s" % (len(frame), frame.hex(" ")))
    res = exchange_response_frame(sess, frame, b"Ver-BOOTa\x00", "只读探针", say)
    if not res["ok"]:
        return False, res["detail"] + "（未写闪存）"
    say("    收 %s" % _format_hex(res["raw"]))
    err = sess.close_session()
    if err is not None:
        return False, ("应答帧正确，但补发 1 字节 0x06 收尾失败（%s）；设备可能停在等收尾字节的状态，"
                       "建议断电并重新进 BOOT 模式后再试。" % err)
    say("    已补发 1 字节 0x06 收尾")
    return True, res["detail"]


def step_2_unlock(sess: DeviceSession, frame: bytes, say: Callable[[str], None], tag: str) -> Tuple[bool, str]:
    say("步骤 %s：解锁帧 cmd 0/0x20，u32 0x%08X（只写 RAM [0xC0107B44]）" % (tag, UNLOCK_MAGIC))
    say("    发 %d 字节（整包一次写出）：%s" % (len(frame), frame.hex(" ")))
    res = exchange_bare_ack(sess, frame, "解锁帧", say)
    if not res["ok"]:
        return False, res["detail"] + "（未写闪存；不要继续发首包）"
    say("    收到裸 0x06（cmd 0 的 ACK 本身即会话结束，不补发 0x06）")
    return True, "解锁帧已 ACK（仅写 RAM；必须靠第 3 步回读确认）"


def step_3_readback(sess: DeviceSession, frame: bytes, say: Callable[[str], None], tag: str) -> Tuple[bool, str]:
    say("步骤 %s：解锁回读 cmd 1/0x20（期望应答帧 payload BE BE ED 0F = 0x0FEDBEBE）" % tag)
    say("    发 %d 字节（整包一次写出）：%s" % (len(frame), frame.hex(" ")))
    res = exchange_response_frame(sess, frame, b"\xBE\xBE\xED\x0F", "解锁回读", say)
    if not res["ok"]:
        return False, res["detail"] + "（解锁未生效或协议异常；未写闪存，不要发首包）"
    val = struct.unpack("<I", res["payload"])[0]
    say("    收 %s → [0xC0107B44] = 0x%08X ✓" % (_format_hex(res["raw"]), val))
    err = sess.close_session()
    if err is not None:
        return False, "回读正确，但补发 1 字节 0x06 收尾失败（%s）；建议断电重插后再试。" % err
    say("    已补发 1 字节 0x06 收尾")
    return True, "回读 0x0FEDBEBE：解锁实测生效"


def step_4_first(sess: DeviceSession, frame: bytes, say: Callable[[str], None], tag: str) -> Tuple[bool, str]:
    say("步骤 %s：首包 cmd 3/0x1D + %d 字节（firmware[0x%X:0x%X]，只追加到 RAM 0x4554500C）"
        % (tag, CHUNK, FIRST_OFFSET, FIRST_OFFSET + CHUNK))
    say("    发 %d 字节（整包一次写出）：头 %s … 尾 %s" % (len(frame), frame[:6].hex(" "), frame[-2:].hex(" ")))
    res = exchange_bare_ack(sess, frame, "首包", say)
    if not res["ok"]:
        return False, res["detail"] + "（未写闪存；设备可能没进数据循环）"
    say("    收到裸 0x06（不补发 0x06）：设备进入内层数据循环 0x1da84")
    return True, "首包已 ACK，设备进入内层数据循环"


def step_5_cont(sess: DeviceSession, frames: List[bytes], say: Callable[[str], None], tag: str,
                progress_cb: Optional[Callable[[int, int], None]] = None) -> Tuple[bool, str]:
    say("步骤 %s：0x02 续包 %d 帧（firmware[0x%X:0x%X]；seq 从 0 起每帧 +1，255→0 回绕）"
        % (tag, len(frames), CONT_OFFSET, CONT_OFFSET + len(frames) * CHUNK))
    if not frames:
        if progress_cb is not None:
            try:
                progress_cb(0, 0)
            except Exception:
                pass
        return True, "本轮没有续包要发（--frames 0）"
    retries_total = 0
    for k, frame in enumerate(frames):
        res = exchange_bare_ack(sess, frame, "续包 k=%d seq=0x%02X" % (k, k % 256), say)
        retries_total += res["retries"]
        if not res["ok"]:
            return False, (
                "续包 k=%d（seq=0x%02X，数据偏移 0x%X）失败：%s —— 未写闪存（第 6 步末包从未发送；"
                "rehearse 不构造它，flash 路径下也只是构造了、没有发）。"
                "重来必须先从第 2 步解锁 + 第 4 步首包重来，并先手动断电/复位。"
                % (k, k % 256, CONT_OFFSET + k * CHUNK, res["detail"]))
        if progress_cb is not None:
            try:
                progress_cb(k + 1, len(frames))
            except Exception:
                pass
        if (k + 1) % 100 == 0 or k + 1 == len(frames):
            say("    已确认 %d/%d 帧（累计 0x15 重试 %d 次）" % (k + 1, len(frames), retries_total))
    return True, "%d/%d 续包全部收到裸 0x06（累计 0x15 重试 %d 次）" % (len(frames), len(frames), retries_total)


def step_6_final(sess: DeviceSession, say: Callable[[str], None], tag: str) -> Tuple[int, str]:
    """第 6 步：发 0x03 末包（不可逆）。返回 (退出码, 说明)。发出后绝不再发送任何帧/字节。"""
    auth = sess.auth
    if auth is None or not isinstance(auth, WriteAuthorization) or not auth.sealed:
        raise GuardError("没有有效写授权：拒绝进入第 6 步（0x03 末包）")
    frame = auth.frame
    say("步骤 %s：末包 0x03（不可逆）seq=0x%02X，数据 %d 字节（firmware[0x%X:0x%X]），帧总长 %d"
        % (tag, frame[1], auth.data_len, FINAL_OFFSET, FINAL_OFFSET + FINAL_LEN, len(frame)))
    say("    头 %s … 尾 %s" % (frame[:4].hex(" "), frame[-4:].hex(" ")))
    say("    ⚠️ 发出后主机没有中止窗口：设备会在同一调用栈里 CheckFirm(1)→TransFirm(1)，写序先写开头 12 扇区 0xFF。")
    try:
        sess.send_final()
    except GuardError:
        raise
    except Exception as e:
        return EXIT_PROTOCOL, (
            "发送末包时 USB 写入失败（%s）：设备可能已收到部分或全部帧，无法判断是否已开始写闪存。"
            "不要再发送任何帧，等设备掉线后手动断电重启观察。" % _format_exc(e))
    raw, err = sess.read_raw(FINAL_FIRST_TIMEOUT_MS)
    if err is not None:
        return EXIT_PROTOCOL, (
            "等待末包应答超时/读取失败（%s）：无法判断 CheckFirm/TransFirm 是否已开始。"
            "不要再发送任何帧，等设备掉线后手动断电重启观察。" % err)
    say("    收到 %s" % _format_hex(raw))
    if raw == b"\x06":
        say("")
        say("  → 收到裸 0x06：CheckFirm(1) 通过、TransFirm(1) 已开始写 MAIN 闪存。")
        say("  ⚠️ 不可逆：现在【不要断电、不要拔线、不要再发任何帧】——本脚本不会再发送任何东西，也不会自动重启。")
        say("  ⚠️ 写完（外部文档：约 20–90 秒）设备会进 0xd354 死循环 / 自动关机，USB 会断开消失 —— 那是写完的正常现象。")
        say("  ⚠️ 主机侧无法区分『写成功』与『写中途复位』：请等设备从 USB 消失后手动断电，再开机验证。")
        return EXIT_OK, "CheckFirm 通过、TransFirm 已开始写；设备随后会掉线，需手动断电开机验证"
    if raw == b"\x15":
        second, err2 = sess.read_raw(FINAL_SECOND_TIMEOUT_MS)
        if err2 is not None:
            second_text = "再读一字节超时/失败（%s）" % err2
        else:
            second_text = "再读一字节收到 %s" % _format_hex(second)
        say("  → 收到裸 0x15（%s）⇒ CheckFirm(1) 失败。" % second_text)
        say("  → 闪存未写（CheckFirm 在 TransFirm 之前就失败，TransFirm 没有被调用）。")
        say("  ⚠️ 必须手动断电/复位后再决定；【不得再发 0x03】——[0xC01084E7] 残留 1 时重发会直接重跑 CheckFirm/TransFirm。")
        return EXIT_PROTOCOL, "CheckFirm 失败（0x15），未写闪存；必须断电复位"
    if raw == b"\x18":
        say("  → 收到单个裸 0x18：seq 错或 0x29ee8 返回非 0（子命令/状态错）；未写闪存。")
        say("  ⚠️ 必须手动断电/复位后再决定；【不得再发 0x03】。")
        return EXIT_PROTOCOL, "单个 0x18，未写闪存；必须断电复位"
    if raw == b"\x11":
        say("  → 收到裸 0x11：命令错误（读帧失败）；没有走到 CheckFirm，未写闪存。")
        say("  ⚠️ 必须手动断电/复位后再决定；【不得再发 0x03】。")
        return EXIT_PROTOCOL, "0x11 命令错误，未写闪存；必须断电复位"
    say("  → 未知应答 %s：无法判断是否已写。不要再发送任何帧，等设备掉线后手动断电重启观察。" % _format_hex(raw))
    return EXIT_PROTOCOL, "未知应答，无法判断；不要再发任何帧，手动断电重启观察"


# ---------------------------------------------------------------------------
# 设备执行器（rehearse / flash 共用）
# ---------------------------------------------------------------------------

def _run_steps_on_device(fw: bytes, frames: Dict[str, Any], *, auth: Optional[WriteAuthorization],
                         do_final: bool, rec: Any, total_cont: int,
                         profile: Optional[str] = None,
                         progress_cb: Optional[Callable[[int, int], None]] = None) -> int:
    """在设备上执行第 1–5 步（do_final=True 时再执行第 6 步）。

    profile 传入后由 DeviceSession 内所有 send_frame 叠加 per-mode 守门（只收不宽）。
    """
    say = rec.say
    # 延迟 import：selftest 与 flash（无 --confirm-write）不需要 pyusb。
    try:
        import usb
        import usb.core  # noqa: F401
        import usb.util  # noqa: F401
    except Exception as e:
        say("缺少依赖 pyusb：%s" % _format_exc(e))
        say("请先安装：%s -m pip install pyusb（可选 libusb-package）；或运行 doctor 查看环境。" % (sys.executable or "python3"))
        rec.step("依赖 pyusb", False, _format_exc(e))
        rec.save(EXIT_USAGE)
        return EXIT_USAGE

    backend, source, backend_errors = load_backend()
    if backend is None:
        say("找不到可用的 libusb 后端：")
        for msg in backend_errors:
            say("  - %s" % msg)
        for h in backend_install_hints(platform.system()):
            say("  · %s" % h)
        rec.step("libusb 后端", False, "; ".join(backend_errors))
        rec.save(EXIT_USAGE)
        return EXIT_USAGE
    say("libusb 后端：%s" % source)

    dev, code, err = open_rescue_device(usb, backend, say, rec)
    if dev is None:
        say("")
        say(err)
        rec.step("打开设备", False, err)
        rec.save(code)
        return code

    total_steps = 6 if do_final else 5
    exit_code = EXIT_FAIL
    try:
        sess = DeviceSession(dev, usb, auth=auth, profile=profile)

        ok, detail = step_1_probe(sess, frames["probe"], say, "1/%d" % total_steps)
        rec.step("只读探针 cmd 4/0x1A", ok, detail)
        if not ok:
            exit_code = EXIT_PROTOCOL
            return exit_code

        ok, detail = step_2_unlock(sess, frames["unlock"], say, "2/%d" % total_steps)
        rec.step("解锁帧 cmd 0/0x20", ok, detail)
        if not ok:
            exit_code = EXIT_PROTOCOL
            return exit_code

        ok, detail = step_3_readback(sess, frames["readback"], say, "3/%d" % total_steps)
        rec.step("解锁回读 cmd 1/0x20", ok, detail)
        if not ok:
            exit_code = EXIT_PROTOCOL
            return exit_code

        ok, detail = step_4_first(sess, frames["first"], say, "4/%d" % total_steps)
        rec.step("首包 cmd 3/0x1D（%d 字节）" % CHUNK, ok, detail)
        if not ok:
            exit_code = EXIT_PROTOCOL
            return exit_code

        ok, detail = step_5_cont(sess, frames["conts"], say, "5/%d" % total_steps, progress_cb=progress_cb)
        rec.step("0x02 续包 ×%d" % total_cont, ok, detail)
        if not ok:
            exit_code = EXIT_PROTOCOL
            return exit_code

        if not do_final:
            say("")
            if total_cont == TOTAL_CONT:
                say("演练完成：第 1–5 步全部通过，%d 个续包全部收到裸 0x06。" % total_cont)
            else:
                say("演练（部分）完成：只发了 %d/%d 个续包，全部收到裸 0x06。" % (total_cont, TOTAL_CONT))
            say("闪存未改：第 6 步 0x03 末包在本命令里从未构造、从未发送。")
            say("设备现在停在 0x1da84 内层数据循环等下一帧 —— 请手动断电重启"
                "（断电后 RAM 缓冲清空；再进 BOOT 模式要重新按 ▷+○ 装电池）。")
            exit_code = EXIT_OK
            return exit_code

        exit_code, detail = step_6_final(sess, say, "6/%d" % total_steps)
        rec.step("末包 0x03（不可逆）", exit_code == EXIT_OK, detail)
        return exit_code
    finally:
        cleanup_device(dev, usb)
        rec.save(exit_code)


# ---------------------------------------------------------------------------
# 子命令：rehearse
# ---------------------------------------------------------------------------

def _cmd_prefix() -> str:
    script = os.path.abspath(__file__)
    py = sys.executable or "python3"
    if " " in py:
        py = '"%s"' % py
    if " " in script:
        script = '"%s"' % script
    return "%s %s" % (py, script)


def _make_rec(name: str, args: argparse.Namespace) -> RunLog:
    rec = RunLog(name, getattr(args, "_raw_argv", None))
    rec.quiet = bool(getattr(args, "json", False))
    return rec


def _emit_cli_json(args: argparse.Namespace, payload: Dict[str, Any]) -> None:
    if getattr(args, "json", False):
        data = dict(payload)
        data.setdefault("ok", data.get("exit_code") == EXIT_OK)
        data.setdefault("error_key", None if data.get("exit_code") == EXIT_OK else "command_failed")
        data["exit_code"] = int(data.get("exit_code", EXIT_FAIL))
        data["lang"] = getattr(args, "lang", "zh") or "zh"
        print(json.dumps(data, ensure_ascii=False))


def _exit_error_key(code: int, text: str = "") -> Optional[str]:
    if code == EXIT_OK:
        return None
    if code == EXIT_NO_DEVICE:
        return "no_device"
    if code == EXIT_OPEN:
        return "open_denied"
    if code == EXIT_USAGE:
        return "usage_or_firmware"
    if code == EXIT_PROTOCOL:
        if "超时" in text or "timeout" in text.lower():
            return "ack_timeout"
        return "protocol_error"
    return "failed"


def _auto_firmware_args(args: argparse.Namespace) -> None:
    """兼容旧脚本直接构造 Namespace：补齐可选属性默认值。"""
    for k, default in (("firmware", None), ("frames", TOTAL_CONT), ("dry_run", False),
                       ("confirm_write", False), ("json", False), ("lang", "zh")):
        if not hasattr(args, k):
            setattr(args, k, default)


def cmd_rehearse(args: argparse.Namespace) -> int:
    _auto_firmware_args(args)
    rec = _make_rec("rehearse", args)
    say = rec.say
    say("=== 小蚁 M1 救砖工具 · 无写盘演练（rehearse：协议第 1–5 步，绝不发 0x03 末包）===")
    say("【会不会向设备发数据】会：发送第 1–5 步的 hostcomm 帧（探针/解锁/回读/首包/续包，只碰 RAM，闪存不会改）。")
    say("【安全守门】本次会话 profile='rehearse'：即使伪造授权也拒绝首字节 0x03 末包。")
    say("")
    if not 0 <= args.frames <= TOTAL_CONT:
        say("--frames 必须在 0..%d 之间（收到 %d）" % (TOTAL_CONT, args.frames))
        rec.step("参数", False, "--frames 越界")
        rec.save(EXIT_USAGE)
        _emit_cli_json(args, {"command": "rehearse", "exit_code": EXIT_USAGE, "ok": False,
                              "error_key": "usage_frames", "dry_run": False})
        return EXIT_USAGE
    try:
        fw_path = _resolve_firmware_path(args.firmware, say)
        fw, fw_info = load_and_validate_firmware(fw_path)
    except FirmwareError as e:
        say("固件校验失败：%s" % e)
        say("→ 没有打开设备、没有向设备发送任何数据。")
        rec.step("固件校验", False, str(e))
        rec.save(EXIT_USAGE)
        _emit_cli_json(args, {"command": "rehearse", "exit_code": EXIT_USAGE, "ok": False,
                              "error_key": "fw_invalid", "detail": redact_secrets(str(e))})
        return EXIT_USAGE
    say("固件核对通过：%d 字节，SHA-256 %s…" % (len(fw), fw_info["sha256"][:16]))
    say("  来源：%s" % fw_info.get("source", fw_info["path"]))
    if fw_info.get("header"):
        say("  包内头：%s" % fw_info["header"])
    try:
        frames = build_upgrade_frames(fw, args.frames, profile="rehearse")
    except GuardError as e:
        say("守门拒绝：%s" % e)
        rec.step("守门自检", False, str(e))
        rec.save(EXIT_USAGE)
        _emit_cli_json(args, {"command": "rehearse", "exit_code": EXIT_USAGE, "ok": False,
                              "error_key": "guard_rejected", "detail": str(e)})
        return EXIT_USAGE
    say("守门通过：%d 帧（1 探针 + 1 解锁 + 1 回读 + 1 首包 + %d 续包），没有 0x03 末包"
        % (4 + args.frames, args.frames))
    say("  首包：头 %s …（总长 %d）" % (frames["first"][:8].hex(" "), len(frames["first"])))
    if frames["conts"]:
        say("  续包 k=0：头 %s …（总长 %d）" % (frames["conts"][0][:8].hex(" "), len(frames["conts"][0])))
    say("  覆盖数据 firmware[0x%X:0x%X]；末包区间 firmware[0x%X:0x%X]（%d 字节）不构造、不发送"
        % (FIRST_OFFSET, CONT_OFFSET + args.frames * CHUNK, FINAL_OFFSET, EXPECT_SIZE, FINAL_LEN))
    say("")
    if args.dry_run:
        say("--dry-run：只做了固件校验与守门自检，没有碰设备。")
        rec.step("dry-run", True, "未碰设备")
        rec.save(EXIT_OK)
        _emit_cli_json(args, {"command": "rehearse", "exit_code": EXIT_OK, "ok": True,
                              "dry_run": True, "firmware": fw_info, "profile": "rehearse"})
        return EXIT_OK
    # rehearse 路径：auth=None、do_final=False、profile='rehearse' 三重保证绝不发末包。
    code = _run_steps_on_device(fw, frames, auth=None, do_final=False, rec=rec,
                                total_cont=args.frames, profile="rehearse")
    if code == EXIT_OK:
        say("下一步（必须手动完成）：拔 USB / 取电池断电 10 秒 → 电源 ON → 按住 ▷ 和 ○ → 装电池重进 BOOT。")
        say("演练数据只在 RAM 里，断电后才清空；本 rehearse 子命令到此结束，不会接着刷机。")
    _emit_cli_json(args, {"command": "rehearse", "exit_code": code, "ok": code == EXIT_OK,
                          "error_key": _exit_error_key(code, "\n".join(rec.lines[-6:])) if code != EXIT_OK else None,
                          "dry_run": False, "profile": "rehearse", "frames": args.frames,
                          "sha256": fw_info["sha256"]})
    return code


# ---------------------------------------------------------------------------
# 子命令：flash
# ---------------------------------------------------------------------------

def cmd_flash(args: argparse.Namespace) -> int:
    _auto_firmware_args(args)
    rec = _make_rec("flash", args)
    say = rec.say
    say("=== 小蚁 M1 救砖工具 · 正式写 MAIN（flash：协议第 1–6 步，第 6 步不可逆）===")
    say("【会不会向设备发数据】会（仅当带 --confirm-write）：发送第 1–6 步的 hostcomm 帧；没有 --confirm-write 则拒绝且不碰设备。")
    say("")
    try:
        fw_path = _resolve_firmware_path(args.firmware, say)
        fw, fw_info = load_and_validate_firmware(fw_path)
    except FirmwareError as e:
        say("固件校验失败：%s" % e)
        say("→ 没有打开设备、没有向设备发送任何数据。")
        rec.step("固件校验", False, str(e))
        rec.save(EXIT_USAGE)
        _emit_cli_json(args, {"command": "flash", "exit_code": EXIT_USAGE, "ok": False,
                              "error_key": "fw_invalid", "detail": redact_secrets(str(e))})
        return EXIT_USAGE
    say("固件核对通过：%d 字节，SHA-256 %s…" % (len(fw), fw_info["sha256"][:16]))
    say("  来源：%s" % fw_info.get("source", fw_info["path"]))
    if fw_info.get("header"):
        say("  包内头：%s" % fw_info["header"])

    if not args.confirm_write:
        say("")
        say("拒绝：flash 没有带 --confirm-write —— 不会构造/发送 0x03 末包，也没有碰设备。")
        say("  · 未打开、未枚举设备；未 claim 接口；未向设备发送任何字节；闪存未被触碰。")
        say("  · 第 6 步（0x03 末包）会让设备 CheckFirm(1)→TransFirm(1) 写 MAIN 闪存，不可逆"
            "（写序先写开头 12 扇区 0xFF，中断即砖；发出后主机没有中止窗口）。")
        say("  · 只验证第 1–5 步（只碰 RAM、不写闪存）：%s rehearse --firmware <官方 firmware.bin>" % _cmd_prefix())
        say("  · 确认要写 MAIN：%s flash --firmware <官方 firmware.bin> --confirm-write" % _cmd_prefix())
        say("  · 推荐使用网页分步向导（默认入口）：%s" % _cmd_prefix())
        rec.step("拒绝发末包（缺 --confirm-write）", True, "未碰设备、未发送任何数据")
        rec.save(EXIT_USAGE)
        _emit_cli_json(args, {"command": "flash", "exit_code": EXIT_USAGE, "ok": False,
                              "error_key": "missing_confirm_write", "confirm_write": False})
        return EXIT_USAGE

    # 有 --confirm-write：签发写授权（内部再次核对固件、按固件尾部算期望末包）
    try:
        auth = authorize_write(True, fw)
    except (GuardError, FirmwareError) as e:
        say("守门拒绝：%s" % e)
        say("→ 没有打开设备、没有向设备发送任何数据。")
        rec.step("写授权", False, str(e))
        rec.save(EXIT_USAGE)
        _emit_cli_json(args, {"command": "flash", "exit_code": EXIT_USAGE, "ok": False,
                              "error_key": "guard_rejected", "detail": str(e)})
        return EXIT_USAGE
    try:
        frames = build_upgrade_frames(fw, TOTAL_CONT, profile="flash")
    except GuardError as e:
        say("守门拒绝：%s" % e)
        rec.step("守门自检", False, str(e))
        rec.save(EXIT_USAGE)
        _emit_cli_json(args, {"command": "flash", "exit_code": EXIT_USAGE, "ok": False,
                              "error_key": "guard_rejected", "detail": str(e)})
        return EXIT_USAGE

    say("守门通过：1 探针 + 1 解锁 + 1 回读 + 1 首包 + %d 续包 + 1 末包（seq 0x%02X，%d 字节数据）"
        % (TOTAL_CONT, FINAL_SEQ, FINAL_LEN))
    say("  末包：头 %s … 尾 %s（总长 %d）" % (auth.frame[:4].hex(" "), auth.frame[-4:].hex(" "), len(auth.frame)))
    say("  覆盖整个文件 [0x0:0x%X]" % len(fw))
    say("")
    if args.dry_run:
        say("--dry-run：只做了固件校验、写授权与守门自检，没有碰设备。")
        rec.step("dry-run", True, "未碰设备")
        rec.save(EXIT_OK)
        _emit_cli_json(args, {"command": "flash", "exit_code": EXIT_OK, "ok": True,
                              "dry_run": True, "firmware": fw_info, "profile": "flash"})
        return EXIT_OK
    code = _run_steps_on_device(fw, frames, auth=auth, do_final=True, rec=rec,
                                total_cont=TOTAL_CONT, profile="flash")
    if code == EXIT_OK:
        say("")
        say("CheckFirm 通过、TransFirm 已开始写 MAIN；请继续等设备自己关机、USB 断开"
            "（实测约 4 分钟量级），勿拔线！")
        say("⚠️ 看到末包 0x06 只代表开始写 MAIN：在相机自己关机、USB 从电脑消失前，不要拔线、不要拆电池、不要关电脑。")
        say("（CLI flash 命令到此返回 0，不阻塞等待掉线；如需自动等 USB 断开判成功，请用默认网页向导或 wizard。）")
    _emit_cli_json(args, {"command": "flash", "exit_code": code, "ok": code == EXIT_OK,
                          "error_key": _exit_error_key(code, "\n".join(rec.lines[-8:])) if code != EXIT_OK else None,
                          "flash_ack_ok": code == EXIT_OK, "dry_run": False, "profile": "flash"})
    return code

# ---------------------------------------------------------------------------
# 子命令：probe
# ---------------------------------------------------------------------------

def _print_pyusb_descriptors(dev: Any, usb_mod: Any, say: Callable[[str], None]) -> None:
    say("设备信息（读描述符；不写设备）：")
    say("  bus=%s address=%s speed=%s" % (dev.bus, dev.address, _speed_text(getattr(dev, "speed", None))))
    say("  idVendor=0x%04X idProduct=0x%04X bcdDevice=0x%04X bDeviceClass=0x%02X bNumConfigurations=%d"
        % (dev.idVendor, dev.idProduct, dev.bcdDevice, dev.bDeviceClass, dev.bNumConfigurations))
    for name, idx in (("manufacturer", dev.iManufacturer), ("product", dev.iProduct),
                      ("serial", dev.iSerialNumber)):
        try:
            val = usb_mod.util.get_string(dev, idx) if idx else None
        except Exception as e:
            val = "<读取失败 %s>" % _format_exc(e)
        say("  %-12s: %r" % (name, val))
    try:
        cfg = dev.get_active_configuration()
        say("  configuration: bConfigurationValue=%s" % getattr(cfg, "bConfigurationValue", "?"))
        for intf in cfg:
            say("    interface %d alt %d bNumEndpoints=%d class=0x%02X/0x%02X/0x%02X"
                % (intf.bInterfaceNumber, intf.bAlternateSetting, intf.bNumEndpoints,
                   getattr(intf, "bInterfaceClass", 0), getattr(intf, "bInterfaceSubClass", 0),
                   getattr(intf, "bInterfaceProtocol", 0)))
            for ep in intf:
                say("      EP 0x%02X attr=0x%02X(%s) maxPacket=%d interval=%d"
                    % (ep.bEndpointAddress, ep.bmAttributes, _ep_type(int(ep.bmAttributes)),
                       ep.wMaxPacketSize, ep.bInterval))
    except Exception as e:
        say("  读配置描述符失败：%s" % _format_exc(e))


def step_probe_key(sess: DeviceSession, frame: bytes, say: Callable[[str], None], tag: str) -> Tuple[bool, str]:
    """只读密钥回读 cmd 1/0x20（读 RAM [0xC0107B44]）。值是什么都不算错：probe 不会写解锁魔数。"""
    say("步骤 %s：只读密钥回读 cmd 1/0x20（读 RAM [0xC0107B44]）" % tag)
    say("    发 %d 字节（整包一次写出）：%s" % (len(frame), frame.hex(" ")))
    res = exchange_response_frame(sess, frame, None, "密钥回读", say)
    if not res["ok"]:
        return False, res["detail"] + "（未写闪存）"
    payload = res["payload"]
    if payload is None or len(payload) != 4:
        return False, "应答 payload 长度不是 4 字节（收到 %s），不是预期的 u32 LE；原始字节 %s" % (
            payload.hex(" ") if payload is not None else "无", _format_hex(res["raw"]))
    val = struct.unpack("<I", payload)[0]
    say("    收 %s → 密钥回读 [0xC0107B44] = 0x%08X" % (_format_hex(res["raw"]), val))
    err = sess.close_session()
    if err is not None:
        return False, "应答帧正确，但补发 1 字节 0x06 收尾失败（%s）；建议断电并重新进 BOOT 模式后再试。" % err
    say("    已补发 1 字节 0x06 收尾")
    if val == UNLOCK_MAGIC:
        return True, "回读 0x0FEDBEBE：解锁已生效（设备当前处于已解锁状态；probe 本身不写解锁魔数）"
    if val == 0:
        return True, "回读 0x00000000：未解锁（正常 —— probe 不会写解锁魔数）"
    return True, "回读 0x%08X：不是解锁魔数 0x0FEDBEBE（当前未解锁，正常；probe 不会写解锁魔数）" % val


def _perform_readonly_probe(rec: Any, profile: str = "probe",
                            print_desc: bool = False) -> Tuple[int, str, Dict[str, Any]]:
    """只读探测实现（probe CLI、RescueFlow、AI 工具共用）。

    DeviceSession 固定带 profile='probe'：只能发 (04,1A) 与 (01,20) 命令帧 + 应答收尾 0x06。
    返回 (exit_code, detail_text, info_dict)。
    """
    say = rec.say
    try:
        import usb
        import usb.core  # noqa: F401
        import usb.util  # noqa: F401
    except Exception as e:
        detail = "缺少依赖 pyusb：%s" % _format_exc(e)
        say(detail)
        rec.step("依赖 pyusb", False, detail)
        rec.save(EXIT_USAGE)
        return EXIT_USAGE, detail, {}

    backend, source, backend_errors = load_backend()
    if backend is None:
        detail = "找不到可用的 libusb 后端：" + "; ".join(backend_errors)
        say(detail)
        rec.step("libusb 后端", False, detail)
        rec.save(EXIT_USAGE)
        return EXIT_USAGE, detail, {}
    say("libusb 后端：%s" % source)

    dev, code, err = open_rescue_device(usb, backend, say, rec)
    if dev is None:
        say(err)
        rec.step("打开设备", False, err)
        rec.save(code)
        return code, err, {}

    exit_code = EXIT_PROTOCOL
    info: Dict[str, Any] = {"profile": profile}
    try:
        if print_desc:
            _print_pyusb_descriptors(dev, usb, say)
            say("")
        frames = _probe_frames(profile=profile)
        sess = DeviceSession(dev, usb, auth=None, profile=profile)
        ok1, detail1 = step_1_probe(sess, frames["probe"], say, "1/2")
        rec.step("只读探针 cmd 4/0x1A（Ver-BOOTa）", ok1, detail1)
        if not ok1:
            exit_code = EXIT_PROTOCOL
            rec.save(exit_code)
            return exit_code, detail1, info
        info["ver"] = "Ver-BOOTa"
        say("")
        ok2, detail2 = step_probe_key(sess, frames["readback"], say, "2/2")
        rec.step("只读密钥回读 cmd 1/0x20", ok2, detail2)
        if not ok2:
            exit_code = EXIT_PROTOCOL
            rec.save(exit_code)
            return exit_code, detail2, info
        info["key_detail"] = detail2
        info["detail"] = "probe 完成：Ver-BOOTa ✓；" + detail2
        say("")
        say("probe 完成：Ver-BOOTa ✓；密钥回读 —— %s" % detail2)
        exit_code = EXIT_OK
        rec.save(exit_code)
        return exit_code, info["detail"], info
    finally:
        cleanup_device(dev, usb)


def cmd_probe(args: argparse.Namespace) -> int:
    _auto_firmware_args(args)
    rec = _make_rec("probe", args)
    say = rec.say
    say("=== 小蚁 M1 救砖工具 · 只读探测（probe，profile='probe'）===")
    say("【会不会向设备发数据】会：只发只读命令帧 cmd 4/0x1A 与 cmd 1/0x20（以及应答后的 1 字节 0x06 收尾）。不写闪存、不解锁。")
    say("")
    code, detail, info = _perform_readonly_probe(rec, profile="probe", print_desc=True)
    if code != EXIT_OK:
        say("")
        say("probe 失败（退出码 %d）：%s" % (code, detail))
    _emit_cli_json(args, {"command": "probe", "exit_code": code, "ok": code == EXIT_OK,
                          "error_key": _exit_error_key(code, detail + "\n" + "\n".join(rec.lines[-6:])) if code != EXIT_OK else None,
                          "profile": "probe", "info": info, "detail": redact_secrets(detail)})
    return code


def _probe_frames(profile: Optional[str] = "probe") -> Dict[str, bytes]:
    """probe 只发两条只读帧：cmd 4/0x1A（Ver-BOOTa）与 cmd 1/0x20（密钥回读）；构造后立即守门校验。"""
    probe = build_cmd_frame(bytes([0x04, 0x1A]))
    readback = build_cmd_frame(bytes([0x01, 0x20]))
    guard_frame(probe, profile=profile)
    guard_frame(readback, profile=profile)
    return {"probe": probe, "readback": readback}

# ---------------------------------------------------------------------------
# 子命令：doctor / bundle 的环境采集与打印
# ---------------------------------------------------------------------------

def collect_environment(include_device: bool = True) -> Dict[str, Any]:
    """采集环境信息（Python / pyusb / 后端 / 设备枚举与描述符 / 权限）。**不发送任何 USB 数据**。"""
    sysname = platform.system()
    report: Dict[str, Any] = {
        "os": {
            "system": sysname,
            "release": platform.release(),
            "version": platform.version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
        },
        "python": {"version": platform.python_version(), "executable": sys.executable,
                   "ok": sys.version_info >= (3, 8), "required": ">=3.8"},
        "pyusb": {"installed": False, "version": None, "error": None},
        "backend": {"ok": False, "source": None, "errors": []},
        "device": None,
    }
    usb_mod = None
    try:
        import usb
        import usb.core  # noqa: F401
        import usb.util  # noqa: F401
        usb_mod = usb
        report["pyusb"]["installed"] = True
        report["pyusb"]["version"] = getattr(usb, "__version__", "未知")
    except Exception as e:
        report["pyusb"]["error"] = _format_exc(e)

    backend = None
    if usb_mod is not None:
        backend, source, errs = load_backend()
        report["backend"] = {"ok": backend is not None, "source": source, "errors": errs}
    else:
        report["backend"]["errors"].append("pyusb 未安装，无法加载 libusb 后端")

    if include_device and backend is not None and usb_mod is not None:
        try:
            report["device"] = collect_device_status(usb_mod, backend)
        except Exception as e:
            report["device"] = {"vid": "0x%04X" % VID, "pid": "0x%04X" % PID, "enumerated": False,
                                "error": _format_exc(e)}
    else:
        report["device"] = {"vid": "0x%04X" % VID, "pid": "0x%04X" % PID, "enumerated": False,
                            "error": None, "skipped": True}
    return report


def print_environment_report(report: Dict[str, Any], say: Callable[[str], None]) -> None:
    osr = report["os"]
    say("[1/4] 操作系统")
    say("  %s（%s，%s）" % (osr["system"], osr["release"], osr["machine"]))
    say("  %s" % osr["platform"])
    say("")
    say("[2/4] Python")
    py = report["python"]
    say("  版本: %s（%s）" % (py["version"], "满足 >=3.8" if py["ok"] else "不满足：需要 Python 3.8+"))
    say("  解释器: %s" % py["executable"])
    say("")
    say("[3/4] pyusb 与 libusb 后端")
    pyusb = report["pyusb"]
    if pyusb["installed"]:
        say("  pyusb: 已安装（版本 %s）" % pyusb["version"])
    else:
        say("  pyusb: 未安装（%s）" % pyusb.get("error"))
    backend = report["backend"]
    if backend["ok"]:
        say("  libusb 后端: 可用 —— %s" % backend["source"])
    else:
        say("  libusb 后端: 不可用")
        for msg in backend["errors"]:
            say("    - %s" % msg)
    say("")
    say("[4/4] 设备 296b:0001（XACTI DSC (for BOOT)）")
    dev = report.get("device") or {}
    _describe_device_status(dev, osr["system"], say)


def _describe_device_status(dev: Dict[str, Any], sysname: str, say: Callable[[str], None]) -> None:
    if dev.get("skipped"):
        say("  跳过（没有可用的 pyusb / libusb 后端）")
        return
    if dev.get("error"):
        say("  枚举出错：%s" % dev["error"])
    if not dev.get("enumerated"):
        say("  枚举结果：未找到（VID %s / PID %s）" % (dev.get("vid"), dev.get("pid")))
        return
    say("  枚举结果：已找到 296b:0001")
    say("  bus=%s address=%s speed=%s" % (dev.get("bus"), dev.get("address"),
                                         "%s（枚举值 %s）" % (dev.get("speed_text"), dev.get("speed"))))
    if dev.get("source"):
        say("  描述符来源：%s" % dev["source"])
    if sysname == "Linux":
        sf = dev.get("sysfs_fields") or {}
        if sf:
            say("  sysfs: manufacturer=%r product=%r serial=%r bConfigurationValue=%s bNumInterfaces=%s"
                % (sf.get("manufacturer"), sf.get("product"), sf.get("serial"),
                   sf.get("bConfigurationValue"), sf.get("bNumInterfaces")))
        desc = dev.get("descriptors") or {}
        if desc.get("parse_error"):
            say("  描述符解析提示：%s" % desc["parse_error"])
        d = desc.get("device") or {}
        if d:
            say("  设备描述符: bcdUSB=0x%04X bDeviceClass=0x%02X bMaxPacketSize0=%d idVendor=0x%04X "
                "idProduct=0x%04X bcdDevice=0x%04X bNumConfigurations=%d"
                % (d["bcdUSB"], d["bDeviceClass"], d["bMaxPacketSize0"], d["idVendor"],
                   d["idProduct"], d["bcdDevice"], d["bNumConfigurations"]))
        for cfg in desc.get("configs", []):
            say("  配置描述符: wTotalLength=%d bNumInterfaces=%d bConfigurationValue=%d bmAttributes=0x%02X bMaxPower=%d"
                % (cfg["wTotalLength"], cfg["bNumInterfaces"], cfg["bConfigurationValue"],
                   cfg["bmAttributes"], cfg["bMaxPower"]))
            for intf in cfg["interfaces"]:
                say("    接口 %d alt %d: bNumEndpoints=%d class=0x%02X/0x%02X/0x%02X"
                    % (intf["bInterfaceNumber"], intf["bAlternateSetting"], intf["bNumEndpoints"],
                       intf["bInterfaceClass"], intf["bInterfaceSubClass"], intf["bInterfaceProtocol"]))
                for ep in intf["endpoints"]:
                    say("      端点 0x%02X attr=0x%02X(%s) wMaxPacketSize=%d bInterval=%d"
                        % (ep["bEndpointAddress"], ep["bmAttributes"], _ep_type(ep["bmAttributes"]),
                           ep["wMaxPacketSize"], ep["bInterval"]))
            eps = [ep for intf in cfg["interfaces"] for ep in intf["endpoints"]]
            if eps:
                has_out = any(ep["bEndpointAddress"] == EP_OUT and (ep["bmAttributes"] & 3) == 2
                              and ep["wMaxPacketSize"] == 512 for ep in eps)
                has_in = any(ep["bEndpointAddress"] == EP_IN and (ep["bmAttributes"] & 3) == 2
                             and ep["wMaxPacketSize"] == 512 for ep in eps)
                has_ep3 = any(ep["bEndpointAddress"] == 0x83 for ep in eps)
                if has_out and has_in and not has_ep3:
                    say("    ✓ 与实测描述符一致：EP 0x01 Bulk OUT 512、EP 0x82 Bulk IN 512、端点总数=%d、没有 EP3" % len(eps))
                else:
                    say("    ✗ 与实测描述符不一致：期望 EP 0x01 Bulk OUT 512 + EP 0x82 Bulk IN 512 且无 EP3；"
                        "实际端点=%s" % ", ".join("0x%02X" % ep["bEndpointAddress"] for ep in eps))
        perm = dev.get("permission") or {}
        if perm:
            say("  权限：节点 %s（owner=%s group=%s mode=%s）当前用户可读=%s 可写=%s"
                % (perm.get("node"), perm.get("owner"), perm.get("group"), perm.get("mode"),
                   perm.get("readable"), perm.get("writable")))
            if perm.get("os_open_ok") is True:
                say("  权限测试（只 open 节点，不传输数据）：可读写 ✓")
            elif perm.get("os_open_ok") is False:
                say("  权限测试（只 open 节点，不传输数据）：失败 —— %s" % perm.get("error_text"))
            say("  udev 规则 99-xacti-296b.rules：%s"
                % ("已安装" if perm.get("udev_rule_installed") else "未安装"))
    else:
        d = dev.get("descriptors") or {}
        if d:
            say("  设备描述符（pyusb 缓存，未发控制请求）: bcdUSB=0x%04X bDeviceClass=0x%02X bMaxPacketSize0=%s "
                "idVendor=0x%04X idProduct=0x%04X bcdDevice=0x%04X bNumConfigurations=%s"
                % (d.get("bcdUSB") or 0, d.get("bDeviceClass") or 0, d.get("bMaxPacketSize0"),
                   d.get("idVendor") or 0, d.get("idProduct") or 0, d.get("bcdDevice") or 0,
                   d.get("bNumConfigurations")))
        say("  端点/配置描述符：请用 probe 查看（probe 会读配置描述符并做只读探测）。")
        note = (dev.get("permission") or {}).get("note")
        if note:
            say("  权限/驱动：%s" % note)


def device_hints(sysname: str, dev: Dict[str, Any]) -> List[str]:
    """按操作系统给出针对性的下一步提示。"""
    hints: List[str] = []
    if not dev or dev.get("skipped"):
        return hints
    if dev.get("error"):
        hints.append("pyusb 枚举设备时出错：%s" % dev["error"])
    if not dev.get("enumerated"):
        hints.append("没有枚举到 VID 0x296B / PID 0x0001（XACTI DSC (for BOOT)）—— 相机不在 BOOT USB 模式时这是正常结果。")
        hints.append("相机开机运行 MAIN（正常拍摄）时不会枚举 296b:0001；只有 BOOT USB 模式才枚举。")
        hints.append("进入 BOOT USB 模式：电源开关 ON，按住背面 ▷ 和 ○，装入充满电的电池，保持 1–2 秒再松手。")
        if sysname == "Linux":
            hints.append("进入后用 `lsusb -d 296b:0001` 确认出现 XACTI DSC (for BOOT)；然后重跑：%s doctor" % _cmd_prefix())
        elif sysname == "Windows":
            hints.append("Windows 驱动：设备管理器里出现 XACTI DSC (for BOOT) / USB\\VID_296B&PID_0001（Code 28 无驱动属预期）"
                         "→ 用 Zadig（管理员）选它 → 目标驱动 WinUSB → Install；"
                         "或自签 INF 后 `pnputil /add-driver .\\XactiBootWinUSB.inf /install`"
                         "（INF 型号行写 USB\\VID_296B&PID_0001，不要带 REV_?8;0）。")
            hints.append("装好后重插相机 / 重新进 BOOT 模式，再重跑：%s doctor" % _cmd_prefix())
        elif sysname == "Darwin":
            hints.append("macOS 不需要绑驱动（装好 libusb 即可）；重新进 BOOT 模式后重跑：%s doctor" % _cmd_prefix())
        else:
            hints.append("重新进 BOOT 模式后重跑：%s doctor" % _cmd_prefix())
        return hints

    if sysname == "Linux":
        perm = dev.get("permission") or {}
        if perm:
            hints.append("设备节点 %s：owner=%s group=%s mode=%s；当前用户可读=%s 可写=%s"
                         % (perm.get("node"), perm.get("owner"), perm.get("group"), perm.get("mode"),
                            perm.get("readable"), perm.get("writable")))
            if perm.get("ok") is False:
                hints.append("权限不足：打开设备节点失败，原文：%s" % perm.get("error_text"))
                if perm.get("udev_rule_installed"):
                    hints.append("udev 规则文件 99-xacti-296b.rules 已存在但仍打不开：可能规则没 reload 或装好后没重插相机。"
                                 "可先临时放权限（你自己执行，需要 sudo；不要用 sudo 跑本脚本）：sudo chmod 0666 %s"
                                 % perm.get("node"))
                else:
                    hints.append("udev 规则未安装。请你自己执行下面这条 sudo 命令（不要用 sudo 跑本脚本）：")
                    hints.append("  规则内容：" + UDEV_RULE_LINE)
                    hints.append("  " + UDEV_INSTALL_CMD)
                hints.append("装好后重插相机（或重新进 BOOT 模式），再重跑：%s doctor" % _cmd_prefix())
            elif perm.get("ok") is True:
                hints.append("设备节点可读写 ✓ —— 可以运行：%s probe（只读探测，不写闪存）" % _cmd_prefix())
        else:
            hints.append("可以运行：%s probe（只读探测，不写闪存）" % _cmd_prefix())
    elif sysname == "Windows":
        hints.append("设备已枚举。若 probe 打开失败（Access denied / Not supported / Insufficient permissions），"
                     "说明 296b:0001 还没绑定 WinUSB：用 Zadig（管理员）选 XACTI DSC (for BOOT) → 目标驱动 WinUSB → Install，"
                     "重插后再试。")
        hints.append("驱动绑好后可以运行：%s probe（只读探测，不写闪存）" % _cmd_prefix())
        hints.append("中文路径：本脚本用 Python 3 的 unicode 路径 API，支持中文目录；若控制台乱码，请改用 Windows Terminal 或 chcp 65001。")
    elif sysname == "Darwin":
        hints.append("libusb 已能看到设备（macOS 不需要绑驱动）—— 可以运行：%s probe（只读探测，不写闪存）" % _cmd_prefix())
    else:
        hints.append("可以运行：%s probe（只读探测，不写闪存）" % _cmd_prefix())
    return hints


def next_step_hints(report: Dict[str, Any]) -> List[str]:
    sysname = report["os"]["system"]
    hints: List[str] = []
    if not report["python"]["ok"]:
        hints.append("Python 版本太旧（%s）：本工具需要 Python 3.8+。" % report["python"]["version"])
    if not report["pyusb"]["installed"]:
        hints.append("pyusb 未安装：%s -m pip install pyusb（可选再装 libusb-package）" % (sys.executable or "python3"))
    if report["pyusb"]["installed"] and not report["backend"]["ok"]:
        hints.extend(backend_install_hints(sysname))
    if report["backend"]["ok"]:
        hints.extend(device_hints(sysname, report.get("device") or {}))
    if sysname == "Linux":
        # 不论设备是否枚举、也不论 device_hints 是否提前返回，Linux 都要给 euid 相关提醒。
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            hints.append("提醒：当前以 root 运行。建议改用普通用户 + udev 规则运行本工具（不要用 sudo 跑）。")
        else:
            hints.append("Linux 提醒：不要用 sudo 跑本脚本；设备权限靠 udev 规则（99-xacti-296b.rules）或临时 chmod 0666。")
    if not hints:
        hints.append("环境正常。")
    return hints


# ---------------------------------------------------------------------------
# 子命令：doctor / selftest
# ---------------------------------------------------------------------------

def cmd_doctor(args: argparse.Namespace) -> int:
    rec = _make_rec("doctor", args)
    say = rec.say
    say("=== 小蚁 M1 救砖工具 · 环境自检（doctor）===")
    say("【会不会向设备发数据】不会：只做只读枚举 + 读系统文件（Linux 只 open 节点测权限）；"
        "不发送任何 hostcomm 帧、不 claim 接口、不写设备。")
    say("")
    report = collect_environment(include_device=True)
    print_environment_report(report, say)
    say("")
    say("提示与下一步：")
    hints = next_step_hints(report)
    for h in hints:
        say("  · %s" % h)
    env_ok = report["python"]["ok"] and report["pyusb"]["installed"] and report["backend"]["ok"]
    exit_code = EXIT_OK if env_ok else EXIT_USAGE
    rec.step("环境自检", env_ok, "Python/pyusb/后端 %s" % ("可用" if env_ok else "不可用"))
    rec.extra["device_enumerated"] = bool((report.get("device") or {}).get("enumerated"))
    if not (report.get("device") or {}).get("enumerated"):
        say("")
        if env_ok:
            say("（设备不在是正常状态：相机开机运行 MAIN 时不会枚举 296b:0001。doctor 仍以退出码 0 结束，"
                "因为环境本身可用。）")
        else:
            say("（设备不在是正常状态：相机开机运行 MAIN 时不会枚举 296b:0001。但上面的环境检查没通过，"
                "doctor 以退出码 %d 结束 —— 请先按提示修好环境。）" % EXIT_USAGE)
    rec.save(exit_code)
    _emit_cli_json(args, {"command": "doctor", "exit_code": exit_code, "ok": env_ok,
                          "error_key": None if env_ok else "env_missing", "report": report,
                          "device_enumerated": bool((report.get("device") or {}).get("enumerated"))})
    return exit_code


class _FakeDevice:
    """selftest 用的假设备：只记录 dev.write 调用，绝不碰 USB。"""

    def __init__(self) -> None:
        self.write_calls: List[Tuple[int, bytes, Any]] = []

    def write(self, endpoint: int, data: bytes, timeout: Any = None) -> int:
        self.write_calls.append((endpoint, bytes(data), timeout))
        return len(data)


def cmd_selftest(args: argparse.Namespace) -> int:
    saved_auth_issued = _AUTH_ISSUED
    rec = _make_rec("selftest", args)
    say = rec.say
    say("=== 小蚁 M1 救砖工具 · selftest（守门与帧构造自测）===")
    say("【会不会向设备发数据】不会：完全不碰设备（不 import pyusb，只用内存里的假设备）。")
    say("")
    results: List[Tuple[bool, str]] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        results.append((bool(cond), "%s%s" % (name, (" —— " + detail) if detail else "")))

    def _raises(exc_type: Any, fn: Callable[[], Any]) -> bool:
        try:
            fn()
        except exc_type:
            return True
        except Exception:
            return False
        return False

    def _allowed(frame: bytes, auth: Any = None) -> bool:
        try:
            guard_frame(frame, auth=auth)
            return True
        except GuardError:
            return False

    def expect_reject(name: str, frame: bytes, auth: Any = None) -> None:
        try:
            guard_frame(frame, auth=auth)
        except GuardError as e:
            check(name, True, "已拒绝：%s" % e)
        except Exception as e:
            check(name, False, "抛出的不是 GuardError：%r" % (e,))
        else:
            check(name, False, "没有被拒绝！")

    def expect_allow(name: str, frame: bytes, want_kind: str, auth: Any = None) -> None:
        try:
            kind = guard_frame(frame, auth=auth)
            check(name, kind == want_kind, "放行（%s）" % kind)
        except Exception as e:
            check(name, False, "被误拒：%s" % e)

    # ---------- A. 帧构造逐字节对照（event12.md:123-125；upgrade_plan.md:46,57,66,81,95） ----------
    probe = build_cmd_frame(bytes([0x04, 0x1A]))
    check("A1 实测只读帧 cmd 4/0x1A 字节逐字节 = 1b430200041a1e00",
          probe.hex() == "1b430200041a1e00", probe.hex())
    const_frame = build_cmd_frame(bytes([0x01, 0x12]))
    check("A2 实测只读帧 cmd 1/0x12 字节逐字节 = 1b43020001121300",
          const_frame.hex() == "1b43020001121300", const_frame.hex())
    unlock = build_cmd_frame(bytes([0x00, 0x20]) + struct.pack("<I", UNLOCK_MAGIC))
    check("A3 解锁帧 = 1b4306000020bebeed0f9802（upgrade_plan.md:46）",
          unlock.hex() == "1b4306000020bebeed0f9802", unlock.hex())
    readback = build_cmd_frame(bytes([0x01, 0x20]))
    check("A4 回读帧 = 1b43020001202100（upgrade_plan.md:57）",
          readback.hex() == "1b43020001202100", readback.hex())
    first0 = build_cmd_frame(bytes([0x03, 0x1D]) + b"\x00" * CHUNK)
    # 注意：首包 payload = [0x03, 0x1D] + 数据，所以零数据时 sum16 = 0x03 + 0x1D = 0x0020（LE 20 00）。
    check("A5 首包头 = 1b 43 02 40 03 1d、L=0x4002、总长 16392、帧尾 sum16=0x0020（payload 含 cmd+sub）",
          first0[:6] == bytes.fromhex("1b430240031d")
          and struct.unpack_from("<H", first0, 2)[0] == 0x4002
          and len(first0) == 16392 and first0[-2:] == b"\x20\x00",
          "len=%d L=0x%X 尾=%s" % (len(first0), struct.unpack_from("<H", first0, 2)[0], first0[-2:].hex(" ")))
    cont0 = build_cont_frame(0, b"\x00" * CHUNK)
    check("A6 续包 k=0 帧头 = 02 00 00 40、总长 16390",
          cont0[:4] == bytes.fromhex("02000040") and len(cont0) == 16390, "len=%d" % len(cont0))
    cont_c8 = build_cont_frame(0xC8, b"\x00" * CHUNK)
    check("A7 续包 k=712 帧头 = 02 c8 00 40", cont_c8[:4] == bytes.fromhex("02c80040"), cont_c8[:4].hex(" "))
    check("A8 布局：713 续包、末包 seq=0xC9(=201)、末包 6656 字节、覆盖整个 11,704,832 字节文件",
          TOTAL_CONT == 713 and FINAL_SEQ == 0xC9 == 201 and FINAL_LEN == 6656
          and CONT_OFFSET + TOTAL_CONT * CHUNK == FINAL_OFFSET and FINAL_OFFSET + FINAL_LEN == EXPECT_SIZE,
          "TOTAL_CONT=%d FINAL_SEQ=0x%02X FINAL_LEN=%d" % (TOTAL_CONT, FINAL_SEQ, FINAL_LEN))
    final0 = _build_final_frame_raw(FINAL_SEQ, b"\x00" * FINAL_LEN)
    check("A9 末包（零数据）头 = 03 c9 00 1a、L=0x1A00、总长 6662",
          final0[:4] == bytes.fromhex("03c9001a") and len(final0) == FINAL_LEN + 6
          and struct.unpack_from("<H", final0, 2)[0] == FINAL_LEN, "len=%d" % len(final0))
    info1, err1 = parse_reply_frame(bytes.fromhex("03 00 0A 00 56 65 72 2D 42 4F 4F 54 61 00 EF 02"))
    check("A10 实测应答帧 1 解析：payload=Ver-BOOTa\\0，sum16=0x02EF",
          err1 is None and info1 is not None and info1["payload"] == b"Ver-BOOTa\x00"
          and info1["sum_ok"] and info1["sum_calc"] == 0x02EF, "%s" % (err1 or "ok"))
    info2, err2 = parse_reply_frame(bytes.fromhex("03 00 04 00 01 00 00 00 01 00"))
    check("A11 实测应答帧 2 解析：payload=u32 1，sum16=0x0001",
          err2 is None and info2 is not None and info2["payload"] == b"\x01\x00\x00\x00"
          and info2["sum_ok"] and info2["sum_calc"] == 0x0001, "%s" % (err2 or "ok"))
    info3, err3 = parse_reply_frame(bytes.fromhex("03 00 04 00 BE BE ED 0F 78 02"))
    check("A12 解锁回读应答帧（upgrade_plan.md:58）解析：payload=BE BE ED 0F，sum16=0x0278",
          err3 is None and info3 is not None and info3["payload"] == b"\xBE\xBE\xED\x0F"
          and info3["sum_ok"] and info3["sum_calc"] == 0x0278, "%s" % (err3 or "ok"))

    # ---------- B. 白名单命令帧被放行 ----------
    expect_allow("B1 放行 cmd 4/0x1A（实测只读帧）", bytes.fromhex("1b430200041a1e00"), "command")
    expect_allow("B2 放行 cmd 1/0x12（实测只读帧）", bytes.fromhex("1b43020001121300"), "command")
    expect_allow("B3 放行 cmd 1/0x20（解锁回读）", readback, "command")
    expect_allow("B4 放行 cmd 0/0x20（解锁帧，只写 RAM）", unlock, "command")
    expect_allow("B5 放行 cmd 3/0x1D（首包，只追加 RAM 缓冲）", first0, "command")
    expect_allow("B6 放行 0x02 续帧", cont0, "cont")
    check("B7 守门读的是 frame[4]/frame[5]（不是 frame[0]=0x1B）：04/1A 放行而 03/18 被拒（回归 event12.md:136）",
          _allowed(bytes.fromhex("1b430200041a1e00")) and not _allowed(bytes.fromhex("1b43020003181b00")), "")

    # ---------- C. 0x03 末包：无授权/伪造授权被拒；有授权也只能发恰好一帧 ----------
    expect_reject("C1 首字节 0x03 末包（无授权）被拒", final0)
    expect_reject("C2 首字节 0x03 末包（假 auth=object()）被拒", final0, auth=object())
    forged = object.__new__(WriteAuthorization)
    expect_reject("C3 首字节 0x03 末包（绕过构造函数伪造的 WriteAuthorization）被拒", final0, auth=forged)
    check("C4 WriteAuthorization 不能直接构造（seal 必须来自 authorize_write）",
          _raises(TypeError, lambda: WriteAuthorization(object(), final0)), "")
    # 按 authorize_write 成功后的形态构造一个真授权（模块私有 seal），检验「只放行期望帧本身」
    good_auth = WriteAuthorization(_WRITE_SEAL, final0)
    expect_allow("C5 带有效授权、与期望帧逐字节相等的末包被放行", final0, "final", auth=good_auth)
    bad_final = bytearray(final0)
    bad_final[-1] ^= 0xFF
    expect_reject("C6 带授权但帧内容与期望末包不一致（改了 1 字节）被拒", bytes(bad_final), auth=good_auth)
    wrong_seq = _build_final_frame_raw(0xC8, b"\x00" * FINAL_LEN)
    expect_reject("C7 带授权但 seq 不是 0xC9（续包数 mod 256）的末包被拒", wrong_seq, auth=good_auth)
    wrong_len = _build_final_frame_raw(FINAL_SEQ, b"\x00" * (FINAL_LEN - 1))
    expect_reject("C8 带授权但数据不是固件尾部 6656 字节（少 1 字节）的末包被拒", wrong_len, auth=good_auth)

    fake = _FakeDevice()
    saved_sent = _final_state["sent"]
    _final_state["sent"] = False
    try:
        try:
            kind = send_frame(fake, final0, auth=good_auth)
            check("C9 带有效授权发末包：send_frame 放行，且只调用 1 次 dev.write（整包一次写）",
                  kind == "final" and len(fake.write_calls) == 1 and fake.write_calls[0][1] == final0,
                  "write 次数=%d" % len(fake.write_calls))
        except Exception as e:
            check("C9 带有效授权发末包：send_frame 放行，且只调用 1 次 dev.write（整包一次写）",
                  False, "意外异常：%s" % e)
        try:
            send_frame(fake, final0, auth=good_auth)
            check("C10 第二帧 0x03 末包被拒（整个流程只允许恰好一帧）", False, "没有被拒绝")
        except GuardError as e:
            check("C10 第二帧 0x03 末包被拒（整个流程只允许恰好一帧）",
                  len(fake.write_calls) == 1, "已拒绝：%s" % e)
        except Exception as e:
            check("C10 第二帧 0x03 末包被拒（整个流程只允许恰好一帧）", False, "抛出的不是 GuardError：%r" % (e,))
    finally:
        _final_state["sent"] = saved_sent

    # ---------- D. 命令帧被拒：cmd 0x02/0x05/0x06/0x64/0x66、非白名单 sub、非法首字节 ----------
    for cmd in (0x02, 0x05, 0x06, 0x64, 0x66):
        expect_reject("D1 命令帧 cmd 0x%02X 被拒" % cmd, build_cmd_frame(bytes([cmd, 0x00])))
    for cmd, sub in ((0x00, 0x02), (0x00, 0x00), (0x01, 0x1A), (0x01, 0x00), (0x04, 0x20),
                     (0x03, 0x18), (0x06, 0x1A), (0x02, 0x20), (0x05, 0x1D)):
        expect_reject("D2 命令 0x%02X/0x%02X 不在白名单被拒" % (cmd, sub), build_cmd_frame(bytes([cmd, sub])))
    for first_byte in (0x00, 0xFF, 0x06, 0x1A, 0x04, 0x43, 0x01):
        bad = bytes([first_byte]) + bytes.fromhex("430200041a1e00")
        expect_reject("D3 首字节 0x%02X 不在 {0x1B, 0x02, 0x03} 被拒" % first_byte, bad)
    expect_reject("D4 帧头第二字节不是 0x43（1B 42 …）被拒", bytes.fromhex("1b420200041a1e00"))

    # ---------- E. 长度字段与实际长度不符被拒 ----------
    expect_reject("E1 命令帧 L=3 但实际总长 8（应 9）被拒", bytes.fromhex("1b430300041a1e00"))
    expect_reject("E2 命令帧 L=2 但实际总长 9 被拒", bytes.fromhex("1b430200041a1e0000"))
    expect_reject("E3 续帧 L=0x4000 但实际总长 8 被拒", bytes.fromhex("0200004000000000"))
    expect_reject("E4 续帧 L=0x0001 但实际总长 8（应 7）被拒", bytes.fromhex("0200000100000000"))
    expect_reject("E5 帧太短（5 字节）被拒", b"\x02\x00\x00\x00\x00")
    expect_reject("E6 命令帧 L=1（负载放不下 cmd+sub）被拒",
                  bytes([0x1B, 0x43]) + struct.pack("<H", 1) + b"\x04" + struct.pack("<H", 4))
    raw_big_cmd = (bytes([0x1B, 0x43]) + struct.pack("<H", 0x8001) + b"\x04\x1A"
                   + b"\x00" * (0x8001 - 2) + struct.pack("<H", sum16(b"\x04\x1A")))
    expect_reject("E7 命令帧 L=0x8001 超过单帧上限被拒", raw_big_cmd)
    expect_reject("E8 续帧 L=0x8001 超过单帧上限被拒",
                  bytes([0x02, 0x00]) + struct.pack("<H", 0x8001) + b"\x00" * 0x8001 + struct.pack("<H", 0))
    expect_reject("E9 续帧 L=0 被拒", bytes([0x02, 0x00]) + struct.pack("<H", 0) + struct.pack("<H", 0))

    # ---------- F. sum16 不符被拒 ----------
    bad_sum_cmd = bytearray(bytes.fromhex("1b430200041a1e00"))
    bad_sum_cmd[-1] ^= 0xFF
    expect_reject("F1 命令帧 sum16 不符被拒", bytes(bad_sum_cmd))
    bad_sum_cont = bytearray(cont0)
    bad_sum_cont[-2] ^= 0xFF
    expect_reject("F2 续帧 sum16 不符被拒", bytes(bad_sum_cont))

    # ---------- G. 裸字节白名单 ----------
    def _bare_ok(data: bytes) -> bool:
        try:
            guard_bare_byte(data)
            return True
        except GuardError:
            return False

    check("G1 裸字节 0x06 放行（应答帧后的会话收尾）", _bare_ok(b"\x06"), "")
    for data in (b"\x15", b"\x18", b"\x1b", b"\x00", b"\xff", b"\x06\x06", b""):
        check("G2 裸字节 %s 被拒（主机→设备只允许 1 字节 0x06）" % (data.hex(" ") or "<空>"),
              not _bare_ok(data), "")

    # ---------- H. 整包一次写出 ----------
    fake2 = _FakeDevice()
    send_frame(fake2, bytes.fromhex("1b430200041a1e00"))
    check("H1 send_frame 对只读帧只调 1 次 dev.write，且数据就是整帧（不拆包）",
          len(fake2.write_calls) == 1 and fake2.write_calls[0][0] == EP_OUT
          and fake2.write_calls[0][1] == bytes.fromhex("1b430200041a1e00"),
          "write 调用次数=%d" % len(fake2.write_calls))
    fake3 = _FakeDevice()
    send_frame(fake3, first0)
    check("H2 16392 字节长帧同样只调 1 次 dev.write（实测整包要求，event12.md:133）",
          len(fake3.write_calls) == 1 and len(fake3.write_calls[0][1]) == 16392
          and fake3.write_calls[0][1] == first0, "write 调用次数=%d" % len(fake3.write_calls))

    # ---------- I. 固件硬校验（没有覆盖开关） ----------
    check("I1 固件大小不符（16 字节）被拒",
          _raises(FirmwareError, lambda: validate_firmware_bytes(b"\x00" * 16)), "")
    big_wrong = b"\x00" * EXPECT_SIZE
    check("I2 固件大小对但 SHA-256 不符被拒（%d 字节全 0）" % EXPECT_SIZE,
          _raises(FirmwareError, lambda: validate_firmware_bytes(big_wrong)), "")
    del big_wrong
    check("I3 authorize_write(confirm_write=False, …) 拒绝构造末包（缺 --confirm-write）",
          _raises(GuardError, lambda: authorize_write(False, b"")), "")
    check("I4 authorize_write(confirm_write=True, 非官方字节) 仍被固件校验拒绝（哈希不能靠参数覆盖）",
          _raises(FirmwareError, lambda: authorize_write(True, b"")), "")
    check("I5 上面失败的 authorize_write 没有新增写授权（_AUTH_ISSUED 与自检前一致）",
          _AUTH_ISSUED == saved_auth_issued, "")
    check("I6 selftest 用过的假授权/假设备没有留下末包发送状态", _final_state["sent"] == saved_sent, "")
    pf = _probe_frames()
    check("I7 probe 的两条只读帧构造并过守门（cmd 4/0x1A、cmd 1/0x20）",
          pf["probe"].hex() == "1b430200041a1e00" and pf["readback"].hex() == "1b43020001202100", "")

    # ---------- J. 复核建议加固点（纯内存假设备，不碰 USB） ----------
    class _ShortWriteFake:
        def __init__(self, ret: int) -> None:
            self.ret = ret
            self.calls: List[Tuple[int, bytes]] = []

        def write(self, endpoint: int, data: bytes, timeout: Any = None) -> int:
            self.calls.append((endpoint, bytes(data)))
            return self.ret

    close_ok = _ShortWriteFake(1)
    send_session_close(close_ok)
    check("J1 send_session_close 发恰好 1 字节 0x06 到 EP 0x01",
          close_ok.calls == [(EP_OUT, b"\x06")], "calls=%r" % (close_ok.calls,))
    try:
        send_session_close(_ShortWriteFake(0))
        check("J2 send_session_close 对短写（0/1 字节）抛 IOError", False, "没有抛错")
    except IOError as e:
        check("J2 send_session_close 对短写（0/1 字节）抛 IOError", True, str(e))
    check("J3 _not_configured_error 只认「未配置」类错误，不掩盖掉线/权限错误",
          _not_configured_error(Exception("Configuration not set"))
          and not _not_configured_error(Exception("[Errno 19] No such device"))
          and not _not_configured_error(Exception("Access denied")), "")
    saved_geteuid = getattr(os, "geteuid", None)
    if saved_geteuid is not None:
        try:
            os.geteuid = lambda: 0  # type: ignore[assignment]
            rep = {"os": {"system": "Linux"}, "python": {"ok": True, "version": "3.8"},
                   "pyusb": {"installed": True}, "backend": {"ok": True},
                   "device": {"skipped": True}}
            hs = next_step_hints(rep)
            check("J4 Linux euid==0 且设备未枚举时仍给出「不要用 sudo」提醒",
                  any("不要用 sudo" in h for h in hs), "提示=%r" % (hs,))
        finally:
            os.geteuid = saved_geteuid
    else:
        check("J4 Linux euid==0 且设备未枚举时仍给出「不要用 sudo」提醒", True, "本平台无 os.geteuid，跳过")

    # ---------- K. per-mode 守门收窄（只收不宽） ----------
    def _p_ok(fr: bytes, prof: str, auth: Any = None, want: str = "") -> bool:
        try:
            k = guard_frame(fr, auth=auth, profile=prof)
            return k == want if want else True
        except Exception:
            return False

    check("K1 profile='probe' 放行 (04,1A) 与 (01,20)",
          _p_ok(pf["probe"], "probe", want="command") and _p_ok(pf["readback"], "probe", want="command"), "")
    check("K2 profile='probe' 拒绝解锁 00/20、首包 03/1D、0x02 续帧、0x03 末包",
          all(_raises(GuardError, lambda fr=fr: guard_frame(fr, auth=good_auth, profile="probe"))
              for fr in (unlock, first0, cont0, final0)), "")
    check("K3 profile='rehearse' 放行首包与续包，但即使有 auth 也拒首字节 0x03 末包",
          _p_ok(first0, "rehearse", want="command") and _p_ok(cont0, "rehearse", want="cont")
          and _raises(GuardError, lambda: guard_frame(final0, auth=good_auth, profile="rehearse")), "")
    check("K4 profile='doctor' 拒绝任何帧；未知 profile 也拒绝",
          all(_raises(GuardError, lambda fr=fr: guard_frame(fr, auth=good_auth, profile="doctor"))
              for fr in (probe, unlock, readback, first0, cont0, final0))
          and _raises(GuardError, lambda: guard_frame(probe, profile="bogus")), "")
    check("K5 profile='flash' 仍要求有效授权才放行末包",
          _raises(GuardError, lambda: guard_frame(final0, auth=None, profile="flash"))
          and _p_ok(final0, "flash", auth=good_auth, want="final")
          and _final_state["sent"] == saved_sent, "")

    # ---------- 汇总 ----------
    passed = sum(1 for ok, _ in results if ok)
    total = len(results)
    say("")
    for ok, text in results:
        say("  [%s] %s" % ("PASS" if ok else "FAIL", text))
    say("")
    say("selftest：%d/%d 项通过" % (passed, total))
    exit_code = EXIT_OK if passed == total else EXIT_FAIL
    rec.step("selftest 汇总", exit_code == EXIT_OK, "%d/%d" % (passed, total))
    rec.save(exit_code)
    _emit_cli_json(args, {"command": "selftest", "exit_code": exit_code, "ok": exit_code == EXIT_OK,
                          "error_key": None if exit_code == EXIT_OK else "selftest_failed",
                          "passed": passed, "total": total,
                          "failures": [t for ok, t in results if not ok]})
    return exit_code


# ---------------------------------------------------------------------------
# 子命令：bundle（+ --ai）
# ---------------------------------------------------------------------------

ERROR_CODE_TABLE: List[Dict[str, str]] = [
    {"byte": "0x06", "direction": "设备→主机",
     "meaning": "ACK / 成功（cmd 0/2/3/5、数据帧接收、CheckFirm 通过后、TransFirm 开始前）",
     "source": "hostcomm.md §2.3；event12.md:129"},
    {"byte": "0x15", "direction": "设备→主机",
     "meaning": "重试/NAK（请原帧重发；同一帧最多 6 次，第 7 次回 0x18）；CheckFirm 失败时也发 0x15（紧跟 0x18）",
     "source": "hostcomm.md §2.3/§4；upgrade_plan.md:87,99"},
    {"byte": "0x11", "direction": "设备→主机",
     "meaning": "命令错误（未知命令/参数；实测拆包发送也回 0x11）",
     "source": "hostcomm.md §2.3；event12.md:133"},
    {"byte": "0x18", "direction": "设备→主机",
     "meaning": "数据/状态错误（seq 错、子命令错、状态非法、重试耗尽）",
     "source": "hostcomm.md §2.3/§4；upgrade_plan.md:88,100-101"},
    {"byte": "0x06", "direction": "主机→设备",
     "meaning": "应答帧之后的会话收尾事件（0x1d718 只等 1 字节）；本工具只在读完应答帧后发 1 字节 0x06",
     "source": "hostcomm.md §2.3；event12.md:127"},
    {"byte": "0x1B", "direction": "主机→设备",
     "meaning": "同会话续帧（会沿用旧 buf 长度，风险高）—— 本工具永不发送",
     "source": "hostcomm.md §3.1；HANDOFF.md:84,119"},
    {"byte": "0x00/0xFF", "direction": "主机→设备",
     "meaning": "旧笔记里的『轮询字节』，无固件依据 —— 本工具永不发送",
     "source": "HANDOFF.md:83"},
]

KNOWN_LESSONS: List[str] = [
    "只读守门读错字节：曾把 frame[0]（帧头 0x1B）当命令码导致任何帧都被拒；命令码在 frame[4]、子命令在 frame[5]（event12.md:136；HANDOFF.md:47）。selftest B7 是回归检查。",
    "拆包发送：send_frame 拆成 4 字节头 + L+2 两次写，固件回裸 0x11（命令错误）；必须整包一次 dev.write（event12.md:133）。本工具 send_frame 只调一次 dev.write，selftest H1/H2 用假设备验证。",
    "末包 = 不可逆：一旦发出 0x03，主机没有中止窗口；写序先写开头 12 扇区 0xFF，中断即砖（upgrade_plan.md:125-130；HANDOFF.md:156）。",
    "重刷不能证明写完整：BOOT 写 MAIN 时确实逐块读回比对（0xcc3c），但 TransFirm 在 mode=1 于 0xd2e8 丢弃返回值后进 0xd354 死循环；host 命令 0..6 里没有读 NAND 的命令（HANDOFF.md:156）。",
    "设备权限：Linux 上 /dev/bus/usb/BBB/DDD 默认 root:root 0664，需要 udev 规则或 chmod 0666；不要用 sudo 跑探测/刷写脚本（event12.md:108；HANDOFF.md:19）。",
    "写完设备自动关机、USB 断开消失（外部文档：约 20–90 秒）—— 这是写完的正常现象；主机侧无法区分写成功与中途复位（flash_attempt.md:23-33）。",
    "红绿蓝屏幕是硬件问题（屏幕延长排线有地方断了，2026-12-26 用户确认），不是固件问题；几轮静态分析找不到 RGB 来源，正是因为它不在固件里 —— 这是『静态分析的边界』的教训。",
    "MAIN 的 SD 更新检查开机不会自动跑（\\\\FIRMWARE.BIN 根目录检查函数 0x43c90 的唯一入口 0x41d78 只由消息 0x54 触发，MAIN 内找不到发送者），插卡没反应符合静态预期、不是卡不兼容；MAIN 的 SD 驱动接受 58.9 GB / 32 KB 簇 / MBR 的卡。",
    "MAIN 没有开机自检（90 项 boot marker 里没有 VERIFY/CRC 阶段）；IPL 只认分区记录不认内容（解码失败只在 0x80c8 打印 Decode Error! 仍返回 0）。",
    "ND1 与 IPL 在 BOOT 的 TransFirm 里不写（走 0xbe5c 打印 Error Param/SKIP 后返回 1）；外部群友文档说会写，与我们两轮独立复核冲突，以复核为准（HANDOFF.md:105）。",
    "写的是 MAIN（cmd 0x69 → PTBL area 5，base 扇区 0x10200，size 0x23600 扇区），与 BOOT（area 4，base 0x200）和 IPL 不重叠（upgrade_plan.md:148,162；flash_attempt.md:36-39）。",
    "BOOT 阶段没有屏幕输出；写完要手动断电再开机验证（HANDOFF.md:162）。",
    "官方 3.2-cn 包四段 SUM 按固件规则实算全部一致：MAIN 937552776、ND1 299791776、IPL 5714438、PTBL 5181；块起点 0x0/0x707900/0xB08800/0xB28900（HANDOFF.md:108,141）。",
]

KNOWN_LIMITATIONS: List[str] = [
    "主机侧无法区分『写成功』与『写中途复位』；写完设备自动关机 / USB 断开消失（外部文档约 20–90 秒）是唯一的外部信号（flash_attempt.md:23-33）。",
    "host 命令 0..6 里没有读 NAND 的命令 → 重刷不能证明上次写完整（HANDOFF.md:156）。",
    "第 6 步发出 0x03 后主机没有中止窗口；写序先写开头 12 扇区 0xFF（upgrade_plan.md:125-130）。",
    "第 6 步若收到 0x15（+0x18）= CheckFirm 失败、未写闪存，但 [0xC01084E7] 残留 1，必须断电复位，不能重发 0x03（upgrade_plan.md:99,106）。",
    "若设备 PTBL 与包内 PTBL 不一致，0x2082 分支语义未验证，属残余风险；静态无法读取设备 PTBL（upgrade_plan.md:161,169）。",
    "BOOT 阶段没有屏幕输出（HANDOFF.md:162）；写后要手动断电再开机验证。",
    "Linux 需 udev 规则或临时 chmod 0666；Windows 需 WinUSB/libusb 驱动（Zadig）；macOS 需 libusb。",
    "本工具不提供固件哈希覆盖开关：非官方 3.2-cn 包一律拒绝（大小 11,704,832 + SHA-256 92b3f1fd… 必须同时匹配）。",
    "设备不在（相机开机运行 MAIN 时不会枚举 296b:0001）时 probe/rehearse/flash 直接以退出码 3 结束，不发送任何数据。",
    "bundle 的『最近一次命令与输出』来自本机运行记录（Linux ~/.cache/yi-m1-rescue/last_run.json，Windows %LOCALAPPDATA%\\yi-m1-rescue\\last_run.json，macOS ~/Library/Caches/yi-m1-rescue/last_run.json；可用环境变量 YI_M1_RESCUE_STATE_DIR 覆盖）；bundle 自己不自写记录。",
]

AI_SYSTEM_PROMPT = """你是「小蚁 M1 USB 救砖工具 m1_rescue.py」的诊断助手。你只输出文字建议；工具不会、你也不能执行任何命令。

事实基线（来自 2026-12-25 真机实测与独立复核，不要与之矛盾）：
1. 设备：相机进 BOOT USB 模式后枚举为 296b:0001「XACTI DSC (for BOOT)」，High Speed；EP 0x01 Bulk OUT 512、EP 0x82 Bulk IN 512，接口 bNumEndpoints=2，配置描述符里没有 EP3。相机开机运行 MAIN 时不会枚举 296b:0001，这是正常的。
2. 协议：主机→设备帧 1B 43 <u16 L> <payload> <u16 sum16>（总长 L+6），必须整包一次写出；设备→主机应答帧 03 <seq> <u16 L> <payload> <u16 sum16>；读完应答帧要向 EP 0x01 补发 1 字节 0x06；裸字节 0x06=ACK、0x15=重试、0x11=命令错误、0x18=数据/状态错误。
3. 事件 0x12 的触发：主机往 EP 0x01 发一个整包 bulk OUT 即可（OUT 完成置位寄存器 0x21000148 低 8 位 → 0x22e3c 返回 0x12 → 0x1e1b8 调 0x1ddf4），不需要任何唤醒序列/控制请求/魔法字节。
4. 升级 7 步（第 1–5 步只碰 RAM；第 6 步不可逆）：1) 只读探针 cmd 4/0x1A → Ver-BOOTa\\0；2) 解锁 cmd 0/0x20 u32 0x0FEDBEBE → 裸 0x06（只写 RAM [0xC0107B44]）；3) 回读 cmd 1/0x20 → BE BE ED 0F；4) 首包 cmd 3/0x1D + firmware[0x0:0x4000] → 裸 0x06；5) 0x02 续包 ×713，seq 0..0xC8，每帧裸 0x06，0x15 原帧重发最多 6 次；6) 0x03 末包 seq 0xC9 + firmware[0xB28000:0xB29A00]（6656 字节）→ 裸 0x06 = CheckFirm(1) 通过、TransFirm(1) 已开始写 MAIN，不可逆，主机没有中止窗口；0x15(+0x18) = CheckFirm 失败、未写闪存、必须断电复位；7) 可选存活探针 —— 本工具不发。
5. 写的是 MAIN（cmd 0x69 → PTBL area 5，base 扇区 0x10200），与 BOOT/IPL 不重叠。ND1 与 IPL 在 BOOT 的 TransFirm 里不写。任何情况下都不许发 cmd 0x66（写 BOOT）或 0x64（写 IPL）；命令白名单只有 (00,20)(01,20)(01,12)(04,1A)(03,1D)。
6. 固件硬校验：必须是官方 3.2-cn firmware.bin，11,704,832 字节，SHA-256 92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4；不匹配一律拒绝，没有覆盖开关。
7. 写完现象：设备进 0xd354 死循环 / 自动关机，USB 断开消失（外部文档：约 20–90 秒）；主机侧无法区分写成功与中途复位；host 命令里没有读 NAND 的命令，所以重刷不能证明写完整。写完要手动断电再开机验证。
8. 红绿蓝屏幕是硬件问题（屏幕延长排线断开，2026-12-26 用户确认），不是固件问题；不要再建议从固件里找 RGB。MAIN 的 SD 更新检查开机不会自动跑（插卡没反应符合预期，不是卡不兼容）。MAIN 没有开机自检。
9. 已实测：无写盘演练第 1–5 步 717 帧全部 ACK、零重试，闪存未改；正式刷写第 6 步收到裸 0x06，之后设备从 USB 消失，用户确认相机能正常开机。
10. 设备权限：Linux 的 /dev/bus/usb/BBB/DDD 默认 root:root 0664，需 udev 规则（99-xacti-296b.rules）或临时 chmod 0666，不要用 sudo 跑本脚本；Windows 必须绑 WinUSB/libusb（Zadig）；macOS 需 libusb。

输出要求：
- 只用中文，简短可操作，按顺序给出 1–5 条建议。
- 每条写明：命令（只能是 m1_rescue.py 的子命令：doctor / selftest / probe / rehearse / flash / bundle）、是否向设备发数据、风险。
- 绝不要建议绕过工具直接发原始 USB 命令、修改白名单、发 cmd 0x64/0x66、刷非官方固件或修改哈希校验。
- 涉及 flash 必须提醒：需要 --confirm-write，第 6 步不可逆。
- 信息不足时明确说“需要用户确认/补充”，不要编造设备状态。
"""


def suggest_next_steps(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """根据当前状态给出下一步候选（给 AI 与人类看；本工具不会自动执行）。"""
    sysname = report["os"]["system"]
    steps: List[Dict[str, Any]] = []
    prefix = _cmd_prefix()

    if not report["python"]["ok"]:
        steps.append({"id": "fix-python", "title": "升级 Python 到 3.8+", "command": "",
                      "sends_data_to_device": False, "risk": "无"})
    if not report["pyusb"]["installed"]:
        steps.append({"id": "install-pyusb", "title": "安装 pyusb（可选 libusb-package）",
                      "command": "%s -m pip install pyusb libusb-package" % (sys.executable or "python3"),
                      "sends_data_to_device": False, "risk": "无"})
    if report["pyusb"]["installed"] and not report["backend"]["ok"]:
        steps.append({"id": "fix-libusb", "title": "让 libusb 后端可用", "command": "；".join(backend_install_hints(sysname)),
                      "sends_data_to_device": False, "risk": "无"})

    dev = report.get("device") or {}
    if report["backend"]["ok"]:
        if not dev.get("enumerated"):
            steps.append({
                "id": "enter-boot-mode",
                "title": "让相机进入 BOOT USB 模式：电源 ON，按住背面 ▷ 和 ○，装入电池保持 1–2 秒；"
                         "相机开机运行 MAIN 时不会枚举 296b:0001（正常）",
                "command": "lsusb -d 296b:0001" if sysname == "Linux" else "",
                "sends_data_to_device": False, "risk": "无"})
            if sysname == "Windows":
                steps.append({
                    "id": "bind-winusb",
                    "title": "Windows：用 Zadig（管理员）给 XACTI DSC (for BOOT) 绑 WinUSB 驱动，或 pnputil 安装自签 INF",
                    "command": "Zadig → XACTI DSC (for BOOT) → WinUSB → Install",
                    "sends_data_to_device": False, "risk": "无（绑定驱动本身需要管理员）"})
            steps.append({"id": "rerun-doctor", "title": "重跑 doctor 确认设备枚举与权限",
                          "command": "%s doctor" % prefix, "sends_data_to_device": False, "risk": "无"})
        else:
            perm = dev.get("permission") or {}
            if sysname == "Linux" and perm.get("ok") is False:
                steps.append({
                    "id": "linux-udev",
                    "title": "安装 udev 规则（需要你自己执行 sudo，不要用 sudo 跑本脚本），然后重插相机 / 重新进 BOOT 模式",
                    "command": UDEV_INSTALL_CMD + "  # 规则行: " + UDEV_RULE_LINE,
                    "sends_data_to_device": False, "risk": "无"})
                steps.append({"id": "rerun-doctor", "title": "重跑 doctor 确认权限",
                              "command": "%s doctor" % prefix, "sends_data_to_device": False, "risk": "无"})
            else:
                steps.append({
                    "id": "probe",
                    "title": "只读探测：读描述符 + cmd 4/0x1A（Ver-BOOTa）+ cmd 1/0x20（密钥回读），读完应答补发 0x06",
                    "command": "%s probe" % prefix, "sends_data_to_device": True, "risk": "只读，不写闪存"})
                steps.append({
                    "id": "rehearse",
                    "title": "无写盘演练（第 1–5 步，只碰 RAM，绝不发 0x03 末包；做完手动断电重启）",
                    "command": "%s rehearse --firmware <官方 firmware.bin>" % prefix,
                    "sends_data_to_device": True,
                    "risk": "只碰 RAM；需要官方 3.2-cn firmware.bin（大小+SHA-256 核对通过）"})
                steps.append({
                    "id": "flash",
                    "title": "正式写 MAIN（第 6 步 0x03 末包不可逆：写序先写开头 12 扇区 0xFF，中断即砖；写后手动断电重启验证）",
                    "command": "%s flash --firmware <官方 firmware.bin> --confirm-write" % prefix,
                    "sends_data_to_device": True, "risk": "不可逆"})
    steps.append({
        "id": "ai-second-opinion",
        "title": "把 bundle 交给 OpenAI 兼容接口做二次判断（只打印建议，绝不自动执行）",
        "command": "%s bundle --ai --api-base <URL> --api-key <KEY> --model <MODEL>" % prefix,
        "sends_data_to_device": False, "risk": "会把 bundle 发到模型 API"})
    steps.append({"id": "selftest", "title": "在任何设备操作前先跑守门自测",
                  "command": "%s selftest" % prefix, "sends_data_to_device": False, "risk": "无"})
    return steps


def _extract_permission_error(report: Dict[str, Any], last_run: Optional[Dict[str, Any]]) -> Optional[str]:
    dev = report.get("device") or {}
    perm = dev.get("permission") or {}
    if perm.get("error_text"):
        return perm["error_text"]
    if dev.get("error"):
        return dev["error"]
    if last_run and last_run.get("permission_error"):
        return last_run["permission_error"]
    return None


def _chat_completions_url(api_base: str) -> str:
    base = (api_base or "").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    if base.endswith("/v1"):
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


def _run_ai_advice(bundle: Dict[str, Any], args: argparse.Namespace) -> int:
    """把 bundle 发给 OpenAI 兼容接口，只打印模型建议。绝不执行任何命令、绝不访问 USB 设备。"""
    api_base = (args.api_base or os.environ.get("OPENAI_BASE_URL") or os.environ.get("OPENAI_API_BASE")
                or "https://api.openai.com/v1")
    api_key = args.api_key or os.environ.get("OPENAI_API_KEY") or os.environ.get("YI_M1_AI_API_KEY")
    model = args.model or os.environ.get("OPENAI_MODEL") or "gpt-4o-mini"
    print()
    print("=== AI 建议（--ai）===")
    print("【会不会向设备发数据】不会：这一步只把 bundle 发给模型 API，只打印模型文字建议，绝不执行任何命令。")
    if not api_key:
        print("缺少 API key：请用 --api-key 或环境变量 OPENAI_API_KEY 提供。没有发送任何请求。")
        return EXIT_USAGE
    url = _chat_completions_url(api_base)
    print("接口：%s；模型：%s" % (url, model))
    user_text = (
        "以下是当前 bundle（JSON）：\n```json\n%s\n```\n"
        "请只输出下一步建议（中文、简短、可操作），每条标明命令、是否向设备发数据、风险。"
        % json.dumps(bundle, ensure_ascii=False, indent=2)
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": AI_SYSTEM_PROMPT},
            {"role": "user", "content": user_text},
        ],
        "stream": False,
    }
    try:
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + api_key},
            method="POST")
    except Exception as e:
        print("构造模型请求失败：%s" % _format_exc(e))
        return EXIT_FAIL
    try:
        with urllib.request.urlopen(req, timeout=int(args.timeout)) as resp:
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:2000]
        except Exception:
            detail = ""
        print("模型接口返回 HTTP %s：%s" % (e.code, detail))
        return EXIT_FAIL
    except Exception as e:
        print("调用模型接口失败：%s" % _format_exc(e))
        return EXIT_FAIL
    try:
        data = json.loads(body)
        content = data["choices"][0]["message"]["content"]
    except Exception:
        content = None
    if not isinstance(content, str) or not content.strip():
        print("模型返回不是预期的 chat/completions 结构，原文（截断）：%s" % body[:2000])
        return EXIT_FAIL
    print("----- 模型建议（仅供参考，脚本不会执行任何一条）-----")
    print(content.strip())
    print("----- /模型建议 -----")
    print("提醒：以上只是模型建议；本工具不会自动执行任何命令。涉及 flash 的建议请自行确认后再带 --confirm-write 运行。")
    return EXIT_OK


def _build_bundle_dict(report: Dict[str, Any], last_run: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    device = report.get("device") or {}
    bundle: Dict[str, Any] = {
        "generated_at": _now_iso(),
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION, "script": os.path.abspath(__file__)},
        "os": report["os"],
        "python": report["python"],
        "pyusb": report["pyusb"],
        "backend": report["backend"],
        "device": device,
        "permission_error_text": _extract_permission_error(report, last_run),
        "last_run": last_run,
        "error_codes": ERROR_CODE_TABLE,
        "firmware_requirement": {
            "size": EXPECT_SIZE,
            "sha256": EXPECT_SHA256,
            "header": FW_HEADER_HINT,
            "note": "不匹配一律拒绝；没有覆盖开关",
        },
        "allowed_command_frames": [
            {"cmd": "0x%02X" % c, "sub": "0x%02X" % s}
            for c, s in sorted(ALLOWED_COMMAND_FRAMES)
        ],
        "forbidden": {
            "command_frames": "cmd 0x02/0x05/0x06 不在白名单；cmd 0x64=写 IPL、0x66=写 BOOT 永不发送",
            "final_frame": "0x03 末包只允许 flash --confirm-write 构造并发恰好一帧（seq 0xC9、固件尾部 6656 字节）",
            "bare_bytes": "主机→设备只允许 1 字节 0x06（应答帧后的会话收尾）",
        },
        "upgrade_layout": {
            "chunk": CHUNK, "first_offset": FIRST_OFFSET, "cont_offset": CONT_OFFSET,
            "total_cont": TOTAL_CONT, "final_offset": FINAL_OFFSET, "final_len": FINAL_LEN,
            "final_seq": FINAL_SEQ, "irreversible_step": 6,
        },
        "known_error_code_semantics": ERROR_CODE_TABLE,
        "known_lessons": KNOWN_LESSONS,
        "known_limitations": KNOWN_LIMITATIONS,
        "next_steps": suggest_next_steps(report),
    }

    return bundle


def cmd_bundle(args: argparse.Namespace) -> int:
    # 先读「上一次命令」的记录，再采集环境 —— bundle 自己不写运行记录，避免把有效记录冲掉。
    last_run = read_last_run()
    report = collect_environment(include_device=True)
    device = report.get("device") or {}
    bundle = _build_bundle_dict(report, last_run)

    say = print
    say("=== 小蚁 M1 救砖工具 · bundle（结构化状态报告，给 AI / 排障用）===")
    say("【会不会向设备发数据】不会：只做只读枚举 + 读系统文件 + 读上次运行记录（不发送任何 hostcomm 帧）。"
        "加 --ai 时才会把本报告发给模型 API。")
    say("")
    print_environment_report(report, say)
    say("")
    say("[最近一次命令与输出]")
    if last_run:
        say("  时间: %s" % last_run.get("time"))
        say("  命令: %s（退出码 %s）" % (last_run.get("command"), last_run.get("exit_code")))
        say("  argv: %s" % " ".join(str(x) for x in (last_run.get("argv") or [])))
        steps = last_run.get("steps") or []
        if steps:
            say("  步骤:")
            for st in steps:
                say("    %s %s%s" % ("✓" if st.get("ok") else "✗", st.get("name"),
                                     (" —— " + st.get("detail", "")) if st.get("detail") else ""))
        tail = last_run.get("output_tail") or []
        if tail:
            say("  输出尾部（最后 %d 行）:" % len(tail))
            for line in tail[-30:]:
                say("    | %s" % line)
        if last_run.get("permission_error"):
            say("  权限错误原文: %s" % last_run.get("permission_error"))
    else:
        say("  没有记录（运行过 probe / rehearse / flash / doctor / selftest 之后才有）。记录位置：%s" % state_path())
    say("")
    say("[权限错误原文]")
    say("  %s" % (bundle["permission_error_text"] or "（无）"))
    say("")
    say("[已知错误码语义]")
    for item in ERROR_CODE_TABLE:
        say("  %-9s %s %s（%s）" % (item["byte"], item["direction"], item["meaning"], item["source"]))
    say("")
    say("[建议的下一步候选]（本工具不会自动执行）")
    for i, st in enumerate(bundle["next_steps"], 1):
        say("  %d. [%s] %s" % (i, st["id"], st["title"]))
        if st.get("command"):
            say("     命令: %s" % st["command"])
        say("     向设备发数据: %s；风险: %s" % ("是" if st["sends_data_to_device"] else "否", st["risk"]))
    say("")
    say("[已知限制]")
    for item in KNOWN_LIMITATIONS:
        say("  · %s" % item)
    say("")
    say("----- JSON -----")
    say(json.dumps(bundle, ensure_ascii=False, indent=2))
    say("----- /JSON -----")

    if args.ai:
        return _run_ai_advice(bundle, args)
    if args.api_base or args.api_key or args.model:
        say("（已给出 --api-base/--api-key/--model，但没加 --ai：不会调用模型接口。）")
    return EXIT_OK


# ---------------------------------------------------------------------------
# 中英双语集中文案与语言判定（子命令/参数名/退出码永不随语言变）
# ---------------------------------------------------------------------------

def detect_system_lang() -> str:
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(name) or ""
        if "zh" in val.lower():
            return "zh"
    if os.name == "nt" or platform.system() == "Windows":
        try:
            loc = locale.getdefaultlocale()[0] or ""
            if loc.lower().startswith("zh"):
                return "zh"
        except Exception:
            pass
    return "en"


STRINGS: Dict[str, Dict[str, str]] = {
    "zh": {
        "tool_title": "小蚁 M1 USB 救砖工具",
        "lang_switch": "语言：中文",
        "step1_short": "自检与固件",
        "step2_short": "只读探测",
        "step3_short": "无写盘演练",
        "step4_short": "断电重进 BOOT",
        "step5_short": "确认写闪存",
        "step6_short": "传输与末包",
        "step7_short": "等相机自关",
        "btn_start": "开始救砖（先跑不写闪存的演练）",
        "btn_continue_reboot": "我已重进 BOOT，重新只读检测",
        "btn_confirm_flash": "确认写入 MAIN（不可逆）",
        "btn_manual_done": "我已查看确认相机已关机",
        "btn_restart": "重新开始",
        "reboot_title": "演练已完成：请断电并重新进入 BOOT 模式",
        "reboot_steps": "拔 USB / 取电池断电 10 秒 → 电源开关 ON → 按住背面 ▷ 和 ○ → 装电池 → 继续按 1–2 秒松手（黑屏无灯正常）→ 插 USB",
        "reboot_why": "为什么要断电：演练写入的是内存（RAM）缓冲，只有断电重进 BOOT 才能清空残留状态，确保正式刷写走干净通道。",
        "reboot_retry_fail": "重进 BOOT 后的只读探测未通过，仍停留在第 4 步，可重试",
        "reboot_need_check": "请先勾选确认你已完成拔电池断电并重新进入 BOOT",
        "confirm_title": "人类确认门：确认写入 MAIN 闪存",
        "confirm_warn": "下一步将不可逆写入 MAIN 分区，发出末包后无法中止",
        "flash_start": "已开始正式写入 MAIN（协议步骤 1–6）",
        "wait_title": "相机正在内部写入闪存，请静候自关与 USB 断开",
        "wait_hint": "相机在机身内部写闪存，主机收不到百分比，以下时间仅作参考，以相机自关/USB 断开为准（参考约 4 分钟量级）",
        "stalled_title": "已等待超过参考时间仍未检测到 USB 断开，请查看相机屏幕/指示灯是否已正常关机，切勿直接重刷",
        "manual_done_msg": "由用户人工确认已关机：请拔线开机验证",
        "cancel_ok": "已取消当前流程（尚未进入写闪存阶段，可重新开始）",
        "cancel_denied": "已进入写闪存或等掉线阶段，无法取消：切勿假装中止，请保持供电与连接",
        "env_missing": "环境检查未通过（Python 3.8+ / pyusb / libusb 后端不可用），未触碰设备",
        "fw_invalid": "固件校验未通过（不是官方 3.2-cn 包或大小/SHA-256 不符），未触碰设备",
        "no_device": "未找到 296b:0001（XACTI DSC (for BOOT)）。请确认已断电并重新进入 BOOT USB 模式",
        "open_denied": "打不开 296b:0001 设备（权限或驱动问题）。Windows 用 Zadig 只给 296b:0001 绑 WinUSB；Linux 安装 udev 规则（勿用 sudo 运行本工具）",
        "rehearse_failed": "无写盘演练未通过，闪存未写（末包从未构造或发送），未进入确认刷写门",
        "flash_pre_failed": "正式刷写在发送 0x03 末包之前失败，闪存未写（末包未发出）",
        "final_not_written": "末包 CheckFirm 失败（0x15），闪存未写；严禁自动重试或重发末包，请手动断电 10 秒复位",
        "final_unknown": "末包已发出但未收到正常 0x06 确认：无法确定是否已开始写闪存（可能已写）。严禁自动重试、严禁重发末包，请断电检查指引操作",
        "flash_not_written_label": "闪存未写",
        "not_started_msg": "就绪：先判断这台机器能不能救。本流程会先跑不写闪存的检查、只读探测和无写盘演练。",
        "webview_open_hint": "浏览器会自动打开；没弹出时请手动复制网址到浏览器地址栏",
        "terminal_keep_open": "⚠️ 这个黑色/终端窗口是救砖服务的后台发动机，请最小化，千万不要关闭它！所有操作都在浏览器网页里点按钮。",
        "terminal_keep_open_en": "⚠️ Keep this black/terminal window OPEN (minimize it, do NOT close it)! Do everything in the browser page.",
        "rgb_cable_warn": "如果开机屏幕红/绿/蓝循环：是屏幕延长排线断裂（硬件问题），不是固件问题，千万不要再重刷！",
    },
    "en": {
        "tool_title": "Yi M1 USB Rescue Tool",
        "lang_switch": "Language: English",
        "step1_short": "Check & firmware",
        "step2_short": "Read-only probe",
        "step3_short": "No-write rehearsal",
        "step4_short": "Power-cycle BOOT",
        "step5_short": "Confirm flash",
        "step6_short": "Transfer & final",
        "step7_short": "Wait power-off",
        "btn_start": "Start rescue (safe no-write rehearsal first)",
        "btn_continue_reboot": "I re-entered BOOT, re-run read-only check",
        "btn_confirm_flash": "Confirm writing MAIN (irreversible)",
        "btn_manual_done": "I checked the camera and confirmed it powered off",
        "btn_restart": "Start over",
        "reboot_title": "Rehearsal finished: power off and re-enter BOOT mode",
        "reboot_steps": "Unplug USB / remove battery for 10s -> Switch ON -> Hold rear ▷ and ○ -> Insert battery -> Keep holding 1-2s then release (black screen & no LED is normal) -> Plug USB",
        "reboot_why": "Why power off: rehearsal data lives in RAM. Only a full power cycle clears stale state before the real write.",
        "reboot_retry_fail": "Read-only probe after re-entering BOOT failed; still at step 4, you can retry",
        "reboot_need_check": "Please confirm you powered off and re-entered BOOT first",
        "confirm_title": "Human confirmation gate: write MAIN firmware",
        "confirm_warn": "The next step irreversibly writes the MAIN partition; once the final frame is sent it cannot be stopped",
        "flash_start": "Started writing MAIN (protocol steps 1-6)",
        "wait_title": "Camera is writing flash internally; wait for auto power-off and USB detach",
        "wait_hint": "The camera writes flash internally and the host receives no percentage; times below are reference only, auto power-off / USB detach is the criterion (~4 minutes order of magnitude)",
        "stalled_title": "Still no USB detach after reference time. Check camera screen/LED to see if it powered off normally; do NOT reflash directly",
        "manual_done_msg": "Power-off manually confirmed by user: unplug USB and power on to verify",
        "cancel_ok": "Flow cancelled (flash writing had not started; you can start over)",
        "cancel_denied": "Flash writing / detach-wait stage already reached; cannot cancel or pretend to abort",
        "env_missing": "Environment check failed (needs Python 3.8+, pyusb, and libusb backend); device untouched",
        "fw_invalid": "Firmware validation failed (not official 3.2-cn or size/SHA-256 mismatch); device untouched",
        "no_device": "296b:0001 (XACTI DSC (for BOOT)) not found. Power-cycle and re-enter BOOT USB mode",
        "open_denied": "Cannot open 296b:0001 (permission/driver). On Windows bind WinUSB ONLY to 296b:0001 via Zadig; on Linux install udev rule (do not run this tool with sudo)",
        "rehearse_failed": "No-write rehearsal failed; flash NOT written (final frame never built/sent); confirm-flash gate not entered",
        "flash_pre_failed": "Failed before sending the 0x03 final frame; flash NOT written (final frame never sent)",
        "final_not_written": "Final-frame CheckFirm failed (0x15); flash NOT written. Never auto-retry or resend final frame; power off for 10s manually",
        "final_unknown": "Final frame sent but normal 0x06 confirmation missing: cannot tell whether flash writing started (may be written). Never auto-retry or resend final frame; follow power-off check guide",
        "flash_not_written_label": "Flash NOT written",
        "not_started_msg": "Ready: first check whether this camera can be rescued. Runs check, read-only probe, and no-write rehearsal first.",
        "webview_open_hint": "The browser opens automatically; if not, paste the URL into your browser address bar",
        "terminal_keep_open": "⚠️ 这个黑色/终端窗口是救砖服务的后台发动机，请最小化，千万不要关闭它！所有操作都在浏览器网页里点按钮。",
        "terminal_keep_open_en": "⚠️ Keep this black/terminal window OPEN (minimize it, do NOT close it)! Do everything in the browser page.",
        "rgb_cable_warn": "If the screen loops red/green/blue on power-on: that is a broken LCD extension flex cable (hardware), NOT firmware — do NOT reflash!",
    },
}


def tr(lang: str, key: str, **kwargs: Any) -> str:
    d = STRINGS.get(lang if lang in STRINGS else "en", STRINGS["en"])
    s = d.get(key, STRINGS["en"].get(key, key))
    if kwargs:
        try:
            return s.format(**kwargs)
        except Exception:
            return s
    return s


def _dep_install_cmd(use_mirror: bool = False, python_exe: Optional[str] = None) -> str:
    py = python_exe or sys.executable or "python"
    mirror = "-i https://pypi.tuna.tsinghua.edu.cn/simple " if use_mirror else ""
    return '"%s" -m pip install %s--timeout 60 pyusb libusb-package' % (py, mirror)


def _platform_notes(sysname: Optional[str] = None) -> Tuple[str, str]:
    s = sysname or platform.system()
    if s == "Linux":
        return (
            "Linux ✅ 底层协议路线已真机验证（3.2-cn 写入 MAIN 后正常开机）；新向导界面离线测试通过、待真机复测。需 udev 规则权限，勿用 sudo 运行本工具。",
            "Linux ✅ Underlying protocol verified on real hardware (3.2-cn MAIN write booted fine); new wizard UI passed offline tests, pending hardware re-test. udev rule needed; do not use sudo.",
        )
    if s == "Windows":
        return (
            "Windows ⚠️ 代码就绪、尚未真机验证：必须用 Zadig 只给 296b:0001（XACTI DSC (for BOOT)）绑定 WinUSB 驱动。",
            "Windows ⚠️ Code ready, NOT yet verified on real hardware: use Zadig to bind WinUSB ONLY to 296b:0001 (XACTI DSC (for BOOT)).",
        )
    return (
        "macOS ⚠️ 代码就绪、尚未真机验证：需系统 libusb（如 brew install libusb）或 libusb-package。",
        "macOS ⚠️ Code ready, NOT yet verified on real hardware: libusb required (e.g. brew install libusb or libusb-package).",
    )


# ---------------------------------------------------------------------------
# 阶段 7 被动在线检测（绝不发 USB 请求；查询错误一律当“仍在线”）
# ---------------------------------------------------------------------------

def default_is_device_present() -> bool:
    """检测 296b:0001 是否仍在 USB 上（只读，不 open/claim/发 bulk 或控制请求）。

    - Linux 优先纯读 /sys/bus/usb/devices/*/idVendor 与 idProduct 普通文本文件；
      只有 sysfs 不可读时才回退 pyusb `usb.core.find(find_all=True, ...)` 只读枚举。
    - 任何查询异常 / 后端错误 / 枚举中断 一律视为「仍在/未知」，返回 True 并记录（绝不误判为断开成功）。
    """
    global _LAST_PRESENCE_ERROR
    last_err: Optional[BaseException] = None
    if platform.system() == "Linux":
        sys_base = "/sys/bus/usb/devices"
        sysfs_readable = False
        try:
            names = sorted(os.listdir(sys_base))
            for name in names:
                vpath = os.path.join(sys_base, name, "idVendor")
                ppath = os.path.join(sys_base, name, "idProduct")
                try:
                    with open(vpath, "r", encoding="ascii", errors="strict") as f:
                        vtxt = f.read().strip()
                    with open(ppath, "r", encoding="ascii", errors="strict") as f:
                        ptxt = f.read().strip()
                except (OSError, UnicodeError):
                    continue
                sysfs_readable = True
                try:
                    if int(vtxt, 16) == VID and int(ptxt, 16) == PID:
                        return True
                except ValueError:
                    continue
            if sysfs_readable:
                return False
        except Exception as e:
            last_err = e
    # 回退：只读 pyusb 枚举（不打开、不 claim、不 ctrl/bulk 传输）
    try:
        import usb  # noqa: F401
        import usb.core  # noqa: F401
        backend, _source, errs = load_backend()
        if backend is None:
            return True
        found = usb.core.find(find_all=True, idVendor=VID, idProduct=PID, backend=backend)
        if found is None:
            return False
        devs = list(found)
        return len(devs) > 0
    except Exception as e:
        _LAST_PRESENCE_ERROR = _format_exc(e) if last_err is None else "%s | %s" % (_format_exc(last_err), _format_exc(e))
        return True


_LAST_PRESENCE_ERROR: Optional[str] = None


class _FlowRec:
    """给 _run_steps_on_device / _perform_readonly_probe 用的轻量记录器（不刷屏、不写状态文件）。"""

    def __init__(self, log_func: Optional[Callable[[str], None]] = None) -> None:
        self.device: Dict[str, Any] = {}
        self.permission_error: Optional[str] = None
        self.lines: List[str] = []
        self.steps: List[Dict[str, Any]] = []
        self.final_attempted = False
        self.final_ok = False
        self.last_detail = ""
        self._log_func = log_func

    def say(self, text: str = "") -> None:
        text = redact_secrets(str(text))
        self.lines.append(text)
        if len(self.lines) > 300:
            self.lines = self.lines[-300:]
        if self._log_func is not None and text and ("步骤" in text or "失败" in text or "0x06" in text or "后端" in text):
            try:
                self._log_func(text)
            except Exception:
                pass

    def step(self, name: str, ok: bool, detail: str = "") -> None:
        self.steps.append({"name": name, "ok": bool(ok), "detail": redact_secrets(detail)})
        self.last_detail = detail
        if name.startswith("末包"):
            self.final_attempted = True
            self.final_ok = bool(ok)

    def save(self, exit_code: int) -> None:
        pass


def _norm_probe_result(res: Any) -> Tuple[bool, int, str, Dict[str, Any]]:
    if isinstance(res, dict):
        ok = bool(res.get("ok"))
        code = int(res.get("exit_code", EXIT_OK if ok else EXIT_PROTOCOL))
        detail = str(res.get("detail", ""))
        info = res.get("info") if isinstance(res.get("info"), dict) else {}
        return ok, code, detail, dict(info)
    if isinstance(res, tuple):
        ok = bool(res[0])
        if len(res) == 2 and isinstance(res[1], str):
            return ok, EXIT_OK if ok else EXIT_PROTOCOL, res[1], {}
        code = int(res[1]) if len(res) > 1 and isinstance(res[1], int) else (EXIT_OK if ok else EXIT_PROTOCOL)
        detail = str(res[2]) if len(res) > 2 else ("ok" if ok else "probe failed")
        info = dict(res[3]) if len(res) > 3 and isinstance(res[3], dict) else {}
        return ok, code, detail, info
    ok = bool(res)
    return ok, EXIT_OK if ok else EXIT_PROTOCOL, ("ok" if ok else "probe failed"), {}


def _norm_runner_result(res: Any, default_final_attempted: bool) -> Tuple[int, bool, bool, str]:
    """把注入 runner 的返回值归一成 (exit_code, final_attempted, flash_ack_ok, detail)。"""
    if isinstance(res, dict):
        code = int(res.get("exit_code", EXIT_OK if res.get("ok", True) else EXIT_PROTOCOL))
        fa = bool(res.get("final_attempted", default_final_attempted or code == EXIT_OK))
        ack = bool(res.get("flash_ack_ok", code == EXIT_OK))
        detail = str(res.get("detail", ""))
        return code, fa, ack, detail
    if isinstance(res, tuple):
        code = int(res[0])
        fa = bool(res[1]) if len(res) > 1 else (code == EXIT_OK)
        detail = str(res[2]) if len(res) > 2 else ""
        return code, fa, code == EXIT_OK, detail
    if isinstance(res, bool):
        code = EXIT_OK if res else EXIT_PROTOCOL
        return code, code == EXIT_OK, code == EXIT_OK, ""
    code = int(res)
    # 仅返回非零整数时，保守视为末包之前失败（闪存未写）
    fa = (code == EXIT_OK) if default_final_attempted else (code == EXIT_OK)
    return code, fa, code == EXIT_OK, ""


# ---------------------------------------------------------------------------
# 无头 7 阶段状态机（网页 serve 与终端 wizard 共用；支持依赖注入）
# ---------------------------------------------------------------------------

class RescueFlow:
    """小蚁 M1 救砖 7 阶段无头流程状态机（与协议内部「步骤 1/6」区分开）：

    1 check（0 USB 帧） -> 2 probe（只读） -> 3 rehearse（只写 RAM） ->
    4 await_reboot（人工断电重进 BOOT 门，continue_after_reboot 后再做一次只读 probe） ->
    5 await_confirm（一次性 confirm_token 人类确认门） ->
    6 flash（唯一签发 WriteAuthorization 与发送 0x03 末包处，profile="flash"） ->
    7 wait_detach（0 USB 发送，被动等相机自关/USB 断开才判 success）。
    """

    STAGE_NAMES = ("check", "probe", "rehearse", "await_reboot", "await_confirm", "flash", "wait_detach")

    def __init__(
        self,
        firmware: Optional[str] = None,
        lang: str = "zh",
        *,
        runner: Optional[Callable[..., Any]] = None,
        probe_func: Optional[Callable[[], Any]] = None,
        env_check_func: Optional[Callable[[], Any]] = None,
        is_device_present: Optional[Callable[[], bool]] = None,
        firmware_finder: Optional[Callable[[], List[str]]] = None,
        sleep_func: Callable[[float], None] = time.sleep,
        monotonic_func: Callable[[], float] = time.monotonic,
        poll_interval: float = 2.0,
        detach_timeout_sec: float = 600.0,
        log_func: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._op_lock = threading.Lock()
        self.lang = lang if lang in ("zh", "en") else "zh"
        self.firmware = firmware
        self._runner = runner
        self._probe_func = probe_func
        self._env_check_func = env_check_func
        self._is_device_present = is_device_present
        self._firmware_finder = firmware_finder
        self._sleep = sleep_func
        self._monotonic = monotonic_func
        self.poll_interval = float(poll_interval)
        self.detach_timeout_sec = float(detach_timeout_sec)
        self._log_func = log_func

        self.stage = 1
        self.flow_state = "idle"
        self.stage_done: List[bool] = [False] * 7
        self.progress_cont = 0
        self.total_cont = TOTAL_CONT
        self.elapsed_write_sec: Optional[float] = None
        self.detached = False
        self.flash_ack_ok = False
        self.error_code: Optional[int] = None
        self.error_key: Optional[str] = None
        self.exit_code: Optional[int] = None
        self.confirm_token: Optional[str] = None
        self.can_confirm_flash = False
        self.message_zh = tr(self.lang, "not_started_msg")
        self.message_en = STRINGS["en"]["not_started_msg"]
        self.platform_note_zh, self.platform_note_en = _platform_notes()

        self.firmware_info: Dict[str, Any] = {
            "source": firmware or "(auto-detect)", "size": EXPECT_SIZE, "sha256": EXPECT_SHA256,
        }
        self.probe_info: Dict[str, Any] = {}
        self.flash_written_state = "not_written"  # not_written | unknown | writing
        self._flash_ever_started = False
        self._device_seen_online = False
        self._cancel_requested = False
        self.write_start_monotonic: Optional[float] = None
        self._write_elapsed_final: Optional[float] = None
        self._precheck_thread: Optional[threading.Thread] = None
        self._flash_thread: Optional[threading.Thread] = None
        self._last_presence_error: Optional[str] = None

    # ---- 内部小工具 ----
    def _log(self, text: str) -> None:
        if self._log_func is not None:
            try:
                self._log_func(redact_secrets(text))
            except Exception:
                pass

    def _set_msg(self, zh: str, en: str) -> None:
        self.message_zh = redact_secrets(zh)
        self.message_en = redact_secrets(en)

    def _is_cancelled_locked(self) -> bool:
        return self._cancel_requested or self.flow_state == "cancelled"

    def _enter_error(self, code: int, key: str, zh: str, en: str, written_state: str = "not_written") -> None:
        with self._lock:
            self.flow_state = "error"
            self.error_code = int(code)
            self.error_key = key
            self.exit_code = int(code)
            self.confirm_token = None
            self.can_confirm_flash = False
            self.flash_written_state = written_state
            self._set_msg(zh, en)

    def _default_env_check(self) -> Dict[str, Any]:
        rep = collect_environment(include_device=False)
        ok = bool(rep["python"]["ok"] and rep["pyusb"]["installed"] and rep["backend"]["ok"])
        missing_parts = []
        if not rep["pyusb"]["installed"]:
            missing_parts.append("pyusb 未安装")
        if rep["pyusb"]["installed"] and not rep["backend"]["ok"]:
            missing_parts.append("找不到可用的 libusb-1.0 后端（装 libusb-package 可自带）")
        detail = ("；缺：" + "、".join(missing_parts)) if missing_parts else ""
        return {"ok": ok, "exit_code": EXIT_OK if ok else EXIT_USAGE,
                "python_ok": rep["python"]["ok"], "pyusb_installed": rep["pyusb"]["installed"],
                "backend_ok": rep["backend"]["ok"], "detail": detail}

    def _do_probe_once(self) -> Tuple[bool, int, str, Dict[str, Any]]:
        if self._probe_func is not None:
            try:
                return _norm_probe_result(self._probe_func())
            except Exception as e:
                return False, EXIT_PROTOCOL, _format_exc(e), {}
        rec = _FlowRec(None)
        try:
            code, detail, info = _perform_readonly_probe(rec, profile="probe", print_desc=False)
            return code == EXIT_OK, code, detail, info
        except Exception as e:
            return False, EXIT_PROTOCOL, _format_exc(e), {}

    def _call_runner(self, mode: str, fw: bytes, auth: Optional[WriteAuthorization],
                     progress_cb: Optional[Callable[[int, int], None]],
                     rec: _FlowRec) -> Tuple[int, bool, bool, str]:
        if self._runner is not None:
            try:
                raw = self._runner(mode, fw, auth, progress_cb)
            except Exception as e:
                return EXIT_PROTOCOL, False, False, _format_exc(e)
            default_fa = True if mode == "flash" else False
            return _norm_runner_result(raw, default_fa)
        frames = build_upgrade_frames(fw, TOTAL_CONT, profile=("flash" if mode == "flash" else "rehearse"))
        code = _run_steps_on_device(
            fw, frames, auth=auth, do_final=(mode == "flash"), rec=rec,
            total_cont=TOTAL_CONT, profile=("flash" if mode == "flash" else "rehearse"),
            progress_cb=progress_cb)
        detail = rec.last_detail or "\n".join(rec.lines[-6:])
        if mode == "flash":
            return code, rec.final_attempted, rec.final_ok, detail
        return code, False, False, detail

    # ---- 阶段 1→2→3→4 ----
    def run_until_reboot_gate(self) -> str:
        """同步执行 stage 1→2→3，成功停在 await_reboot（stage 4），绝不自动接着刷写。"""
        with self._lock:
            self._cancel_requested = False
            self.stage = 1
            self.flow_state = "checking"
            self.stage_done = [False] * 7
            self.progress_cont = 0
            self.detached = False
            self.flash_ack_ok = False
            self.error_code = None
            self.error_key = None
            self.exit_code = None
            self.confirm_token = None
            self.can_confirm_flash = False
            self._set_msg("正在执行环境自检与固件 SHA-256 校验（本步 0 USB 帧）……",
                          "Running environment check and firmware SHA-256 validation (0 USB frames)…")
        # Stage 1a：环境自检
        try:
            env_res = (self._env_check_func() if self._env_check_func is not None else self._default_env_check())
        except Exception as e:
            env_res = {"ok": False, "exit_code": EXIT_USAGE, "error": _format_exc(e)}
        env_ok = bool(env_res.get("ok")) if isinstance(env_res, dict) else bool(env_res)
        if not env_ok:
            env_detail = str(env_res.get("detail") or "") if isinstance(env_res, dict) else ""
            zh_msg = tr("zh", "env_missing") + env_detail + "（闪存未写；请按下方「缺少运行依赖」卡片安装后点重新开始）"
            en_msg = tr("en", "env_missing") + (" (%s)" % env_detail if env_detail else "") + " (flash NOT written; install per the dependency card below and click Start over)"
            self._enter_error(EXIT_USAGE, "env_missing", zh_msg, en_msg)
            return self.flow_state

        # Stage 1b：固件定位 + 大小/SHA-256（0 USB 帧）
        try:
            fw_path = _resolve_firmware_path(self.firmware, lambda s: self._log(s), self._firmware_finder)
            fw, fw_info = load_and_validate_firmware(fw_path)
        except FirmwareError as e:
            msg = str(e)
            if "SHA-256" in msg:
                key = "fw_hash_mismatch"
            elif "找不到" in msg or "未找到" in msg:
                key = "fw_not_found"
            else:
                key = "fw_invalid"
            self._enter_error(EXIT_USAGE, key, tr("zh", "fw_invalid") + "：" + msg,
                              tr("en", "fw_invalid") + ". Only official 3.2-cn (11,704,832 bytes, fixed SHA-256) is accepted.")
            return self.flow_state
        except Exception as e:
            self._enter_error(EXIT_USAGE, "fw_invalid", tr("zh", "fw_invalid") + "：" + _format_exc(e),
                              tr("en", "fw_invalid"))
            return self.flow_state
        with self._lock:
            if self._is_cancelled_locked():
                return self.flow_state
            self.firmware = fw_path
            self.firmware_info = {
                "path": fw_info.get("path"), "source": fw_info.get("source", fw_path),
                "size": fw_info["size"], "sha256": fw_info["sha256"],
                "header": fw_info.get("header", ""),
            }
            self.stage_done[0] = True

        # Stage 2：只读探测（profile="probe"）
        with self._lock:
            if self._is_cancelled_locked():
                return self.flow_state
            self.stage = 2
            self.flow_state = "probing"
            self._set_msg("正在只读探测相机 BOOT 通道（只发 Ver-BOOTa 与密钥回读，不写任何东西）……",
                          "Running read-only probe (Ver-BOOTa and key readback only; writes nothing)…")
        ok, code, detail, info = self._do_probe_once()
        if not ok:
            if code == EXIT_NO_DEVICE:
                key = "no_device"
            elif code == EXIT_OPEN:
                key = "open_denied"
            elif code == EXIT_USAGE:
                key = "env_missing"
            else:
                key = "ack_timeout" if ("超时" in detail or "timeout" in detail.lower()) else "probe_failed"
            base_zh = tr("zh", key) if key in STRINGS["zh"] else ("只读探测失败：" + detail)
            base_en = tr("en", key) if key in STRINGS["en"] else ("Read-only probe failed: " + detail)
            self._enter_error(code if code in (1, 2, 3, 4, 5) else EXIT_PROTOCOL, key,
                              base_zh + ("；" + detail if detail and key not in ("env_missing",) else "") + "（闪存未写）",
                              base_en + " (flash not written)")
            return self.flow_state
        with self._lock:
            if self._is_cancelled_locked():
                return self.flow_state
            self._device_seen_online = True
            self.probe_info = dict(info or {})
            self.probe_info.setdefault("ver", "Ver-BOOTa")
            self.stage_done[1] = True

        # Stage 3：无写盘演练（profile="rehearse"，完整 713 续包，绝不发 0x03）
        with self._lock:
            if self._is_cancelled_locked():
                return self.flow_state
            self.stage = 3
            self.flow_state = "rehearsing"
            self.progress_cont = 0
            self._set_msg("正在进行无写盘演练（协议第 1–5 步，完整 713 个续包只写内存 RAM，绝不发末包）……",
                          "Running no-write rehearsal (protocol steps 1-5, 713 continuation frames to RAM only, final frame forbidden)…")

        def _reh_cb(n: int, total: int) -> None:
            with self._lock:
                self.progress_cont = max(0, min(TOTAL_CONT, int(n)))

        rec = _FlowRec(self._log_func)
        code, _fa, _ack, rdetail = self._call_runner("rehearse", fw, None, _reh_cb, rec)
        if code != EXIT_OK:
            key = "no_device" if code == EXIT_NO_DEVICE else ("open_denied" if code == EXIT_OPEN else "rehearse_failed")
            zh = tr("zh", key) + ("；详情：" + rdetail if rdetail else "")
            en = tr("en", key) + (": " + rdetail if rdetail else "")
            self._enter_error(code if code in (1, 2, 3, 4, 5) else EXIT_PROTOCOL, key, zh, en, "not_written")
            return self.flow_state

        with self._lock:
            if self._is_cancelled_locked():
                return self.flow_state
            self._device_seen_online = True
            self.stage_done[2] = True
            self.progress_cont = TOTAL_CONT
            self.stage = 4
            self.flow_state = "await_reboot"
            self.error_code = None
            self.error_key = None
            self.confirm_token = None
            self.can_confirm_flash = False
            self._set_msg(tr("zh", "reboot_title") + "：" + tr("zh", "reboot_steps") + "。"
                          "完成后勾选确认并点击「重新只读检测」。",
                          tr("en", "reboot_title") + ": " + tr("en", "reboot_steps")
                          + ". Then check the box and click to re-run read-only probe.")
        self._log(self.message_zh)
        return self.flow_state

    def start_flow_background(self, firmware: Optional[str] = None) -> bool:
        """网页 start_flow 用：仅 idle/error/cancelled 且无在跑前序线程时原子启动后台线程。"""
        with self._lock:
            if self.flow_state not in ("idle", "error", "cancelled"):
                return False
            if self._precheck_thread is not None and self._precheck_thread.is_alive():
                return False
            if firmware is not None and isinstance(firmware, str):
                self.firmware = firmware if firmware.strip() else None
            self.flow_state = "checking"
            self.stage = 1
            self.confirm_token = None
            self.can_confirm_flash = False
            t = threading.Thread(target=self.run_until_reboot_gate, name="m1-rescue-precheck", daemon=True)
            self._precheck_thread = t
            t.start()
            return True

    # ---- 阶段 4：人工断电重进门 ----
    def continue_after_reboot(self, confirmed: bool = True) -> bool:
        """外部确认断电重进后，重跑一次只读 probe（profile="probe"），成功才进 await_confirm 并发 token。"""
        with self._lock:
            if self.flow_state != "await_reboot" or self._flash_ever_started:
                return False
            if confirmed is not True:
                self._set_msg(tr("zh", "reboot_need_check"), tr("en", "reboot_need_check"))
                return False
        if not self._op_lock.acquire(blocking=False):
            return False
        try:
            with self._lock:
                if self.flow_state != "await_reboot":
                    return False
                self._set_msg("正在重新执行只读探测确认 BOOT 通道干净可用……",
                              "Re-running read-only probe to confirm clean BOOT channel…")
            ok, code, detail, info = self._do_probe_once()
            with self._lock:
                if self.flow_state != "await_reboot":
                    return False
                if not ok:
                    self._set_msg(
                        tr("zh", "reboot_retry_fail") + "：" + detail
                        + "。请检查是否已断电 10 秒并重新按住 ▷+○ 装电池、USB 是否插紧，然后重试。",
                        tr("en", "reboot_retry_fail") + ": " + detail
                        + ". Power off 10s, hold ▷+○ while inserting battery, check USB, then retry.")
                    self.last_reboot_probe_code = code
                    return False
                self.probe_info.update(info or {})
                self.probe_info.setdefault("ver", "Ver-BOOTa")
                self._device_seen_online = True
                self.confirm_token = secrets.token_urlsafe(24)
                self.stage_done[3] = True
                self.stage = 5
                self.flow_state = "await_confirm"
                self.can_confirm_flash = True
                self.error_code = None
                self.error_key = None
                fw_sha = str(self.firmware_info.get("sha256", EXPECT_SHA256))
                fw_size = self.firmware_info.get("size", EXPECT_SIZE)
                src = str(self.firmware_info.get("source", self.firmware or ""))
                self._set_msg(
                    "只读探测通过（Ver-BOOTa）。已进入人类确认门：固件 %d 字节，SHA-256 %s，来源 %s。"
                    "下一步将不可逆写入 MAIN 分区，发出末包后无法中止。" % (fw_size, fw_sha, src),
                    "Read-only probe passed (Ver-BOOTa). Human confirmation gate: firmware %d bytes, SHA-256 %s, source %s. "
                    "Next step irreversibly writes MAIN and cannot be stopped once the final frame is sent." % (fw_size, fw_sha, src))
                self._log(self.message_zh)
                return True
        finally:
            self._op_lock.release()

    # ---- 阶段 5 门 + 阶段 6 刷写 ----
    def confirm_flash(self, confirm_token: Any, confirm_write: Any, background: bool = True) -> bool:
        """同一把锁内原子校验并接管；任何重复/并发/错 token/非 True confirm_write 一律返回 False。"""
        with self._lock:
            if self.flow_state != "await_confirm" or self.stage != 5:
                return False
            if self._flash_ever_started or not self.can_confirm_flash:
                return False
            if self.confirm_token is None or not isinstance(confirm_token, str):
                return False
            if not hmac.compare_digest(confirm_token.encode("utf-8"), self.confirm_token.encode("utf-8")):
                return False
            if confirm_write is not True:
                return False
            # 通过瞬间原子置位
            self.flow_state = "flashing"
            self.stage = 6
            self.confirm_token = None
            self.can_confirm_flash = False
            self._flash_ever_started = True
            self.flash_ack_ok = False
            self.detached = False
            self.progress_cont = 0
            self.error_code = None
            self.error_key = None
            self.exit_code = None
            self._set_msg(tr("zh", "flash_start") + "：请勿拔线、勿断电、勿关电脑。",
                          tr("en", "flash_start") + ": do NOT unplug USB, cut power, or turn off the computer.")
        if background:
            t = threading.Thread(target=self._run_flash_and_wait, name="m1-rescue-flash", daemon=True)
            self._flash_thread = t
            t.start()
        else:
            self._run_flash_and_wait()
        return True

    def _run_flash_and_wait(self) -> None:
        # 唯一签发 WriteAuthorization 的地方
        try:
            fw_path = self.firmware
            fw, fw_info = load_and_validate_firmware(fw_path or "")
            auth = authorize_write(True, fw)
        except Exception as e:
            code = EXIT_USAGE
            self._enter_error(code, "auth_or_fw_rejected",
                              "写授权或固件复核未通过（闪存未写，未向设备发送任何字节）：" + _format_exc(e),
                              "Write authorization or firmware re-check failed (flash NOT written, 0 bytes sent): " + _format_exc(e))
            return

        def _fl_cb(n: int, total: int) -> None:
            with self._lock:
                self.progress_cont = max(0, min(TOTAL_CONT, int(n)))

        rec = _FlowRec(self._log_func)
        with self._lock:
            self.progress_cont = 0
            self.stage_done[4] = True
        code, final_attempted, final_ok, detail = self._call_runner("flash", fw, auth, _fl_cb, rec)

        if code == EXIT_OK and final_ok:
            with self._lock:
                self.flash_ack_ok = True
                self._device_seen_online = True  # 收到设备裸 0x06 本身即证明末包时设备在线
                self.flash_written_state = "writing"
                self.write_start_monotonic = self._monotonic()
                self.elapsed_write_sec = 0.0
                self.progress_cont = TOTAL_CONT
                self.stage = 7
                self.flow_state = "wait_detach"
                self.stage_done = [True, True, True, True, True, True, False]
                self.error_code = None
                self.error_key = None
                self._set_msg(
                    "已收到末包裸 0x06：CheckFirm 通过、TransFirm 已开始写 MAIN。现在被动等待相机自己关机、USB 断开"
                    "（参考约 4 分钟量级）。切勿拔线、切勿拆电池！此后主机不再向设备发送任何字节。",
                    "Received bare 0x06 on final frame: CheckFirm passed and TransFirm is writing MAIN. Now passively waiting "
                    "for camera auto power-off and USB detach (~4 minutes order). Do NOT unplug! Host sends 0 bytes from now on.")
            self._log(self.message_zh)
            self._wait_for_detach()
            return

        # 失败分支：绝不自动重试、绝不重发末包
        tail = detail or "\n".join(rec.lines[-5:])
        if final_attempted:
            if ("0x15" in tail and ("CheckFirm" in tail or "未写闪存" in tail)) or ("未写闪存" in tail and "0x18" in tail):
                key = "final_failed"
                wstate = "not_written"
                zh = "末包未通过（" + tail + "）。" + tr("zh", "final_not_written")
                en = "Final frame failed (" + tail + "). " + tr("en", "final_not_written")
            else:
                key = "final_failed"
                wstate = "unknown"
                zh = tr("zh", "final_unknown") + "（详情：" + tail + "）"
                en = tr("en", "final_unknown") + " (detail: " + tail + ")"
            self._enter_error(EXIT_PROTOCOL, key, zh, en, wstate)
        else:
            key = "no_device" if code == EXIT_NO_DEVICE else ("open_denied" if code == EXIT_OPEN else "flash_pre_final_failed")
            base_zh = tr("zh", key) if key in STRINGS["zh"] else tr("zh", "flash_pre_failed")
            base_en = tr("en", key) if key in STRINGS["en"] else tr("en", "flash_pre_failed")
            self._enter_error(code if code in (1, 2, 3, 4, 5) else EXIT_PROTOCOL, key,
                              base_zh + (("：" + tail) if tail else "") + "。闪存未写。",
                              base_en + ((": " + tail) if tail else "") + ". Flash NOT written.", "not_written")
        self._log(self.message_zh)

    def _safe_is_device_present(self) -> bool:
        try:
            if self._is_device_present is not None:
                return bool(self._is_device_present())
            return bool(default_is_device_present())
        except Exception as e:
            self._last_presence_error = _format_exc(e)
            return True

    def _wait_for_detach(self) -> None:
        last_hb = 0.0
        absent_streak = 0  # 连续 2 次确认枚举不到 296b:0001 才判断开，防单次瞬时抖动误判成功
        while True:
            with self._lock:
                if self.flow_state != "wait_detach":
                    return
            present = self._safe_is_device_present()
            now = self._monotonic()
            with self._lock:
                if present:
                    self._device_seen_online = True
                    absent_streak = 0
                else:
                    absent_streak += 1
                start_t = self.write_start_monotonic if self.write_start_monotonic is not None else now
                elapsed = max(0.0, now - start_t)
                self.elapsed_write_sec = elapsed
                if not present and self._device_seen_online and absent_streak >= 2:
                    self.detached = True
                    self.flow_state = "success"
                    self.stage = 7
                    self.stage_done = [True] * 7
                    self.exit_code = EXIT_OK
                    self.error_code = None
                    self.error_key = None
                    self.flash_written_state = "done_detached"
                    self._write_elapsed_final = elapsed
                    mm, ss = divmod(int(round(elapsed)), 60)
                    self._set_msg(
                        "成功！相机已自动关机、USB 断开（用时 %d 分 %02d 秒）。请拔线、装电池正常开机验证。" % (mm, ss)
                        + " ⚠️ " + tr("zh", "rgb_cable_warn"),
                        "Success! Camera powered itself off and USB detached (elapsed %d min %02d s). Unplug USB and power on normally to verify. "
                        "Warning: %s" % (mm, ss, tr("en", "rgb_cable_warn")))
                    self._log(self.message_zh)
                    return
                if elapsed >= self.detach_timeout_sec:
                    self.flow_state = "stalled_check_power"
                    self.stage = 7
                    self.error_code = None
                    self.error_key = None
                    self._write_elapsed_final = elapsed
                    self.elapsed_write_sec = elapsed
                    self._set_msg(tr("zh", "stalled_title") + "（已等待 %d 秒）" % int(elapsed),
                                  tr("en", "stalled_title") + " (waited %ds)" % int(elapsed))
                    self._log(self.message_zh)
                    return
                interval = min(self.poll_interval, max(0.001, self.detach_timeout_sec - elapsed))
            if now - last_hb >= 15.0:
                last_hb = now
                self._log("等待相机自关/USB 断开中…已等待 %d 秒（参考约 4 分钟量级），请勿拔线。" % int(elapsed))
            self._sleep(interval)

    # ---- 人工收尾 / 取消 ----
    def manual_poweroff_done(self) -> bool:
        with self._lock:
            if self.flow_state != "stalled_check_power":
                return False
            self.flow_state = "manual_confirmed"
            self.stage = 7
            self.stage_done = [True] * 7
            self.error_code = None
            self.error_key = None
            self.exit_code = EXIT_OK
            self._set_msg(tr("zh", "manual_done_msg") + "。若开机红/绿/蓝屏循环是排线硬件问题，切勿重刷。",
                          tr("en", "manual_done_msg") + ". Red/green/blue loop screen on boot means flex-cable hardware fault, not firmware.")
            return True

    def cancel(self) -> bool:
        with self._lock:
            if self._flash_ever_started or self.flow_state in (
                    "flashing", "wait_detach", "stalled_check_power", "success", "manual_confirmed"):
                return False
            self._cancel_requested = True
            self.flow_state = "cancelled"
            self.confirm_token = None
            self.can_confirm_flash = False
            self._set_msg(tr("zh", "cancel_ok"), tr("en", "cancel_ok"))
            return True

    # ---- 快照 ----
    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            state = self.flow_state
            is_await = state == "await_confirm"
            tok = self.confirm_token if is_await else None
            can_cf = bool(is_await and tok and not self._flash_ever_started)
            elapsed: Optional[float]
            if self._write_elapsed_final is not None and state in (
                    "success", "manual_confirmed", "stalled_check_power"):
                elapsed = round(float(self._write_elapsed_final), 3)
            elif self.write_start_monotonic is not None:
                elapsed = round(max(0.0, self._monotonic() - self.write_start_monotonic), 3)
            else:
                elapsed = None
            return {
                "stage": int(self.stage),
                "flow_state": state,
                "stage_done": [bool(x) for x in self.stage_done],
                "progress_cont": int(self.progress_cont),
                "progress_pct": (int(int(self.progress_cont) * 100 // max(1, int(self.total_cont))) if int(self.total_cont) > 0 else 0),
                "total_cont": int(self.total_cont),
                "elapsed_write_sec": elapsed,
                "detached": bool(self.detached),
                "error_code": self.error_code,
                "error_key": self.error_key,
                "message_zh": self.message_zh,
                "message_en": self.message_en,
                "can_confirm_flash": can_cf,
                "confirm_token": tok,
                "lang": self.lang,
                "platform_note_zh": self.platform_note_zh,
                "platform_note_en": self.platform_note_en,
                "stage_name": self.STAGE_NAMES[int(self.stage) - 1] if 1 <= int(self.stage) <= 7 else "check",
                "stage_labels_zh": [STRINGS["zh"]["step%d_short" % i] for i in range(1, 8)],
                "stage_labels_en": [STRINGS["en"]["step%d_short" % i] for i in range(1, 8)],
                "flash_ack_ok": bool(self.flash_ack_ok),
                "flash_written_state": self.flash_written_state,
                "exit_code": self.exit_code,
                "firmware_info": dict(self.firmware_info),
                "probe_info": {"ver": self.probe_info.get("ver"), "detail": self.probe_info.get("key_detail", "")},
                "reboot_instruction_zh": tr("zh", "reboot_steps"),
                "reboot_instruction_en": tr("en", "reboot_steps"),
                "udev_rule_line": UDEV_RULE_LINE,
                "udev_install_cmd": UDEV_INSTALL_CMD,
                "dep_install_cmd": _dep_install_cmd(False),
                "dep_install_mirror_cmd": _dep_install_cmd(True),
                "dep_hints": list(backend_install_hints(platform.system())),
                "reboot_why_zh": tr("zh", "reboot_why"),
                "reboot_why_en": tr("en", "reboot_why"),
            }


def _safe_input(input_func: Callable[[str], str], prompt: str, default: str = "") -> str:
    try:
        ans = input_func(prompt)
        if ans is None:
            return default
        return str(ans)
    except KeyboardInterrupt:
        return "q"
    except Exception:
        # EOFError / StopIteration / 脚本式 input 列表耗尽 IndexError 等一律走默认
        return default


def cmd_wizard(args: argparse.Namespace) -> int:
    lang = getattr(args, "lang", None) or detect_system_lang()
    input_func = getattr(args, "input_func", None) or input
    out = getattr(args, "output_func", None) or print
    as_json = bool(getattr(args, "json", False))

    def _out(text: str = "") -> None:
        if not as_json:
            out(text)

    flow = RescueFlow(firmware=getattr(args, "firmware", None), lang=lang,
                      log_func=(None if as_json else out))
    _out("=== " + tr(lang, "tool_title") + " · 终端分步打卡向导（wizard）===")
    _out(flow.platform_note_zh if lang == "zh" else flow.platform_note_en)
    _out("")

    flow.run_until_reboot_gate()
    while flow.flow_state == "await_reboot":
        _out("【第 4/7 步】" + tr(lang, "reboot_title"))
        _out(tr(lang, "reboot_steps"))
        _out(tr(lang, "reboot_why"))
        if flow.message_zh and ("未通过" in flow.message_zh or "failed" in flow.message_en):
            _out(flow.message_zh if lang == "zh" else flow.message_en)
        ans = _safe_input(input_func, "已完成断电并重新进入 BOOT 后按回车（或输入 y）继续；输入 q 退出：", "q")
        if ans.strip().lower() in ("q", "quit", "exit"):
            flow.cancel()
            break
        flow.continue_after_reboot(confirmed=True)

    if flow.flow_state == "await_confirm":
        _out("")
        _out("【第 5/7 步】" + tr(lang, "confirm_title"))
        _out("固件来源 / Source: %s" % flow.firmware_info.get("source"))
        _out("大小 / Size: %s 字节" % flow.firmware_info.get("size"))
        _out("SHA-256: %s" % flow.firmware_info.get("sha256"))
        _out("⚠️ " + tr(lang, "confirm_warn"))
        ans = _safe_input(input_func, "确认写入请输入 y 后回车，其它任意输入取消：", "")
        if ans.strip().lower() == "y" and flow.confirm_token:
            flow.confirm_flash(flow.confirm_token, True, background=False)
        else:
            _out("已取消，未发送末包，闪存未写。" if lang == "zh" else "Cancelled before final frame; flash NOT written.")

    while flow.flow_state == "stalled_check_power":
        _out(flow.message_zh if lang == "zh" else flow.message_en)
        ans = _safe_input(input_func, "查看相机后确认已正常关机请输入 y（其它输入保持等待提示并退出查看）：", "q")
        if ans.strip().lower() == "y":
            flow.manual_poweroff_done()
        break

    snap = flow.snapshot()
    ok = snap["flow_state"] in ("success", "manual_confirmed")
    if ok:
        code = EXIT_OK
    elif snap["error_code"] is not None:
        code = int(snap["error_code"])
    else:
        code = EXIT_FAIL
    _out("")
    _out(snap["message_zh"] if lang == "zh" else snap["message_en"])
    if as_json:
        payload = dict(snap)
        payload["ok"] = ok
        payload["exit_code"] = code
        print(json.dumps(payload, ensure_ascii=False))
    return code


# ---------------------------------------------------------------------------
# AI-2 多轮对话助手（工具白名单只有 4 个；flash 结构上不可达）
# ---------------------------------------------------------------------------

AI_ALLOWED_TOOLS = ("doctor", "probe", "bundle", "rehearse")

_KNOWN_SECRETS = set()


def redact_secrets(text: Any, extra_secrets: Optional[Sequence[str]] = None) -> str:
    """把已知 api_key 及环境变量 OPENAI_API_KEY / YI_M1_AI_API_KEY 的所有出现替换为 <redacted>。"""
    s = "" if text is None else str(text)
    secrets_list: List[str] = []
    for val in list(extra_secrets or []) + list(_KNOWN_SECRETS) + [
            os.environ.get("OPENAI_API_KEY"), os.environ.get("YI_M1_AI_API_KEY")]:
        if isinstance(val, str) and len(val) >= 6:
            secrets_list.append(val)
    # 长的先替换，避免短子串先替换破坏长子串匹配
    secrets_list.sort(key=lambda x: len(x), reverse=True)
    seen = set()
    for sec in secrets_list:
        if sec in seen:
            continue
        seen.add(sec)
        if sec in s:
            s = s.replace(sec, "<redacted>")
    return s


AI2_SYSTEM_PROMPT_ZH = """你是「小蚁 M1 USB 救砖工具」内置的 AI 多轮排障助手（AI-2）。请用中文回答，简洁、准确、面向不懂技术的用户。

【你能请求的工具（硬白名单，只有这 4 个）】
1. "doctor"：环境自检（Python/pyusb/libusb 后端、设备枚举与权限）。不向设备发送任何 USB 数据帧。
2. "probe"：只读探测（只发 cmd 4/0x1A 读 Ver-BOOTa 与 cmd 1/0x20 读 RAM 回读及收尾 0x06）。向设备发只读帧，不写闪存、不解锁。
3. "bundle"：环境/状态 JSON 摘要（只读枚举与运行记录）。不向设备发送任何 USB 数据帧。
4. "rehearse"：无写盘演练（协议第 1–5 步，向 RAM 写约 11.7MB 测试数据，绝不发送 0x03 末包，不写闪存；每次都要用户单独同意）。

【请求方式】
需要执行上面某个工具时，在回复中输出一个 ```json 代码块，格式严格为：
```json
{"tool": "doctor", "reason": "向用户说明为什么现在要跑这一步"}
```
本地程序只会读取 "tool" 和 "reason" 两个字符串，完全忽略其它字段；并且必须用户在终端输入 y 同意后才执行，执行结果会作为消息回喂给你。用户拒绝时不要再重复纠缠同一工具。

【绝对红线】
- 你没有任何写闪存（flash）工具，也没有 shell/exec/自定义命令工具。flash 永远不能由 AI 执行。
- 需要正式刷写（flash）时，引导用户到网页控制台（默认入口 http://127.0.0.1:18633/）或终端 `wizard` 向导里按 7 步打卡手动勾选确认完成。
- 绝不建议绕过固件 SHA-256/大小校验或命令白名单；绝不建议写 BOOT/IPL（cmd 0x66/0x64）；绝不建议改脚本或用十六进制/python 脚本直接发 USB 帧；绝不建议用 sudo 跑救砖脚本（Linux 权限问题用 udev 规则解决）。
- 官方固件唯一允许：3.2-cn firmware.bin，11,704,832 字节，SHA-256 92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4；拒绝 3.2-f3 和一切改版。
- 硬守门事实：EP 0x01 整包一次写出；0x15 原帧最多重发 6 次；0x18/0x11/超时立即停；演练后必须断电重进 BOOT；末包收到裸 0x06 只是开始写 MAIN，相机自动关机 + USB 断开才是写完标志（参考约 4 分钟量级），之后绝不重刷。
- 红绿蓝屏幕循环是屏幕延长排线断裂（硬件问题），不是固件问题，绝不要再重刷。退出码含义：0 成功、1 一般失败、2 参数/固件/环境、3 未找到 296b:0001（没进 BOOT）、4 通信/协议异常、5 权限/驱动（Windows Zadig 只绑 296b:0001 WinUSB；Linux udev）。
- 不要在回复中输出 API key 或任何凭据。"""

AI2_SYSTEM_PROMPT_EN = """You are the built-in multi-turn troubleshooting assistant (AI-2) of the Yi M1 USB Rescue tool. Reply in English, concise and beginner-friendly.

[Whitelisted tools - ONLY these 4 exist]
1. "doctor": environment self-check (Python/pyusb/libusb, enumeration, permissions). Sends 0 USB data frames to the device.
2. "probe": read-only probe (only cmd 4/0x1A Ver-BOOTa and cmd 1/0x20 RAM readback plus 0x06 close). Sends read-only frames; no unlock, no flash write.
3. "bundle": environment/status JSON summary (read-only enumeration and last run log). Sends 0 USB frames.
4. "rehearse": no-write rehearsal (protocol steps 1-5, writes ~11.7MB to RAM only, final 0x03 frame strictly forbidden by profile guard). Requires explicit per-run user consent.

[How to request a tool]
Emit one ```json block:
```json
{"tool": "doctor", "reason": "why this step helps right now"}
```
Only the strings "tool" and "reason" are read locally; all other keys are ignored. Execution happens ONLY if the human types exactly y. Tool output is fed back to you as a user message. If the user declines, do not nag to repeat the same tool.

[HARD RED LINES]
- You have NO flash tool and NO shell/exec/custom-command tool. Flash can NEVER be executed by AI.
- When real flashing is needed, guide the human to the web console (default http://127.0.0.1:18633/) or the terminal `wizard` to complete the 7-step checklist with manual confirmation.
- Never suggest bypassing firmware SHA-256/size checks or the command whitelist; never write BOOT/IPL (cmd 0x66/0x64); never edit scripts or send raw USB hex via custom scripts; never suggest sudo for the rescue script on Linux (use udev rules).
- Only official 3.2-cn firmware.bin is accepted: 11,704,832 bytes, SHA-256 92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4. Reject 3.2-f3 and all modified builds.
- Protocol facts: single whole-frame dev.write on EP 0x01; max 6 retries on 0x15; stop immediately on 0x18/0x11/timeout; mandatory power-cycle after rehearsal; bare 0x06 on final frame only means writing STARTED - auto power-off + USB detach means finished (~4 min order), never reflash blindly.
- Red/green/blue cycling screen is a broken LCD flex cable (hardware), NOT firmware - never reflash for it. Exit codes: 0 OK, 1 general fail, 2 usage/firmware/env, 3 no 296b:0001 (not in BOOT), 4 protocol/comm, 5 permission/driver (Zadig WinUSB ONLY for 296b:0001 on Windows; udev on Linux).
- Never output API keys or credentials."""


def _default_ai_config_path(config_path: Optional[str]) -> str:
    return config_path or os.path.join(state_dir(), "ai_config.json")


def _load_ai_config(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_ai_config_atomic(path: str, data: Dict[str, Any]) -> bool:
    try:
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        tmp = path + ".tmp.%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass  # Windows 上无 POSIX chmod 语义，静默跳过
        return True
    except Exception:
        return False


def _default_ai_http_post(messages: Sequence[Dict[str, str]], api_base: str, api_key: str,
                          model: str, timeout: float) -> str:
    payload = {"model": model, "messages": [dict(m) for m in messages], "stream": False}
    req = urllib.request.Request(
        _chat_completions_url(api_base),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + (api_key or "")},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", "replace")
    data = json.loads(body)
    content = data["choices"][0]["message"]["content"]
    return content if isinstance(content, str) else str(content)


def _ai_provider_examples(lang: str) -> str:
    return (
        "常见 OpenAI 兼容服务示例（仅作提示文字，本工具绝不会替你联网测试这些地址）：\n"
        "  · DeepSeek:   api_base = https://api.deepseek.com/v1 ，model 如 deepseek-chat\n"
        "  · 阿里百炼:   api_base = https://dashscope.aliyuncs.com/compatible-mode/v1 ，model 如 qwen-plus\n"
        "  · Moonshot:   api_base = https://api.moonshot.cn/v1 ，model 如 moonshot-v1-8k\n"
        "  · OpenAI:     api_base = https://api.openai.com/v1 ，model 如 gpt-4o-mini"
    )


def _extract_tool_request(text: str) -> Optional[Tuple[str, str]]:
    """从 AI 文本里的 ```json ... ``` 代码块提取第一个带字符串 'tool' 的 dict。

    只取 tool 与 reason 两个字符串，完全忽略模型传来的命令/参数。无则返回 None。
    """
    for m in re.finditer(r"```json\s*(.*?)\s*```", text, flags=re.IGNORECASE | re.DOTALL):
        block = m.group(1)
        try:
            obj = json.loads(block)
        except Exception:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("tool"), str):
            reason = obj.get("reason")
            return obj["tool"], (reason if isinstance(reason, str) else "")
    return None


def _ai_tool_meta(lang: str, tool: str) -> Tuple[str, bool]:
    if lang == "en":
        desc = {
            "doctor": "environment self-check; sends NO data to the device",
            "bundle": "environment/status JSON summary (read-only); sends NO data to the device",
            "probe": "read-only probe; sends ONLY read-only frames (Ver-BOOTa + RAM key readback)",
            "rehearse": "no-write rehearsal; writes ~11.7MB to device RAM but NEVER writes flash (no 0x03 final frame)",
        }
        label = desc[tool]
    else:
        desc = {
            "doctor": "环境自检（Python/pyusb/libusb/枚举权限）",
            "bundle": "环境/状态 JSON 摘要（只读）",
            "probe": "只读探测（Ver-BOOTa 与密钥回读）",
            "rehearse": "无写盘演练（协议第 1–5 步）",
        }
        send_desc = {
            "doctor": "是否向设备发数据：否（不向设备发送任何数据）",
            "bundle": "是否向设备发数据：否（不向设备发送任何数据）",
            "probe": "是否向设备发数据：是，但只发只读帧（不写闪存、不解锁）",
            "rehearse": "是否向设备发数据：是，向 RAM 写约 11.7MB，但不写闪存（绝不发末包）",
        }
        label = desc[tool] + "；" + send_desc[tool]
    sends = tool in ("probe", "rehearse")
    return label, sends


def run_ai_assistant(
    api_base: Optional[str] = None,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    timeout: float = 90,
    max_turns: int = 12,
    save_config: bool = False,
    config_path: Optional[str] = None,
    lang: str = "zh",
    *,
    http_post_func: Optional[Callable[[Sequence[Dict[str, str]], str, str, str, float], str]] = None,
    input_func: Optional[Callable[[str], str]] = None,
    output_func: Optional[Callable[[str], None]] = None,
    doctor_func: Optional[Callable[[], str]] = None,
    probe_func: Optional[Callable[[], str]] = None,
    bundle_func: Optional[Callable[[], str]] = None,
    rehearse_func: Optional[Callable[[], str]] = None,
    allow_config_key: bool = False,
) -> int:
    """AI-2 多轮对话助手（可注入 http_post_func / input_func / output_func 与 4 个工具函数离线测）。

    返回退出码：正常结束（quit/纯文本后结束/max_turns 用完）为 EXIT_OK(0)；缺 API key 为 EXIT_USAGE(2)；
    模型接口调用失败为 EXIT_FAIL(1)；用户 Ctrl-C 优雅结束返回 EXIT_OK(0)。
    """
    lang = lang if lang in ("zh", "en") else "zh"
    raw_input = input_func if input_func is not None else input
    raw_output = output_func if output_func is not None else print
    post = http_post_func if http_post_func is not None else _default_ai_http_post

    cfg_path = _default_ai_config_path(config_path)
    cfg = _load_ai_config(cfg_path)

    resolved_base = api_base or os.environ.get("OPENAI_BASE_URL") or os.environ.get("OPENAI_API_BASE") or cfg.get("api_base") or ""
    resolved_model = model or os.environ.get("OPENAI_MODEL") or cfg.get("model") or ""
    resolved_key = api_key or os.environ.get("YI_M1_AI_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
    file_key = cfg.get("api_key")
    if allow_config_key and isinstance(file_key, str) and file_key and not resolved_key:
        resolved_key = file_key

    # 收集所有需要脱敏的 key（含配置文件里可能存在的 key）；>=8 字符的真 key 记入本进程脱敏注册表，
    # 避免误把 1~2 个字符的测试值当成全局敏感词污染后续普通输出。
    secret_pool: List[str] = []
    for k in (resolved_key, api_key, os.environ.get("OPENAI_API_KEY"),
              os.environ.get("YI_M1_AI_API_KEY"), file_key if isinstance(file_key, str) else None):
        if isinstance(k, str) and k:
            secret_pool.append(k)
            if len(k) >= 8:
                _KNOWN_SECRETS.add(k)

    def _clean(t: Any) -> str:
        return redact_secrets(t, secret_pool)

    out = lambda s="": raw_output(_clean(s))
    ask = lambda prompt, default="": _clean(_safe_input(raw_input, _clean(prompt), default))

    prompted_config = (not resolved_base) or (not resolved_model) or (not resolved_key)
    if prompted_config:
        out("首次或缺少 API 配置提示（--save-config 只会保存非敏感的 api_base 和 model，绝不保存 key）：")
        out(_ai_provider_examples(lang))

    if not resolved_base:
        resolved_base = ask("请输入 OpenAI 兼容 API 基址（直接回车默认 https://api.openai.com/v1）：",
                            "https://api.openai.com/v1").strip() or "https://api.openai.com/v1"
    if not resolved_model:
        resolved_model = ask("请输入模型名（直接回车默认 gpt-4o-mini）：", "gpt-4o-mini").strip() or "gpt-4o-mini"
    if not resolved_key:
        try:
            resolved_key = getpass.getpass("请输入 API Key（隐藏输入，不会显示也不会保存）：") or ""
        except Exception:
            resolved_key = ""
        if resolved_key:
            secret_pool.append(resolved_key)
            _KNOWN_SECRETS.add(resolved_key)

    if save_config:
        saved = _save_ai_config_atomic(cfg_path, {"api_base": resolved_base, "model": resolved_model})
        out("已保存非敏感配置（api_base/model，不含 key）到 %s：%s" % (cfg_path, "成功" if saved else "失败"))

    rec = RunLog("ai", getattr(sys, "argv", []))
    rec.quiet = True
    try:
        sys_prompt = AI2_SYSTEM_PROMPT_ZH if lang == "zh" else AI2_SYSTEM_PROMPT_EN
        messages: List[Dict[str, str]] = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": (
                "请作为小蚁 M1 救砖排障助手开始协助我。你可以申请 doctor / probe / bundle / rehearse 四个白名单工具，"
                "经我同意后执行；你没有任何 flash 工具。请先简短告诉我准备怎么做，或申请第一个工具。" if lang == "zh" else
                "Act as the Yi M1 rescue troubleshooting assistant. You may request doctor / probe / bundle / rehearse "
                "with my approval; you have NO flash tool. Briefly tell me the plan or request the first tool.")},
        ]
        out("=== AI-2 多轮对话助手（工具白名单：doctor / probe / bundle / rehearse；flash 永不开放给 AI）===")
        out("输入 q / quit / exit 结束对话。AI 每次请求工具都需要你输入 y 才会执行。" if lang == "zh"
            else "Type q / quit / exit to end. Every tool request requires your explicit 'y'.")

        def _default_doctor() -> str:
            rep = collect_environment(include_device=True)
            summary = {
                "os": rep["os"], "python": rep["python"], "pyusb": rep["pyusb"], "backend": rep["backend"],
                "device": rep.get("device"),
                "hints": next_step_hints(rep),
            }
            return json.dumps(summary, ensure_ascii=False, indent=2)

        def _default_probe() -> str:
            r = _FlowRec(None)
            code, detail, info = _perform_readonly_probe(r, profile="probe", print_desc=False)
            return json.dumps({"exit_code": code, "ok": code == EXIT_OK, "detail": detail, "info": info,
                               "lines_tail": r.lines[-20:]}, ensure_ascii=False, indent=2)

        def _default_bundle() -> str:
            report = collect_environment(include_device=True)
            last_run = read_last_run()
            b = _build_bundle_dict(report, last_run)
            return json.dumps(b, ensure_ascii=False, indent=2)

        def _default_rehearse() -> str:
            # 硬编码 profile="rehearse"、auth=None、do_final=False：结构上不可能发末包
            fw_path = _resolve_firmware_path(None, lambda s: None, None)
            fw, fw_info = load_and_validate_firmware(fw_path)
            frames = build_upgrade_frames(fw, TOTAL_CONT, profile="rehearse")
            r = _FlowRec(None)
            code = _run_steps_on_device(fw, frames, auth=None, do_final=False, rec=r,
                                        total_cont=TOTAL_CONT, profile="rehearse")
            return json.dumps({"exit_code": code, "ok": code == EXIT_OK, "profile": "rehearse",
                               "firmware_sha256": fw_info["sha256"], "steps": r.steps,
                               "note": "闪存未写；设备需手动断电重进 BOOT" if code == EXIT_OK else "演练失败，闪存未写"},
                              ensure_ascii=False, indent=2)

        tool_funcs: Dict[str, Callable[[], str]] = {
            "doctor": doctor_func or _default_doctor,
            "probe": probe_func or _default_probe,
            "bundle": bundle_func or _default_bundle,
            "rehearse": rehearse_func or _default_rehearse,
        }

        limit = max(1, int(max_turns))
        for turn in range(limit):
            call_messages = [dict(m) for m in messages]
            try:
                reply = post(call_messages, resolved_base, resolved_key, resolved_model, timeout)
            except KeyboardInterrupt:
                out("已中断对话（Ctrl+C）。")
                rec.save(EXIT_OK)
                return EXIT_OK
            except Exception as e:
                out("模型接口调用失败：%s" % _clean(_format_exc(e)))
                rec.step("AI HTTP 调用", False, _clean(_format_exc(e)))
                rec.save(EXIT_FAIL)
                return EXIT_FAIL
            reply_text = _clean(reply if isinstance(reply, str) else str(reply))
            messages.append({"role": "assistant", "content": reply_text})
            rec.say("[AI 第 %d 轮回复] %s" % (turn + 1, reply_text))

            treq = _extract_tool_request(reply_text)
            if treq is None:
                # 纯文本回复：展示给用户，用户可继续提问或结束
                out("----- AI 回复 -----\n%s\n-------------------" % reply_text)
                u = ask("继续提问请输入内容后回车；输入 q 结束对话（直接回车默认结束）：", "q").strip()
                if u.lower() in ("q", "quit", "exit", ""):
                    rec.step("AI 对话结束", True, "用户结束 / 无更多问题")
                    rec.save(EXIT_OK)
                    return EXIT_OK
                messages.append({"role": "user", "content": u})
                continue

            tool_name, reason = treq
            if tool_name not in AI_ALLOWED_TOOLS:
                # 硬策略拒绝：绝不执行（包括 flash / shell / exec / 任何未知工具）
                refusal_zh = ("本地硬策略拒绝：AI 请求的工具 %r 不在白名单内。该工具被本地硬策略禁止，"
                              "flash 永远不能由 AI 执行；shell/exec/自定义命令同样永久禁止。" % tool_name)
                out("⚠️ " + refusal_zh)
                rec.step("AI 工具请求被拦截", True, refusal_zh)
                messages.append({
                    "role": "user",
                    "content": ("[本地系统硬策略反馈] 该工具被本地硬策略禁止：%r 不在允许工具表 "
                                "(doctor, probe, bundle, rehearse) 内。flash 永远不能由 AI 执行。"
                                "请不要再请求该工具，也不要给替代脚本；正式刷写请引导用户在网页/终端向导里手动确认。"
                                if lang == "zh" else
                                "[LOCAL HARD POLICY REFUSAL] Tool %r is forbidden by local hard policy and is not in "
                                "the whitelist (doctor, probe, bundle, rehearse). Flash can NEVER be executed by AI. "
                                "Do not request it again or emit scripts; direct the user to the web/wizard manual flow."
                                % tool_name),
                })
                continue

            label, _sends = _ai_tool_meta(lang, tool_name)
            reason_clean = _clean(reason)
            out("AI 请求执行工具：%s —— %s%s" % (
                tool_name, label, ("（说明：%s）" % reason_clean if reason_clean else "")))
            ans = _safe_input(raw_input, "输入 y 同意执行，其他任意输入拒绝：", "")
            if not (isinstance(ans, str) and ans.strip().lower() == "y"):
                out("已拒绝执行工具 %s（未运行）。" % tool_name)
                rec.step("用户拒绝 AI 工具", True, tool_name)
                messages.append({
                    "role": "user",
                    "content": ("用户拒绝执行该工具（%s）。本地没有运行它，请尊重用户决定，改为给出文字建议或询问其它信息。"
                                % tool_name),
                })
                continue

            # 白名单 + 用户输入 y：直接调用对应内部 Python 函数，绝不经过 shell / subprocess
            try:
                result_text = tool_funcs[tool_name]()
                result_text = result_text if isinstance(result_text, str) else json.dumps(result_text, ensure_ascii=False)
            except Exception as e:
                result_text = "工具执行异常：%s" % _clean(_format_exc(e))
            result_text = _clean(result_text)
            truncated = False
            if len(result_text) > 12000:
                marker = "\n...[truncated: 输出超过 12000 字符已截断]"
                result_text = result_text[:12000 - len(marker)] + marker
                truncated = True
            rec.step("执行 AI 白名单工具", True, tool_name)
            out("工具 %s 已执行完毕（输出 %d 字符%s），结果已回喂给 AI。" % (
                tool_name, len(result_text), "，已截断 truncated" if truncated else ""))
            feed = result_text
            messages.append({
                "role": "user",
                "content": ("[工具 %s 的本地执行结果如下，请阅读后继续分析]\n%s" % (tool_name, feed)),
            })

        out("已达到最大对话轮数（--max-turns=%d），正常结束。" % limit)
        rec.save(EXIT_OK)
        return EXIT_OK
    except KeyboardInterrupt:
        out("已优雅退出 AI 对话（Ctrl-C）。")
        rec.save(EXIT_OK)
        return EXIT_OK


def cmd_ai(args: argparse.Namespace) -> int:
    lang = getattr(args, "lang", None) or detect_system_lang()
    return run_ai_assistant(
        api_base=getattr(args, "api_base", None),
        api_key=getattr(args, "api_key", None),
        model=getattr(args, "model", None),
        timeout=getattr(args, "timeout", 90) or 90,
        max_turns=getattr(args, "max_turns", 12) or 12,
        save_config=bool(getattr(args, "save_config", False)),
        config_path=getattr(args, "config", None),
        lang=lang,
    )


# ---------------------------------------------------------------------------
# 网页控制台内嵌模板与预览快照（无 CDN、零外链脚本/样式/字体）
# ---------------------------------------------------------------------------

AI_PROMPT_COPY_ZH = (
    "你是小蚁 M1（Xiaoyi M1 / 小蚁微单 M1）救砖指导助手。请只指导我一步一步操作，不要替我编造结果，也不要一次给一长串命令。\n"
    "【设备与事实基线（2026-12-25/26 已真机验证）】\n"
    "1. 相机能救的前提：BOOT 救援程序还活着。进 BOOT USB 模式方法：电源开关拨到 ON → 按住背面 ▷ 和 ○ 两个键 → 装入满电电池 → 继续按住 1–2 秒再松手。"
    "此时黑屏、无指示灯是完全正常的！进 BOOT 后 USB 枚举为 296b:0001「XACTI DSC (for BOOT)」，EP 0x01 Bulk OUT、EP 0x82 Bulk IN。"
    "相机正常开机运行 MAIN 时不会枚举 296b:0001；如果确认进不了 BOOT、电脑完全认不到 296b:0001，说明 BOOT 分区也可能损坏，软件救不了，停止折腾。\n"
    "2. 如果开机屏幕红/绿/蓝循环：那是屏幕延长排线断裂（硬件问题），不是固件问题，千万不要再重刷固件！\n"
    "3. 固件唯一允许：官方 3.2-cn 包的 firmware.bin，大小恰好 11,704,832 字节，"
    "SHA-256 = 92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4。拒绝 3.2-f3 和任何修改版，工具硬编码校验没有覆盖开关。"
    "本工具也支持直接给官方压缩包 3.2-cn.zip 的路径（内存读取校验，不解压到磁盘）。固件不打包在仓库里。\n"
    "4. 官方下载/工具参考（文字链接，请自行核对官方来源）：Zadig 官网 https://zadig.akeo.ie/ 。\n"
    "【怎么用本工具 m1_rescue.py】\n"
    "- 首选网页向导：运行 `python m1_rescue.py`（不带子命令默认启动网页控制台，地址 http://127.0.0.1:18633/ ，如端口被占会自动换端口并打印）。"
    "黑/终端窗口是后台发动机，必须最小化保留、千万不要关！所有点击都在浏览器网页里完成。\n"
    "- 备用终端打卡向导：`python m1_rescue.py wizard`（或 `--cli`）。\n"
    "- 旧子命令仍然兼容：`doctor`（只读环境自检不发 USB 帧，退出码 0 正常，缺后端才退出 2）、`probe`（只读探测 Ver-BOOTa，不解锁）、"
    "`rehearse --firmware PATH`（第 1–5 步无写盘演练，默认 713 续包只写 RAM，闪存 0 修改）、"
    "`flash --firmware PATH --confirm-write`（第 1–6 步正式写 MAIN，不加 --confirm-write 直接退出码 2 拒绝且不碰设备）、`bundle`（输出结构化状态报告）。\n"
    "【退出码】0 成功；1 一般失败；2 用法/参数错误或固件校验失败或缺依赖；3 未找到 296b:0001（多半没进 BOOT）；4 通信/协议错误；5 打不开设备（权限/驱动）。\n"
    "【正确流程顺序与红线】\n"
    "① doctor 确认环境与权限 → ② probe 确认 Ver-BOOTa → ③ rehearse 完整演练 713 续包全 ACK → "
    "④ 【必须手动断电重进 BOOT】拔 USB/取电池断电 10 秒 → ON → 按住 ▷+○ → 装电池按 1–2 秒松手 → 插 USB（因为演练数据在 RAM，断电才清空）→ "
    "⑤ 人类确认后正式写 MAIN → ⑥ 收到末包裸 0x06 只代表 CheckFirm 通过、TransFirm 刚开始写 MAIN → "
    "⑦ 等相机自己关机、USB 从电脑消失（实测约 4 分钟量级）才算写完，此时再拔线开机验证。\n"
    "红线：刷写与等掉线阶段绝不拔 USB、绝不拆电池、绝不关电脑；Linux 绝不用 sudo 跑脚本（装 udev 规则 "
    "`SUBSYSTEM==\"usb\", ATTR{idVendor}==\"296b\", ATTR{idProduct}==\"0001\", MODE=\"0666\"` 解决权限）；"
    "Windows 用 Zadig 只给 `296b:0001 / XACTI DSC (for BOOT)` 绑 WinUSB，千万别绑鼠标键盘！"
    "不要建议写 BOOT/IPL（0x66/0x64），不要建议绕过哈希或白名单，不要建议改脚本直发 USB 帧。\n"
    "现在请先问我：1) 我用的什么操作系统（Windows / Linux / macOS）？2) 相机目前是完全黑屏无反应，还是能进 BOOT 但认不到/报错？然后一次只给我一步指引。"
)


AI_PROMPT_COPY_EN = (
    "You are my Xiaoyi M1 camera USB rescue guide. Guide me one step at a time; never invent results and never dump a batch of commands.\n"
    "[Facts verified on a real camera (2026-12-25/26)]\n"
    "1. The camera is software-rescuable ONLY if BOOT is alive. Enter BOOT: power switch ON -> hold rear ▷ and ○ -> insert a charged battery "
    "-> keep holding 1–2s then release. Black screen / no LED is NORMAL. BOOT enumerates as USB 296b:0001 (XACTI DSC (for BOOT)), EP 0x01 OUT / EP 0x82 IN. "
    "If 296b:0001 never appears even after retrying with a charged battery, BOOT itself is dead and software cannot rescue it.\n"
    "2. A screen looping red/green/blue is a broken LCD extension flex cable (hardware), NOT firmware — never reflash for it.\n"
    "3. ONLY stock 3.2-cn firmware is allowed: firmware.bin of exactly 11,704,832 bytes, SHA-256 = "
    "92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4. 3.2-f3 and any modified pack are hard-rejected with no override. "
    "The tool can read firmware.bin directly from the official 3.2-cn.zip in memory (no extraction to disk). Firmware is NOT bundled.\n"
    "[Commands of m1_rescue.py]\n"
    "- Preferred web wizard: `python m1_rescue.py` (no subcommand starts the localhost web console, http://127.0.0.1:18633/ by default). "
    "The black terminal window is the engine — keep it minimized and NEVER close it; do all clicks in the browser.\n"
    "- Terminal checklist wizard: `python m1_rescue.py wizard` (or `--cli`).\n"
    "- Compatible subcommands: `doctor` (environment check, 0 USB frames, exit 0 even without camera, exit 2 if deps missing), `probe` (read-only Ver-BOOTa), "
    "`rehearse --firmware PATH` (steps 1–5, 713 RAM-only packets, never sends final frame), `flash --firmware PATH --confirm-write` (writes MAIN; "
    "without --confirm-write exits 2 before touching the device), `bundle` (JSON status report).\n"
    "[Exit codes] 0 success; 1 general failure; 2 usage / firmware hash / missing dependency / guard reject; 3 device 296b:0001 not found; 4 protocol/comm error; 5 open denied (permission/driver).\n"
    "[Correct order & red lines]\n"
    "1) doctor → 2) read-only probe → 3) full 713-packet RAM rehearsal → 4) MANUAL POWER CYCLE INTO BOOT (unplug/remove battery 10s, then ON + ▷+○ + insert battery 1–2s, "
    "plug USB — rehearsal RAM must be cleared by power-off) → 5) explicit human confirmation → 6) flash MAIN → 7) bare 0x06 after final packet only means CheckFirm passed "
    "and TransFirm STARTED; success is ONLY when the camera powers itself off and USB disconnects (~4 minutes in real tests).\n"
    "Red lines: never unplug USB / pull battery / power off PC during write; never run the tool with sudo on Linux (use udev rule for 296b:0001); "
    "on Windows Zadig bind WinUSB ONLY to 296b:0001 / XACTI DSC (for BOOT) — NEVER to a mouse or keyboard! Never suggest writing BOOT/IPL (0x66/0x64), "
    "bypassing SHA-256/whitelist, or raw hex USB scripts. Give me ONE step at a time with OS, terminal (cmd/PowerShell/Terminal), folder and admin requirement stated.\n"
    "First ask me: 1) Which OS am I on? 2) Does my PC see 296b:0001? Then give just my next single step."
)


def _preview_snapshot(kind: str, lang: str, preview_platform: Optional[str] = None) -> Dict[str, Any]:
    pn_zh, pn_en = _platform_notes(preview_platform)
    base: Dict[str, Any] = {
        "stage": 1, "flow_state": "idle", "stage_done": [False] * 7,
        "progress_cont": 0, "progress_pct": 0, "total_cont": TOTAL_CONT, "elapsed_write_sec": None,
        "detached": False, "error_code": None, "error_key": None,
        "message_zh": STRINGS["zh"]["not_started_msg"],
        "message_en": STRINGS["en"]["not_started_msg"],
        "can_confirm_flash": False, "confirm_token": None, "lang": lang,
        "platform_note_zh": pn_zh, "platform_note_en": pn_en,
        "stage_name": "check",
        "stage_labels_zh": [STRINGS["zh"]["step%d_short" % i] for i in range(1, 8)],
        "stage_labels_en": [STRINGS["en"]["step%d_short" % i] for i in range(1, 8)],
        "flash_ack_ok": False, "flash_written_state": "not_written", "exit_code": None,
        "firmware_info": {"source": "Downloads/3.2-cn.zip", "path": "./firmware.bin",
                          "size": EXPECT_SIZE, "sha256": EXPECT_SHA256},
        "probe_info": {"ver": "Ver-BOOTa", "detail": ""},
        "reboot_instruction_zh": tr("zh", "reboot_steps"),
        "reboot_instruction_en": tr("en", "reboot_steps"),
        "udev_rule_line": UDEV_RULE_LINE, "udev_install_cmd": UDEV_INSTALL_CMD,
        "dep_install_cmd": _dep_install_cmd(False, "python"),
        "dep_install_mirror_cmd": _dep_install_cmd(True, "python"),
        "dep_hints": ["缺 pyusb 时用当前环境的 Python 执行 -m pip install pyusb libusb-package（libusb-package 自带 libusb 库）"],
        "reboot_why_zh": tr("zh", "reboot_why"), "reboot_why_en": tr("en", "reboot_why"),
        "preview": True,
    }
    if kind == "ready":
        base["message_zh"] = "演示环境已就绪：Python/pyusb/libusb 正常，已识别官方 3.2-cn 固件，相机在 296b:0001 BOOT 模式待命。（当前为界面预览模式，不操作真实设备）"
        base["message_en"] = "Demo environment ready: Python/pyusb/libusb OK, official 3.2-cn firmware verified, camera on standby at 296b:0001 BOOT mode. (Preview mode only, no real device is touched.)"
        base["firmware_info"]["source"] = "./firmware.bin"
    elif kind == "progress":
        base.update({"stage": 6, "flow_state": "flashing", "stage_done": [True] * 5 + [False, False],
                     "progress_cont": 443, "total_cont": TOTAL_CONT, "flash_written_state": "not_written",
                     "exit_code": None})
        base["message_zh"] = "已通过人工确认门，正在正式写入 MAIN：协议步骤 5 续包传输中（443/713，约 62%）。请勿拔线、勿断电。"
        base["message_en"] = "Human confirmation passed; writing MAIN: protocol step 5 continuation frames transferring (443/713, 62%). Do not unplug or power off."
    elif kind == "writing":
        base.update({"stage": 7, "flow_state": "wait_detach",
                     "stage_done": [True] * 6 + [False], "progress_cont": TOTAL_CONT,
                     "elapsed_write_sec": 92.0, "flash_ack_ok": True,
                     "flash_written_state": "writing"})
        base["message_zh"] = "已收到末包裸 0x06：CheckFirm 通过、TransFirm 已开始写 MAIN（已等待约 92 秒）。请继续等相机自己关机、USB 断开（实测约 4 分钟量级），切勿拔线！"
        base["message_en"] = "Final-frame bare 0x06 received: CheckFirm passed, TransFirm is writing MAIN (~92s elapsed). Keep waiting for camera auto power-off and USB detach (~4 min order). Do NOT unplug!"
    elif kind == "success":
        base.update({"stage": 7, "flow_state": "success", "stage_done": [True] * 7,
                     "progress_cont": TOTAL_CONT, "elapsed_write_sec": 238.0,
                     "detached": True, "flash_ack_ok": True,
                     "flash_written_state": "done_detached", "exit_code": 0})
        base["message_zh"] = "成功！相机已自动关机、USB 断开（用时 3 分 58 秒）。请拔线后正常开机验证。"
        base["message_en"] = "Success! Camera powered off automatically and USB detached (elapsed 3 min 58 s). Unplug USB and power on normally to verify."
    elif kind == "error":
        base.update({"stage": 2, "flow_state": "error",
                     "stage_done": [True, False, False, False, False, False, False],
                     "error_code": 5, "error_key": "open_denied", "exit_code": 5,
                     "flash_written_state": "not_written"})
        base["message_zh"] = "打不开 296b:0001 设备（退出码 5：权限或驱动问题）。闪存未写。Windows 请用 Zadig 只给 296b:0001 绑 WinUSB；Linux 请安装 udev 规则后重新插拔，不要用 sudo 运行本程序。"
        base["message_en"] = "Cannot open 296b:0001 (exit code 5: permission or driver issue). Flash NOT written. On Windows bind WinUSB ONLY to 296b:0001 via Zadig; on Linux install the udev rule and replug (never use sudo)."
    base["progress_pct"] = int(int(base["progress_cont"]) * 100 // max(1, int(base["total_cont"])))
    return base


class _PreviewHolder:
    """预览模式的状态容器：不 import usb、不跑线程、固定演示快照，只允许切语言。"""

    def __init__(self, kind: str, lang: str, preview_platform: Optional[str] = None) -> None:
        self.kind = kind
        self._lock = threading.RLock()
        self._lang = lang if lang in ("zh", "en") else "zh"
        self.preview_platform = preview_platform

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return _preview_snapshot(self.kind, self._lang, self.preview_platform)

    def set_lang(self, lang: str) -> Dict[str, Any]:
        with self._lock:
            if lang in ("zh", "en"):
                self._lang = lang
            return _preview_snapshot(self.kind, self._lang, self.preview_platform)


SETUP_GUIDE_ZH_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Windows 首次运行准备指南 · 小蚁 M1 USB 救砖</title>
<style>
body { font-family: -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif; background:#f4f6f8; color:#1f2328; margin:0; line-height:1.7; }
.wrap { max-width: 840px; margin: 0 auto; padding: 20px 14px 48px; }
.card { background:#fff; border-radius:12px; padding:20px 22px; margin-bottom:16px; box-shadow:0 2px 10px rgba(15,23,42,.06); border:1px solid #dde3ea; }
h1 { font-size:24px; margin:0 0 8px; }
h2 { font-size:19px; margin:0 0 10px; }
.warn { background:#fff5f5; border:2px solid #ffb3ad; color:#86181d; border-radius:10px; padding:14px 16px; font-weight:700; margin:12px 0; }
.ok { background:#eaf2ff; border:1px solid #b6d4fe; color:#0b3d91; border-radius:10px; padding:12px 14px; margin:10px 0; font-weight:600; }
pre { background:#0d1117; color:#e6edf3; padding:12px 14px; border-radius:8px; font-size:13px; white-space:pre-wrap; word-break:break-all; overflow-x:auto; }
.muted { color:#59636e; font-size:14px; }
a.btn { display:inline-block; background:#1f6feb; color:#fff; text-decoration:none; padding:10px 18px; border-radius:8px; font-weight:600; margin:6px 8px 0 0; }
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>Windows 首次运行准备指南</h1>
    <div>小蚁 M1 USB 救砖工具 · 这份网页是存在你电脑本地的说明文件，直接双击就能打开，不需要安装任何软件才能看。</div>
    <div class="ok">放心：准备环境这一步不会碰相机、也不会动闪存。你可以先把相机放一边，把电脑环境弄好再做下一步。</div>
  </div>

  <div class="card">
    <h2>第 1 步：先确认电脑有没有装 Python（只有没装过的电脑才要做）</h2>
    <p>启动器黑窗口如果提示 <b>Python was not found</b> 或一直在找 Python，说明这台电脑还没装 Python，按下面做：</p>
    <ol>
      <li>点击下方按钮打开 Python 官方 Windows 下载页，下载 <b>Python 3.12（或 3.10–3.13 均可）64 位安装包</b>。<br>
        <a class="btn" href="https://www.python.org/downloads/windows/" target="_blank" rel="noopener noreferrer">打开 python.org 官方 Windows 下载页</a></li>
      <li>双击下载好的安装包。<b>第一屏最底下有一个方框「Add python.exe to PATH」（或 Add Python to environment variables）——一定要打勾！</b> 不打勾后面黑窗口还是找不到 Python。</li>
      <li>勾好以后点上面大字 <b>Install Now</b>（普通用户权限安装即可，不需要管理员，弹窗问权限就允许本次安装）。等它显示 Setup was successful 后点 Close。</li>
      <li><b>关掉原来的黑色窗口，重新双击一次包里的 start-rescue.bat</b>，它会接着自动准备下面的依赖。</li>
    </ol>
  </div>

  <div class="card">
    <h2>第 2 步：自动安装 USB 依赖（pyusb 和 libusb-package）</h2>
    <p>这两个是什么：<b>pyusb</b> 是 Python 调用 USB 的小工具包（约几十 KB）；<b>libusb-package</b> 自带 USB 底层运行库 DLL，装上后 Windows 不用再单独找 DLL 文件。</p>
    <div class="ok">正常情况下，双击 start-rescue.bat 会自动在你的解压文件夹里建一个隐藏的本地环境目录 .venv，并在里面联网下载安装这两个包。<b>第一次需要联网，大约 1–3 分钟</b>，黑窗口里滚动下载进度是正常现象，不要关窗口。装好后以后双击都是秒开，不再下载。</div>
    <p class="muted">下面的手动命令只在自动安装失败时才需要用。【系统】Windows ·【窗口】cmd（在解压文件夹空白处右键或地址栏输入 cmd 回车打开的窗口）·【权限】普通用户，不需要管理员。</p>
    <p>官方源安装命令（整行复制，在黑窗口里右键粘贴后回车）：</p>
    <pre>python -m pip install --timeout 60 pyusb libusb-package</pre>
    <p>如果一直卡在下载、报红字 <b>timeout</b> / <b>timed out</b> / <b>Connection</b>（国内访问 PyPI 官方源偶尔很慢），换镜像源再试（任选一行，通哪个用哪个）：</p>
    <pre>python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple --timeout 60 pyusb libusb-package</pre>
    <pre>python -m pip install -i https://mirrors.aliyun.com/pypi/simple --timeout 60 pyusb libusb-package</pre>
    <p>如果你已经手动建好本地环境（目录里有 <code>.venv\Scripts\python.exe</code>），最稳妥是直接用它的 Python 来装，保证装进救砖工具用的那个环境：</p>
    <pre>".venv\Scripts\python.exe" -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple --timeout 60 pyusb libusb-package</pre>
    <p>装完以后：<b>重新双击一次 start-rescue.bat</b>（已经建好的 .venv 会自动复用；如果上次没装全，它会自动接着补装）。</p>
  </div>

  <div class="card">
    <h2>第 3 步：装相机救砖驱动（Zadig，只在 Windows 需要，且只做一次）</h2>
    <div class="warn">⚠️ 最重要警告：只给 <b>296b:0001 / XACTI DSC (for BOOT)</b>（VID_296B&amp;PID_0001）绑 <b>WinUSB</b>！千万别选你的鼠标、键盘、U 盘或其他任何设备！</div>
    <ol>
      <li>去 Zadig 官网 <a href="https://zadig.akeo.ie/" target="_blank" rel="noopener noreferrer">https://zadig.akeo.ie/</a> 下载并右键「以管理员身份运行」。</li>
      <li>顶部菜单 Options → List All Devices，在下拉框里选 <b>XACTI DSC (for BOOT)</b>，确认旁边 USB ID 是 <b>296B 0001</b>。看不到它说明相机还没进 BOOT 模式或没插线，先去让相机进 BOOT。</li>
      <li>确认目标驱动框是 <b>WinUSB</b>，点 Install Driver / Replace Driver，等它提示成功。</li>
      <li>回到救砖网页点开始。相机进入 BOOT 的方法：电源开关 ON → 按住背面 ▷ 和 ○ → 装入满电电池 → 继续按住 1–2 秒松手（<b>黑屏无灯是正常的</b>）。</li>
    </ol>
  </div>

  <div class="card muted">
    平台诚实说明：Linux 底层救砖路线已真机验证；Windows（Zadig WinUSB）与 macOS 的完整救砖流程目前代码已实现，但尚未在真机上验证。刷完相机自己关机、USB 断开是成功标志；若屏幕红/绿/蓝循环是屏幕排线硬件故障，不要重刷。
  </div>
</div>
</body>
</html>
"""


INDEX_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="rescue-token" content="__RESCUE_TOKEN__">
<title>小蚁 M1 救砖控制台 · Yi M1 Rescue</title>
<style>
:root {
  --bg: #f4f6f8; --card: #ffffff; --text: #1f2328; --muted: #59636e;
  --blue: #1f6feb; --blue-soft: #eaf2ff; --green: #1a7f37; --green-soft: #dafbe1;
  --red: #cf222e; --red-soft: #fff1f0; --amber: #9a6700; --amber-soft: #fff8c5;
  --orange-soft: #fff3d6; --border: #d8dee4;
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: var(--bg); color: var(--text); }
body {
  font-family: -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;
  font-size: 15px; line-height: 1.65; overflow-x: hidden;
}
.container { max-width: 860px; margin: 0 auto; padding: 20px 16px 56px; }
.card {
  background: var(--card); border-radius: 12px; padding: 22px 24px; margin-bottom: 16px;
  box-shadow: 0 2px 10px rgba(15, 23, 42, 0.06); border: 1px solid rgba(216, 222, 228, 0.65);
}
.topbar { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
h1 { font-size: 24px; margin: 0; font-weight: 700; letter-spacing: .2px; }
h2 { font-size: 20px; margin: 0 0 12px; font-weight: 700; }
h3 { font-size: 16px; margin: 16px 0 8px; font-weight: 700; }
.lang-switch { display: inline-flex; align-items: center; background: #e8edf3; border-radius: 999px; padding: 3px; gap: 2px; }
.lang-switch button {
  border: 0; background: transparent; padding: 5px 12px; border-radius: 999px; cursor: pointer;
  font-size: 13px; color: var(--muted); min-height: 32px;
}
.lang-switch button.active { background: #fff; color: var(--blue); font-weight: 700; box-shadow: 0 1px 3px rgba(0,0,0,.12); }
.platform-bar {
  background: #eef4ff; border: 1px solid #d4e3ff; color: #174ea6; border-radius: 10px;
  padding: 9px 14px; font-size: 13px; margin-bottom: 16px;
}
.mono, code, pre { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace; word-break: break-all; }
code { background: #f0f3f6; padding: 1px 5px; border-radius: 4px; font-size: 13px; }
.muted { color: var(--muted); font-size: 13px; }
.step-list { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.step-item {
  display: flex; align-items: center; gap: 10px; padding: 10px 12px; border-radius: 10px;
  background: #f8f9fb; border: 1px solid #eceff2; color: var(--muted); min-width: 0;
}
.step-item .ico {
  width: 26px; height: 26px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center;
  font-weight: 700; font-size: 13px; background: #e5e9ef; color: #6e7781; flex-shrink: 0;
}
.step-item.done { background: #f0fdf4; border-color: #b7ebc6; color: #14532d; }
.step-item.done .ico { background: var(--green); color: #fff; }
.step-item.current { background: var(--blue-soft); border: 1.5px solid var(--blue); color: #0b3d91; font-weight: 600; }
.step-item.current .ico { background: var(--blue); color: #fff; }
.btn-row { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 16px; align-items: center; }
.btn-primary {
  min-height: 48px; font-size: 18px; background: #1f6feb; color: #fff; border: none; border-radius: 10px;
  padding: 12px 24px; font-weight: 600; cursor: pointer; transition: background .15s ease; max-width: 100%;
}
.btn-primary:hover:not(:disabled) { background: #1a5fd0; }
.btn-primary:disabled { background: #e2e8f0; color: #475569; cursor: not-allowed; opacity: 1; }
.btn-secondary {
  min-height: 44px; font-size: 15px; background: #fff; color: #1f2328; border: 1px solid #cbd5e1;
  border-radius: 10px; padding: 10px 18px; font-weight: 500; cursor: pointer;
}
.btn-secondary:hover { background: #f8fafc; border-color: #94a3b8; }
.info-box { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 14px; margin: 12px 0; }
.info-box ul, .info-box ol { margin: 6px 0 0; padding-left: 20px; }
.warn-red { background: var(--red-soft); border: 2px solid #ffb3ad; color: #86181d; border-radius: 10px; padding: 14px 16px; margin: 14px 0; font-weight: 600; }
.warn-amber { background: var(--amber-soft); border: 1.5px solid #eac54f; color: #6b4e00; border-radius: 10px; padding: 14px 16px; margin: 14px 0; }
.warn-orange { background: var(--orange-soft); border: 2px solid #f0b429; color: #7c2d12; border-radius: 10px; padding: 14px 16px; margin: 16px 0; font-weight: 700; font-size: 15px; }
.ok-box { background: var(--green-soft); border: 1px solid #8ee2a5; color: #14532d; border-radius: 10px; padding: 12px 14px; margin: 10px 0; }
.check-line { display: flex; align-items: flex-start; gap: 10px; padding: 12px 14px; background: #f8fafc; border: 1px solid #dbe2ea; border-radius: 10px; margin-top: 14px; cursor: pointer; font-size: 15px; font-weight: 600; }
.check-line input { width: 20px; height: 20px; margin-top: 3px; flex-shrink: 0; accent-color: var(--blue); }
.big-status { font-size: 21px; font-weight: 700; color: #0b3d91; margin-bottom: 8px; }
.big-ok { font-size: 23px; font-weight: 800; color: var(--green); margin-bottom: 10px; }
.big-err { font-size: 21px; font-weight: 800; color: var(--red); margin-bottom: 8px; }
.elapsed { font-size: 34px; font-weight: 800; color: #1f2328; letter-spacing: 1px; margin: 8px 0 2px; }
.progress-track { width: 100%; height: 20px; background: #e6ebf2; border-radius: 999px; overflow: hidden; margin: 12px 0 8px; }
.progress-fill { height: 100%; background: linear-gradient(90deg, #1f6feb, #4b95ff); border-radius: 999px; transition: width .4s ease; }
.breath-track { width: 100%; height: 20px; background: #e6ebf2; border-radius: 999px; overflow: hidden; margin: 10px 0 6px; position: relative; }
.breath-fill { width: 100%; height: 100%; background: repeating-linear-gradient(45deg, #64748b 0 14px, #cbd5e1 14px 28px); background-size: 40px 40px; animation: stripe 1.2s linear infinite; }
@keyframes stripe { from { background-position: 0 0; } to { background-position: 40px 0; } }
@media (prefers-reduced-motion: reduce) { .breath-fill { animation: none; } }
#step-7 { grid-column: 1 / -1; }
.flash-safe { background: #eaf2ff; border: 1.5px solid #b6d4fe; color: #0b3d91; font-weight: 600; border-radius: 10px; padding: 12px 14px; margin: 10px 0; }
.red-banner { background: #cf222e; color: #fff; font-size: 19px; font-weight: 800; text-align: center; padding: 14px 16px; border-radius: 10px; margin: 16px 0 10px; }
input[type="text"] { width: 100%; padding: 10px 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 14px; margin-top: 4px; }
pre.cmd-block { background: #0d1117; color: #e6edf3; padding: 12px 14px; border-radius: 8px; font-size: 12.5px; overflow-x: auto; white-space: pre-wrap; }
details { margin-top: 16px; border-top: 1px solid #e5e7eb; padding-top: 12px; }
.btn-primary, .btn-secondary { white-space: normal; text-align: center; line-height: 1.4; }
@media (max-width: 640px) {
  .container { padding: 12px 10px 40px; }
  .card { padding: 18px 16px; }
  .step-list { grid-template-columns: 1fr 1fr; gap: 5px; }
  .step-item { padding: 6px 8px; font-size: 12.5px; }
  .step-item .ico { width: 18px; height: 18px; font-size: 11px; flex-shrink: 0; }
  h1 { font-size: 21px; }
  h2 { font-size: 18px; }
  .btn-row { flex-direction: column; align-items: stretch; }
  .btn-primary, .btn-secondary { width: 100%; }
  .elapsed { font-size: 30px; }
  .red-banner { font-size: 17px; }
}
summary { cursor: pointer; color: var(--muted); font-weight: 600; }
a { color: var(--blue); }
.kv { margin: 4px 0; font-size: 13px; }
</style>
</head>
<body>
<div class="container">
  <div class="topbar">
    <h1 id="app-title">小蚁 M1 USB 救砖工具</h1>
    <div class="lang-switch" role="group" aria-label="Language">
      <button type="button" id="lang-zh">中文</button>
      <button type="button" id="lang-en">English</button>
    </div>
  </div>
  <div id="platform-bar" class="platform-bar"></div>

  <div class="card" id="checklist-card">
    <h2 id="checklist-title">救砖 7 步打卡清单</h2>
    <ol id="step-list" class="step-list">
      <li id="step-1" class="step-item"><span class="ico">1</span><span class="lbl">自检与固件</span></li>
      <li id="step-2" class="step-item"><span class="ico">2</span><span class="lbl">只读探测</span></li>
      <li id="step-3" class="step-item"><span class="ico">3</span><span class="lbl">无写盘演练</span></li>
      <li id="step-4" class="step-item"><span class="ico">4</span><span class="lbl">断电重进 BOOT</span></li>
      <li id="step-5" class="step-item"><span class="ico">5</span><span class="lbl">确认写闪存</span></li>
      <li id="step-6" class="step-item"><span class="ico">6</span><span class="lbl">传输与末包</span></li>
      <li id="step-7" class="step-item"><span class="ico">7</span><span class="lbl">等相机自关</span></li>
    </ol>
  </div>

  <div id="main-card" class="card" aria-live="polite"></div>

  <div class="card muted" id="footer-card">
    <div id="footer-note">只绑定本机 127.0.0.1 · 每次启动随机令牌防跨站请求 · 无外部 CDN/字体</div>
    <div style="margin-top:6px;">
      <a id="footer-zadig" href="https://zadig.akeo.ie/" target="_blank" rel="noopener noreferrer">Zadig 官网（Windows WinUSB 驱动工具）</a>
    </div>
  </div>
</div>
<script>
(function () {
  "use strict";
  var BOOT = __BOOT_CONFIG__;
  var TOKEN = (document.querySelector('meta[name="rescue-token"]') || {}).content || BOOT.token || "";
  var state = BOOT.initial || null;
  var lastRenderKey = "";
  var rebootChecked = false;
  var confirmChecked = false;
  var busy = false;

  var T = {
    zh: {
      title: "小蚁 M1 USB 救砖工具",
      checklist: "救砖 7 步打卡清单",
      steps: ["自检与固件", "只读探测", "无写盘演练", "断电重进 BOOT", "确认写闪存", "传输与末包", "等相机自关"],
      start: "开始救砖（先跑不写闪存的演练）",
      rebootBtn: "我已重进 BOOT，重新只读检测",
      confirmBtn: "确认写入 MAIN（不可逆）",
      manualBtn: "我已查看确认相机已关机",
      restart: "重新开始",
      copyAi: "复制 AI 提示词给免费 AI",
      copyDiag: "复制排障卡给 AI",
      copied: "已复制到剪贴板！",
      copyFail: "复制失败，请手动选择文本复制",
      cancel: "取消（安全阶段可取消）",
      fwLabel: "固件路径（可留空自动查找）",
      footerNote: "只绑定本机 127.0.0.1 · 每次启动随机令牌防跨站请求 · 无外部 CDN/字体",
      footerZadig: "Zadig 官网（Windows WinUSB 驱动工具）",
      details: "技术参数 / 退出码 / 哈希详情"
    },
    en: {
      title: "Yi M1 USB Rescue Console",
      checklist: "7-Step Rescue Checklist",
      steps: ["Check & firmware", "Read-only probe", "No-write rehearsal", "Power-cycle BOOT", "Confirm flash", "Transfer & final", "Wait power-off"],
      start: "Start rescue (no-write rehearsal first)",
      rebootBtn: "I re-entered BOOT, re-run read-only check",
      confirmBtn: "Confirm writing MAIN (irreversible)",
      manualBtn: "I confirmed the camera powered off",
      restart: "Start over",
      copyAi: "Copy prompt for a free AI",
      copyDiag: "Copy troubleshooting card for AI",
      copied: "Copied to clipboard!",
      copyFail: "Copy failed; please copy manually",
      cancel: "Cancel (only in safe stages)",
      fwLabel: "Firmware path (optional; auto-found if blank)",
      footerNote: "Bound to local 127.0.0.1 only · per-session random token (CSRF protection) · no external CDN/fonts",
      footerZadig: "Zadig official site (WinUSB driver tool for Windows)",
      details: "Technical parameters / exit code / hashes"
    }
  };

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) { n.className = cls; }
    if (text !== undefined && text !== null) { n.textContent = String(text); }
    return n;
  }
  function btn(text, cls, fn, disabled) {
    var b = el("button", cls, text);
    b.type = "button";
    if (disabled) { b.disabled = true; }
    if (fn) { b.addEventListener("click", fn); }
    return b;
  }
  function L() { return (state && state.lang === "en") ? "en" : "zh"; }

  function toast(text) {
    var old = document.getElementById("toast-line");
    if (old) { old.parentNode.removeChild(old); }
    var line = el("div", "info-box", text);
    line.id = "toast-line";
    line.style.marginTop = "10px";
    var main = document.getElementById("main-card");
    if (main) { main.appendChild(line); }
    setTimeout(function () { if (line.parentNode) { line.parentNode.removeChild(line); } }, 2600);
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { toast(T[L()].copied); }, function () { fallbackCopy(text); });
    } else { fallbackCopy(text); }
  }
  function fallbackCopy(text) {
    try {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
      toast(T[L()].copied);
    } catch (e) { toast(T[L()].copyFail); }
  }

  function postAction(body, cb) {
    if (busy && body.action !== "set_lang") { return; }
    busy = true;
    fetch("/api/action", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Rescue-Token": TOKEN },
      credentials: "same-origin",
      body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().then(function (j) { return { status: r.status, json: j }; });
    }).then(function (res) {
      busy = false;
      if (res.json && res.json.flow_state) {
        state = res.json;
        render(true);
        if (cb) { cb(res.status, res.json); }
      } else if (cb) { cb(res.status, res.json); }
    }).catch(function () {
      busy = false;
      toast(L() === "zh" ? "连接后台服务失败：请确认黑色后台窗口还开着。" : "Cannot reach local server: make sure the terminal window is still open.");
    });
  }

  function renderChecklist() {
    var l = L(), t = T[l];
    document.getElementById("app-title").textContent = t.title;
    document.getElementById("checklist-title").textContent = t.checklist;
    document.getElementById("lang-zh").className = l === "zh" ? "active" : "";
    document.getElementById("lang-en").className = l === "en" ? "active" : "";
    document.documentElement.lang = l === "zh" ? "zh-CN" : "en";
    document.getElementById("platform-bar").textContent = l === "zh" ? state.platform_note_zh : state.platform_note_en;
    var fn = document.getElementById("footer-note"); if (fn) { fn.textContent = T[l].footerNote; }
    var fz = document.getElementById("footer-zadig"); if (fz) { fz.textContent = T[l].footerZadig; }
    for (var i = 1; i <= 7; i++) {
      var item = document.getElementById("step-" + i);
      if (!item) { continue; }
      var done = !!(state.stage_done && state.stage_done[i - 1]);
      var current = (state.stage === i) && !done && state.flow_state !== "cancelled";
      if (state.flow_state === "success" || state.flow_state === "manual_confirmed") { current = false; }
      item.className = "step-item" + (done ? " done" : (current ? " current" : ""));
      item.querySelector(".ico").textContent = done ? "✓" : (current ? "▶" : "○");
      item.querySelector(".lbl").textContent = i + ". " + t.steps[i - 1];
    }
  }

  function mmss(sec) {
    var s = Math.max(0, Math.floor(Number(sec) || 0));
    var m = Math.floor(s / 60), r = s % 60;
    return (m < 10 ? "0" + m : "" + m) + ":" + (r < 10 ? "0" + r : "" + r);
  }

  function buildIdle(main, l) {
    main.appendChild(el("h2", null, l === "zh" ? "先判断这台机器能不能救" : "First check: can this camera still be rescued?"));
    var box = el("div", "info-box");
    var ol = el("ol");
    ol.style.margin = "0"; ol.style.paddingLeft = "20px";
    var items = [
      l === "zh" ? "进 BOOT 模式：电源开关 ON → 按住背面 ▷ 和 ○ → 装入电池 → 继续按住 1–2 秒再松手（黑屏、无指示灯完全正常）。" : "Enter BOOT mode: power switch ON → hold rear ▷ and ○ → insert battery → keep holding 1–2s then release (black screen & no LED is normal).",
      l === "zh" ? "插 USB 看电脑：应看到 296b:0001 / XACTI DSC (for BOOT)。Windows 在设备管理器找它（黄色感叹号没关系）；Linux 可用 lsusb 看 296b:0001。" : "Plug USB and check: look for 296b:0001 / XACTI DSC (for BOOT). Windows Device Manager (yellow warning icon is fine); Linux: lsusb for 296b:0001.",
      l === "zh" ? "完全认不到（且换满电电池重试后仍不行）= BOOT 本身坏了，软件救不了，别再折腾。" : "Still completely undetected after retrying with a charged battery = BOOT itself is damaged; software cannot save it."
    ];
    items.forEach(function (s) { var li = el("li", null, s); li.style.margin = "5px 0"; ol.appendChild(li); });
    box.appendChild(ol);
    main.appendChild(box);
    main.appendChild(el("div", "warn-amber", l === "zh"
      ? "⚠️ 若开机后屏幕红/绿/蓝循环 = 屏幕排线断裂（硬件问题），不是固件问题，千万不要重刷！"
      : "⚠️ If the screen loops red/green/blue = broken LCD flex cable (hardware fault), NOT firmware — do NOT reflash!"));

    var fw = state.firmware_info || {};
    var fwbox = el("div", "info-box");
    fwbox.appendChild(el("div", null, l === "zh"
      ? "固件要求：官方 3.2-cn，严格 11,704,832 字节（直接支持 3.2-cn.zip 或 firmware.bin，只读校验；本仓库不打包固件）。"
      : "Firmware: official 3.2-cn only, exactly 11,704,832 bytes (pass 3.2-cn.zip or firmware.bin directly; verified in memory, never bundled)."));
    fwbox.appendChild(el("div", "mono muted", "SHA-256: " + (fw.sha256 || BOOT.expected_sha256)));
    var lbl = el("label", "muted", T[l].fwLabel);
    lbl.setAttribute("for", "fw-path");
    var inp = el("input");
    inp.type = "text"; inp.id = "fw-path";
    inp.placeholder = l === "zh" ? "Downloads/3.2-cn.zip 或 ./firmware.bin" : "Downloads/3.2-cn.zip or ./firmware.bin";
    fwbox.appendChild(lbl);
    fwbox.appendChild(inp);
    main.appendChild(fwbox);

    if (state.message_zh) {
      main.appendChild(el("p", "muted", l === "zh" ? state.message_zh : state.message_en));
    }
    var row = el("div", "btn-row");
    row.appendChild(btn(T[l].start, "btn-primary", function () {
      var v = document.getElementById("fw-path").value.trim();
      postAction({ action: "start_flow", firmware: v || null });
    }));
    row.appendChild(btn(T[l].copyAi, "btn-secondary", function () {
      copyText(l === "zh" ? BOOT.ai_prompt : (BOOT.ai_prompt_en || BOOT.ai_prompt));
    }));
    main.appendChild(row);
  }

  function buildRunningPrecheck(main, l) {
    var fs = state.flow_state;
    var titleMap = {
      checking: l === "zh" ? "第 1 步：正在自检环境与核对固件哈希…" : "Step 1: checking environment & firmware hash…",
      probing: l === "zh" ? "第 2 步：正在只读探测 BOOT 通道…" : "Step 2: running read-only probe…",
      rehearsing: l === "zh" ? "第 3 步：正在无写盘演练（只写内存 RAM，不写闪存）…" : "Step 3: running no-write rehearsal (RAM only)…"
    };
    main.appendChild(el("div", "big-status", titleMap[fs] || (l === "zh" ? "正在运行检查…" : "Running checks…")));
    if (fs === "rehearsing") {
      var p0 = state.progress_cont || 0, total0 = state.total_cont || 713;
      var pt = el("div", "mono"); pt.id = "progress-text"; pt.textContent = progressLineText(l, p0, total0, true);
      main.appendChild(pt);
      var track = el("div", "progress-track"), fill = el("div", "progress-fill");
      fill.id = "progress-fill";
      fill.style.width = Math.min(100, Math.round(p0 * 100 / total0)) + "%";
      track.appendChild(fill); main.appendChild(track);
    }
    main.appendChild(el("p", null, l === "zh" ? state.message_zh : state.message_en));
    main.appendChild(el("p", "muted", l === "zh" ? "这一步绝不会写入闪存。完成后会停下来要求你断电重进 BOOT，不会自动接着刷机。" : "This stage never writes flash. It stops and asks you to power-cycle into BOOT; it never flashes automatically."));
    var row = el("div", "btn-row");
    row.appendChild(btn(T[l].cancel, "btn-secondary", function () { postAction({ action: "cancel" }); }));
    main.appendChild(row);
  }

  function buildAwaitReboot(main, l) {
    main.appendChild(el("h2", null, l === "zh" ? "第 4 步：拔电池断电，重新进入 BOOT" : "Step 4: Power off and re-enter BOOT"));
    var ok = el("div", "ok-box", l === "zh"
      ? "✓ 第 1–3 步已完成：固件校验通过、Ver-BOOTa 只读探测通过、713 个续包无写盘演练全部 ACK！闪存仍是原样（未写）。"
      : "✓ Steps 1-3 done: firmware verified, Ver-BOOTa probe passed, full rehearsal ACKed! Flash is untouched.");
    main.appendChild(ok);
    var steps = [
      l === "zh" ? "拔掉 USB 线（或取出电池），让相机彻底断电 10 秒。" : "Unplug USB (or remove battery); leave camera fully unpowered for 10 seconds.",
      l === "zh" ? "电源开关拨到 ON。" : "Slide the power switch to ON.",
      l === "zh" ? "按住背面的 ▷ 和 ○ 两个键不松手。" : "Hold the rear ▷ and ○ buttons down together.",
      l === "zh" ? "保持按住的同时装入电池，继续按 1–2 秒后松手。" : "While holding, insert the battery; keep holding 1–2s then release.",
      l === "zh" ? "此刻黑屏、无指示灯是正常的。现在插上 USB 线连电脑。" : "Black screen / no LED is normal. Now plug the USB cable into the computer."
    ];
    var ul = el("ol");
    steps.forEach(function (s) { ul.appendChild(el("li", null, s)); });
    main.appendChild(ul);
    main.appendChild(el("p", "muted", l === "zh" ? state.reboot_why_zh : state.reboot_why_en));
    if (state.message_zh && (state.message_zh.indexOf("未通过") >= 0 || (state.message_en || "").indexOf("failed") >= 0)) {
      main.appendChild(el("div", "warn-amber", l === "zh" ? state.message_zh : state.message_en));
    }
    var lab = el("label", "check-line");
    var cb = el("input"); cb.type = "checkbox"; cb.id = "reboot-check"; cb.checked = rebootChecked;
    cb.addEventListener("change", function () { rebootChecked = cb.checked; render(true); });
    lab.appendChild(cb);
    lab.appendChild(el("span", null, l === "zh" ? "我已完成拔电池断电并重新进入 BOOT" : "I powered off completely and re-entered BOOT mode"));
    main.appendChild(lab);
    var row = el("div", "btn-row");
    var primary = btn(T[l].rebootBtn, "btn-primary", function () {
      if (!rebootChecked) {
        toast(l === "zh" ? "请先勾选确认已完成断电重进 BOOT" : "Please check the confirmation box first");
        return;
      }
      postAction({ action: "continue_after_reboot", confirmed: true });
    }, !rebootChecked);
    row.appendChild(primary);
    row.appendChild(btn(T[l].cancel, "btn-secondary", function () { postAction({ action: "cancel" }); }));
    main.appendChild(row);
  }

  function buildAwaitConfirm(main, l) {
    main.appendChild(el("h2", null, l === "zh" ? "第 5 步：人类确认门（写入 MAIN 前的最后确认）" : "Step 5: Human confirmation gate (last check before flashing)"));
    var fw = state.firmware_info || {};
    var okbox = el("div", "ok-box");
    okbox.appendChild(el("div", null, l === "zh"
      ? "✓ 固件哈希核对通过（官方 3.2-cn）且断电重进 BOOT 后的只读探测通过！"
      : "✓ Firmware hash verified (official 3.2-cn) and post-reboot read-only probe passed!"));
    okbox.appendChild(el("div", "mono kv", "SHA-256: " + (fw.sha256 || "")));
    okbox.appendChild(el("div", "kv", (l === "zh" ? "大小：" : "Size: ") + (fw.size || 11704832) + " bytes"));
    okbox.appendChild(el("div", "mono kv", (l === "zh" ? "来源：" : "Source: ") + (fw.source || "")));
    main.appendChild(okbox);
    main.appendChild(el("div", "warn-red", "⚠️ " + (l === "zh"
      ? "下一步将不可逆写入 MAIN 分区，发出末包后无法中止。请先确认：1) USB 线插紧；2) 电脑接好电源不会休眠；3) 已准备等待相机自动关机（约 4 分钟量级），中途绝不拔线/拆电池。"
      : "Next step irreversibly writes the MAIN partition and cannot be stopped once the final frame is sent. Ensure: 1) USB firmly plugged; 2) PC on AC power, sleep disabled; 3) ready to wait for camera auto power-off (~4 min order) without ever unplugging.")));
    var lab = el("label", "check-line");
    var cb = el("input"); cb.type = "checkbox"; cb.id = "confirm-check"; cb.checked = confirmChecked;
    cb.addEventListener("change", function () { confirmChecked = cb.checked; render(true); });
    lab.appendChild(cb);
    lab.appendChild(el("span", null, l === "zh"
      ? "我已理解：将正式写入 MAIN 闪存，写入开始后无法中止，且演练数据已在断电重进时清空"
      : "I understand: this writes MAIN flash irreversibly, cannot be stopped after starting, and rehearsal RAM was cleared by power-cycle"));
    main.appendChild(lab);
    var row = el("div", "btn-row");
    var b = btn(T[l].confirmBtn, "btn-primary", function () {
      if (!confirmChecked || !state.confirm_token) {
        toast(l === "zh" ? "请先勾选确认框" : "Please check the confirmation checkbox first");
        return;
      }
      var msg = l === "zh"
        ? "最后二次确认：现在正式向 MAIN 分区写入固件？\n\n点击【确定】后立刻开始，发出末包后无法中止。请确认数据线已插紧、不会中途断电。"
        : "FINAL confirmation: write firmware to MAIN now?\n\nClick OK to start immediately. Cannot be aborted once the final frame is sent.";
      if (!window.confirm(msg)) { return; }
      confirmChecked = false;
      postAction({ action: "confirm_flash", confirm_token: state.confirm_token, confirm_write: true });
    }, !confirmChecked || !state.confirm_token);
    row.appendChild(b);
    main.appendChild(row);
  }

  function progressLineText(l, p, total, isRehearsal) {
    total = total || 713;
    var pct = total > 0 ? Math.floor(p * 100 / total) : 0;
    if (l === "zh") {
      return (isRehearsal ? "演练续包 " : "续包 ") + p + "/" + total + " · " + pct + "% · "
        + (isRehearsal ? "只写内存 RAM，不写闪存" : "协议步骤 5 续包传输中");
    }
    return (isRehearsal ? "Rehearsal packets " : "Packets ") + p + "/" + total + " · " + pct + "% · "
      + (isRehearsal ? "RAM only, flash NOT written" : "protocol step 5 transfer");
  }

  function buildFlashing(main, l) {
    main.appendChild(el("h2", null, l === "zh" ? "第 6 步：传输固件与末包（主机 → 相机）" : "Step 6: Transferring firmware & final frame"));
    var p = state.progress_cont || 0, total = state.total_cont || 713;
    var pct = total > 0 ? Math.floor(p * 100 / total) : 0;
    main.appendChild(el("div", "big-status", l === "zh" ? "正在发送固件数据到相机内存，请勿触碰线缆" : "Sending firmware data to camera RAM; do not touch the cable"));
    var track = el("div", "progress-track"), fill = el("div", "progress-fill");
    fill.id = "progress-fill"; fill.style.width = pct + "%";
    track.appendChild(fill); main.appendChild(track);
    var ptext = el("div", "mono"); ptext.id = "progress-text"; ptext.textContent = progressLineText(l, p, total, false);
    main.appendChild(ptext);
    var info = el("div", "info-box");
    info.appendChild(el("div", null, (l === "zh" ? "已确认首包前的只读版本： " : "Verified BOOT version before first chunk: ") + "Ver-BOOTa"));
    info.appendChild(el("div", "kv", l === "zh"
      ? "安全守门生效中：单次整包 dev.write、末包 seq 0xC9 唯一授权、白名单与 SHA-256 已锁定。"
      : "Hard guards active: single whole-frame dev.write, one-time seq 0xC9 final authorization, whitelist & SHA-256 locked."));
    main.appendChild(info);
    main.appendChild(el("div", "warn-red", l === "zh" ? "⚠️ 现在请保持 USB 连接与电脑供电稳定，不要操作相机按键。" : "⚠️ Keep USB connected and computer powered. Do not touch camera buttons."));
  }

  function buildWaitDetach(main, l) {
    main.appendChild(el("h2", null, l === "zh" ? "第 7 步：等相机写完自己关机" : "Step 7: Wait for camera to finish and power itself off"));
    main.appendChild(el("div", "big-status", l === "zh" ? "末包 0x06 已收到，相机正在机身内部写闪存…" : "Final 0x06 received; camera is writing flash internally…"));
    var et = el("div", "elapsed"); et.id = "elapsed-timer"; et.textContent = mmss(state.elapsed_write_sec || 0);
    main.appendChild(et);
    var note = el("div", null, l === "zh"
      ? "ℹ️ 相机在机身内部写闪存，主机收不到百分比，以上时间仅作参考，以相机自关/USB 断开为准。"
      : "ℹ️ The camera writes flash internally; the host receives no percentage. Time above is reference only — auto power-off / USB detach is the only success signal.");
    note.style.fontSize = "15px"; note.style.color = "#1f2328"; note.style.fontWeight = "600"; note.style.margin = "4px 0 10px";
    main.appendChild(note);
    var rb = el("div", "red-banner", l === "zh"
      ? "✋ 不要拔 USB 线 · 不要拆电池 · 不要关电脑\n不要关黑色后台窗口"
      : "✋ Do NOT unplug USB · Do NOT remove battery · Do NOT turn off PC\nKeep the black console window OPEN");
    rb.style.whiteSpace = "pre-line";
    rb.setAttribute("role", "alert");
    main.appendChild(rb);
    main.appendChild(el("div", "info-box", l === "zh"
      ? "参考时间：实测约 4 分钟量级（可能几分钟内完成）。判断成功的唯一标准：相机自动关机、电脑上的 296b:0001 设备消失（USB 断开）。"
      : "Reference time: around 4 minutes in real tests. The only success signal is camera auto power-off and 296b:0001 disappearing from USB."));
    var bt = el("div", "breath-track"); bt.setAttribute("aria-hidden", "true");
    var bf = el("div", "breath-fill"); bt.appendChild(bf); main.appendChild(bt);
    var bcap = el("div", "kv muted", l === "zh" ? "↑ 流动条纹只是活动示意动画，不是进度百分比" : "↑ Moving stripes are an activity indicator only, NOT % progress");
    main.appendChild(bcap);
    var sub = el("div", null, l === "zh"
      ? "刷新或关闭本网页标签不会中断后台写入；相机自关、USB 断开后本页会自动变成绿色“成功”。"
      : "Refreshing or closing this browser tab does NOT interrupt the write; this page turns green 'Success' when USB detaches.");
    sub.style.fontSize = "14px"; sub.style.color = "#1f2328"; sub.style.marginTop = "6px";
    main.appendChild(sub);
  }

  function buildStalled(main, l) {
    main.appendChild(el("div", "warn-amber", "⚠️ " + (l === "zh"
      ? "等待超过参考时间仍未检测到 USB 断开"
      : "USB detach has not been detected after exceeding the reference time")));
    main.appendChild(el("p", null, l === "zh"
      ? "这不一定代表失败，也不允许程序自动重刷！请现在观察相机：1) 电源指示灯是否已熄灭？2) 屏幕是否有显示？3) 相机是否已经自己关机？"
      : "This does NOT mean failure, and the program will NEVER auto-reflash! Check the camera now: 1) Is the power LED off? 2) Anything on screen? 3) Did the camera power itself off?"));
    main.appendChild(el("p", "muted", l === "zh"
      ? "如果你已经亲眼确认相机正常关机了，点下面按钮人工收尾（状态记为人工确认已关机），然后拔线开机验证。在确认前切勿直接重刷。"
      : "Only after you visually confirm the camera powered off normally, click below to finish manually, then unplug and power on. Do NOT reflash before checking."));
    var row = el("div", "btn-row");
    row.appendChild(btn(T[l].manualBtn, "btn-primary", function () {
      postAction({ action: "manual_poweroff_done" });
    }));
    main.appendChild(row);
  }

  function buildSuccess(main, l) {
    var manual = state.flow_state === "manual_confirmed";
    main.appendChild(el("div", "big-ok", manual
      ? (l === "zh" ? "已人工确认相机关机！请拔线开机验证" : "Power-off manually confirmed! Unplug and power on")
      : (l === "zh" ? "成功！相机已自动关机、USB 断开" : "Success! Camera powered off automatically and USB detached")));
    if (!manual && state.elapsed_write_sec !== null && state.elapsed_write_sec !== undefined) {
      main.appendChild(el("div", "ok-box", (l === "zh" ? "参考用时（mm:ss）：" : "Reference elapsed time (mm:ss): ") + mmss(state.elapsed_write_sec)));
    }
    var box = el("div", "info-box");
    box.appendChild(el("div", null, l === "zh" ? "下一步只需两步：" : "Two final steps:"));
    box.appendChild(el("div", null, l === "zh" ? "1. 拔掉 USB 线（如相机未关机可取出电池等 10 秒再装回）。" : "1. Unplug USB cable (if camera is still on, remove battery for 10s and reinsert)."));
    box.appendChild(el("div", null, l === "zh" ? "2. 正常按电源键开机，检查能否正常进入拍摄界面。" : "2. Power on normally and check that shooting mode works."));
    main.appendChild(box);
    main.appendChild(el("div", "warn-orange", l === "zh"
      ? "⚠️ 如果开机屏幕红/绿/蓝循环：是屏幕延长排线断裂（硬件问题），不是固件问题，千万不要再重刷！"
      : "⚠️ If the screen loops red/green/blue on power-on: that is a broken LCD extension flex cable (hardware fault), NOT a firmware problem — NEVER reflash!"));
  }

  function buildError(main, l) {
    var code = state.error_code, key = state.error_key || "";
    main.appendChild(el("div", "big-err", l === "zh" ? "流程已安全停下（发生错误，绝不自动重试）" : "Flow stopped safely (error; never auto-retried)"));
    main.appendChild(el("p", null, l === "zh" ? state.message_zh : state.message_en));

    var wstate = state.flash_written_state || "not_written";
    var wtext;
    if (wstate === "not_written" || state.stage < 6 || code === 2 || code === 3 || code === 5 || key === "rehearse_failed" || key === "fw_hash_mismatch") {
      wtext = l === "zh" ? "闪存是否被写过：闪存未写（0x03 末包未发出，MAIN 分区未被改动）。" : "Was flash written? Flash NOT written (0x03 final frame never sent; MAIN untouched).";
    } else if (wstate === "unknown") {
      wtext = l === "zh" ? "闪存是否被写过：无法确定（末包已发出但未确认，可能已开始写）——严禁重发末包或立即重刷，先按下方指引断电检查。" : "Was flash written? UNKNOWN (final frame sent without ack, may be written) — never resend final frame or reflash immediately; power-cycle check first.";
    } else {
      wtext = l === "zh" ? "闪存状态：请查看上方说明。" : "Flash state: see message above.";
    }
    main.appendChild(el("div", wstate === "not_written" ? "flash-safe" : "warn-red", wtext));

    var row = el("div", "btn-row");
    row.appendChild(btn(T[l].restart, "btn-primary", function () { postAction({ action: "start_flow", firmware: null }); }));
    row.appendChild(btn(T[l].copyDiag, "btn-secondary", function () {
      var s = state;
      var md;
      if (l === "zh") {
        md = "# 小蚁 M1 救砖排障卡\n\n"
          + "- flow_state: `" + s.flow_state + "`\n- stage: " + s.stage + "\n- exit_code / error_code: " + s.error_code
          + "\n- error_key: `" + (s.error_key || "") + "`\n- 平台状态: " + s.platform_note_zh
          + "\n- 固件 sha256: `" + ((s.firmware_info || {}).sha256 || "") + "`\n- USB VID:PID = 296b:0001, EP_OUT=0x01, EP_IN=0x82\n\n"
          + "## 现场信息\n" + s.message_zh + "\n\n"
          + "## 硬性红线（请 AI 必须遵守）\n- 不要建议绕过固件 SHA-256 或命令白名单。\n- 不要建议写 BOOT/IPL（cmd 0x66/0x64）或改脚本直发 USB。\n"
          + "- flash 只能由人类在网页/wizard 手动确认；AI 没有任何 flash 工具。\n- 红绿蓝屏是屏幕排线硬件问题，不要重刷。\n"
          + "- 每条命令写清在哪个系统、cmd/PowerShell/终端哪个窗口、哪个文件夹、是否需要管理员权限，一次只给一步。\n";
      } else {
        md = "# Yi M1 USB Rescue — Troubleshooting Card\n\n"
          + "- flow_state: `" + s.flow_state + "`\n- stage: " + s.stage + "\n- exit_code / error_code: " + s.error_code
          + "\n- error_key: `" + (s.error_key || "") + "`\n- platform status: " + s.platform_note_en
          + "\n- firmware sha256: `" + ((s.firmware_info || {}).sha256 || "") + "`\n- USB VID:PID = 296b:0001, EP_OUT=0x01, EP_IN=0x82\n\n"
          + "## Current message\n" + s.message_en + "\n\n"
          + "## Hard rules (AI must follow)\n- Never suggest bypassing the firmware SHA-256 check or command whitelist.\n"
          + "- Never suggest writing BOOT/IPL (cmd 0x66/0x64) or raw USB hex scripts.\n"
          + "- flash can ONLY be confirmed manually by a human in the web wizard or terminal wizard; AI has no flash tool.\n"
          + "- A red/green/blue looping screen is a broken LCD flex cable (hardware) — never reflash for it.\n"
          + "- Give ONE step at a time, stating OS, window (cmd / PowerShell / Terminal), folder, and whether admin rights are needed.\n";
      }
      copyText(md);
    }));
    main.appendChild(row);

    if (key === "env_missing") {
      var dcard = el("div", "card");
      dcard.style.border = "1.5px solid #b6d4fe";
      dcard.style.background = "#f8fbff";
      dcard.appendChild(el("h3", null, l === "zh"
        ? "缺少运行依赖（pyusb / libusb 运行库）—— 相机和闪存都没动"
        : "Missing Python/USB dependency (pyusb / libusb) — camera & flash untouched"));
      dcard.appendChild(el("div", null, l === "zh"
        ? "不是相机坏了，只是电脑上缺两个小软件库：pyusb（Python 调 USB）和 libusb-package（自带底层 USB 运行库 DLL，装上就不用单独找 DLL）。"
        : "Nothing is wrong with the camera. Two small PC libraries are missing: pyusb and libusb-package (bundles the libusb DLL/runtime so you do not have to find it yourself)."));
      dcard.appendChild(el("div", "warn-amber", l === "zh"
        ? "在哪里敲：【系统】Windows / 本机系统 ·【窗口】cmd（在解压文件夹地址栏输入 cmd 回车）·【权限】普通用户，不要管理员。把下面这一整行复制进去回车，第一次需联网约 1–3 分钟。"
        : "Where to run: [OS] Windows / your OS · [Window] cmd / Terminal opened in the unzipped folder · [Admin] Normal user (NOT administrator). Paste this whole line and press Enter (first download needs Internet, ~1–3 min)."));
      var dcmd = state.dep_install_cmd || "python -m pip install --timeout 60 pyusb libusb-package";
      dcard.appendChild(el("pre", "cmd-block", dcmd));
      var drow = el("div", "btn-row");
      drow.appendChild(btn(l === "zh" ? "复制安装命令" : "Copy install command", "btn-secondary", function () { copyText(dcmd); }));
      var guideA = el("a", "btn-secondary", l === "zh" ? "打开中文图文安装指南（新标签）" : "Open visual setup guide (new tab)");
      guideA.href = "/help/setup-guide"; guideA.target = "_blank"; guideA.rel = "noopener noreferrer";
      guideA.style.textDecoration = "none"; guideA.style.display = "inline-block"; guideA.style.padding = "10px 18px";
      drow.appendChild(guideA);
      dcard.appendChild(drow);
      var mcmd = state.dep_install_mirror_cmd || "";
      if (mcmd) {
        dcard.appendChild(el("div", "muted", l === "zh"
          ? "如果报 timeout / 连接超时（PyPI 官方源慢），复制这行换国内镜像源装："
          : "If you hit timeout errors, use this mirror command instead:"));
        dcard.appendChild(el("pre", "cmd-block", mcmd));
        var drow2 = el("div", "btn-row");
        drow2.appendChild(btn(l === "zh" ? "复制镜像源安装命令" : "Copy mirror install command", "btn-secondary", function () { copyText(mcmd); }));
        dcard.appendChild(drow2);
      }
      if (state.dep_hints && state.dep_hints.length) {
        var ulh = el("ul", "muted");
        state.dep_hints.forEach(function (h) { ulh.appendChild(el("li", null, h)); });
        dcard.appendChild(ulh);
      }
      dcard.appendChild(el("div", "ok-box", l === "zh"
        ? "装好后不用关黑窗口：直接点本页上方的蓝色「重新开始」按钮，就会重新检测环境继续下一步。"
        : "After installing you do NOT need to restart the console: click 'Start over' above and environment check will run again."));
      main.appendChild(dcard);
    }

    if (code === 5 || key === "open_denied") {
      // Windows Zadig troubleshooting card (red warning box)
      var wcard = el("div", "card");
      wcard.style.border = "1.5px solid #ffb3ad";
      wcard.style.boxShadow = "none";
      wcard.style.background = "#fffafa";
      wcard.appendChild(el("h3", null, l === "zh" ? "Windows · Zadig 驱动绑定排障" : "Windows · Zadig WinUSB driver setup"));
      var zol = el("ol");
      (l === "zh"
        ? ["下载并右键以管理员身份运行 Zadig（官网 zadig.akeo.ie）。",
           "在设备下拉列表中找到 XACTI DSC (for BOOT)（USB ID 为 296B 0001，即 VID_296B&PID_0001）。",
           "目标驱动选择 WinUSB，点击 Install / Reinstall Driver。",
           "装完后拔插 USB 或重新断电进 BOOT，再回来点「重新开始」。"]
        : ["Download Zadig from zadig.akeo.ie and right-click → Run as administrator.",
           "In the device drop-down list, select XACTI DSC (for BOOT) (USB ID 296B 0001, i.e. VID_296B&PID_0001).",
           "Choose WinUSB as the target driver and click Install Driver / Replace Driver.",
           "Afterwards, unplug/replug USB (or power-cycle into BOOT again), then click 'Start over' above."]
      ).forEach(function (s) { zol.appendChild(el("li", null, s)); });
      wcard.appendChild(zol);
      wcard.appendChild(el("div", "warn-red", l === "zh"
        ? "⚠️ 只给 296b:0001 / XACTI DSC (for BOOT)（VID_296B&PID_0001）绑 WinUSB！千万别选鼠标、键盘或其他任何设备！"
        : "⚠️ Bind WinUSB ONLY to 296b:0001 / XACTI DSC (for BOOT) (VID_296B&PID_0001)! NEVER select your mouse, keyboard or any other device!"));
      wcard.appendChild(el("div", "muted", l === "zh"
        ? "注意：若下拉框里看到鼠标/键盘或名字不对，说明选错了设备，立即停止。"
        : "If the selected item shows a mouse/keyboard or anything other than XACTI DSC (for BOOT), STOP immediately — you picked the wrong device."));
      main.appendChild(wcard);

      // Linux udev permission card
      var lcard = el("div", "card");
      lcard.style.border = "1.5px solid #d4e3ff";
      lcard.style.boxShadow = "none";
      lcard.style.background = "#f8fbff";
      lcard.appendChild(el("h3", null, l === "zh" ? "Linux · udev 规则权限排障" : "Linux · udev rule permission fix"));
      lcard.appendChild(el("div", "muted", l === "zh" ? "规则内容：" : "Rule content:"));
      lcard.appendChild(el("pre", "cmd-block", state.udev_rule_line || BOOT.udev_rule_line));
      lcard.appendChild(el("div", "muted", l === "zh"
        ? "把包内 99-xacti-296b.rules 安装到 /etc/udev/rules.d/（请你自己在终端执行，程序不会自动 sudo）："
        : "Install 99-xacti-296b.rules into /etc/udev/rules.d/ yourself in a terminal (this program never runs sudo):"));
      lcard.appendChild(el("pre", "cmd-block", state.udev_install_cmd || BOOT.udev_install_cmd));
      var lrow = el("div", "btn-row");
      lrow.appendChild(btn(l === "zh" ? "复制 udev 安装命令" : "Copy udev install command", "btn-secondary", function () {
        copyText(state.udev_install_cmd || BOOT.udev_install_cmd);
      }));
      lcard.appendChild(lrow);
      lcard.appendChild(el("div", "warn-amber", l === "zh"
        ? "不要用 sudo 运行本程序！正确做法是用上面的 udev 规则放开 296b:0001 权限，然后拔插 USB 或重新进 BOOT。"
        : "Do NOT run this tool with sudo! Use the udev rule above to grant access to 296b:0001, then replug USB or re-enter BOOT."));
      main.appendChild(lcard);
    }
    if (code === 3 || key === "no_device") {
      var nbox = el("div", "info-box");
      nbox.appendChild(el("h3", null, l === "zh" ? "找不到 296b:0001：重进 BOOT 图解与电池检查" : "296b:0001 not found: re-enter BOOT & battery check"));
      nbox.appendChild(el("div", null, l === "zh" ? "① 换一块确认有电的满电电池（电量不足是进不了 BOOT 的常见原因）。" : "① Try a fully charged battery."));
      nbox.appendChild(el("div", null, l === "zh" ? "② 电源开关 ON → 手指同时按紧背面 ▷ 和 ○ → 装入电池 → 继续按紧 1–2 秒再松手。" : "② Switch ON → press rear ▷ + ○ together → insert battery → hold 1–2s more then release."));
      nbox.appendChild(el("div", null, l === "zh" ? "③ 插 USB；黑屏无灯是对的，看电脑有没有 296b:0001。若换电池多次仍完全无枚举，BOOT 可能已损坏。" : "③ Plug USB; black screen is expected. If 296b:0001 never enumerates after many tries, BOOT may be damaged."));
      main.appendChild(nbox);
    }
    if (code === 4 && key !== "open_denied") {
      main.appendChild(el("div", "warn-amber", l === "zh"
        ? "通信异常（退出码 4）：请手动拔 USB/取电池断电 10 秒，重新按住 ▷+○ 进 BOOT 后插线；先用只读探测（probe）确认通道恢复再考虑演练。切勿连续重发。"
        : "Protocol/comm error (exit code 4): power off 10s, re-enter BOOT with ▷+○, replug, and run read-only probe first. Never spam retries."));
    }

    var det = el("details"), sum = el("summary", null, T[l].details);
    det.appendChild(sum);
    var pre = el("pre", "cmd-block", JSON.stringify({
      exit_code: state.error_code, flow_state: state.flow_state, stage: state.stage,
      error_key: state.error_key, detached: state.detached, progress_cont: state.progress_cont,
      sha256: (state.firmware_info || {}).sha256, vid: "0x296B", pid: "0x0001", ep_out: "0x01", ep_in: "0x82"
    }, null, 2));
    det.appendChild(pre);
    main.appendChild(det);
  }

  function buildCancelled(main, l) {
    main.appendChild(el("h2", null, l === "zh" ? "已取消（未写闪存）" : "Cancelled (flash NOT written)"));
    main.appendChild(el("p", null, l === "zh" ? state.message_zh : state.message_en));
    var row = el("div", "btn-row");
    row.appendChild(btn(T[l].start, "btn-primary", function () { postAction({ action: "start_flow", firmware: null }); }));
    main.appendChild(row);
  }

  function updateDynamic() {
    if (!state) { return; }
    var l = L(), p = state.progress_cont || 0, total = state.total_cont || 713;
    var pct = total > 0 ? Math.floor(p * 100 / total) : 0;
    var f = document.getElementById("progress-fill");
    if (f) { f.style.width = pct + "%"; }
    var pt = document.getElementById("progress-text");
    if (pt) {
      var isReh = (state.flow_state === "rehearsing");
      pt.textContent = progressLineText(l, p, total, isReh);
    }
    var et = document.getElementById("elapsed-timer");
    if (et) { et.textContent = mmss(state.elapsed_write_sec || 0); }
  }

  function render(force) {
    if (!state) { return; }
    renderChecklist();
    var key = state.flow_state + ":" + state.stage + ":" + L() + ":" + (state.error_code || "") + ":" + (state.error_key || "");
    var main = document.getElementById("main-card");
    if (force || key !== lastRenderKey) {
      lastRenderKey = key;
      if (state.flow_state === "idle") { rebootChecked = false; confirmChecked = false; }
      main.textContent = "";
      var fs = state.flow_state, l = L();
      if (fs === "idle" || (state.preview && fs === "idle")) { buildIdle(main, l); }
      else if (fs === "checking" || fs === "probing" || fs === "rehearsing") { buildRunningPrecheck(main, l); }
      else if (fs === "await_reboot") { buildAwaitReboot(main, l); }
      else if (fs === "await_confirm") { buildAwaitConfirm(main, l); }
      else if (fs === "flashing") { buildFlashing(main, l); }
      else if (fs === "wait_detach") { buildWaitDetach(main, l); }
      else if (fs === "stalled_check_power") { buildStalled(main, l); }
      else if (fs === "success" || fs === "manual_confirmed") { buildSuccess(main, l); }
      else if (fs === "error") { buildError(main, l); }
      else if (fs === "cancelled") { buildCancelled(main, l); }
      else { buildIdle(main, l); }
    }
    updateDynamic();
  }

  document.getElementById("lang-zh").addEventListener("click", function () {
    if (state) { state.lang = "zh"; }
    postAction({ action: "set_lang", lang: "zh" });
    if (state) { render(true); }
  });
  document.getElementById("lang-en").addEventListener("click", function () {
    if (state) { state.lang = "en"; }
    postAction({ action: "set_lang", lang: "en" });
    if (state) { render(true); }
  });

  function poll() {
    fetch("/api/status", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (j) {
      if (!j || !j.flow_state) { return; }
      var prevKey = state ? (state.flow_state + ":" + state.stage + ":" + state.lang) : "";
      state = j;
      var newKey = j.flow_state + ":" + j.stage + ":" + j.lang;
      render(prevKey !== newKey);
    }).catch(function () {});
  }
  if (state) { render(true); }
  poll();
  setInterval(poll, 1000);
})();
</script>
</body>
</html>
"""


def render_index_html(token: str, lang: str = "zh", initial_snapshot: Optional[Dict[str, Any]] = None) -> str:
    boot = {
        "token": token,
        "initial": initial_snapshot,
        "lang": lang if lang in ("zh", "en") else "zh",
        "expected_size": EXPECT_SIZE,
        "expected_sha256": EXPECT_SHA256,
        "ai_prompt": AI_PROMPT_COPY_ZH,
        "ai_prompt_en": AI_PROMPT_COPY_EN,
        "udev_rule_line": UDEV_RULE_LINE,
        "udev_install_cmd": UDEV_INSTALL_CMD,
    }
    boot_js = json.dumps(boot, ensure_ascii=False).replace("</", "<\\/")
    return (INDEX_HTML_TEMPLATE
            .replace("__RESCUE_TOKEN__", token)
            .replace("__BOOT_CONFIG__", boot_js))


# ---------------------------------------------------------------------------
# localhost 网页控制台（标准库 ThreadingHTTPServer，仅绑 127.0.0.1）
# ---------------------------------------------------------------------------

MAX_POST_BODY = 64 * 1024  # 64 KiB


class RescueHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: Tuple[str, int], handler_cls: Any, *, flow: Any,
                 token: str, lang: str = "zh", preview_mode: bool = False,
                 preview_state: Optional[str] = None) -> None:
        self.flow = flow
        self.token = token
        self.lang = lang
        self.preview_mode = bool(preview_mode)
        self.preview_state = preview_state
        super().__init__(server_address, handler_cls)


class RescueRequestHandler(BaseHTTPRequestHandler):
    server_version = "M1Rescue/" + TOOL_VERSION
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:
        # 安静模式：不向终端刷每个轮询请求
        pass

    def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        # 绝不发送 Access-Control-Allow-Origin
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _send_json(self, obj: Any, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, "application/json; charset=utf-8", body)

    def _host_ok(self) -> bool:
        raw = (self.headers.get("Host") or "").strip()
        if not raw or raw.startswith("["):
            return False
        hostname = raw.split(":", 1)[0].strip().lower()
        return hostname in ("127.0.0.1", "localhost")

    def _token_ok(self) -> bool:
        got = (self.headers.get("X-Rescue-Token") or "").encode("utf-8", "surrogatepass")
        want = str(self.server.token).encode("utf-8")
        if not got:
            return False
        try:
            return hmac.compare_digest(got, want)
        except Exception:
            return False

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        port = int(self.server.server_address[1])
        allowed = ("http://127.0.0.1:%d" % port, "http://localhost:%d" % port)
        return origin in allowed

    def do_GET(self) -> None:
        if not self._host_ok():
            self.close_connection = True
            self._send_json({"ok": False, "error_key": "forbidden_host"}, status=403)
            return
        path = urlsplit(self.path or "/").path
        if path == "/":
            html = render_index_html(self.server.token, getattr(self.server, "lang", "zh"), getattr(self.server, "initial_snapshot", None))
            self._send_bytes(200, "text/html; charset=utf-8", html.encode("utf-8"))
            return
        if path == "/api/status":
            try:
                snap = self.server.flow.snapshot()
            except Exception as e:
                self._send_json({"ok": False, "error_key": "snapshot_error", "error": str(e)}, status=500)
                return
            self._send_json(snap, status=200)
            return
        if path in ("/help/setup-guide", "/help/windows-setup"):
            self._send_bytes(200, "text/html; charset=utf-8", SETUP_GUIDE_ZH_HTML.encode("utf-8"))
            return
        self._send_json({"ok": False, "error_key": "not_found"}, status=404)

    def do_OPTIONS(self) -> None:
        self.close_connection = True
        self._send_json({"ok": False, "error_key": "cors_not_allowed"}, status=403)

    def do_POST(self) -> None:
        if not self._host_ok():
            self.close_connection = True
            self._send_json({"ok": False, "error_key": "forbidden_host"}, status=403)
            return
        path = urlsplit(self.path or "/").path
        if path != "/api/action":
            self._send_json({"ok": False, "error_key": "not_found"}, status=404)
            return
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site == "cross-site":
            self._send_json({"ok": False, "error_key": "cross_site_blocked"}, status=403)
            return
        if not self._token_ok():
            self._send_json({"ok": False, "error_key": "bad_or_missing_token"}, status=403)
            return
        if not self._origin_ok():
            self._send_json({"ok": False, "error_key": "bad_origin"}, status=403)
            return
        ctype = (self.headers.get("Content-Type") or "").strip().lower()
        if not ctype.startswith("application/json"):
            self._send_json({"ok": False, "error_key": "content_type_must_be_json"}, status=415)
            return
        try:
            clen = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            self._send_json({"ok": False, "error_key": "bad_content_length"}, status=400)
            return
        if clen < 0:
            self._send_json({"ok": False, "error_key": "bad_content_length"}, status=400)
            return
        if clen > MAX_POST_BODY:
            self.close_connection = True
            self._send_json({"ok": False, "error_key": "body_too_large"}, status=413)
            return
        raw = self.rfile.read(clen) if clen > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json({"ok": False, "error_key": "invalid_json_body"}, status=400)
            return
        if not isinstance(body, dict):
            self._send_json({"ok": False, "error_key": "json_object_required"}, status=400)
            return

        flow = self.server.flow
        action = body.get("action")

        if self.server.preview_mode:
            # 预览模式：绝不触发任何后台动作、绝不 import pyusb / 枚举 USB；set_lang 正常切换语言
            if action == "set_lang":
                self._send_json(flow.set_lang(body.get("lang")), status=200)
            else:
                self._send_json(flow.snapshot(), status=200)
            return

        if action == "start_flow":
            fw = body.get("firmware")
            if fw is not None and not isinstance(fw, str):
                self._send_json({"ok": False, "error_key": "firmware_must_be_string"}, status=400)
                return
            ok = flow.start_flow_background(fw)
            self._send_json(flow.snapshot(), status=200 if ok else 409)
            return

        if action == "continue_after_reboot":
            with flow._lock:
                if flow.flow_state != "await_reboot":
                    self._send_json(flow.snapshot(), status=409)
                    return
            flow.continue_after_reboot(body.get("confirmed", True))
            self._send_json(flow.snapshot(), status=200)
            return

        if action == "confirm_flash":
            ok = flow.confirm_flash(body.get("confirm_token"), body.get("confirm_write"))
            self._send_json(flow.snapshot(), status=200 if ok else 409)
            return

        if action == "manual_poweroff_done":
            with flow._lock:
                if flow.flow_state != "stalled_check_power":
                    self._send_json(flow.snapshot(), status=409)
                    return
            ok = flow.manual_poweroff_done()
            self._send_json(flow.snapshot(), status=200 if ok else 409)
            return

        if action == "set_lang":
            lang = body.get("lang")
            if lang in ("zh", "en"):
                with flow._lock:
                    flow.lang = lang
            self._send_json(flow.snapshot(), status=200)
            return

        if action == "cancel":
            ok = flow.cancel()
            self._send_json(flow.snapshot(), status=200 if ok else 409)
            return

        self._send_json({"ok": False, "error_key": "unknown_action"}, status=400)


def create_rescue_server(port: int = 18633, flow: Any = None, lang: str = "zh",
                         preview_state: Optional[str] = None,
                         token: Optional[str] = None,
                         preview_platform: Optional[str] = None) -> Tuple[RescueHTTPServer, str]:
    """创建绑定在 127.0.0.1 的服务实例（供 cmd_serve 与离线测试复用）。

    端口被占用（OSError）时自动回退 ("127.0.0.1", 0) 由系统分配空闲端口。
    """
    if preview_state is not None:
        target = _PreviewHolder(preview_state, lang, preview_platform)
        is_preview = True
    else:
        target = flow if flow is not None else RescueFlow(lang=lang)
        is_preview = False
    tok = token or secrets.token_urlsafe(32)
    try:
        httpd = RescueHTTPServer(("127.0.0.1", int(port)), RescueRequestHandler, flow=target,
                                 token=tok, lang=lang, preview_mode=is_preview,
                                 preview_state=preview_state)
    except OSError:
        httpd = RescueHTTPServer(("127.0.0.1", 0), RescueRequestHandler, flow=target,
                                 token=tok, lang=lang, preview_mode=is_preview,
                                 preview_state=preview_state)
    try:
        httpd.initial_snapshot = target.snapshot()
    except Exception:
        httpd.initial_snapshot = None
    return httpd, tok


def _try_copy_clipboard(text: str) -> bool:
    """尽力把短网址复制到系统剪贴板：列表参数调用、绝不 shell=True、失败静默返回 False。"""
    try:
        sysname = platform.system()
        if sysname == "Windows":
            candidates = [["clip"]]
        elif sysname == "Darwin":
            candidates = [["pbcopy"]]
        else:
            if not os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY"):
                return False
            candidates = [["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"]]
        start = time.monotonic()
        payload = text.encode("utf-8")
        for cmd in candidates:
            if time.monotonic() - start > 1.0:
                break
            if shutil.which(cmd[0]) is None:
                continue
            try:
                proc = subprocess.run(cmd, input=payload, timeout=3,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if proc.returncode == 0:
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def _open_browser_safe(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception:
        pass


def _print_serve_banner(url: str, lang: str, no_browser: bool, copied: bool, preview_state: Optional[str]) -> None:
    line = "=" * 66
    print("")
    print(line)
    print("  小蚁 M1 USB 救砖网页控制台  |  Yi M1 USB Rescue Web Console")
    print(line)
    print("  请用浏览器打开下面这个短网址 / Open this short URL in your browser:")
    print("")
    print("  " + line)
    print("      " + url)
    print("  " + line)
    print("")
    if no_browser:
        print("  ① 已指定 --no-browser，未自动弹出浏览器。请手动复制上面的网址到浏览器地址栏回车。")
        print("     (--no-browser set. Paste the URL above into your browser address bar.)")
    else:
        print("  ① 浏览器会在约 0.8 秒后自动打开上面的页面。")
        print("     The browser will open automatically in ~0.8 seconds.")
    print("  ② 如果浏览器没有自动弹出：请复制上面的网址，粘贴到 Chrome / Edge / Firefox / Safari 任意现代浏览器地址栏回车。")
    print("     If it does not pop up, copy & paste the URL into Chrome / Edge / Firefox / Safari.")
    if copied:
        print("  ③ 短网址已尽力复制到系统剪贴板，你可以直接在浏览器地址栏 Ctrl+V 粘贴。")
        print("     Short URL copied to your clipboard (paste with Ctrl+V).")
    else:
        print("  ③ 未能自动写入剪贴板（不影响使用），请手动选中上面的短网址复制。")
        print("     Clipboard copy unavailable here (no problem) — select and copy the URL manually.")
    if preview_state:
        print("  [预览模式 / PREVIEW MODE] 当前状态 = %s：只展示固定演示界面，绝不连接或写入相机。" % preview_state)
    print("")
    print("  " + tr(lang, "terminal_keep_open"))
    print("  " + tr("zh", "terminal_keep_open"))
    print("  " + STRINGS["en"]["terminal_keep_open_en"])
    print(line)
    print("")


def cmd_serve(args: argparse.Namespace) -> int:
    _configure_stdio()
    lang = getattr(args, "lang", None) or detect_system_lang()
    preview_state = getattr(args, "preview_state", None)
    if preview_state is not None and preview_state not in ("ready", "progress", "writing", "success", "error"):
        print("无效的 --preview-state：%r" % preview_state)
        return EXIT_USAGE
    host = getattr(args, "host", "127.0.0.1") or "127.0.0.1"
    if host != "127.0.0.1":
        print("安全限制：本网页控制台只允许绑定 127.0.0.1（收到 --host=%r，已拒绝）。" % host)
        return EXIT_USAGE
    port = getattr(args, "port", None)
    port = 18633 if port is None else int(port)
    no_browser = bool(getattr(args, "no_browser", False))

    if os.name == "nt":
        try:
            sys.stdout.write("\033]0;小蚁 M1 救砖后台服务 - 请勿关闭 / Yi M1 Rescue Server\007")
            sys.stdout.flush()
        except Exception:
            pass

    # 预览模式绝不构造会碰硬件的流程，也不 import pyusb
    flow_obj = None if preview_state else RescueFlow(lang=lang)
    preview_platform = getattr(args, "preview_platform", None) or None
    httpd, _tok = create_rescue_server(port=port, flow=flow_obj, lang=lang, preview_state=preview_state,
                                       preview_platform=preview_platform)
    actual_port = int(httpd.server_address[1])
    url = "http://127.0.0.1:%d/" % actual_port

    copied = _try_copy_clipboard(url)
    _print_serve_banner(url, lang, no_browser, copied, preview_state)

    timer: Optional[threading.Timer] = None
    if not no_browser:
        timer = threading.Timer(0.8, _open_browser_safe, args=(url,))
        timer.daemon = True
        timer.start()

    worker = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2},
                              name="m1-rescue-http", daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            worker.join(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass
        try:
            httpd.shutdown()
        except Exception:
            pass
        try:
            httpd.server_close()
        except Exception:
            pass
        worker.join(timeout=5)
    print("")
    print("救砖网页服务已干净退出（shutdown + server_close 完成）。若写入阶段曾进行，请确认相机已正常关机再拔线。")
    print("Rescue web server stopped cleanly. Never close the terminal during flash writing.")
    return EXIT_OK


# ---------------------------------------------------------------------------
# 命令行入口（子命令与参数名全英文稳定；--lang / --json 通用；默认进 serve，--cli 进 wizard）
# ---------------------------------------------------------------------------

def _configure_stdio() -> None:
    """Windows 控制台默认 GBK/cp936：统一成 UTF-8，避免中文路径与 ✓/⚠️ 文案编码报错。"""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _add_sub_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--lang", dest="sub_lang", choices=["zh", "en"], default=None,
                   help="界面与提示语言：zh 中文 / en English（默认跟随 --lang 或系统语言）")
    p.add_argument("--json", action="store_true", default=False,
                   help="输出机器可读 JSON（含 ok / exit_code / error_key 等英文字段）；退出码不变")


def build_parser() -> argparse.ArgumentParser:
    epilog = EXIT_CODE_EPILOG + "\n安全守门是硬编码的：命令行参数无法绕过白名单、固件校验、末包授权或整包写出。"
    ap = argparse.ArgumentParser(
        prog=TOOL_NAME,
        description=(
            "小蚁 M1（Xacti 296b:0001『XACTI DSC (for BOOT)』）USB 救砖工具 v%s。\n"
            "默认不带子命令时启动本机网页控制台（http://127.0.0.1:18633/ ，只绑 127.0.0.1）；\n"
            "加 --cli 进入终端分步打卡向导（等价于 wizard 子命令）。\n"
            "兼容旧子命令：doctor / selftest / probe / rehearse / flash / bundle。" % TOOL_VERSION
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=epilog,
    )
    ap.add_argument("--version", action="version", version="%(prog)s " + TOOL_VERSION)
    ap.add_argument("--lang", dest="lang", choices=["zh", "en"], default=None,
                    help="全局语言选择（也可放在子命令后面）：zh 中文 / en English")
    ap.add_argument("--cli", action="store_true", default=False,
                    help="不带子命令时进入终端分步打卡向导（wizard），而不是默认的网页 serve")
    sub = ap.add_subparsers(dest="command", metavar="<command>")
    sub.required = False

    p = sub.add_parser(
        "doctor",
        help="环境自检（不向设备发数据、不 claim；设备不在也返回 0）",
        description=(
            "环境自检：Python / pyusb / libusb 后端 / 设备 296b:0001 只读枚举与权限提示。\n"
            "【会不会向设备发数据】不会：不发送 hostcomm 帧、不 claim 接口。设备不在是正常状态，仍返回 0。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXIT_CODE_EPILOG,
    )
    _add_sub_common(p)
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser(
        "selftest",
        help="守门与帧构造离线自检（完全不碰设备、不 import pyusb）",
        description="纯内存假设备自检：守门白名单、per-mode 收窄、末包一次性授权、sum16/长度、单次 dev.write 等。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXIT_CODE_EPILOG,
    )
    _add_sub_common(p)
    p.set_defaults(func=cmd_selftest)

    p = sub.add_parser(
        "probe",
        help="只读探测：cmd 4/0x1A + cmd 1/0x20（profile=probe，只发只读帧）",
        description="只读探测 BOOT 版本与 RAM 密钥回读；profile='probe' 硬守门禁止解锁/首包/续包/末包。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXIT_CODE_EPILOG,
    )
    _add_sub_common(p)
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser(
        "rehearse",
        help="无写盘演练：第 1–5 步（只写 RAM，绝不发 0x03 末包）",
        description=(
            "无写盘演练：探针 → 解锁 → 回读 → 首包 → 713 个 0x02 续包，全部只碰 RAM。\n"
            "profile='rehearse' 硬守门拒绝一切首字节 0x03 帧。做完请手动断电重进 BOOT。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXIT_CODE_EPILOG,
    )
    p.add_argument("--firmware", default=None,
                   help="官方 3.2-cn firmware.bin 或 3.2-cn.zip 路径（可选；不给则自动在常见目录查找）")
    p.add_argument("--frames", type=int, default=TOTAL_CONT,
                   help="发送前 N 个 0x02 续包（0..%d，默认 %d = 完整演练）" % (TOTAL_CONT, TOTAL_CONT))
    p.add_argument("--dry-run", action="store_true", help="只校验固件与守门自检，不碰设备")
    _add_sub_common(p)
    p.set_defaults(func=cmd_rehearse)

    p = sub.add_parser(
        "flash",
        help="正式写 MAIN：第 1–6 步（没有 --confirm-write 退出码 2 拒绝且不碰设备）",
        description=(
            "正式写 MAIN 闪存（不可逆）。没有 --confirm-write 时直接以退出码 2 拒绝，不枚举/不打开/不发字节。\n"
            "末包收到裸 0x06 只表示 CheckFirm 通过、TransFirm 已开始写 MAIN；本 CLI 随后返回 0，"
            "请继续等设备自关、USB 断开（如需自动等掉线判成功请用网页或 wizard 向导）。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXIT_CODE_EPILOG,
    )
    p.add_argument("--firmware", default=None,
                   help="官方 3.2-cn firmware.bin 或 3.2-cn.zip 路径（可选；不给则自动查找）")
    p.add_argument("--confirm-write", action="store_true",
                   help="明确确认写 MAIN（真正执行的唯一开关）；缺它退出码 2 且不碰设备")
    p.add_argument("--dry-run", action="store_true",
                   help="配合 --confirm-write：只做固件校验、写授权与守门自检，不碰设备")
    _add_sub_common(p)
    p.set_defaults(func=cmd_flash)

    p = sub.add_parser(
        "bundle",
        help="结构化状态报告（只读；--ai 只把报告发给模型打印建议，不执行）",
        description="输出人类可读摘要与 JSON 报告；加 --ai 时调用 OpenAI 兼容接口仅打印文字建议。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXIT_CODE_EPILOG,
    )
    p.add_argument("--ai", action="store_true", help="把 bundle 发给模型接口，只打印建议、绝不执行")
    p.add_argument("--api-base", default=None, help="OpenAI 兼容 API 基址")
    p.add_argument("--api-key", default=None, help="API key（优先 --api-key 或环境变量，不写进运行记录）")
    p.add_argument("--model", default=None, help="模型名")
    p.add_argument("--timeout", type=int, default=60, help="模型接口超时秒数（默认 60）")
    _add_sub_common(p)
    p.set_defaults(func=cmd_bundle)

    p = sub.add_parser(
        "wizard",
        help="终端分步打卡交互向导（与网页共用 RescueFlow 状态机）",
        description="按 1–7 步打卡推进：自检/固件 → 只读探测 → 演练 → 人工断电重进 BOOT → 人类确认 → 写 MAIN → 等掉线。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXIT_CODE_EPILOG,
    )
    p.add_argument("--firmware", default=None, help="官方固件或 zip 路径（可选，默认自动查找）")
    _add_sub_common(p)
    p.set_defaults(func=cmd_wizard)

    p = sub.add_parser(
        "serve",
        help="本机网页控制台（固定只绑 127.0.0.1；默认入口）",
        description=(
            "启动 localhost 网页控制台：只绑 127.0.0.1，带 Host/Origin/自定义 token 头防 CSRF 与 DNS rebinding。\n"
            "终端打印短网址并自动尝试打开浏览器；黑色终端窗口请最小化保留、千万不要关闭！"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXIT_CODE_EPILOG,
    )
    p.add_argument("--port", type=int, default=18633, help="监听端口（默认 18633；被占用自动换系统空闲端口；0 表示随机）")
    p.add_argument("--no-browser", action="store_true", help="不自动调用浏览器打开网页")
    p.add_argument("--host", default="127.0.0.1", help="仅允许 127.0.0.1（传其它地址会被拒绝）")
    p.add_argument("--preview-state", choices=["ready", "progress", "writing", "success", "error"], default=None,
                   help="纯前端演示预览（不 import pyusb、不碰设备）：ready/progress/writing/success/error")
    p.add_argument("--preview-platform", choices=["Linux", "Windows", "Darwin"], default=None,
                   help="仅配合 --preview-state：预览指定平台的顶部提示横幅排版，不影响真实设备检测")
    _add_sub_common(p)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser(
        "ai",
        help="AI-2 多轮对话助手（白名单只读工具 + 人工确认；flash 永不开放给 AI）",
        description=(
            "多轮 OpenAI 兼容对话助手。AI 只能申请 doctor / probe / bundle / rehearse 四个白名单工具，"
            "每次必须人类输入 y 才执行；flash 不在工具表内，结构上不可由 AI 调用。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXIT_CODE_EPILOG,
    )
    p.add_argument("--api-base", default=None, help="OpenAI 兼容 API 基址（优先级最高）")
    p.add_argument("--api-key", default=None, help="API key（不会写入配置文件）")
    p.add_argument("--model", default=None, help="模型名")
    p.add_argument("--timeout", type=float, default=90, help="单次请求超时秒数（默认 90）")
    p.add_argument("--max-turns", type=int, default=12, help="最大对话轮数（默认 12）")
    p.add_argument("--save-config", action="store_true",
                   help="把非敏感的 api_base / model 原子写入本地配置（权限 0600），绝不保存 key")
    p.add_argument("--config", default=None, help="自定义配置文件路径（默认在 state_dir()/ai_config.json）")
    _add_sub_common(p)
    p.set_defaults(func=cmd_ai)
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    lang = (getattr(args, "sub_lang", None) or getattr(args, "lang", None) or detect_system_lang())
    args.lang = lang if lang in ("zh", "en") else "en"
    args._raw_argv = list(argv) if argv is not None else list(sys.argv[1:])
    try:
        if getattr(args, "command", None) is None:
            if getattr(args, "cli", False):
                return int(cmd_wizard(args))
            return int(cmd_serve(args))
        return int(args.func(args))
    except GuardError as e:
        print("守门拒绝：%s" % redact_secrets(str(e)))
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "exit_code": EXIT_USAGE, "error_key": "guard_rejected",
                              "lang": args.lang, "detail": redact_secrets(str(e))}, ensure_ascii=False))
        return EXIT_USAGE
    except FirmwareError as e:
        print("固件校验拒绝：%s" % redact_secrets(str(e)))
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "exit_code": EXIT_USAGE, "error_key": "fw_invalid",
                              "lang": args.lang, "detail": redact_secrets(str(e))}, ensure_ascii=False))
        return EXIT_USAGE
    except KeyboardInterrupt:
        print("")
        print("已中断（Ctrl+C）。若正在传输中，设备状态未知：不要再发送任何帧，手动断电重启。")
        print("Interrupted (Ctrl+C). If transfer was in progress, do not send any more frames; power-cycle manually.")
        return EXIT_FAIL
    except Exception as e:
        print("未预期的错误：%s" % redact_secrets(_format_exc(e)))
        if not getattr(args, "json", False):
            traceback.print_exc()
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "exit_code": EXIT_FAIL, "error_key": "internal_error",
                              "lang": args.lang, "detail": redact_secrets(_format_exc(e))}, ensure_ascii=False))
        return EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
