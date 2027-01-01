# -*- coding: utf-8 -*-
import hashlib
import io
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


class DisconnectAndRetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="m1_disc_test_")
        self.dir = Path(self.tmp.name)
        self.old_env = os.environ.get("YI_M1_RESCUE_STATE_DIR")
        os.environ["YI_M1_RESCUE_STATE_DIR"] = str(self.dir / "state")
        self.fw = fake_usb.make_test_fw(b"disconnect-retry-fw")
        self.sha = hashlib.sha256(self.fw).hexdigest()
        self.fw_path = self.dir / "firmware.bin"
        self.fw_path.write_bytes(self.fw)
        self.k_target = 5
        self.target_cont = m1.build_cont_frame(
            self.k_target,
            self.fw[m1.CONT_OFFSET + self.k_target * m1.CHUNK:m1.CONT_OFFSET + (self.k_target + 1) * m1.CHUNK])

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("YI_M1_RESCUE_STATE_DIR", None)
        else:
            os.environ["YI_M1_RESCUE_STATE_DIR"] = self.old_env
        self.tmp.cleanup()

    def _run_flash(self, dev):
        with fake_usb.clean_guard_state(m1, fw_sha256=self.sha), \
                fake_usb.patch_m1_usb(m1, devices=[dev]):
            code = m1.main(["flash", "--firmware", str(self.fw_path), "--confirm-write"])
            return code

    def test_0x15_twice_then_ack_resends_exact_frame_and_finishes(self):
        counters = {"n": 0}

        def on_out(dev, ep, data):
            if data == self.target_cont:
                counters["n"] += 1
                if counters["n"] <= 2:
                    return [b"\x15"]
                return [b"\x06"]
            return None

        dev = fake_usb.FakeDevice(on_out=on_out)
        code = self._run_flash(dev)
        self.assertEqual(code, 0)
        writes = dev.ep_out_writes
        idxs = [i for i, w in enumerate(writes) if w == self.target_cont]
        self.assertEqual(len(idxs), 3, "首发 1 次 + 0x15 原帧重发 2 次 = 共 3 次写")
        self.assertEqual(idxs, [idxs[0], idxs[0] + 1, idxs[0] + 2], "0x15 后立即原地重发，中间无其它帧")
        # 重发帧与原帧逐字节一致（target_cont 本身就是原始构造帧）
        for w in writes[idxs[0]:idxs[0] + 3]:
            self.assertEqual(w, self.target_cont)
        # 末包恰好 1 次且是最后一次 dev.write（末包后 0 字节发送）
        finals = [w for w in writes if w[0] == 0x03]
        self.assertEqual(len(finals), 1)
        self.assertEqual(writes[-1][0], 0x03)

    def test_0x15_exhaustion_stops_after_max_retries_no_final(self):
        def on_out(dev, ep, data):
            if data == self.target_cont:
                return [b"\x15"]
            return None

        dev = fake_usb.FakeDevice(on_out=on_out)
        code = self._run_flash(dev)
        self.assertNotEqual(code, 0)
        self.assertEqual(code, m1.EXIT_PROTOCOL)
        # ORIG exchange_bare_ack：resend 从 0 起，resend < MAX_RETRIES(6) 时重发，
        # 所以总写次数 = 首次 1 次 + 重发 6 次 = 7 次（收到 7 次 0x15 后停止）
        n_target_writes = sum(1 for w in dev.ep_out_writes if w == self.target_cont)
        self.assertEqual(n_target_writes, 1 + m1.MAX_RETRIES)
        # 后续续包不再发，末包绝不发，_final_state['sent'] 仍为 False
        self.assertFalse(m1._final_state["sent"])
        self.assertEqual(sum(1 for w in dev.ep_out_writes if w[0] == 0x03), 0)
        # 后续续包没有再写：target_cont 的最后一次写就是整个 ep_out_writes 的最后一笔
        self.assertEqual(dev.ep_out_writes[-1], self.target_cont)

    def test_0x18_and_0x11_single_immediate_stop(self):
        for bad_byte in (b"\x18", b"\x11"):
            with self.subTest(bad=bad_byte):
                def on_out(dev, ep, data, bb=bad_byte):
                    if data == self.target_cont:
                        return [bb]
                    return None

                dev = fake_usb.FakeDevice(on_out=on_out)
                code = self._run_flash(dev)
                self.assertEqual(code, m1.EXIT_PROTOCOL)
                writes = dev.ep_out_writes
                # 该帧只写恰好一次（0 次重发）
                self.assertEqual(sum(1 for w in writes if w == self.target_cont), 1)
                # 它后面的续包没有再写：末次写就是 target_cont 本身（末包前失败停止）
                self.assertEqual(writes[-1], self.target_cont)
                self.assertFalse(any(w[0] == 0x03 for w in writes))
                self.assertFalse(m1._final_state["sent"])

    def test_rehearse_full_flow_zero_0x03_frames(self):
        dev = fake_usb.FakeDevice()
        with fake_usb.clean_guard_state(m1, fw_sha256=self.sha), \
                fake_usb.patch_m1_usb(m1, devices=[dev]):
            code = m1.main(["rehearse", "--firmware", str(self.fw_path)])
            self.assertEqual(code, 0)
        writes = dev.ep_out_writes
        self.assertEqual(sum(1 for w in writes if w[0] == 0x03), 0, "rehearse 首字节 0x03 帧数恒为 0")
        self.assertTrue(any(w[0] == 0x1B and len(w) >= 6 and (w[4], w[5]) == (0x03, 0x1D) for w in writes),
                       "03/1D 首包存在（命令码在 frame[4] 而非 frame[0]）")
        self.assertEqual(sum(1 for w in writes if w[0] == 0x02), m1.TOTAL_CONT)
        self.assertFalse(m1._AUTH_ISSUED)

    def _make_stage7_flow(self, is_present, timeout_sec=20.0, poll=5.0):
        clock = [0.0]
        runner_calls = []

        def runner(mode, fw, auth, progress_cb):
            runner_calls.append(mode)
            return 0

        flow = m1.RescueFlow(
            firmware=str(self.fw_path), runner=runner, probe_func=lambda: True,
            env_check_func=lambda: {"ok": True}, is_device_present=is_present,
            sleep_func=lambda s: clock.__setitem__(0, clock[0] + s),
            monotonic_func=lambda: clock[0], poll_interval=poll, detach_timeout_sec=timeout_sec)
        with fake_usb.clean_guard_state(m1, fw_sha256=self.sha):
            flow.run_until_reboot_gate()
            self.assertEqual(flow.flow_state, "await_reboot")
            self.assertTrue(flow.continue_after_reboot())
            self.assertTrue(flow.confirm_flash(flow.confirm_token, True, background=False))
        return flow, runner_calls

    def test_stage7_timeout_stalled_never_reflash_then_manual_confirm(self):
        flow, runner_calls = self._make_stage7_flow(is_present=lambda: True)
        self.assertEqual(flow.flow_state, "stalled_check_power")
        self.assertEqual(flow.stage, 7)
        self.assertIsNone(flow.error_code)
        self.assertIn("切勿直接重刷", flow.message_zh)
        self.assertEqual(runner_calls.count("flash"), 1, "超时绝不自动重刷")
        self.assertFalse(flow.cancel())
        # 人工确认收尾
        self.assertTrue(flow.manual_poweroff_done())
        self.assertEqual(flow.flow_state, "manual_confirmed")
        self.assertIn("人工确认", flow.message_zh)
        self.assertFalse(flow.manual_poweroff_done())
        self.assertEqual(runner_calls.count("flash"), 1)

    def test_stage7_presence_exception_treated_as_still_present(self):
        def raising_present():
            raise RuntimeError("simulated USB backend failure while enumerating")

        flow, runner_calls = self._make_stage7_flow(is_present=raising_present)
        self.assertNotEqual(flow.flow_state, "success")
        self.assertEqual(flow.flow_state, "stalled_check_power")
        self.assertFalse(flow.detached)
        self.assertEqual(runner_calls.count("flash"), 1)

    def test_stage7_single_transient_absent_does_not_declare_success(self):
        # 序列：在线 → 单次假断开 → 又在线 → 真断开 → 再确认断开；单次 False 绝不判成功
        seq = [True, False, True, False, False]
        holder = []

        def spy_present():
            v = seq.pop(0) if seq else False
            if holder:
                # 每次进入下一次查询时，前面那次单次 False 都不应已经把状态判为成功
                self.assertFalse(holder[0].detached, "单次瞬时查询不到不能立即判定 USB 断开成功")
            return v

        clock = [0.0]
        runner_calls = []

        def runner(mode, fw, auth, progress_cb):
            runner_calls.append(mode)
            return 0

        with fake_usb.clean_guard_state(m1, fw_sha256=self.sha):
            flow = m1.RescueFlow(
                firmware=str(self.fw_path), runner=runner, probe_func=lambda: True,
                env_check_func=lambda: {"ok": True}, is_device_present=spy_present,
                sleep_func=lambda s: clock.__setitem__(0, clock[0] + s),
                monotonic_func=lambda: clock[0], poll_interval=1.0, detach_timeout_sec=120.0)
            holder.append(flow)
            flow.run_until_reboot_gate()
            self.assertTrue(flow.continue_after_reboot())
            self.assertTrue(flow.confirm_flash(flow.confirm_token, True, background=False))
        self.assertEqual(flow.flow_state, "success")
        self.assertTrue(flow.detached)
        self.assertEqual(runner_calls.count("flash"), 1, "任何情况下绝不自动重刷")

    def test_default_is_device_present_sysfs_and_fallback(self):
        # Linux sysfs 纯文本读取：不 import 真实 pyusb，直接用假 usb 模块监控 fallback 是否被调
        fake_root = mock.Mock()
        fake_root.__enter__ = lambda s: s
        fake_root.__exit__ = mock.Mock(return_value=False)

        def fake_open_factory(files_map):
            # Windows 上 m1 用 os.path.join 拼出的路径带反斜杠，统一成正斜杠再比对
            norm_map = {str(k).replace("\\", "/"): v for k, v in files_map.items()}

            def _open(path, mode="r", *a, **kw):
                key = str(path).replace("\\", "/")
                if key in norm_map:
                    return io.StringIO(norm_map[key])
                raise OSError("no such sysfs file: " + str(path))
            return _open

        # 1) sysfs 里有 296b/0001 -> True
        files_hit = {
            "/sys/bus/usb/devices/1-1/idVendor": "296b\n",
            "/sys/bus/usb/devices/1-1/idProduct": "0001\n",
        }
        with mock.patch.object(m1.platform, "system", return_value="Linux"), \
                mock.patch("os.listdir", return_value=["1-1", "usb1"]), \
                mock.patch("builtins.open", side_effect=fake_open_factory(files_hit)), \
                fake_usb.patch_m1_usb(m1, devices=[]) as fs:
            self.assertTrue(m1.default_is_device_present())
            self.assertEqual(fs["find_calls"], [], "sysfs 可读时不需要 fallback pyusb")

        # 2) sysfs 可读且只有别的 USB 设备 -> False（明确枚举到列表且无 296b:0001）
        files_miss = {
            "/sys/bus/usb/devices/1-1/idVendor": "1d6b\n",
            "/sys/bus/usb/devices/1-1/idProduct": "0002\n",
            "/sys/bus/usb/devices/usb1/idVendor": "1d6b\n",
            "/sys/bus/usb/devices/usb1/idProduct": "0001\n",
        }
        with mock.patch.object(m1.platform, "system", return_value="Linux"), \
                mock.patch("os.listdir", return_value=["1-1", "usb1"]), \
                mock.patch("builtins.open", side_effect=fake_open_factory(files_miss)), \
                fake_usb.patch_m1_usb(m1, devices=[]) as fs:
            self.assertFalse(m1.default_is_device_present())
            self.assertEqual(fs["find_calls"], [])

        # 3) sysfs 不可读 -> 回退只读 usb.core.find(find_all=True, ...)；有设备 True、空列表 False、抛错 True
        with mock.patch.object(m1.platform, "system", return_value="Linux"), \
                mock.patch("os.listdir", side_effect=OSError("sysfs unreadable")), \
                fake_usb.patch_m1_usb(m1, devices=[fake_usb.FakeDevice()]) as fs:
            self.assertTrue(m1.default_is_device_present())
            self.assertTrue(fs["find_calls"][-1].get("find_all"))

        with mock.patch.object(m1.platform, "system", return_value="Linux"), \
                mock.patch("os.listdir", side_effect=OSError("sysfs unreadable")), \
                fake_usb.patch_m1_usb(m1, devices=[]):
            self.assertFalse(m1.default_is_device_present())

        with mock.patch.object(m1.platform, "system", return_value="Linux"), \
                mock.patch("os.listdir", side_effect=OSError("sysfs unreadable")), \
                fake_usb.patch_m1_usb(m1, devices=[], find_error=RuntimeError("backend exploded")):
            self.assertTrue(m1.default_is_device_present(), "枚举抛异常必须当作仍在线 True")


if __name__ == "__main__":
    unittest.main()
