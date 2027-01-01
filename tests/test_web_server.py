# -*- coding: utf-8 -*-
import builtins
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import m1_rescue as m1
import fake_usb


class WebServerTests(unittest.TestCase):
    def setUp(self):
        self.servers = []
        self.tmp = tempfile.TemporaryDirectory(prefix="m1_web_test_")
        import os
        self._old_env = os.environ.get("YI_M1_RESCUE_STATE_DIR")
        os.environ["YI_M1_RESCUE_STATE_DIR"] = self.tmp.name

    def tearDown(self):
        for httpd, t in reversed(self.servers):
            try:
                httpd.shutdown()
            except Exception:
                pass
            try:
                httpd.server_close()
            except Exception:
                pass
            t.join(timeout=5)
        if self._old_env is None:
            import os
            os.environ.pop("YI_M1_RESCUE_STATE_DIR", None)
        else:
            import os
            os.environ["YI_M1_RESCUE_STATE_DIR"] = self._old_env
        self.tmp.cleanup()

    def _start(self, flow=None, preview_state=None, lang="zh", token=None):
        httpd, tok = m1.create_rescue_server(port=0, flow=flow, lang=lang,
                                             preview_state=preview_state, token=token)
        self.assertEqual(httpd.server_address[0], "127.0.0.1", "固定只绑 127.0.0.1")
        t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        self.servers.append((httpd, t))
        port = httpd.server_address[1]
        return httpd, t, port, tok

    def _req(self, port, method, path, body=None, headers=None):
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, dict(resp.getheaders()), raw
        finally:
            conn.close()

    def test_get_html_token_7steps_no_cdn_and_api_status(self):
        httpd, t, port, tok = self._start()
        st, hdrs, raw = self._req(port, "GET", "/")
        self.assertEqual(st, 200)
        self.assertTrue(hdrs["Content-Type"].startswith("text/html; charset=utf-8"))
        html = raw.decode("utf-8")
        m = re.search(r'<meta name="rescue-token" content="([^"]+)">', html)
        self.assertIsNotNone(m, "HTML 内嵌 rescue-token meta")
        self.assertEqual(m.group(1), tok)
        for i in range(1, 8):
            self.assertIn('id="step-%d"' % i, html)
        self.assertIn('id="step-list"', html)
        self.assertNotIn("<script src=", html)
        self.assertNotIn('<link rel="stylesheet" href="http', html)
        self.assertNotIn('src="http', html)
        # 文字链接必须有 rel="noopener noreferrer" 和 target="_blank"
        for m_a in re.finditer(r'<a [^>]*href="https?://[^"]*"[^>]*>', html):
            tag = m_a.group(0)
            self.assertIn('target="_blank"', tag)
            self.assertIn('rel="noopener noreferrer"', tag)
        self.assertNotIn("Access-Control-Allow-Origin", hdrs)

        st2, hdrs2, raw2 = self._req(port, "GET", "/api/status")
        self.assertEqual(st2, 200)
        self.assertTrue(hdrs2["Content-Type"].startswith("application/json; charset=utf-8"))
        snap = json.loads(raw2.decode("utf-8"))
        self.assertIn("flow_state", snap)
        self.assertIn("stage", snap)
        self.assertIn("stage_done", snap)
        self.assertEqual(len(snap["stage_done"]), 7)
        self.assertNotIn("Access-Control-Allow-Origin", hdrs2)

        # Host 头校验（防 DNS rebinding）
        st_evil, _, _ = self._req(port, "GET", "/", headers={"Host": "evil.com"})
        self.assertEqual(st_evil, 403)
        st_evil_port, _, _ = self._req(port, "GET", "/api/status", headers={"Host": "evil.com:1234"})
        self.assertEqual(st_evil_port, 403)
        st_local, _, _ = self._req(port, "GET", "/", headers={"Host": "localhost:%d" % port})
        self.assertEqual(st_local, 200)

    def test_post_token_origin_fetchsite_content_type_and_body_limits(self):
        httpd, t, port, tok = self._start()
        good_body = {"action": "set_lang", "lang": "en"}

        st, h, _ = self._req(port, "POST", "/api/action", body=good_body)
        self.assertEqual(st, 403, "不带 X-Rescue-Token 拒绝")

        st, h, _ = self._req(port, "POST", "/api/action", body=good_body,
                             headers={"X-Rescue-Token": tok, "Origin": "http://evil.com"})
        self.assertEqual(st, 403, "恶意 Origin 拒绝")

        st, _, _ = self._req(port, "POST", "/api/action", body=good_body,
                             headers={"X-Rescue-Token": tok, "Origin": "http://127.0.0.1:1"})
        self.assertEqual(st, 403, "错误端口的 Origin 也拒绝")

        st, _, _ = self._req(port, "POST", "/api/action", body=good_body,
                             headers={"X-Rescue-Token": tok, "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(st, 403, "Sec-Fetch-Site cross-site 拒绝")

        st, h, _ = self._req(port, "POST", "/api/action", body=b"action=x",
                             headers={"X-Rescue-Token": tok, "Content-Type": "text/plain"})
        self.assertIn(st, (400, 415))

        st, _, _ = self._req(port, "POST", "/api/action", body=b"{bad json",
                             headers={"X-Rescue-Token": tok, "Content-Type": "application/json"})
        self.assertEqual(st, 400)

        st, _, _ = self._req(port, "POST", "/api/action", body=b" " * (65 * 1024),
                             headers={"X-Rescue-Token": tok, "Content-Type": "application/json"})
        self.assertEqual(st, 413, "超过 64KB 请求体返回 413")

        st, _, _ = self._req(port, "POST", "/api/action", body={"action": "rm_rf"},
                             headers={"X-Rescue-Token": tok})
        self.assertEqual(st, 400, "未知 action 返回 400")

        st_opt, h_opt, _ = self._req(port, "OPTIONS", "/api/action")
        self.assertNotIn(st_opt, range(200, 300))

        # 正确的 Origin 和本机 Origin 放行，响应永远没有 CORS 头
        for origin in (None, "http://127.0.0.1:%d" % port, "http://localhost:%d" % port):
            hdrs = {"X-Rescue-Token": tok}
            if origin:
                hdrs["Origin"] = origin
            st_ok, h_ok, raw_ok = self._req(port, "POST", "/api/action", body=good_body, headers=hdrs)
            self.assertEqual(st_ok, 200)
            self.assertNotIn("Access-Control-Allow-Origin", h_ok)
            self.assertEqual(json.loads(raw_ok)["lang"], "en")
            # 切回 zh
            self._req(port, "POST", "/api/action", body={"action": "set_lang", "lang": "zh"},
                      headers={"X-Rescue-Token": tok})

    def test_confirm_flash_guards_double_post_and_runner_once(self):
        flash_calls = []
        flash_started = threading.Event()
        release_flash = threading.Event()

        def runner(mode, fw, auth, progress_cb):
            if mode == "flash":
                flash_calls.append(1)
                flash_started.set()
                release_flash.wait(timeout=5)
                return {"exit_code": 0, "final_attempted": True, "flash_ack_ok": True}
            return 0

        import hashlib
        fw_bytes = fake_usb.make_test_fw(b"web-confirm-fw")
        sha = hashlib.sha256(fw_bytes).hexdigest()
        fw_p = Path(self.tmp.name) / "fw_confirm.bin"
        fw_p.write_bytes(fw_bytes)

        with fake_usb.clean_guard_state(m1, fw_sha256=sha):
            flow = m1.RescueFlow(firmware=str(fw_p), runner=runner,
                                 probe_func=lambda: True, env_check_func=lambda: {"ok": True},
                                 is_device_present=lambda: False, poll_interval=0.05,
                                 detach_timeout_sec=2.0, lang="zh")

            # 先在 idle 状态直接 confirm_flash -> 非 2xx 且 flash 0 次调用
            httpd, t, port, tok = self._start(flow=flow)
            tok_post = {"X-Rescue-Token": tok}
            st_idle, _, _ = self._req(port, "POST", "/api/action",
                                      body={"action": "confirm_flash", "confirm_token": "x", "confirm_write": True},
                                      headers=tok_post)
            self.assertIn(st_idle, (403, 409))
            self.assertEqual(len(flash_calls), 0)

            # 手动推进 flow 到 await_confirm（不走 runner 后台线程或走同步接口均可）
            with flow._lock:
                flow.flow_state = "await_confirm"
                flow.stage = 5
                flow.can_confirm_flash = True
                flow.confirm_token = "tok-secret-abc123"
            token_str = flow.confirm_token

            # 错 token / confirm_write=False 返回 409/403，不碰 runner
            for bad_body in (
                {"action": "confirm_flash", "confirm_token": "wrong", "confirm_write": True},
                {"action": "confirm_flash", "confirm_token": token_str, "confirm_write": False},
            ):
                st_b, _, _ = self._req(port, "POST", "/api/action", body=bad_body, headers=tok_post)
                self.assertIn(st_b, (403, 409))
            self.assertEqual(len(flash_calls), 0)

            # start_flow 在 await_confirm 状态必须 409
            st_sf, _, _ = self._req(port, "POST", "/api/action", body={"action": "start_flow"},
                                    headers=tok_post)
            self.assertEqual(st_sf, 409)

            # 正确第一次 POST 接受，随后立刻第二次相同 POST 拒绝
            try:
                good = {"action": "confirm_flash", "confirm_token": token_str, "confirm_write": True}
                st1, _, raw1 = self._req(port, "POST", "/api/action", body=good, headers=tok_post)
                self.assertEqual(st1, 200, raw1)
                self.assertTrue(flash_started.wait(timeout=5))
                st2, _, _ = self._req(port, "POST", "/api/action", body=good, headers=tok_post)
                self.assertIn(st2, (403, 409), "第二次相同 confirm_flash 必须 409/403")

                # flashing 中 cancel 必须 409（写闪存不可假装中止）
                st_c, _, _ = self._req(port, "POST", "/api/action", body={"action": "cancel"}, headers=tok_post)
                self.assertEqual(st_c, 409)
                # flashing 中 start_flow / confirm / continue_after_reboot / manual_poweroff_done 全 409
                for act in ("start_flow", "continue_after_reboot", "manual_poweroff_done"):
                    st_a, _, _ = self._req(port, "POST", "/api/action", body={"action": act}, headers=tok_post)
                    self.assertEqual(st_a, 409, act)
            finally:
                release_flash.set()
            if flow._flash_thread is not None:
                flow._flash_thread.join(timeout=5)
            self.assertEqual(len(flash_calls), 1, "confirm 后刷写函数总共只被调用 1 次")
            self.assertEqual(flow.flow_state, "success")

    def test_start_flow_background_guard_and_manual_poweroff_action(self):
        rehearse_entered = threading.Event()
        release_rehearse = threading.Event()
        with fake_usb.clean_guard_state(m1):
            def runner(mode, fw, auth, progress_cb):
                if mode == "rehearse":
                    rehearse_entered.set()
                    release_rehearse.wait(timeout=5)
                    return 0
                return 0

            flow = m1.RescueFlow(firmware="/tmp/not-exists", runner=runner, probe_func=lambda: True,
                                 env_check_func=lambda: {"ok": True})
            # start_flow 在阶段 1 固件检查失败会进 error；这里用有效固件路径或直接测试状态守卫
            with flow._lock:
                flow.flow_state = "idle"
            # 直接测试 run_until_reboot_gate 中固件错误状态转换 start_flow 并发守卫：
            # 用真实临时固件文件走 runner
            import hashlib
            fw = fake_usb.make_test_fw(b"web-start-fw")
            fp = Path(self.tmp.name) / "firmware.bin"
            fp.write_bytes(fw)
            sha = hashlib.sha256(fw).hexdigest()

            with mock.patch.object(m1, "EXPECT_SHA256", sha):
                httpd, t, port, tok = self._start(flow=flow)
                hdrs = {"X-Rescue-Token": tok}
                st1, _, _ = self._req(port, "POST", "/api/action",
                                      body={"action": "start_flow", "firmware": str(fp)}, headers=hdrs)
                self.assertEqual(st1, 200)
                self.assertTrue(rehearse_entered.wait(timeout=5))
                # 后台仍在 rehearsing：再次 start_flow 返回 409
                st2, _, _ = self._req(port, "POST", "/api/action",
                                      body={"action": "start_flow", "firmware": str(fp)}, headers=hdrs)
                self.assertEqual(st2, 409)
                # 非 await_reboot 状态 continue_after_reboot -> 409
                st3, _, _ = self._req(port, "POST", "/api/action",
                                      body={"action": "continue_after_reboot"}, headers=hdrs)
                self.assertEqual(st3, 409)
                release_rehearse.set()
                if flow._precheck_thread is not None:
                    flow._precheck_thread.join(timeout=10)
                self.assertEqual(flow.flow_state, "await_reboot")

                # 非 stalled_check_power 状态 manual_poweroff_done -> 409
                st4, _, _ = self._req(port, "POST", "/api/action",
                                      body={"action": "manual_poweroff_done"}, headers=hdrs)
                self.assertEqual(st4, 409)
                with flow._lock:
                    flow.flow_state = "stalled_check_power"
                    flow.stage = 7
                st5, _, raw5 = self._req(port, "POST", "/api/action",
                                         body={"action": "manual_poweroff_done"}, headers=hdrs)
                self.assertEqual(st5, 200)
                self.assertEqual(json.loads(raw5)["flow_state"], "manual_confirmed")

    def test_preview_states_contract_and_zero_pyusb_import(self):
        import os
        expected_map = {
            "ready": ("idle", 1),
            "progress": ("flashing", 6),
            "writing": ("wait_detach", 7),
            "success": ("success", 7),
            "error": ("error", 2),
        }
        real_import = builtins.__import__

        def guarded_import(name, *args, **kwargs):
            if name == "usb" or name.startswith("usb.") or name == "libusb_package":
                raise AssertionError("预览模式绝不 import pyusb/libusb：%s" % name)
            return real_import(name, *args, **kwargs)

        for kind, (want_state, want_stage) in expected_map.items():
            with self.subTest(kind=kind):
                before_threads = set(threading.enumerate())
                with mock.patch("builtins.__import__", side_effect=guarded_import), \
                        mock.patch.object(m1, "load_backend", side_effect=AssertionError("no backend in preview")):
                    httpd, t, port, tok = self._start(preview_state=kind)
                    st_html, _, raw_html = self._req(port, "GET", "/")
                    self.assertEqual(st_html, 200)
                    self.assertIn(b"rescue-token", raw_html)
                    st_s, _, raw_s = self._req(port, "GET", "/api/status")
                    self.assertEqual(st_s, 200)
                    snap = json.loads(raw_s.decode("utf-8"))
                    self.assertEqual(snap["flow_state"], want_state)
                    self.assertEqual(snap["stage"], want_stage)
                    raw_text = json.dumps(snap, ensure_ascii=False)
                    self.assertNotIn("/home/", raw_text)
                    self.assertNotIn("/Users/", raw_text)
                    self.assertTrue(snap["message_zh"] and snap["message_en"])

                    if kind == "progress":
                        self.assertEqual(snap["progress_cont"], 443)
                        self.assertEqual(int(snap["progress_cont"] * 100 / snap["total_cont"]), 62)
                    if kind == "writing":
                        self.assertAlmostEqual(snap["elapsed_write_sec"], 92.0, delta=1.0)
                    if kind == "success":
                        self.assertTrue(snap["detached"])
                        self.assertEqual(snap["stage_done"], [True] * 7)
                        self.assertAlmostEqual(snap["elapsed_write_sec"], 238.0, delta=0.1)
                    if kind == "error":
                        self.assertEqual(snap["error_code"], 5)
                        self.assertEqual(snap["error_key"], "open_denied")

                    # set_lang 正常切语言；其它 action 只返回演示快照不触发任何后台动作
                    hdrs = {"X-Rescue-Token": tok}
                    st_l, _, raw_l = self._req(port, "POST", "/api/action",
                                               body={"action": "set_lang", "lang": "en"}, headers=hdrs)
                    self.assertEqual(st_l, 200)
                    self.assertEqual(json.loads(raw_l)["lang"], "en")
                    st_c, _, raw_c = self._req(port, "POST", "/api/action",
                                               body={"action": "confirm_flash", "confirm_token": "x",
                                                     "confirm_write": True}, headers=hdrs)
                    self.assertEqual(st_c, 200)
                    self.assertEqual(json.loads(raw_c)["flow_state"], want_state)
                    time.sleep(0.05)
                    new_threads = set(threading.enumerate()) - before_threads
                    # 除本测试起的 httpd.serve_forever 主循环线程（1 个）外无后台 worker 线程
                    self.assertEqual(len(new_threads), 1, "预览模式绝不启动后台流程线程")

    def test_clipboard_helper_safe_and_serve_cli_banners(self):
        with mock.patch("shutil.which", side_effect=lambda name: "/usr/bin/" + name), \
                mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as mr, \
                mock.patch.dict("os.environ", {"WAYLAND_DISPLAY": "wayland-1"}):
            self.assertTrue(m1._try_copy_clipboard("http://127.0.0.1:18633/"))
            args, kwargs = mr.call_args
            self.assertIsInstance(args[0], list, "列表参数调用，绝不拼 shell 字符串")
            self.assertNotIn("shell", kwargs)
            self.assertEqual(kwargs.get("input"), b"http://127.0.0.1:18633/")
            self.assertEqual(kwargs.get("timeout"), 3)

        with mock.patch("shutil.which", return_value=None):
            self.assertFalse(m1._try_copy_clipboard("x"))

        with mock.patch("shutil.which", return_value="/usr/bin/xclip"), \
                mock.patch("subprocess.run", side_effect=OSError("boom")), \
                mock.patch.dict("os.environ", {"DISPLAY": ":0"}):
            self.assertFalse(m1._try_copy_clipboard("x"), "剪贴板工具报错静默返回 False 不抛异常")

        # cmd_serve 打印短网址与「千万不要关闭窗口」双语警告，干净 shutdown/server_close
        # 在后台线程启动后由我们找到端口并通过直接 shutdown 结束
        import contextlib
        import io
        buf = io.StringIO()
        orig_serve_forever = m1.ThreadingHTTPServer.serve_forever
        captured = {}

        def fake_sf(self, poll_interval=0.5):
            captured["port"] = self.server_address[1]
            # 设置 __is_shut_down 事件并立即返回，避免 shutdown() 永久等待 Event
            self._BaseServer__is_shut_down.set()
            return

        real_server_close = m1.RescueHTTPServer.server_close

        def wrapped_close(self):
            captured["closed"] = True
            return real_server_close(self)

        with mock.patch.object(m1.ThreadingHTTPServer, "serve_forever", fake_sf), \
                mock.patch.object(m1.RescueHTTPServer, "server_close", wrapped_close), \
                mock.patch.object(m1, "_try_copy_clipboard", return_value=False), \
                contextlib.redirect_stdout(buf):
            rc = m1.main(["serve", "--port", "0", "--no-browser", "--lang", "zh",
                          "--preview-state", "ready"])
            self.assertEqual(rc, 0)

        out = buf.getvalue()
        self.assertIn("http://127.0.0.1:%d/" % captured["port"], out)
        self.assertIn("千万不要关闭它", out)
        self.assertIn("terminal window OPEN", out)
        self.assertTrue(captured.get("closed"), "退出时调用 server_close 干净收尾")

    def test_dep_missing_guidance_route_snapshot_fields_and_card(self):
        httpd, t, port, tok = self._start(preview_state="ready", lang="zh")
        # 内置中文图文指南路由：200 且受 Host 校验保护
        st, hdrs, raw = self._req(port, "GET", "/help/setup-guide")
        self.assertEqual(st, 200)
        self.assertIn("text/html", hdrs.get("Content-Type", ""))
        txt = raw.decode("utf-8")
        self.assertIn("Add python.exe to PATH", txt)
        self.assertIn("pyusb", txt)
        self.assertIn("296b:0001", txt)
        self.assertIn("pypi.tuna.tsinghua.edu.cn", txt)
        st_bad, _, _ = self._req(port, "GET", "/help/setup-guide", headers={"Host": "evil.example.com"})
        self.assertEqual(st_bad, 403)
        # 快照含一键安装命令字段；预览快照不含个人绝对路径
        _, _, body = self._req(port, "GET", "/api/status")
        snap = json.loads(body)
        self.assertIn("dep_install_cmd", snap)
        self.assertIn("dep_install_mirror_cmd", snap)
        self.assertIn("dep_hints", snap)
        self.assertNotIn("/home/", body.decode("utf-8"))
        # 真实状态机在环境自检失败（env_check_func 返回 ok=False）时进入 env_missing 且带安装命令
        flow = m1.RescueFlow(firmware="/nonexistent.bin", env_check_func=lambda: {"ok": False})
        flow.run_until_reboot_gate()
        self.assertEqual(flow.flow_state, "error")
        self.assertEqual(flow.error_key, "env_missing")
        self.assertEqual(flow.error_code, m1.EXIT_USAGE)
        rsnap = flow.snapshot()
        self.assertIn("-m pip install", rsnap["dep_install_cmd"])
        html = m1.render_index_html(token="tok", lang="zh", initial_snapshot=rsnap)
        self.assertIn("env_missing", html)
        self.assertIn("/help/setup-guide", html)
        self.assertIn("dep_install_mirror_cmd", html)

    def test_visual_review_i18n_and_live_update_hooks_in_html(self):
        html = m1.render_index_html(token="tok", lang="en", initial_snapshot=m1._preview_snapshot("error", "en"))
        # P0-1：英文 Zadig 警告、udev 警告、页脚、复制排障卡均有英文分支
        self.assertIn("Bind WinUSB ONLY to 296b:0001 / XACTI DSC (for BOOT)", html)
        self.assertIn("NEVER select your mouse, keyboard or any other device!", html)
        self.assertIn("Windows · Zadig WinUSB driver setup", html)
        self.assertIn("Do NOT run this tool with sudo!", html)
        self.assertIn("Hard rules (AI must follow)", html)
        self.assertIn("footerNote", html)
        # P0-2：存在幂等实时刷新函数，且重绘键不含 progress/elapsed（避免每秒重建卡片打断交互）
        self.assertIn("function updateDynamic()", html)
        self.assertIn('fill.id = "progress-fill"', html)
        self.assertIn('"progress-text"', html)
        self.assertIn('"elapsed-timer"', html)
        m_key = re.search(r"var key = ([^\n]+);", html)
        self.assertIsNotNone(m_key)
        self.assertNotIn("progress_cont", m_key.group(1))
        self.assertNotIn("elapsed_write_sec", m_key.group(1))
        self.assertIn("updateDynamic();", html)

    @unittest.skipUnless(shutil.which("node"), "node runtime available for offline JS DOM harness")
    def test_live_progress_and_timer_update_without_card_rebuild_node_harness(self):
        node_harness = r"""
const vm = require("vm");
const payload = JSON.parse(require("fs").readFileSync(process.argv[1], "utf8"));
function runScenario(initialSnap, nextSnaps) {
  const byId = {};
  let mainClears = 0;
  function makeEl(tag) {
    const e = {
      tagName: String(tag || "div").toUpperCase(),
      children: [], style: {}, className: "", _id: "", _text: "",
      type: "", value: "", checked: false, disabled: false,
      attributes: {}, listeners: {}, parentNode: null,
      appendChild(c) { c.parentNode = e; e.children.push(c); return c; },
      removeChild(c) { e.children = e.children.filter(x => x !== c); c.parentNode = null; return c; },
      setAttribute(k, v) { e.attributes[k] = String(v); },
      getAttribute(k) { return e.attributes[k]; },
      addEventListener(ev, fn) { (e.listeners[ev] = e.listeners[ev] || []).push(fn); },
      querySelector(sel) { return queryOne(e, sel); },
      querySelectorAll(sel) { return queryAll(e, sel); }
    };
    Object.defineProperty(e, "id", {
      get() { return e._id; },
      set(v) { e._id = String(v); byId[e._id] = e; }
    });
    Object.defineProperty(e, "textContent", {
      get() {
        if (e.children.length > 0) return e.children.map(c => c.textContent).join("");
        return e._text;
      },
      set(v) {
        e._text = String(v);
        e.children = [];
        if (e._id === "main-card" && e._text === "") mainClears += 1;
      }
    });
    return e;
  }
  function matches(e, sel) {
    if (sel.startsWith(".")) return (e.className || "").split(/\s+/).indexOf(sel.slice(1)) >= 0;
    if (sel.startsWith("#")) return e._id === sel.slice(1);
    return e.tagName === sel.toUpperCase();
  }
  function queryAll(root, sel) {
    let out = [];
    for (const c of root.children) { if (matches(c, sel)) out.push(c); out = out.concat(queryAll(c, sel)); }
    return out;
  }
  function queryOne(root, sel) { const a = queryAll(root, sel); return a.length ? a[0] : null; }

  ["app-title", "checklist-title", "lang-zh", "lang-en", "platform-bar", "main-card",
   "footer-note", "footer-zadig"].forEach(id => { const d = makeEl("div"); d.id = id; });
  for (let i = 1; i <= 7; i++) {
    const li = makeEl("li"); li.id = "step-" + i;
    const ico = makeEl("span"); ico.className = "ico";
    const lbl = makeEl("span"); lbl.className = "lbl";
    li.appendChild(ico); li.appendChild(lbl);
  }
  const meta = { content: "test-token" };
  const documentStub = {
    getElementById(id) { return byId[id] || null; },
    querySelector(sel) {
      if (sel.indexOf('meta[name="rescue-token"]') >= 0) return meta;
      return null;
    },
    createElement(tag) { return makeEl(tag); },
    documentElement: { lang: "zh-CN" }
  };
  let intervalFn = null;
  const fetchQueue = nextSnaps.slice();
  let lastSnap = nextSnaps.length ? nextSnaps[nextSnaps.length - 1] : initialSnap;
  const context = {
    document: documentStub,
    navigator: { userAgent: "node-offline-test" },
    window: { confirm() { return true; } },
    console: { log() {}, error() {} },
    Promise: Promise, JSON: JSON, Math: Math, Number: Number, String: String, Object: Object,
    Array: Array, setTimeout: function() { return 1; },
    setInterval: function(fn) { intervalFn = fn; return 1; },
    fetch: function() {
      const snap = fetchQueue.length ? fetchQueue.shift() : lastSnap;
      lastSnap = snap;
      return Promise.resolve({ json: () => Promise.resolve(JSON.parse(JSON.stringify(snap))) });
    }
  };
  vm.createContext(context);
  vm.runInContext(payload.script, context);
  async function flush() { for (let i = 0; i < 8; i++) await new Promise(r => setImmediate(r)); }
  return (async () => {
    await flush(); // initial render + first poll settled
    const afterFirstClears = mainClears;
    const timerAfterFirst = byId["elapsed-timer"] ? byId["elapsed-timer"].textContent : null;
    const widthAfterFirst = byId["progress-fill"] ? byId["progress-fill"].style.width : null;
    const ptextAfterFirst = byId["progress-text"] ? byId["progress-text"].textContent : null;
    if (intervalFn) { intervalFn(); }
    await flush(); // second poll settled
    return {
      clearsFirst: afterFirstClears, clearsSecond: mainClears,
      timerAfterFirst: timerAfterFirst,
      timerAfterSecond: byId["elapsed-timer"] ? byId["elapsed-timer"].textContent : null,
      widthAfterFirst: widthAfterFirst,
      widthAfterSecond: byId["progress-fill"] ? byId["progress-fill"].style.width : null,
      ptextAfterFirst: ptextAfterFirst,
      ptextAfterSecond: byId["progress-text"] ? byId["progress-text"].textContent : null
    };
  })();
}
(async () => {
  const out = [];
  for (const sc of payload.scenarios) {
    out.push(await runScenario(sc.initial, sc.next));
  }
  process.stdout.write(JSON.stringify(out));
})().catch(e => { console.error(e && e.stack || e); process.exit(1); });
"""
        scenarios = []
        # 场景 1：第 7 步等掉线，计时器两轮轮询从 10s 走到 42s 且不重绘卡片
        s1 = m1._preview_snapshot("writing", "zh")
        s1["elapsed_write_sec"] = 10.0
        s2 = dict(s1)
        s2["elapsed_write_sec"] = 42.0
        scenarios.append({"initial": s1, "next": [s1, s2]})
        # 场景 2：第 6 步传输，进度条与文本两轮轮询从 10/713 到 500/713
        f1 = m1._preview_snapshot("progress", "zh")
        f1["progress_cont"] = 10
        f2 = dict(f1)
        f2["progress_cont"] = 500
        scenarios.append({"initial": f1, "next": [f1, f2]})

        html = m1.render_index_html(token="t", lang="zh", initial_snapshot=scenarios[0]["initial"])
        script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
        # Windows CreateProcess environment blocks are limited to 32767 chars total;
        # the JSON payload alone exceeds that, so pass it via a temp file instead of env.
        payload_path = Path(self.tmp.name) / "node_harness_payload.json"
        payload_path.write_text(
            json.dumps({"script": script, "scenarios": scenarios}, ensure_ascii=False),
            encoding="utf-8")
        r = subprocess.run(["node", "-e", node_harness, str(payload_path)], input=b"", stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(r.returncode, 0, "node harness stderr: %s" % r.stderr.decode("utf-8", "replace")[:2000])
        res = json.loads(r.stdout.decode("utf-8"))
        # 场景 1 断言：计时器从 00:10 变 00:42，卡片没有被清空重建
        self.assertEqual(res[0]["timerAfterFirst"], "00:10")
        self.assertEqual(res[0]["timerAfterSecond"], "00:42", "第二轮轮询后计时器必须实时更新")
        self.assertEqual(res[0]["clearsFirst"], res[0]["clearsSecond"], "轮询更新数值时不得重建主卡片")
        # 场景 2 断言：进度条宽度与文本实时更新且不重绘卡片
        self.assertEqual(res[1]["widthAfterFirst"], "1%")
        self.assertEqual(res[1]["widthAfterSecond"], "70%")
        self.assertIn("500/713", res[1]["ptextAfterSecond"])
        self.assertIn("70%", res[1]["ptextAfterSecond"])
        self.assertEqual(res[1]["clearsFirst"], res[1]["clearsSecond"], "进度更新时不得重建主卡片")


if __name__ == "__main__":
    unittest.main()
