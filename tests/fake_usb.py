# -*- coding: utf-8 -*-
"""纯内存可编程假 USB 后端与假设备（绝不 import 真实 pyusb 后端、绝不碰硬件）。

用法：
    import fake_usb
    with fake_usb.patch_m1_usb(m1, devices=[dev]) as fake_env:
        ...  # m1 内部 import usb / load_backend / open_rescue_device 全部走假模块
"""
import contextlib
import hashlib
import os
import struct
import sys
import tempfile
import types
from collections import deque
from pathlib import Path
from unittest import mock

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


def sum16(data):
    return sum(data) & 0xFFFF


def reply_frame(payload, seq=0):
    payload = bytes(payload)
    return b"\x03" + bytes([seq & 0xFF]) + struct.pack("<H", len(payload)) + payload + struct.pack("<H", sum16(payload))


VER_REPLY = reply_frame(b"Ver-BOOTa\x00")
READBACK_UNLOCKED_REPLY = reply_frame(b"\xBE\xBE\xED\x0F")
READBACK_LOCKED_REPLY = reply_frame(b"\x00\x00\x00\x00")


def make_test_fw(seed=b"builder1-test-fw"):
    """构造确定性的 11,704,832 字节测试固件（非官方字节；配合临时 patch EXPECT_SHA256 测正例）。"""
    size = 11704832
    data = bytearray(hashlib.shake_256(seed).digest(size))
    hdr = b"LENGTH=7370752 C59Y1 VER=M1CN DVR=Ver1.42 SUM=937552776 ND1 IPL PTBL\r\n"
    data[:len(hdr)] = hdr
    return bytes(data)


def reset_guard_globals(m1):
    m1._AUTH_ISSUED = False
    m1._final_state["sent"] = False


@contextlib.contextmanager
def clean_guard_state(m1, fw_sha256=None):
    """重置模块全局写授权/末包封印与可选 EXPECT_SHA256，退出时恢复原值。"""
    old_a = m1._AUTH_ISSUED
    old_s = m1._final_state["sent"]
    old_sha = m1.EXPECT_SHA256
    m1._AUTH_ISSUED = False
    m1._final_state["sent"] = False
    if fw_sha256 is not None:
        m1.EXPECT_SHA256 = fw_sha256
    try:
        yield
    finally:
        m1._AUTH_ISSUED = old_a
        m1._final_state["sent"] = old_s
        m1.EXPECT_SHA256 = old_sha


class FakeEndpoint:
    def __init__(self, addr, attr=2, max_packet=512, interval=0):
        self.bEndpointAddress = addr
        self.bmAttributes = attr
        self.wMaxPacketSize = max_packet
        self.bInterval = interval


class FakeInterface:
    def __init__(self, eps):
        self.bInterfaceNumber = 0
        self.bAlternateSetting = 0
        self.bNumEndpoints = len(eps)
        self.bInterfaceClass = 0xFF
        self.bInterfaceSubClass = 0xFF
        self.bInterfaceProtocol = 0
        self._eps = list(eps)

    def __iter__(self):
        return iter(self._eps)


class FakeConfig:
    def __init__(self, intfs):
        self.bConfigurationValue = 1
        self.bNumInterfaces = len(intfs)
        self._intfs = list(intfs)

    def __iter__(self):
        return iter(self._intfs)


