# -*- coding: utf-8 -*-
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


class RescueFlowRealByteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="m1_flow_test_")
        self.dir = Path(self.tmp.name)
        self.old_env = os.environ.get("YI_M1_RESCUE_STATE_DIR")
        os.environ["YI_M1_RESCUE_STATE_DIR"] = str(self.dir / "state")
        self.fw = fake_usb.make_test_fw(b"flow-real-byte-fw")
        import hashlib
        self.sha = hashlib.sha256(self.fw).hexdigest()
        self.fw_path = self.dir / "firmware.bin"
        self.fw_path.write_bytes(self.fw)

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("YI_M1_RESCUE_STATE_DIR", None)
        else:
            os.environ["YI_M1_RESCUE_STATE_DIR"] = self.old_env
        self.tmp.cleanup()

    def test_real_byte_path_full_flow_and_gates(self):
        """真走 open_rescue_device / DeviceSession / send_frame / guard_frame / step_1..6 字节路径。"""
        fail_probe = [False]
        first_cmd = bytes.fromhex("1b430200041a")

        def on_out(dev, ep, data):
            if fail_probe[0] and ep == m1.EP_OUT and data[:len(first_cmd)] == first_cmd:
                return []  # 故意不应答 -> read 触发超时异常
            return None      # 其余走默认协议自动应答

        dev = fake_usb.FakeDevice(on_out=on_out)
        clock = [1000.0]
        present_calls = [0]

        def is_present():
            # 末包 0x06 之后的前 2 次查询在线，第 3 次起明确掉线
            if clock[0] > 2000.0:
                present_calls[0] += 1
                return present_calls[0] < 3
            return True

        with fake_usb.clean_guard_state(m1, fw_sha256=self.sha), \
                fake_usb.patch_m1_usb(m1, devices=[dev]):
            flow = m1.RescueFlow(
                firmware=str(self.fw_path), lang="zh",
                is_device_present=is_present,
                sleep_func=lambda s: clock.__setitem__(0, clock[0] + s),
                monotonic_func=lambda: clock[0],
                poll_interval=2.0, detach_timeout_sec=600.0)
            clock[0] = 3000.0  # 放在流程前设基准；is_present 用标志位区分更直观

            # 用独立标志控制等掉线阶段的在线 -> 离线切换
            det_stage = [False]
            det_polls = [0]

            def is_present2():
                if not det_stage[0]:
                    return True
                det_polls[0] += 1
                return det_polls[0] <= 2

            flow._is_device_present = is_present2

            # ---- 阶段 1→2→3→4：绝不自动进入刷写 ----
            flow.run_until_reboot_gate()
            self.assertEqual(flow.flow_state, "await_reboot")
            self.assertEqual(flow.stage, 4)
            self.assertEqual(flow.stage_done, [True, True, True, False, False, False, False])
            self.assertIsNone(flow.confirm_token)
            self.assertFalse(flow.can_confirm_flash)
            self.assertFalse(m1._AUTH_ISSUED, "阶段 1–3 绝不签发写授权")

            # 阶段 1–3 累计发送的字节里绝无任何首字节 0x03 末包
            self.assertEqual(sum(1 for ep, d in dev.write_calls if d and d[0] == 0x03), 0)
            self.assertTrue(any(d[0] == 0x1B and d[4] == 0x03 and d[5] == 0x1D for _, d in dev.write_calls))

            # 未 continue_after_reboot 前 confirm_flash 拒绝
            self.assertFalse(flow.confirm_flash("bogus", True))
            self.assertFalse(flow.confirm_flash(None, True))

            # 未勾选 confirmed 确认 -> 拒绝且不 probe
            writes_before = len(dev.write_calls)
            self.assertFalse(flow.continue_after_reboot(confirmed=False))
            self.assertEqual(len(dev.write_calls), writes_before)

            # 断电重进后 probe 不响应 -> 留在第 4 步可重试，绝不给 token
            fail_probe[0] = True
            self.assertFalse(flow.continue_after_reboot())
            self.assertEqual(flow.flow_state, "await_reboot")
            self.assertEqual(flow.stage, 4)
            self.assertIsNone(flow.confirm_token)
            self.assertIn("重试", flow.message_zh)

            # 恢复后重试 continue_after_reboot -> 进入 await_confirm 并生成 token
            fail_probe[0] = False
            self.assertTrue(flow.continue_after_reboot())
            self.assertEqual(flow.flow_state, "await_confirm")
            self.assertEqual(flow.stage, 5)
            self.assertTrue(flow.can_confirm_flash)
            token = flow.confirm_token
            self.assertIsInstance(token, str)
            self.assertGreater(len(token), 16)

            # 错 token / confirm_write=False / confirm_write=1（非 True 单例）一律拒绝且 0 末包
            final_before = sum(1 for _, d in dev.write_calls if d[0] == 0x03)
            self.assertFalse(flow.confirm_flash("wrong-token-xyz", True))
            self.assertFalse(flow.confirm_flash(token, False))
            self.assertFalse(flow.confirm_flash(token, 1))
            self.assertFalse(flow.confirm_flash(token, None))
            self.assertEqual(flow.flow_state, "await_confirm")
            self.assertEqual(sum(1 for _, d in dev.write_calls if d[0] == 0x03), final_before)

            # 并发同时抢 confirm_flash：用 barrier 让 8 个线程同时调用，只有 1 个返回 True
            import threading
            barrier = threading.Barrier(8)
            results = []

            def worker():
                barrier.wait(timeout=5)
                results.append(flow.confirm_flash(token, True, background=False))

            threads = [threading.Thread(target=worker) for _ in range(8)]
            # 先把设备放在 stage 6 模拟里避免 8 个线程真跑？不行——background=False 的胜出线
            # 会真走设备字节路径跑完整 flash+wait_detach，这正是我们要的！
            det_stage[0] = True
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)

            self.assertEqual(sum(1 for r in results if r is True), 1, "8 线程并发只有一个能拿到写闪存权")
            self.assertEqual(sum(1 for r in results if r is False), 7)
            self.assertEqual(flow.flow_state, "success")
            self.assertEqual(flow.stage, 7)
            self.assertEqual(flow.stage_done, [True] * 7)
            self.assertTrue(flow.detached)
            self.assertTrue(flow.flash_ack_ok)
            self.assertIsNotNone(flow.elapsed_write_sec)
            self.assertGreaterEqual(flow.elapsed_write_sec, 2.0)  # 2 次在线轮询 * 2 秒间隔

            snap = flow.snapshot()
            for key in ("stage", "flow_state", "stage_done", "progress_cont", "total_cont",
                        "elapsed_write_sec", "detached", "error_code", "error_key",
                        "message_zh", "message_en", "can_confirm_flash", "confirm_token",
                        "lang", "platform_note_zh", "platform_note_en"):
                self.assertIn(key, snap)
            self.assertIsNone(snap["confirm_token"])
            self.assertFalse(snap["can_confirm_flash"])
            json.dumps(snap, ensure_ascii=False)  # 可 JSON 序列化

            # ---- 核验 flash 段的全部 dev.write 字节 ----
            self.assertTrue(all(ep == m1.EP_OUT for ep, _ in dev.write_calls), "所有写调用都只在 EP 0x01")
            ep_writes = [d for _, d in dev.write_calls]
            # 找到最后一次 03/1D 首包（即正式 flash 阶段的首包）
            first_indices = [i for i, d in enumerate(ep_writes)
                             if len(d) >= 6 and d[0] == 0x1B and d[4] == 0x03 and d[5] == 0x1D]
            self.assertGreaterEqual(len(first_indices), 2, "rehearse 与 flash 各发过一次首包")
            seg = ep_writes[first_indices[-1]:]
            self.assertEqual(len(seg), 1 + m1.TOTAL_CONT + 1, "首包 + 713 续包 + 1 末包，之后 0 写调用（连 0x06 都没有）")

            first_frame = seg[0]
            self.assertEqual(len(first_frame), 16392)
            self.assertEqual(first_frame[:6].hex(), "1b430240031d")
            self.assertEqual(first_frame[4:-2], b"\x03\x1d" + self.fw[0:m1.CHUNK])

            cont_frames = seg[1:-1]
            self.assertEqual(len(cont_frames), 713)
            seqs = [c[1] for c in cont_frames]
            self.assertEqual(seqs, [k % 256 for k in range(713)])
            self.assertEqual(seqs[255], 255)
            self.assertEqual(seqs[256], 0, "255 -> 0 回绕")
            self.assertEqual(seqs[511], 255)
            self.assertEqual(seqs[512], 0, "第二次 255 -> 0 回绕")
            for c in cont_frames:
                self.assertEqual(len(c), 16390)
                self.assertEqual(c[0], 0x02)
            cont_payload = b"".join(c[4:-2] for c in cont_frames)
            self.assertEqual(cont_payload, self.fw[m1.CONT_OFFSET:m1.CONT_END])

            final_frame = seg[-1]
            self.assertEqual(final_frame[0], 0x03)
            self.assertEqual(final_frame[1], 0xC9)
            self.assertEqual(len(final_frame), 6662)
            self.assertEqual(final_frame[4:-2], self.fw[0xB28000:0xB29A00])
            self.assertEqual(ep_writes[-1], final_frame, "末包之后绝无任何写调用")

    def test_rehearse_failure_stops_in_error_and_no_auth(self):
        # 第 5 步第 1 个续包就收到 0x18 -> 立即停止
        cont0 = m1.build_cont_frame(0, self.fw[m1.CONT_OFFSET:m1.CONT_OFFSET + m1.CHUNK])

        def on_out(dev, ep, data):
            if data == cont0:
                return [b"\x18"]
            return None

        dev = fake_usb.FakeDevice(on_out=on_out)
        with fake_usb.clean_guard_state(m1, fw_sha256=self.sha), \
                fake_usb.patch_m1_usb(m1, devices=[dev]):
            flow = m1.RescueFlow(firmware=str(self.fw_path))
            flow.run_until_reboot_gate()
            self.assertEqual(flow.flow_state, "error")
            self.assertEqual(flow.error_code, m1.EXIT_PROTOCOL)
            self.assertEqual(flow.error_key, "rehearse_failed")
            self.assertFalse(flow.can_confirm_flash)
            self.assertIsNone(flow.confirm_token)
            self.assertFalse(m1._AUTH_ISSUED)
            self.assertFalse(flow.continue_after_reboot())
            self.assertFalse(flow.confirm_flash("x", True))
            # 末包从未发出
            self.assertEqual(sum(1 for _, d in dev.write_calls if d[0] == 0x03), 0)
            # 0x18 单次立即停：cont0 只发了 1 次
            self.assertEqual(sum(1 for _, d in dev.write_calls if d == cont0), 1)

    def test_stage1_firmware_and_env_fail_zero_usb(self):
        bad_fw_path = self.dir / "bad_fw.bin"
        bad_fw_path.write_bytes(b"\x00" * m1.EXPECT_SIZE)
        dev = fake_usb.FakeDevice()
        with fake_usb.clean_guard_state(m1), fake_usb.patch_m1_usb(m1, devices=[dev]) as fs:
            flow = m1.RescueFlow(firmware=str(bad_fw_path))
            flow.run_until_reboot_gate()
            self.assertEqual(flow.flow_state, "error")
            self.assertEqual(flow.error_code, 2)
            self.assertIn(flow.error_key, ("fw_hash_mismatch", "fw_invalid"))
            self.assertEqual(dev.write_calls, [])
            self.assertEqual(fs["find_calls"], [], "固件不过绝不能碰 USB 枚举")

            flow_env = m1.RescueFlow(firmware=str(bad_fw_path),
                                     env_check_func=lambda: {"ok": False})
            flow_env.run_until_reboot_gate()
            self.assertEqual(flow_env.flow_state, "error")
            self.assertEqual(flow_env.error_key, "env_missing")
            self.assertEqual(dev.write_calls, [])
            self.assertEqual(fs["find_calls"], [])

    def test_injected_runner_and_probe_dependencies_and_final_errors(self):
        with fake_usb.clean_guard_state(m1, fw_sha256=self.sha):
            calls = []

            def runner(mode, fw, auth, progress_cb):
                calls.append((mode, auth))
                if progress_cb:
                    progress_cb(100, m1.TOTAL_CONT)
                return 0

            present_seq = [True, True, False, False]
            flow = m1.RescueFlow(
                firmware=str(self.fw_path), lang="en",
                runner=runner, probe_func=lambda: (True, 0, "Ver-BOOTa ok", {"ver": "Ver-BOOTa"}),
                env_check_func=lambda: {"ok": True},
                is_device_present=lambda: present_seq.pop(0) if present_seq else False,
                sleep_func=lambda s: None, poll_interval=0.01)
            flow.run_until_reboot_gate()
            self.assertEqual(flow.flow_state, "await_reboot")
            self.assertTrue(flow.continue_after_reboot())
            self.assertEqual(flow.flow_state, "await_confirm")
            tok = flow.confirm_token
            self.assertTrue(flow.confirm_flash(tok, True, background=False))
            self.assertEqual(flow.flow_state, "success")
            modes = [c[0] for c in calls]
            self.assertEqual(modes, ["rehearse", "flash"])
            self.assertIsNone(calls[0][1], "rehearse 的 runner 不拿写授权")
            self.assertIsInstance(calls[1][1], m1.WriteAuthorization)

        # 末包返回非 0（CheckFirm 失败 0x15）-> error_code 4，严禁自动重试
        with fake_usb.clean_guard_state(m1, fw_sha256=self.sha):
            flash_calls = [0]

            def runner_fail(mode, fw, auth, progress_cb):
                if mode == "rehearse":
                    return 0
                flash_calls[0] += 1
                return {"exit_code": 4, "final_attempted": True, "flash_ack_ok": False,
                        "detail": "末包：收到裸字节 0x15 ⇒ CheckFirm 失败，未写闪存"}

            flow2 = m1.RescueFlow(firmware=str(self.fw_path), runner=runner_fail,
                                  probe_func=lambda: True, env_check_func=lambda: {"ok": True})
            flow2.run_until_reboot_gate()
            self.assertTrue(flow2.continue_after_reboot())
            self.assertTrue(flow2.confirm_flash(flow2.confirm_token, True, background=False))
            self.assertEqual(flow2.flow_state, "error")
            self.assertEqual(flow2.error_code, 4)
            self.assertEqual(flow2.error_key, "final_failed")
            self.assertEqual(flash_calls[0], 1, "末包失败绝不自动重试")
            self.assertIn("闪存未写", flow2.message_zh)
            self.assertFalse(flow2.cancel(), "错误终态不可假装取消写闪存")

        # 末包超时（无法判断是否已写）-> error_code 4 + flash_written_state unknown
        with fake_usb.clean_guard_state(m1, fw_sha256=self.sha):
            def runner_timeout(mode, fw, auth, progress_cb):
                if mode == "rehearse":
                    return 0
                return {"exit_code": 4, "final_attempted": True, "flash_ack_ok": False,
                        "detail": "等待末包应答超时/读取失败 (USBTimeoutError)"}

            flow3 = m1.RescueFlow(firmware=str(self.fw_path), runner=runner_timeout,
                                  probe_func=lambda: True, env_check_func=lambda: {"ok": True})
            flow3.run_until_reboot_gate()
            flow3.continue_after_reboot()
            flow3.confirm_flash(flow3.confirm_token, True, background=False)
            self.assertEqual(flow3.flow_state, "error")
            self.assertEqual(flow3.error_code, 4)
            self.assertEqual(flow3.error_key, "final_failed")
            self.assertEqual(flow3.flash_written_state, "unknown")
            self.assertIn("严禁", flow3.message_zh)

    def test_cancel_safety_rules(self):
        flow = m1.RescueFlow(firmware="/nonexistent")
        self.assertTrue(flow.cancel())
        self.assertEqual(flow.flow_state, "cancelled")
        flow.flow_state = "flashing"
        self.assertFalse(flow.cancel())
        flow.flow_state = "wait_detach"
        self.assertFalse(flow.cancel())


if __name__ == "__main__":
    unittest.main()
