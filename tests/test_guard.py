# -*- coding: utf-8 -*-
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import m1_rescue as m1
import fake_usb


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.fw = fake_usb.make_test_fw(b"guard-fw-seed")
        self.sha = m1.EXPECT_SHA256
        self.ctx = fake_usb.clean_guard_state(m1)
        self.ctx.__enter__()

    def tearDown(self):
        self.ctx.__exit__(None, None, None)

    def _auth_for_fw(self):
        m1.EXPECT_SHA256 = m1.hashlib.sha256(self.fw).hexdigest()
        return m1.authorize_write(True, self.fw)

    def test_frame_packing_exact_hex_and_lengths(self):
        probe = m1.build_cmd_frame(bytes([0x04, 0x1A]))
        self.assertEqual(probe, bytes.fromhex("1b430200041a1e00"))
        unlock = m1.build_cmd_frame(bytes([0x00, 0x20]) + struct.pack("<I", 0x0FEDBEBE))
        self.assertEqual(unlock, bytes.fromhex("1b4306000020bebeed0f9802"))
        readback = m1.build_cmd_frame(bytes([0x01, 0x20]))
        self.assertEqual(readback.hex(), "1b43020001202100")

        first = m1.build_cmd_frame(bytes([0x03, 0x1D]) + self.fw[0:0x4000])
        self.assertEqual(first[:6].hex(), "1b430240031d")
        self.assertEqual(len(first), 0x4002 + 6)
        self.assertEqual(len(first), 16392)
        self.assertEqual(first[4:-2], b"\x03\x1d" + self.fw[:0x4000])
        self.assertEqual(struct.unpack_from("<H", first, 2)[0], 0x4002)
        self.assertEqual(m1.guard_frame(first), "command")

        cont = m1.build_cont_frame(0, self.fw[0x4000:0x8000])
        self.assertEqual(len(cont), 16390)
        self.assertEqual(cont[0], 0x02)
        self.assertEqual(cont[4:-2], self.fw[0x4000:0x8000])
        self.assertEqual(m1.guard_frame(cont), "cont")

        tail = self.fw[0xB28000:0xB29A00]
        self.assertEqual(len(tail), 6656)
        final = m1._build_final_frame_raw(0xC9, tail)
        self.assertEqual(final[0], 0x03)
        self.assertEqual(final[1], 0xC9)
        self.assertEqual(len(final), 6662)
        self.assertEqual(final[4:-2], tail)

        # authorize_write 构造出的封存末包同样精确等于固件尾部
        auth = self._auth_for_fw()
        self.assertEqual(auth.frame, final)
        self.assertEqual(auth.seq, 0xC9)
        self.assertEqual(auth.data_len, 6656)

    def test_permanently_forbidden_and_bad_frames_rejected(self):
        for cmd in (0x02, 0x05, 0x06, 0x64, 0x66):
            for sub in (0x00, 0x20, 0x1D, 0x1A):
                fr = m1.build_cmd_frame(bytes([cmd, sub]))
                with self.assertRaises(m1.GuardError, msg="cmd=%02x sub=%02x" % (cmd, sub)):
                    m1.guard_frame(fr)
                with self.assertRaises(m1.GuardError):
                    m1.guard_frame(fr, profile="flash")

        good = bytes.fromhex("1b430200041a1e00")
        # 错误 sum16
        bad_sum = bytearray(good)
        bad_sum[-1] ^= 0x01
        with self.assertRaises(m1.GuardError):
            m1.guard_frame(bytes(bad_sum))
        # 错误 L（改大/改小）
        for bad_l in (1, 3, 0x40, 0x7FFF):
            raw = bytearray(good)
            struct.pack_into("<H", raw, 2, bad_l)
            with self.assertRaises(m1.GuardError):
                m1.guard_frame(bytes(raw))
        # 拆短包 / 拼接尾巴
        with self.assertRaises(m1.GuardError):
            m1.guard_frame(good[:4])
        with self.assertRaises(m1.GuardError):
            m1.guard_frame(good[:6])
        with self.assertRaises(m1.GuardError):
            m1.guard_frame(good + b"\x00")
        # 非 0x1B/0x02/0x03 首字节
        for fb in (0x00, 0x01, 0x06, 0x11, 0x15, 0x1A, 0x43, 0xFF):
            raw = bytes([fb]) + good[1:]
            with self.assertRaises(m1.GuardError):
                m1.guard_frame(raw)
        # 0x1B 但第二字节不是 0x43
        with self.assertRaises(m1.GuardError):
            m1.guard_frame(bytes.fromhex("1b420200041a1e00"))

    def test_guard_bare_byte_only_06(self):
        m1.guard_bare_byte(b"\x06")  # 不抛错
        for b in (b"\x00", b"\x15", b"\x18", b"\x11", b"\x06\x06", b"\x00\x06", b"", b"\xff"):
            with self.assertRaises(m1.GuardError):
                m1.guard_bare_byte(b)

    def test_per_mode_profile_probe(self):
        probe = m1.build_cmd_frame(bytes([0x04, 0x1A]))
        readback = m1.build_cmd_frame(bytes([0x01, 0x20]))
        const112 = m1.build_cmd_frame(bytes([0x01, 0x12]))
        unlock = m1.build_cmd_frame(bytes([0x00, 0x20]) + struct.pack("<I", m1.UNLOCK_MAGIC))
        first = m1.build_cmd_frame(bytes([0x03, 0x1D]) + self.fw[:m1.CHUNK])
        cont = m1.build_cont_frame(0, self.fw[m1.CONT_OFFSET:m1.CONT_OFFSET + m1.CHUNK])
        final = m1._build_final_frame_raw(m1.FINAL_SEQ, self.fw[m1.FINAL_OFFSET:])

        self.assertEqual(m1.guard_frame(probe, profile="probe"), "command")
        self.assertEqual(m1.guard_frame(readback, profile="probe"), "command")
        auth = self._auth_for_fw()
        for bad in (unlock, first, cont, final, const112):
            with self.assertRaises(m1.GuardError):
                m1.guard_frame(bad, auth=auth, profile="probe")
        # profile=None 时 01/12 仍按原全局白名单放行（向后兼容）
        self.assertEqual(m1.guard_frame(const112), "command")

    def test_per_mode_profile_rehearse_and_doctor(self):
        probe = m1.build_cmd_frame(bytes([0x04, 0x1A]))
        readback = m1.build_cmd_frame(bytes([0x01, 0x20]))
        unlock = m1.build_cmd_frame(bytes([0x00, 0x20]) + struct.pack("<I", m1.UNLOCK_MAGIC))
        first = m1.build_cmd_frame(bytes([0x03, 0x1D]) + self.fw[:m1.CHUNK])
        cont = m1.build_cont_frame(0, self.fw[m1.CONT_OFFSET:m1.CONT_OFFSET + m1.CHUNK])
        auth = self._auth_for_fw()

        # rehearse 下首字节 0x03 即使有真 auth 也拒（连守卫核验都不放行）
        with self.assertRaises(m1.GuardError):
            m1.guard_frame(auth.frame, auth=auth, profile="rehearse")
        # rehearse 下其他非首包/续包/探针解锁回读的帧也拒（如 01/12）
        with self.assertRaises(m1.GuardError):
            m1.guard_frame(m1.build_cmd_frame(bytes([0x01, 0x12])), profile="rehearse")
        for ok in (probe, readback, unlock, first, cont):
            m1.guard_frame(ok, profile="rehearse")

        # doctor 全拒（连只读帧、续帧、末包全拒）
        for fr in (probe, readback, unlock, first, cont, auth.frame):
            with self.assertRaises(m1.GuardError):
                m1.guard_frame(fr, auth=auth, profile="doctor")

        # DeviceSession 持有 profile，send/send_final 内部都走 profile 守门
        fake_dev = fake_usb.FakeDevice()
        sess = m1.DeviceSession(fake_dev, None, auth=None, profile="probe")
        sess.send(probe)
        self.assertEqual(len(fake_dev.write_calls), 1)
        with self.assertRaises(m1.GuardError):
            sess.send(unlock)
        self.assertEqual(len(fake_dev.write_calls), 1)
        sess_reh = m1.DeviceSession(fake_dev, None, auth=auth, profile="rehearse")
        with self.assertRaises(m1.GuardError):
            sess_reh.send_final()
        self.assertEqual(len(fake_dev.write_calls), 1)

    def test_write_authorization_strict_and_single_shot(self):
        # 未 confirm_write 拒绝
        with self.assertRaises(m1.GuardError):
            m1.authorize_write(False, self.fw)
        # 固件 SHA-256 不对拒绝（使用真实 EXPECT_SHA256，不 patch）
        self.assertIs(m1._AUTH_ISSUED, False)
        with self.assertRaises(m1.FirmwareError):
            m1.authorize_write(True, self.fw)
        self.assertIs(m1._AUTH_ISSUED, False)

        auth = self._auth_for_fw()
        tail = self.fw[m1.FINAL_OFFSET:m1.FINAL_OFFSET + m1.FINAL_LEN]
        # seq 非 0xC9
        bad_seq = m1._build_final_frame_raw(0xC8, tail)
        with self.assertRaises(m1.GuardError):
            m1.guard_frame(bad_seq, auth=auth)
        # 内容改 1 字节（同时重算正确 sum16，确保是被封存比对拒绝而不是 checksum 拒绝）
        tampered = bytearray(auth.frame)
        tampered[10] ^= 0x01
        struct.pack_into("<H", tampered, len(tampered) - 2, m1.sum16(tampered[4:-2]))
        with self.assertRaises(m1.GuardError):
            m1.guard_frame(bytes(tampered), auth=auth)
        # 同一进程二次签发授权被拒
        with self.assertRaises(m1.GuardError):
            m1.authorize_write(True, self.fw)

        # 发末包：恰好一次整包 dev.write，第二帧被拒
        fake_dev = fake_usb.FakeDevice(auto_reply=False)
        kind = m1.send_frame(fake_dev, auth.frame, auth=auth, profile="flash")
        self.assertEqual(kind, "final")
        self.assertEqual(len(fake_dev.write_calls), 1)
        self.assertEqual(fake_dev.write_calls[0], (m1.EP_OUT, auth.frame))
        with self.assertRaises(m1.GuardError):
            m1.send_frame(fake_dev, auth.frame, auth=auth, profile="flash")
        self.assertEqual(len(fake_dev.write_calls), 1)

        # 即使末包 dev.write 抛异常，进程内封印也已置位，绝不允许重试第二帧
        self.ctx.__exit__(None, None, None)
        self.ctx = fake_usb.clean_guard_state(m1)
        self.ctx.__enter__()
        auth2 = self._auth_for_fw()
        calls = []

        def _boom(ep, data):
            calls.append((ep, data))
            raise IOError("usb write error after partial transfer")

        class _BoomDev:
            def write(self, endpoint, data, timeout=None):
                return _boom(endpoint, bytes(data))

        with self.assertRaises(IOError):
            m1.send_frame(_BoomDev(), auth2.frame, auth=auth2, profile="flash")
        with self.assertRaises(m1.GuardError):
            m1.send_frame(_BoomDev(), auth2.frame, auth=auth2, profile="flash")
        self.assertEqual(len(calls), 1, "write 抛错后绝不允许第二次调用 dev.write")


if __name__ == "__main__":
    unittest.main()