class FakeDevice:
    """可编程假设备：记录 write 的 (endpoint, bytes)，read 从脚本化 rx 队列取字节或抛异常。"""

    def __init__(self, on_out=None, auto_reply=True, bus=1, address=7):
        self.idVendor = 0x296B
        self.idProduct = 0x0001
        self.bus = bus
        self.address = address
        self.speed = 3
        self.bLength = 18
        self.bcdUSB = 0x0200
        self.bDeviceClass = 0xFF
        self.bDeviceSubClass = 0
        self.bDeviceProtocol = 0
        self.bMaxPacketSize0 = 64
        self.bcdDevice = 0x0100
        self.bNumConfigurations = 1
        self.iManufacturer = 1
        self.iProduct = 2
        self.iSerialNumber = 0
        self._ctx = None

        self.write_calls = []            # List[Tuple[int, bytes]] —— 每次 dev.write 恰好一条记录
        self.write_timeouts = []         # 对应每次 write 的 timeout
        self.read_calls = []            # List[Tuple[int, int, Optional[int]]]
        self.claim_calls = []
        self.release_calls = []
        self.dispose_calls = []
        self.detach_calls = []
        self.set_config_calls = []
        self.ctrl_calls = []
        self.rx_script = deque()
        self.on_out = on_out             # Callable[[FakeDevice, int, bytes], Optional[Iterable]]
        self.auto_reply = auto_reply
        self.unlocked = False
        self.final_reply = b"\x06"
        self.ver_reply = VER_REPLY
        self.fail_write_predicate = None  # Optional[Callable[[int, bytes], Optional[BaseException]]]
        self.claim_error = None
        self.not_configured_once = False
        self._cfg = FakeConfig([FakeInterface([
            FakeEndpoint(0x01, 0x02, 512), FakeEndpoint(0x82, 0x02, 512)])])

    @property
    def write_count(self):
        return len(self.write_calls)

    @property
    def ep_out_writes(self):
        return [data for ep, data in self.write_calls if ep == 0x01]

    def push_rx(self, *items):
        for it in items:
            self.rx_script.append(it)

    def _default_respond(self, ep, data):
        if ep != 0x01:
            return
        if data == b"\x06":
            return  # 裸 0x06 收尾不产生新应答
        if not data:
            return
        b0 = data[0]
        if b0 == 0x1B and len(data) >= 6:
            cmd, sub = data[4], data[5]
            if (cmd, sub) == (0x04, 0x1A):
                self.push_rx(self.ver_reply)
            elif (cmd, sub) == (0x01, 0x20):
                self.push_rx(READBACK_UNLOCKED_REPLY if self.unlocked else READBACK_LOCKED_REPLY)
            elif (cmd, sub) == (0x00, 0x20):
                self.unlocked = True
                self.push_rx(b"\x06")
            elif (cmd, sub) == (0x03, 0x1D):
                self.push_rx(b"\x06")
        elif b0 == 0x02:
            self.push_rx(b"\x06")
        elif b0 == 0x03:
            self.push_rx(self.final_reply)

    def write(self, endpoint, data, timeout=None):
        raw = bytes(data)
        ep = int(endpoint)
        self.write_calls.append((ep, raw))
        self.write_timeouts.append(timeout)
        if self.fail_write_predicate is not None:
            exc = self.fail_write_predicate(ep, raw)
            if exc is not None:
                raise exc
        if self.on_out is not None:
            produced = self.on_out(self, ep, raw)
            if produced is not None:
                # 显式返回列表（含空列表 [] 表示故意不应答以触发超时）：不回落默认应答
                for item in produced:
                    self.rx_script.append(item)
            elif self.auto_reply:
                self._default_respond(ep, raw)
        elif self.auto_reply:
            self._default_respond(ep, raw)
        return len(raw)

    def read(self, endpoint, length, timeout=None):
        self.read_calls.append((int(endpoint), int(length), timeout))
        if self.rx_script:
            item = self.rx_script.popleft()
            if callable(item):
                item = item()
            if isinstance(item, BaseException):
                raise item
            return bytes(item)
        # 未排队的读一律超时，绝不阻塞测试
        import usb.core as _uc
        raise _uc.USBTimeoutError("[Errno 110] Operation timed out (usb bulk read timeout)")

    # pyusb Device 接口（供 open_rescue_device 调用）
    def get_active_configuration(self):
        if self.not_configured_once:
            self.not_configured_once = False
            import usb.core as _uc
            raise _uc.USBError("Configuration not set")
        return self._cfg

    def set_configuration(self, value=1):
        self.set_config_calls.append(value)

    def ctrl_transfer(self, bmRequestType, bRequest, wValue=0, wIndex=0, data_or_wLength=None, timeout=None):
        self.ctrl_calls.append((bmRequestType, bRequest, wValue, wIndex))
        return b"" if data_or_wLength is not None else 0

    def reset(self):
        pass


