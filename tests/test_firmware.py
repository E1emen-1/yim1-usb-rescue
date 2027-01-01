# -*- coding: utf-8 -*-
import hashlib
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import m1_rescue as m1
import fake_usb


class FirmwareTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="m1_fw_test_")
        self.dir = Path(self.tmp.name)
        self.old_state_env = os.environ.get("YI_M1_RESCUE_STATE_DIR")
        os.environ["YI_M1_RESCUE_STATE_DIR"] = str(self.dir / "state")
        self.guard_ctx = fake_usb.clean_guard_state(m1)
        self.guard_ctx.__enter__()
        self.fw = fake_usb.make_test_fw(b"firmware-test-good")
        self.good_sha = hashlib.sha256(self.fw).hexdigest()

    def tearDown(self):
        self.guard_ctx.__exit__(None, None, None)
        if self.old_state_env is None:
            os.environ.pop("YI_M1_RESCUE_STATE_DIR", None)
        else:
            os.environ["YI_M1_RESCUE_STATE_DIR"] = self.old_state_env
        self.tmp.cleanup()

    def _write_fw(self, name="firmware.bin", data=None):
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(self.fw if data is None else data)
        return p

    def test_plain_firmware_positive_and_negative(self):
        p = self._write_fw()
        with mock.patch.object(m1, "EXPECT_SHA256", self.good_sha):
            data, info = m1.load_and_validate_firmware(str(p))
            self.assertEqual(data, self.fw)
            self.assertEqual(info["size"], m1.EXPECT_SIZE)
            self.assertEqual(info["sha256"], self.good_sha)
            self.assertIn("FW_HEADER_HINT"[:0] + "LENGTH=", info["header"])
            # 常量本身未被破坏
            self.assertEqual(m1.EXPECT_SIZE, 11704832)

        # 真实 EXPECT_SHA256 对测试伪造固件一律拒绝
        with self.assertRaises(m1.FirmwareError):
            m1.load_and_validate_firmware(str(p))

        # 差 1 字节大小（+1 和 -1）拒绝
        for delta in (-1, 1):
            p_sz = self._write_fw("size_%d.bin" % delta, (self.fw + b"\x00")[:m1.EXPECT_SIZE + delta])
            with self.assertRaises(m1.FirmwareError) as cm:
                m1.load_and_validate_firmware(str(p_sz))
            self.assertIn("大小", str(cm.exception))

        # 正确大小翻 1 个 bit 拒绝（哈希不符）
        flipped = bytearray(self.fw)
        flipped[12345] ^= 0x01
        p_flip = self._write_fw("flipped.bin", bytes(flipped))
        with self.assertRaises(m1.FirmwareError) as cm2:
            m1.load_and_validate_firmware(str(p_flip))
        self.assertIn("SHA-256", str(cm2.exception))

    def test_simulated_3_2_f3_rejected_in_load_and_cli(self):
        f3_bytes = bytearray(self.fw)
        f3_bytes[0:32] = b"LENGTH=7370752 VER=3.2-f3 MODIFIE"
        p_f3 = self._write_fw("f3_firmware.bin", bytes(f3_bytes))
        with self.assertRaises(m1.FirmwareError):
            m1.load_and_validate_firmware(str(p_f3))

        with fake_usb.patch_m1_usb(m1, devices=[fake_usb.FakeDevice()]) as fs:
            dev = fs["devices"][0]
            with mock.patch.object(m1, "open_rescue_device", wraps=m1.open_rescue_device) as m_open:
                code = m1.main(["flash", "--firmware", str(p_f3), "--confirm-write", "--lang", "en"])
                self.assertEqual(code, 2)
                code_zh = m1.main(["flash", "--firmware", str(p_f3), "--confirm-write", "--lang", "zh"])
                self.assertEqual(code_zh, 2)
                self.assertEqual(m_open.call_count, 0)
                self.assertEqual(dev.write_calls, [])
            # 3.2-f3 zip 包也拒绝，且报错明确提到 3.2-f3 与期望 SHA-256
            zf_path = self.dir / "3.2-f3.zip"
            with zipfile.ZipFile(str(zf_path), "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("firmware.bin", bytes(f3_bytes))
            with self.assertRaises(m1.FirmwareError) as cm:
                m1.load_and_validate_firmware(str(zf_path))
            self.assertIn("3.2-f3", str(cm.exception))
            self.assertIn("已拒绝", str(cm.exception))
            self.assertIn(m1.EXPECT_SHA256, str(cm.exception))

    def test_zip_loading_in_memory_no_extraction(self):
        zpath = self.dir / "3.2-cn.zip"
        with zipfile.ZipFile(str(zpath), "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("readme.txt", "official 3.2-cn package")
            zf.writestr("nested/FIRMWARE.BIN", self.fw)
            zf.writestr("nested/decoy_firmware.bin", b"small decoy")

        before_entries = sorted(str(p.relative_to(self.dir)) for p in self.dir.rglob("*"))
        with mock.patch.object(m1, "EXPECT_SHA256", self.good_sha):
            data, info = m1.load_and_validate_firmware(str(zpath))
        self.assertEqual(data, self.fw)
        self.assertEqual(info["entry"], "nested/FIRMWARE.BIN")
        self.assertIn(str(zpath), info["zip_path"])
        # 只读内存解压：磁盘上没有生成 nested/ 目录或新的 firmware.bin 文件
        after_entries = sorted(str(p.relative_to(self.dir)) for p in self.dir.rglob("*"))
        self.assertEqual(before_entries, after_entries)
        self.assertFalse((self.dir / "nested").exists())

        # 无 zip 路径大小预检也正确：条目大小不对时不读内容直接拒绝
        bad_size_zip = self.dir / "bad_size.zip"
        with zipfile.ZipFile(str(bad_size_zip), "w") as zf:
            zf.writestr("firmware.bin", self.fw[:-100])
        with self.assertRaises(m1.FirmwareError):
            m1.load_and_validate_firmware(str(bad_size_zip))

        # 多个同名条目：跳过坏哈希，取第一个通过校验的
        multi_zip = self.dir / "multi.zip"
        with zipfile.ZipFile(str(multi_zip), "w") as zf:
            zf.writestr("a/firmware.bin", b"\x00" * m1.EXPECT_SIZE)
            zf.writestr("b/firmware.bin", self.fw)
        with mock.patch.object(m1, "EXPECT_SHA256", self.good_sha):
            data2, info2 = m1.load_and_validate_firmware(str(multi_zip))
        self.assertEqual(data2, self.fw)
        self.assertEqual(info2["entry"], "b/firmware.bin")

    def test_find_candidate_firmwares(self):
        d1 = self.dir / "cand1"
        d2 = self.dir / "cand2"
        d1.mkdir()
        d2.mkdir()
        p_bin = self._write_fw("cand1/FIRMWARE.BIN")  # 大小写不敏感
        zp = d1 / "3.2-cn.zip"
        with zipfile.ZipFile(str(zp), "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("dir/firmware.bin", self.fw)
        # 太小的 zip（不应读内容，直接按文件大小过滤）
        with zipfile.ZipFile(str(d1 / "tiny.zip"), "w") as zf:
            zf.writestr("readme.txt", "x")
        # 错误固件的 zip
        with zipfile.ZipFile(str(d2 / "wrong.zip"), "w") as zf:
            zf.writestr("firmware.bin", b"\x11" * m1.EXPECT_SIZE)
        # 子目录里的 firmware.bin 不应被扫描（只扫顶层）
        sub = d1 / "sub"
        sub.mkdir()
        (sub / "firmware.bin").write_bytes(self.fw)

        with mock.patch.object(m1, "EXPECT_SHA256", self.good_sha):
            found = m1.find_candidate_firmwares(extra_dirs=[str(d1), str(d2), str(d1)])
        expected_bin = os.path.abspath(str(d1 / "FIRMWARE.BIN"))
        expected_zip = os.path.abspath(str(zp))
        self.assertIn(expected_bin, found)
        self.assertIn(expected_zip, found)
        self.assertEqual(found.count(expected_bin), 1, "重复目录不应重复返回")
        self.assertFalse(any("wrong.zip" in x or "tiny.zip" in x or "sub" in x for x in found))
        # zip 路径可直接再传给 load_and_validate_firmware
        with mock.patch.object(m1, "EXPECT_SHA256", self.good_sha):
            data_z, _ = m1.load_and_validate_firmware(expected_zip)
        self.assertEqual(data_z, self.fw)

    def test_auto_firmware_in_rehearse_and_flash_cli(self):
        p = self._write_fw()
        with mock.patch.object(m1, "EXPECT_SHA256", self.good_sha), \
                mock.patch.object(m1, "find_candidate_firmwares", return_value=[str(p)]):
            # rehearse --dry-run 不传 --firmware 自动找到并返回 0
            self.assertEqual(m1.main(["rehearse", "--dry-run", "--lang", "zh", "--json"]), 0)
        with mock.patch.object(m1, "find_candidate_firmwares", return_value=[]):
            self.assertEqual(m1.main(["rehearse", "--dry-run"]), 2)
            self.assertEqual(m1.main(["flash", "--confirm-write", "--dry-run"]), 2)

    def test_flash_without_confirm_write_refuses_before_enumeration(self):
        p = self._write_fw()
        dev = fake_usb.FakeDevice()
        with mock.patch.object(m1, "EXPECT_SHA256", self.good_sha), \
                fake_usb.patch_m1_usb(m1, devices=[dev]) as fs, \
                mock.patch.object(m1, "open_rescue_device", wraps=m1.open_rescue_device) as m_open:
            code = m1.main(["flash", "--firmware", str(p), "--json", "--lang", "en"])
            self.assertEqual(code, 2)
            self.assertEqual(m_open.call_count, 0)
            self.assertEqual(dev.write_calls, [])
            self.assertEqual(fs["find_calls"], [], "缺 --confirm-write 时连 USB 枚举都不应发生")
            # flash --dry-run（不带 confirm-write）同样不碰设备并返回 2
            code2 = m1.main(["flash", "--firmware", str(p), "--dry-run"])
            self.assertEqual(code2, 2)
            self.assertEqual(m_open.call_count, 0)
            self.assertEqual(dev.write_calls, [])

        # 同时验证完全不 patch EXPECT_SHA256 的默认真实哈希下，无 --confirm-write 也是退出码 2
        code_real = m1.main(["flash", "--firmware", str(p)])
        self.assertEqual(code_real, 2)

    def test_flash_confirm_write_dry_run_touches_no_device(self):
        p = self._write_fw()
        dev = fake_usb.FakeDevice()
        with mock.patch.object(m1, "EXPECT_SHA256", self.good_sha), \
                fake_usb.patch_m1_usb(m1, devices=[dev]) as fs, \
                mock.patch.object(m1, "open_rescue_device", wraps=m1.open_rescue_device) as m_open:
            code = m1.main(["flash", "--firmware", str(p), "--confirm-write", "--dry-run", "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(m_open.call_count, 0)
            self.assertEqual(dev.write_calls, [])
            self.assertEqual(fs["find_calls"], [])
        # 兼容旧式直接传 Namespace 调用 cmd_flash（_auto_firmware_args 补齐默认字段）
        args = m1.argparse.Namespace(firmware=str(p), confirm_write=False, dry_run=True)
        with mock.patch.object(m1, "EXPECT_SHA256", self.good_sha):
            self.assertEqual(m1.cmd_flash(args), 2)


if __name__ == "__main__":
    unittest.main()
