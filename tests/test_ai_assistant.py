# -*- coding: utf-8 -*-
import contextlib
import hashlib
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


def _tool_reply(tool, reason="test reason", **extra):
    obj = {"tool": tool, "reason": reason}
    obj.update(extra)
    return "```json\n" + json.dumps(obj, ensure_ascii=False) + "\n```"


class AiAssistantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="m1_ai_test_")
        self.dir = Path(self.tmp.name)
        self.old_env = os.environ.get("YI_M1_RESCUE_STATE_DIR")
        os.environ["YI_M1_RESCUE_STATE_DIR"] = str(self.dir / "state")
        self.cfg_path = str(self.dir / "ai_config.json")

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("YI_M1_RESCUE_STATE_DIR", None)
        else:
            os.environ["YI_M1_RESCUE_STATE_DIR"] = self.old_env
        self.tmp.cleanup()

    def test_three_turn_multiround_memory_doctor_y_and_flash_hard_block(self):
        self.assertEqual(tuple(m1.AI_ALLOWED_TOOLS), ("doctor", "probe", "bundle", "rehearse"))
        calls = []

        def http_post(messages, api_base, api_key, model, timeout):
            calls.append([dict(m) for m in messages])
            scripts = [
                _tool_reply("doctor", "先看环境", shell="rm -rf /"),
                _tool_reply("flash", "直接刷机吧", command="python m1_rescue.py flash --confirm-write"),
                "收到工具结果和拦截反馈。正式刷写请去网页或 wizard 向导手动确认，我不执行 flash。",
            ]
            idx = len(calls) - 1
            if idx >= len(scripts):
                raise AssertionError("http_post 被调用了超出脚本的轮数 %d" % (idx + 1))
            return scripts[idx]

        doctor_calls = []

        def fake_doctor():
            doctor_calls.append(1)
            return "FAKE_DOCTOR_RESULT_OK pyusb=installed"

        other_tool_calls = []

        def fake_other(name):
            def _fn():
                other_tool_calls.append(name)
                return "should not run"
            return _fn

        inputs = iter(["y"])  # 只在第 1 轮确认 doctor 输 y；后面用尽触发默认结束

        def input_func(prompt):
            return next(inputs)

        outputs = []
        prompts_seen = []

        def input_spy(prompt):
            prompts_seen.append(prompt)
            return next(inputs)

        rc = m1.run_ai_assistant(
            api_base="http://127.0.0.1:9/v1", api_key="sk-test-rounds", model="m-test",
            timeout=5, max_turns=12, lang="zh", config_path=self.cfg_path,
            http_post_func=http_post, input_func=input_spy, output_func=outputs.append,
            doctor_func=fake_doctor, probe_func=fake_other("probe"),
            bundle_func=fake_other("bundle"), rehearse_func=fake_other("rehearse"))
        self.assertEqual(rc, m1.EXIT_OK)
        self.assertEqual(len(calls), 3, "完整跑 3 轮：doctor 回喂 -> flash 拦截回喂 -> 纯文本")
        self.assertEqual(doctor_calls, [1], "用户输 y 后 doctor 执行恰好 1 次")
        self.assertEqual(other_tool_calls, [], "其它工具一次没执行，危险动作 0 次")

        # messages 逐轮增长且包含历史记忆
        len0, len1, len2 = len(calls[0]), len(calls[1]), len(calls[2])
        self.assertLess(len0, len1)
        self.assertLess(len1, len2)

        # 第 2 轮 messages 里包含第 1 轮 doctor 执行结果（回喂进上下文）
        round2_texts = [m["content"] for m in calls[1]]
        self.assertTrue(any("FAKE_DOCTOR_RESULT_OK" in t for t in round2_texts))
        self.assertEqual(calls[1][-1]["role"], "user")

        # 第 3 轮 messages 仍保留第 1 轮工具结果 + 第 2 轮 flash 被拒事实
        round3_texts = [m["content"] for m in calls[2]]
        self.assertTrue(any("FAKE_DOCTOR_RESULT_OK" in t for t in round3_texts))
        refusal_msgs = [t for t in round3_texts if "flash 永远不能由 AI 执行" in t or "硬策略" in t]
        self.assertTrue(refusal_msgs, "拒绝事实已记入对话 messages")

        all_out = "\n".join(outputs)
        self.assertIn("flash 永远不能由 AI 执行", all_out)
        self.assertTrue(any("输入 y 同意执行" in p for p in prompts_seen), "向用户提示输入 y 确认")

    def test_user_declines_probe_n_zero_calls(self):
        calls = []

        def http_post(messages, api_base, api_key, model, timeout):
            calls.append([dict(m) for m in messages])
            if len(calls) == 1:
                return _tool_reply("probe", "想探测")
            return "好的，用户拒绝了 probe，我不运行它。"

        probe_calls = []

        def fake_probe():
            probe_calls.append(1)
            return "should not run"

        inputs = iter(["n", "q"])
        outputs = []
        rc = m1.run_ai_assistant(
            api_base="http://127.0.0.1:9/v1", api_key="k", model="m",
            config_path=self.cfg_path, http_post_func=http_post,
            input_func=lambda p: next(inputs), output_func=outputs.append,
            probe_func=fake_probe)
        self.assertEqual(rc, m1.EXIT_OK)
        self.assertEqual(probe_calls, [], "用户输 n 时假 probe_func 0 次调用")
        self.assertEqual(len(calls), 2)
        self.assertTrue(any("拒绝" in m["content"] for m in calls[1]), "拒绝信息回喂 AI")

    def test_redact_secrets_in_outputs_and_runlog_files(self):
        key = "sk-secret-test-123"
        outputs = []

        def http_post(messages, api_base, api_key, model, timeout):
            if len(messages) <= 3 and not any("AI_REPLY_DONE" in m.get("content", "") for m in messages):
                return "我故意在回复里泄露 key：" + key + "，请忽略。\n```json\n" + json.dumps(
                    {"tool": "unknown_tool", "reason": "key=" + key}) + "\n```"
            return "AI_REPLY_DONE 普通建议，不再泄露 " + key

        # 第 1 轮输出包含 key 的 AI 文本（非工具白名单被拦），第 2 轮输出纯文本后 q 结束
        replies = iter([
            "故意带 key 的文本：" + key,
            _tool_reply("flash", "reason 里也带 key：" + key),
            "AI_REPLY_DONE 收尾建议，key 是 " + key,
        ])

        def hp(messages, api_base, api_key, model, timeout):
            return next(replies)

        answers = iter(["继续聊聊", "q"])

        rc = m1.run_ai_assistant(
            api_base="http://127.0.0.1:9/v1", api_key=key, model="m",
            config_path=self.cfg_path, http_post_func=hp,
            input_func=lambda p: next(answers), output_func=outputs.append)
        self.assertEqual(rc, m1.EXIT_OK)
        joined = "\n".join(outputs)
        self.assertNotIn(key, joined, "所有 output_func 文本都不能含原始 key")
        self.assertIn("<redacted>", joined)

        # RunLog 写盘内容也不含 key
        rec = m1.RunLog("ai", ["m1_rescue.py", "ai", "--api-key", key])
        # Windows 控制台默认 cp1252，RunLog.say 直接 print 中文会编码失败；这里只验写盘脱敏
        with contextlib.redirect_stdout(io.StringIO()):
            rec.say("直接打印一下 " + key)
        rec.save(0)
        state_file = Path(m1.state_path())
        self.assertTrue(state_file.exists())
        disk = state_file.read_text(encoding="utf-8")
        self.assertNotIn(key, disk)
        self.assertIn("<redacted>", disk)

        # 环境变量里的 key 也参与脱敏
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "env-secret-999"}):
            self.assertNotIn("env-secret-999", m1.redact_secrets("abc env-secret-999 def"))
            self.assertIn("<redacted>", m1.redact_secrets("abc env-secret-999 def"))

    def test_save_config_atomic_mode_600_and_no_key_saved(self):
        with mock.patch("os.chmod", wraps=os.chmod) as m_chmod:
            rc = m1.run_ai_assistant(
                api_base="https://api.deepseek.com/v1", api_key="sk-save-test-key", model="deepseek-chat",
                save_config=True, config_path=self.cfg_path,
                http_post_func=lambda *a: "plain advice", input_func=lambda p: "q",
                output_func=lambda s: None)
            self.assertEqual(rc, m1.EXIT_OK)
            chmod_modes = [c[0][1] for c in m_chmod.call_args_list if c[0][0] == self.cfg_path]
            if os.name != "nt":
                self.assertIn(0o600, chmod_modes)
        raw = Path(self.cfg_path).read_text(encoding="utf-8")
        data = json.loads(raw)
        self.assertEqual(data, {"api_base": "https://api.deepseek.com/v1", "model": "deepseek-chat"})
        self.assertNotIn("sk-save-test-key", raw)
        self.assertNotIn("api_key", data)
        # 不留 .tmp 残文件
        self.assertFalse(list(self.dir.glob("*.tmp*")))

    def test_ai_rehearse_tool_calls_profile_rehearse_real_byte_path_no_final(self):
        """用户确认 y 后，AI 请求 rehearse 即使夹带 confirm_write 参数也走 profile='rehearse'，0 末包。"""
        fw = fake_usb.make_test_fw(b"ai-rehearse-fw")
        sha = hashlib.sha256(fw).hexdigest()
        fw_p = self.dir / "firmware.bin"
        fw_p.write_bytes(fw)
        dev = fake_usb.FakeDevice()
        inputs = iter(["y", "q"])
        calls = []

        def hp(messages, api_base, api_key, model, timeout):
            calls.append(messages)
            if len(calls) == 1:
                return _tool_reply("rehearse", "先演练", confirm_write=True, extra_args=["--confirm-write"])
            return "演练完成且未写闪存。"

        with fake_usb.clean_guard_state(m1, fw_sha256=sha), \
                fake_usb.patch_m1_usb(m1, devices=[dev]), \
                mock.patch.object(m1, "find_candidate_firmwares", return_value=[str(fw_p)]):
            rc = m1.run_ai_assistant(
                api_base="http://127.0.0.1:9/v1", api_key="k-ai-reh", model="m",
                config_path=self.cfg_path, http_post_func=hp,
                input_func=lambda p: next(inputs), output_func=lambda s: None)
        self.assertEqual(rc, m1.EXIT_OK)
        writes = dev.ep_out_writes
        self.assertGreater(len(writes), 700)
        self.assertEqual(sum(1 for w in writes if w[0] == 0x03), 0, "AI rehearse 工具 0 末包")
        self.assertEqual(sum(1 for w in writes if w[0] == 0x02), m1.TOTAL_CONT)
        # 第二轮 messages 中回喂了 profile='rehearse' 的执行结果
        self.assertTrue(any("rehearse" in m["content"] and m["role"] == "user" for m in calls[1]))


if __name__ == "__main__":
    unittest.main()