def build_fake_modules(devices=None, backend="default", find_error=None):
    """构造假的 usb / usb.core / usb.util / usb.backend.libusb1 / libusb_package 模块字典与控制器。"""
    # 类名恰好为 USBError / USBTimeoutError，兼容 _format_exc 与超时字样判断
    class USBError(Exception):
        def __init__(self, message="", errno=None, *args):
            super().__init__(message)
            self.errno = errno

    class USBTimeoutError(USBError):
        def __init__(self, message="[Errno 110] Operation timed out (usb timeout)", errno=110):
            super().__init__(message, errno)

    mod_usb = types.ModuleType("usb")
    mod_usb.__path__ = []
    mod_usb.__version__ = "1.3.1-fake"

    mod_core = types.ModuleType("usb.core")
    mod_core.USBError = USBError
    mod_core.USBTimeoutError = USBTimeoutError
    mod_core.USBErrorNoBackend = type("USBErrorNoBackend", (USBError,), {})

    mod_util = types.ModuleType("usb.util")
    mod_backend = types.ModuleType("usb.backend")
    mod_backend.__path__ = []
    mod_libusb1 = types.ModuleType("usb.backend.libusb1")
    mod_libpkg = types.ModuleType("libusb_package")

    state = {
        "devices": list(devices) if devices is not None else [],
        "backend": (object() if backend == "default" else backend),
        "find_error": find_error,
        "find_calls": [],
        "get_backend_calls": 0,
    }

    def _find(*args, **kwargs):
        state["find_calls"].append(kwargs)
        if state["find_error"] is not None:
            raise state["find_error"]
        vid = kwargs.get("idVendor")
        pid = kwargs.get("idProduct")
        matches = [d for d in state["devices"]
                   if (vid is None or d.idVendor == vid) and (pid is None or d.idProduct == pid)]
        if kwargs.get("find_all"):
            return list(matches)
        return matches[0] if matches else None

    def _get_backend(*args, **kwargs):
        state["get_backend_calls"] += 1
        return state["backend"]

    def _claim_interface(dev, interface):
        if dev.claim_error is not None:
            raise dev.claim_error
        dev.claim_calls.append(interface)
        return None

    def _release_interface(dev, interface):
        dev.release_calls.append(interface)

    def _detach_kernel_driver(dev, interface):
        dev.detach_calls.append(interface)

    def _dispose_resources(dev):
        dev.dispose_calls.append(True)

    def _get_string(dev, index, langid=None):
        if index == dev.iManufacturer:
            return "XACTI"
        if index == dev.iProduct:
            return "DSC (for BOOT)"
        return ""

    mod_core.find = _find
    mod_usb.core = mod_core
    mod_usb.util = mod_util
    mod_usb.backend = mod_backend
    mod_backend.libusb1 = mod_libusb1
    mod_libusb1.get_backend = _get_backend
    mod_libpkg.get_libusb1_backend = lambda: None  # 不加载真实 libusb
    mod_libpkg.__version__ = "0.0-fake"

    for m in (mod_usb, mod_core, mod_util, mod_backend, mod_libusb1):
        m.__package__ = m.__name__
    mod_libusb1.__package__ = "usb.backend"
    mod_util.release_interface = _release_interface
    mod_util.claim_interface = _claim_interface
    mod_util.detach_kernel_driver = _detach_kernel_driver
    mod_util.dispose_resources = _dispose_resources
    mod_util.get_string = _get_string

    modules = {
        "usb": mod_usb,
        "usb.core": mod_core,
        "usb.util": mod_util,
        "usb.backend": mod_backend,
        "usb.backend.libusb1": mod_libusb1,
        "libusb_package": mod_libpkg,
    }
    state["USBError"] = USBError
    state["USBTimeoutError"] = USBTimeoutError
    state["modules"] = modules
    return state


@contextlib.contextmanager
def patch_m1_usb(m1, devices=None, backend="default", find_error=None, temp_state=True, extra_patches=None):
    """把假 usb 模块注入 sys.modules，并隔离 state_dir 与 /dev/bus/usb 权限探测。

    如果系统真实安装了 pyusb，mock.patch.dict(sys.modules, ...) 也会临时替换它，确保绝不触碰真 USB。
    """
    state = build_fake_modules(devices=devices, backend=backend, find_error=find_error)
    old_state_dir = os.environ.get("YI_M1_RESCUE_STATE_DIR")
    tmpdir = None
    patches = [mock.patch.dict(sys.modules, state["modules"])]
    if temp_state:
        tmpdir = tempfile.TemporaryDirectory(prefix="m1_rescue_fake_state_")
        patches.append(mock.patch.dict(os.environ, {"YI_M1_RESCUE_STATE_DIR": tmpdir.name}))
    patches.append(mock.patch.object(m1, "_linux_permission_check", side_effect=lambda dev: {
        "node": None, "ok": True, "applicable": False, "fake": True,
        "udev_rule_installed": False, "readable": True, "writable": True, "os_open_ok": True,
    }))
    if extra_patches:
        patches.extend(extra_patches)
    stack = contextlib.ExitStack()
    try:
        for p in patches:
            stack.enter_context(p)
        state["state_dir"] = tmpdir.name if tmpdir is not None else os.environ.get("YI_M1_RESCUE_STATE_DIR")
        yield state
    finally:
        stack.close()
        if old_state_dir is None:
            os.environ.pop("YI_M1_RESCUE_STATE_DIR", None)
        else:
            os.environ["YI_M1_RESCUE_STATE_DIR"] = old_state_dir
        if tmpdir is not None:
            tmpdir.cleanup()
