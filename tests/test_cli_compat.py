# -*- coding: utf-8 -*-
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import m1_rescue as m1
import fake_usb


class CliCompatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="m1_cli_test_")
        self.dir = Path(self.tmp.name)
        self.old_env = os.environ.get("YI_M1_RESCUE_STATE_DIR")
        os.environ["YI_M1_RESCUE_STATE_DIR"] = str(self.dir / "state")

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("YI_M1_RESCUE_STATE_DIR", None)
        else:
            os.environ["YI_M1_RESCUE_STATE_DIR"] = self.old_env
        self.tmp.cleanup()

    def _call_json(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = m1.main(argv)
        out = buf.getvalue().strip()
        return code, json.loads(out), out

    def test_constants_and_ast_literal_values(self):
        import ast
        tree = ast.parse(Path(m1.__file__).read_text(encoding="utf-8"))
        literals = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                try:
                    literals[node.targets[0].id] = ast.literal_eval(node.value)
                except Exception:
                    pass
        expected = {
            "TOOL_NAME": "m1_rescue.py", "TOOL_VERSION": "1.1.0",
            "EXPECT_SIZE": 11704832,
            "EXPECT_SHA256": "92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4",
            "VID": 0x296B, "PID": 0x0001, "EP_OUT": 0x01, "EP_IN": 0x82, "CHUNK": 0x4000,
            "FIRST_OFFSET": 0, "CONT_OFFSET": 0x4000, "CONT_END": 0xB28000, "TOTAL_CONT": 713,
            "FINAL_OFFSET": 0xB28000, "FINAL_LEN": 6656, "FINAL_SEQ": 0xC9,
            "MAX_RETRIES": 6, "UNLOCK_MAGIC": 0x0FEDBEBE, "MAX_PAYLOAD": 0x8000,
            "EXIT_OK": 0, "EXIT_FAIL": 1, "EXIT_USAGE": 2,
            "EXIT_NO_DEVICE": 3, "EXIT_PROTOCOL": 4, "EXIT_OPEN": 5,
            "UDEV_RULE_LINE": 'SUBSYSTEM=="usb", ATTR{idVendor}=="296b", ATTR{idProduct}=="0001", MODE="0666"',
        }
        for k, v in expected.items():
            self.assertIn(k, literals, "%s 必须是模块顶层字面量赋值" % k)
            self.assertEqual(literals[k], v, k)
        self.assertIn("FW_HEADER_HINT", literals)
        self.assertIn("FW_DO_NOT_USE", literals)

    def test_strings_bilingual_and_redact_argv(self):
        self.assertEqual(set(m1.STRINGS["zh"].keys()), set(m1.STRINGS["en"].keys()))
        self.assertGreater(len(m1.STRINGS["zh"]), 20)
        for k in m1.STRINGS["zh"]:
            self.assertIsInstance(m1.STRINGS["zh"][k], str) and self.assertTrue(m1.STRINGS["zh"][k])
            self.assertIsInstance(m1.STRINGS["en"][k], str) and self.assertTrue(m1.STRINGS["en"][k])

        r1 = m1._redact_argv(["prog", "--api-key", "sk-topsecret", "--model", "m"])
        self.assertNotIn("sk-topsecret", r1)
        r2 = m1._redact_argv(["prog", "--api-key=sk-topsecret2"])
        self.assertFalse(any("sk-topsecret2" in x for x in r2))

    def test_parser_accepts_old_and_new_subcommands_and_flags(self):
        parser = m1.build_parser()
        cases = [
            ["doctor"],
            ["selftest"],
            ["probe"],
            ["rehearse", "--firmware", "fw.bin", "--frames", "20", "--dry-run"],
            ["rehearse"],  # 新版 --firmware 可选
            ["flash", "--firmware", "fw.bin", "--confirm-write", "--dry-run"],
            ["flash"],
            ["bundle", "--ai", "--api-base", "http://127.0.0.1:9/v1", "--api-key", "k", "--model", "m", "--timeout", "30"],
            ["wizard", "--firmware", "fw.bin", "--lang", "en"],
            ["serve", "--port", "18633", "--no-browser", "--preview-state", "progress", "--lang", "zh"],
            ["ai", "--api-base", "https://x/v1", "--api-key", "k", "--model", "m",
             "--timeout", "90", "--max-turns", "12", "--save-config", "--config", "/tmp/x.json"],
        ]
        for argv in cases:
            ns = parser.parse_args(argv)
            self.assertTrue(callable(ns.func), argv)
        # bundle --json 不报错
        ns_b = parser.parse_args(["bundle", "--json"])
        self.assertTrue(ns_b.json)

    def test_selftest_and_doctor_exit_codes_and_json(self):
        code, js, _ = self._call_json(["selftest", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(js["ok"])
        self.assertEqual(js["passed"], js["total"])
        self.assertIsNone(js["error_key"])

        # doctor 在 fake usb 后端可用但无设备时返回 0，且不 claim / 不写 / 不发 ctrl
        with fake_usb.patch_m1_usb(m1, devices=[]):
            code, js, _ = self._call_json(["doctor", "--lang", "zh", "--json"])
            self.assertEqual(code, 0)
            self.assertTrue(js["ok"])
            self.assertFalse(js["device_enumerated"])
            code_en, js_en, _ = self._call_json(["--lang", "en", "doctor", "--json"])
            self.assertEqual(code_en, 0)
            self.assertEqual(js_en["error_key"], js["error_key"])

        dev = fake_usb.FakeDevice()
        with fake_usb.patch_m1_usb(m1, devices=[dev]):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = m1.main(["doctor"])
            self.assertEqual(code, 0)
            self.assertEqual(dev.write_calls, [])
            self.assertEqual(dev.claim_calls, [])
            self.assertEqual(dev.ctrl_calls, [])

        # 缺后端（libusb1.get_backend 返回 None 且 libusb_package 假后端也 None）返回 2
        with fake_usb.patch_m1_usb(m1, devices=[], backend=None):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = m1.main(["doctor"])
            self.assertEqual(code, 2)
            self.assertEqual(code, m1.EXIT_USAGE)

    def test_probe_rehearse_exit_codes_language_invariant_and_lang_positions(self):
        # 无设备时 probe 退出码 3；--lang 在子命令前后都可以，zh/en 退出码与 error_key 相同
        with fake_usb.patch_m1_usb(m1, devices=[]):
            c1, j1, _ = self._call_json(["probe", "--lang", "zh", "--json"])
            c2, j2, _ = self._call_json(["--lang", "en", "probe", "--json"])
            c3, j3, _ = self._call_json(["probe", "--json", "--lang", "zh"])
            self.assertEqual((c1, c2, c3), (3, 3, 3))
            self.assertEqual(j1["error_key"], j2["error_key"])
            self.assertEqual(j1["error_key"], "no_device")
            self.assertEqual(j1["lang"], "zh")
            self.assertEqual(j2["lang"], "en")

            # rehearse / flash 无设备退出码 3 在下面的独立测试中覆盖

    def test_lang_and_json_same_error_key_for_firmware_failure(self):
        p = self.dir / "wrong.bin"
        p.write_bytes(b"bad firmware")
        c1, j1, _ = self._call_json(["rehearse", "--firmware", str(p), "--lang", "zh", "--json"])
        c2, j2, _ = self._call_json(["--lang", "en", "rehearse", "--firmware", str(p), "--json"])
        self.assertEqual(c1, c2)
        self.assertEqual(c1, 2)
        self.assertEqual(j1["error_key"], j2["error_key"])
        self.assertFalse(j1["ok"] and j2["ok"])

    def test_probe_real_device_uses_profile_probe_and_no_device_3(self):
        dev = fake_usb.FakeDevice()
        with fake_usb.clean_guard_state(m1), fake_usb.patch_m1_usb(m1, devices=[dev]):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = m1.main(["probe"])
            self.assertEqual(code, 0)
            # 发出的非 0x06 帧只允许两条只读命令帧
            frames_sent = [d for ep, d in dev.write_calls if d != b"\x06"]
            self.assertTrue(any(d.hex() == "1b430200041a1e00" for d in frames_sent))
            self.assertTrue(any(d.hex() == "1b43020001202100" for d in frames_sent))
            for d in frames_sent:
                self.assertIn(d.hex(), ("1b430200041a1e00", "1b43020001202100"), "probe 绝不发解锁/其它命令帧")

        # rehearse 与 flash 在 fake 无设备时返回 3（flash 带 confirm-write）
        import hashlib
        fw = fake_usb.make_test_fw(b"cli-probe-n")
        fw_p = self.dir / "firmware.bin"
        fw_p.write_bytes(fw)
        sha = hashlib.sha256(fw).hexdigest()
        with fake_usb.clean_guard_state(m1, fw_sha256=sha), fake_usb.patch_m1_usb(m1, devices=[]):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(m1.main(["rehearse", "--firmware", str(fw_p), "--frames", "2"]), 3)
        with fake_usb.clean_guard_state(m1, fw_sha256=sha), fake_usb.patch_m1_usb(m1, devices=[]):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(m1.main(["flash", "--firmware", str(fw_p), "--confirm-write"]), 3)

    def test_bundle_and_bundle_json_keys_english(self):
        with fake_usb.patch_m1_usb(m1, devices=[]):
            for extra in ([], ["--json"]):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    code = m1.main(["bundle"] + extra)
                self.assertEqual(code, 0)
                txt = buf.getvalue()
                self.assertIn("----- JSON -----\n", txt)
                raw_json = txt.split("----- JSON -----\n", 1)[1].split("\n----- /JSON -----", 1)[0]
                data = json.loads(raw_json)
                for k in data.keys():
                    self.assertTrue(k.isascii(), "bundle JSON 字段名全英文：%r" % k)
                self.assertEqual(data["tool"]["name"], "m1_rescue.py")
                self.assertIn("sha256", data["firmware_requirement"])

    def test_default_entry_routes_serve_and_cli_routes_wizard(self):
        with mock.patch.object(m1, "cmd_serve", return_value=0) as ms, \
                mock.patch.object(m1, "cmd_wizard", return_value=0) as mw:
            self.assertEqual(m1.main([]), 0)
            self.assertEqual(ms.call_count, 1)
            self.assertEqual(mw.call_count, 0)

        with mock.patch.object(m1, "cmd_serve", return_value=0) as ms, \
                mock.patch.object(m1, "cmd_wizard", return_value=0) as mw:
            self.assertEqual(m1.main(["--cli", "--lang", "en"]), 0)
            self.assertEqual(mw.call_count, 1)
            self.assertEqual(ms.call_count, 0)
            self.assertEqual(mw.call_args[0][0].lang, "en")

        # 语言自动判断：LC_ALL / LANG 含 zh -> zh，否则 en
        with mock.patch.dict(os.environ, {"LC_ALL": "zh_CN.UTF-8", "LC_MESSAGES": "", "LANG": "C.UTF-8"}):
            self.assertEqual(m1.detect_system_lang(), "zh")
        with mock.patch.dict(os.environ, {"LC_ALL": "C", "LC_MESSAGES": "C", "LANG": "en_US.UTF-8"}):
            self.assertEqual(m1.detect_system_lang(), "en")

        # serve 拒绝非 127.0.0.1 的 host 绑定
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(m1.main(["serve", "--host", "0.0.0.0", "--no-browser"]), 2)


if __name__ == "__main__":
    unittest.main()
