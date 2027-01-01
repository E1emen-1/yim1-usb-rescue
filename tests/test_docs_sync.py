#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline tests for tools/check_docs_sync.py.

Two layers:
 1. Run the checker against the real repository; it must exit 0.
 2. Build a minimal fixture repository (identical README pair, constants, docs)
    in a temporary directory, prove the checker passes it, then break it three
    different ways and prove each break makes the checker exit non-zero.
"""

import pathlib
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(TOOLS))

CHECK = str(TOOLS / "check_docs_sync.py")
SHA = "92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4"
URL = "https://www.xiaoyi.com/weidan_download.html"
VERSION = "1.1.0"
# Forbidden markers are assembled at runtime so this test file itself never
# contains them (the checker scans every text file of the repository).
FORBIDDEN_PATH = "/home/" + "exampleuser"
FORBIDDEN_MARK = "." + "sampletool" + "/global-workspace/"

M1_STUB = '''TOOL_VERSION = "%s"
EXPECT_SIZE = 11704832
EXPECT_SHA256 = "%s"
EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_NO_DEVICE = 3
EXIT_PROTOCOL = 4
EXIT_OPEN = 5
''' % (VERSION, SHA)

COMMANDS = """```bash
python m1_rescue.py doctor
python m1_rescue.py probe
python m1_rescue.py rehearse --firmware firmware.bin
python m1_rescue.py flash --firmware firmware.bin --confirm-write
python m1_rescue.py bundle
python m1_rescue.py selftest
python m1_rescue.py wizard
python m1_rescue.py serve
python m1_rescue.py ai
```
"""

README_EN = """[English](README.md) | [简体中文](README.zh-CN.md)

# Fixture rescue tool

Official firmware: 11,704,832 bytes, SHA-256 {sha}, download page {url}.
Flags: --firmware, --confirm-write, --lang. Release: v{version}.

Sub-commands: doctor, selftest, probe, rehearse, flash, bundle, wizard, serve, ai.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | success |
| `1` | general failure |
| `2` | usage error |
| `3` | device not found |
| `4` | protocol error |
| `5` | cannot open the device |

{commands}
""".format(sha=SHA, url=URL, version=VERSION, commands=COMMANDS)

README_ZH = """[English](README.md) | [简体中文](README.zh-CN.md)

# 夹具救砖工具

官方固件：11,704,832 字节，SHA-256 {sha}，下载页 {url}。
参数：--firmware、--confirm-write、--lang。版本 v{version}。

子命令：doctor、selftest、probe、rehearse、flash、bundle、wizard、serve、ai。

## 退出码

| 退出码 | 意思 |
|---|---|
| `0` | 成功 |
| `1` | 一般失败 |
| `2` | 参数写错 |
| `3` | 未找到设备 |
| `4` | 通信异常 |
| `5` | 打不开设备 |

{commands}
""".format(sha=SHA, url=URL, version=VERSION, commands=COMMANDS)

CLI_MD = """# CLI

See [the Chinese README](../README.zh-CN.md).

`python m1_rescue.py doctor` checks the environment.
"""


def write_fixture(root: pathlib.Path) -> None:
    (root / "docs").mkdir(parents=True)
    (root / "m1_rescue.py").write_text(M1_STUB, encoding="utf-8")
    (root / "README.md").write_text(README_EN, encoding="utf-8")
    (root / "README.zh-CN.md").write_text(README_ZH, encoding="utf-8")
    (root / "docs" / "cli.md").write_text(CLI_MD, encoding="utf-8")
    (root / "docs" / "protocol.zh-CN.md").write_text(
        "# archive\n\n" + ("protocol evidence line\n" * 2500), encoding="utf-8")


def run_check(root) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", CHECK, "--repo", str(root)],
                          capture_output=True, text=True, timeout=300)


class RealRepoTest(unittest.TestCase):
    def test_real_repo_is_in_sync(self):
        proc = run_check(REPO)
        self.assertEqual(proc.returncode, 0,
                         "check_docs_sync.py failed on the real repo:\n%s\n%s"
                         % (proc.stdout, proc.stderr))
        self.assertIn("OK", proc.stdout)

    def test_real_protocol_archive_is_large_enough(self):
        path = REPO / "docs" / "protocol.zh-CN.md"
        self.assertTrue(path.exists(), "docs/protocol.zh-CN.md missing")
        self.assertGreaterEqual(path.stat().st_size, 50000)
        text = path.read_text(encoding="utf-8")
        self.assertNotIn(FORBIDDEN_PATH, text)
        self.assertNotIn(FORBIDDEN_MARK, text)


class FixtureBreakageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        write_fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_fixture_passes(self):
        proc = run_check(self.root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_broken_sha_in_chinese_readme_fails(self):
        path = self.root / "README.zh-CN.md"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace(SHA, SHA[:-1]), encoding="utf-8")
        proc = run_check(self.root)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("README.zh-CN.md", proc.stdout)

    def test_missing_local_link_fails(self):
        path = self.root / "docs" / "cli.md"
        path.write_text(CLI_MD + "\nSee [missing](missing.md).\n", encoding="utf-8")
        proc = run_check(self.root)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("docs/cli.md", proc.stdout)
        self.assertIn("missing.md", proc.stdout)

    def test_forbidden_private_path_fails(self):
        path = self.root / "docs" / "cli.md"
        path.write_text(CLI_MD + "\nOld note: " + FORBIDDEN_PATH + "/x/firmware.bin\n",
                        encoding="utf-8")
        proc = run_check(self.root)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("docs/cli.md", proc.stdout)
        self.assertIn("forbidden", proc.stdout)

    def test_forbidden_workspace_and_other_os_paths_fail(self):
        bad_samples = [
            "workspace " + FORBIDDEN_MARK + "notes.md",
            "win path " + "D:\\" + "Users\\" + "someone\\project\\file.txt",
            "mac path " + "/" + "Users" + "/" + "someone/project/file.txt",
        ]
        for sample in bad_samples:
            path = self.root / "docs" / "cli.md"
            path.write_text(CLI_MD + "\nOld note: " + sample + "\n", encoding="utf-8")
            proc = run_check(self.root)
            self.assertNotEqual(proc.returncode, 0, sample)
            self.assertIn("docs/cli.md", proc.stdout)
            self.assertIn("forbidden", proc.stdout)

    def test_macos_shared_dir_is_not_flagged(self):
        path = self.root / "docs" / "cli.md"
        path.write_text(CLI_MD + "\nShared dir: /Users/Shared/example\n", encoding="utf-8")
        proc = run_check(self.root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
