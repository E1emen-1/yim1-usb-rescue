#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline tests for tools/build_release.py.

They build into a temporary directory only, never touch REPO/dist, never import
pyusb and never touch USB or the network. Every call to build_release.py passes
--skip-tests so the test suite cannot recursively re-run itself.
"""

import hashlib
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
import zipfile

REPO = pathlib.Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(TOOLS))

import build_release  # noqa: E402

BUILD = str(TOOLS / "build_release.py")
SHA = "92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4"
FALSE_NAMES = ("firmware.bin", "BOOT.BIN", "MAIN.decoded.bin", "HANDOFF.md",
               "_extract", "__pycache__", "x.pyc")


def make_wheel(path, top="usb"):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(top + "/__init__.py", b"# stub\n")
        zf.writestr("pyusb-1.3.1.dist-info/METADATA", b"Name: pyusb\n")


def make_embed_zip(path):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("python.exe", b"MZ stub")
        zf.writestr("python312.zip", b"")
        zf.writestr("python312._pth", b"python312.zip\n.\n# import site\n")


def run_build(out, extra=()):
    cmd = [sys.executable, "-I", BUILD, "--repo", str(REPO), "--out", str(out), "--skip-tests"]
    cmd.extend(extra)
    proc = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=600)
    return proc


class ReleaseBuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = pathlib.Path(cls.tmp.name) / "dist"
        cls.proc = run_build(cls.out)
        if cls.proc.returncode != 0:
            raise AssertionError("build_release.py failed:\n%s\n%s"
                                 % (cls.proc.stdout, cls.proc.stderr))
        cls.version = build_release.read_tool_version(REPO)
        cls.zips = sorted(cls.out.glob("yim1-usb-rescue-v*.zip"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def zip_path(self, platform):
        return self.out / ("yim1-usb-rescue-v%s-%s.zip" % (self.version, platform))

    def test_archives_and_checksums_exist(self):
        expected = [self.zip_path("windows-x86_64"),
                    self.zip_path("linux-x86_64"),
                    self.zip_path("macos")]
        self.assertEqual(sorted(self.zips), sorted(expected))
        for path in expected:
            path.name.encode("ascii")  # ASCII file name
        sums = (self.out / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(sums), 3)
        seen = {}
        for line in sums:
            digest, name = line.split("  ", 1)
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
            seen[name] = digest
        for path in expected:
            self.assertIn(path.name, seen)
            self.assertEqual(seen[path.name],
                             hashlib.sha256(path.read_bytes()).hexdigest())

        notes = (self.out / "release_notes_draft.md").read_text(encoding="utf-8")
        self.assertTrue(notes.startswith("[中文](#中文说明) | [English](#english)"))
        for path in expected:
            self.assertIn(hashlib.sha256(path.read_bytes()).hexdigest(), notes)
        self.assertIn("11,704,832", notes)
        self.assertIn(SHA, notes)
        self.assertIn("Zadig", notes)

    def test_zip_layout_is_flat_ascii_and_clean(self):
        for path in self.zips:
            with zipfile.ZipFile(path) as zf:
                names = zf.namelist()
                for name in names:
                    name.encode("ascii")
                    self.assertFalse(name.startswith("/"), name)
                    self.assertNotIn("../", name)
                    low = name.lower()
                    for bad in FALSE_NAMES:
                        self.assertNotIn(bad.lower(), low.replace("_extract", "_extract"), name)
                    self.assertFalse(low.endswith(".bin"), name)
                self.assertIn("m1_rescue.py", names)
                self.assertIn("README.md", names)
                self.assertIn("README.zh-CN.md", names)
                self.assertIn("START-HERE.txt", names)
                self.assertIn("docs/cli.md", names)
                for name in names:
                    if name == "LICENSE" or name.startswith(("docs/", "wheels/", "runtime/")) or "." in name:
                        continue
                    self.fail("unexpected non-root entry %r" % name)

    def test_zip_internal_readme_links_resolve(self):
        import re
        for path in self.zips:
            with zipfile.ZipFile(path) as zf:
                names = set(zf.namelist())
                for md in ("README.md", "README.zh-CN.md"):
                    txt = zf.read(md).decode("utf-8")
                    for m in re.finditer(r"\]\(([^)]+)\)", txt):
                        u = m.group(1).strip()
                        if u.startswith(("http://", "https://", "#", "mailto:")):
                            continue
                        target = u.split("#")[0]
                        if target:
                            self.assertIn(target, names, "%s 内缺少 README 相对链接目标 %s" % (path.name, target))

    def test_windows_dependency_prompts_and_venv_retry_fix(self):
        import re
        with zipfile.ZipFile(self.zip_path("windows-x86_64")) as zf:
            bat = zf.read("start-rescue.bat").decode("ascii")
            # .venv 已存在但 pyusb 未装好时不能跳过安装直接运行，必须检查 import usb 后回 install
            self.assertIn(":check_venv", bat)
            self.assertIn('-c "import usb"', bat)
            m = re.search(r":check_venv(.*?)goto bootstrap", bat, re.S) or re.search(r":check_venv(.*?):bootstrap", bat, re.S)
            self.assertIsNotNone(m)
            self.assertIn("if errorlevel 1 goto install", m.group(1))
            # 首次下载提示联网与耗时、失败提示指向网络而非误报重装 Python，并自动打开中文图文指南
            self.assertIn("First run needs Internet", bat)
            self.assertIn("help\\windows-setup.html", bat)
            psec = re.search(r":pip_failed(.*?)pause", bat, re.S).group(1)
            self.assertIn("Internet", psec)
            self.assertNotIn("Install Python 3.10+ from python.org, then run this file again", psec)
            # 中文图文指南随包提供，含勾选 PATH、pyusb、Zadig 只绑 296b:0001 警告
            html = zf.read("help/windows-setup.html").decode("utf-8")
            self.assertIn("Add python.exe to PATH", html)
            self.assertIn("pyusb", html)
            self.assertIn("296b:0001", html)
            self.assertIn("Zadig", html)
            self.assertIn("千万别选你的鼠标", html)

    def test_m1_rescue_is_byte_identical(self):
        source = (REPO / "m1_rescue.py").read_bytes()
        for path in self.zips:
            with zipfile.ZipFile(path) as zf:
                self.assertEqual(zf.read("m1_rescue.py"), source)

    def test_start_here_has_bom_and_required_facts(self):
        for path in self.zips:
            with zipfile.ZipFile(path) as zf:
                data = zf.read("START-HERE.txt")
                self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
                text = data.decode("utf-8-sig")
                self.assertIn("296b:0001", text)
                self.assertIn("11,704,832", text)
                self.assertIn(SHA, text)
                self.assertIn("127.0.0.1", text)
                en = zf.read("START-HERE.en.txt")
                self.assertFalse(en.startswith(b"\xef\xbb\xbf"))
                self.assertIn(b"11,704,832", en)

    def test_windows_launcher(self):
        path = self.zip_path("windows-x86_64")
        with zipfile.ZipFile(path) as zf:
            data = zf.read("start-rescue.bat")
            self.assertTrue(all(byte < 128 for byte in data), "start-rescue.bat must be pure ASCII")
            text = data.decode("ascii")
            self.assertIn("m1_rescue.py", text)
            self.assertIn("pause", text)
            self.assertIn("runtime\\python.exe", text)
            self.assertIn(".venv\\Scripts\\python.exe", text)
            self.assertNotIn("start-rescue.sh", zf.namelist())
            self.assertNotIn("99-xacti-296b.rules", zf.namelist())
            self.assertIn("docs/platforms/windows-zadig.md", zf.namelist())
            self.assertIn("docs/platforms/linux-udev.md", zf.namelist())
            self.assertIn("docs/platforms/macos-notes.md", zf.namelist())
            self.assertIn("docs/ai-troubleshooting.md", zf.namelist())
            self.assertIn("LICENSE", zf.namelist())

    def test_unix_launchers_are_executable(self):
        for platform in ("linux-x86_64", "macos"):
            with zipfile.ZipFile(self.zip_path(platform)) as zf:
                info = zf.getinfo("start-rescue.sh")
                self.assertTrue((info.external_attr >> 16) & 0o111, "start-rescue.sh needs +x")
                self.assertTrue(all(b < 128 for b in zf.read("start-rescue.sh")))
                self.assertIn("libusb_package", zf.read("start-rescue.sh").decode("ascii"))
        with zipfile.ZipFile(self.zip_path("macos")) as zf:
            info = zf.getinfo("start-rescue.command")
            self.assertTrue((info.external_attr >> 16) & 0o111, "start-rescue.command needs +x")
            self.assertIn("start-rescue.sh", zf.read("start-rescue.command").decode("ascii"))
            self.assertIn("docs/platforms/macos-notes.md", zf.namelist())

    def test_linux_package_contains_udev_rule(self):
        with zipfile.ZipFile(self.zip_path("linux-x86_64")) as zf:
            self.assertIn("99-xacti-296b.rules", zf.namelist())
            rules = zf.read("99-xacti-296b.rules").decode("utf-8")
            self.assertIn('ATTR{idVendor}=="296b"', rules)
            self.assertIn('ATTR{idProduct}=="0001"', rules)
            self.assertIn('MODE="0666"', rules)
            self.assertIn("docs/platforms/linux-udev.md", zf.namelist())
            self.assertNotIn("docs/protocol.md", zf.namelist())
            self.assertNotIn("docs/protocol.zh-CN.md", zf.namelist())


class VendorAndEmbedTest(unittest.TestCase):
    def test_importlib_resources_zipp_bundled_and_start_sh_offline_unpack(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            vendor = tmp / "vendor"
            vendor.mkdir()
            make_wheel(vendor / "pyusb-1.3.1-py3-none-any.whl")
            make_wheel(vendor / "importlib_resources-7.1.0-py3-none-any.whl", top="importlib_resources")
            make_wheel(vendor / "zipp-4.1.2-py3-none-any.whl", top="zipp")
            make_wheel(vendor / "libusb_package-1.0.30.1-py3-none-win_amd64.whl", top="libusb_package")
            make_wheel(vendor / "libusb_package-1.0.30.1-py3-none-manylinux2014_x86_64.whl", top="libusb_package")
            make_wheel(vendor / "libusb_package-1.0.30.1-py3-none-macosx_11_0_arm64.whl", top="libusb_package")
            embed = tmp / "python-3.12.10-embed-amd64.zip"
            make_embed_zip(embed)

            out_l = tmp / "out_l"
            p = run_build(out_l, ["--vendor-dir", str(vendor), "--only", "linux"])
            self.assertEqual(p.returncode, 0, p.stderr)
            lz = out_l / ("yim1-usb-rescue-v%s-linux-x86_64.zip" % build_release.read_tool_version(REPO))
            with zipfile.ZipFile(lz) as zf:
                names = zf.namelist()
                for fn in ("pyusb-1.3.1-py3-none-any.whl",
                           "importlib_resources-7.1.0-py3-none-any.whl",
                           "zipp-4.1.2-py3-none-any.whl",
                           "libusb_package-1.0.30.1-py3-none-manylinux2014_x86_64.whl"):
                    self.assertIn("wheels/" + fn, names)
                self.assertNotIn("wheels/libusb_package-1.0.30.1-py3-none-win_amd64.whl", names)

            # Windows embed must pre-extract importlib_resources & win_amd64 libusb into runtime site-packages
            out_w = tmp / "out_w"
            p = run_build(out_w, ["--vendor-dir", str(vendor), "--win-embed", str(embed), "--only", "windows"])
            self.assertEqual(p.returncode, 0, p.stderr)
            wz = out_w / ("yim1-usb-rescue-v%s-windows-x86_64.zip" % build_release.read_tool_version(REPO))
            with zipfile.ZipFile(wz) as zf:
                names = zf.namelist()
                self.assertIn("runtime/Lib/site-packages/importlib_resources/__init__.py", names)
                self.assertIn("runtime/Lib/site-packages/usb/__init__.py", names)
                self.assertIn("runtime/Lib/site-packages/libusb_package/__init__.py", names)

            # Run start-rescue.sh offline branch on POSIX hosts with --version: no pip, no venv, no network.
            # On Windows runners bash is Git Bash: start-rescue.sh is not a Windows launcher, PYTHONPATH
            # and the python3 lookup (WindowsApps store alias) do not work like on Linux/macOS.
            if os.name != "nt" and shutil.which("bash"):
                sdir = tmp / "sh_run"
                sdir.mkdir()
                (sdir / "wheels").mkdir()
                with zipfile.ZipFile(lz) as zf:
                    (sdir / "start-rescue.sh").write_bytes(zf.read("start-rescue.sh"))
                    (sdir / "m1_rescue.py").write_bytes(zf.read("m1_rescue.py"))
                for wh in vendor.glob("pyusb-*.whl"):
                    shutil.copy(str(wh), str(sdir / "wheels" / wh.name))
                proc = subprocess.run(["bash", str(sdir / "start-rescue.sh"), "--version"],
                                      cwd=str(sdir), capture_output=True, text=True, timeout=60)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn("1.1.0", proc.stdout)
                self.assertTrue((sdir / ".offline_deps" / "usb" / "__init__.py").exists())
                self.assertFalse((sdir / ".venv").exists(), "离线 wheels 分支不应创建 .venv 或调用 pip")

    def test_vendor_dir_bundles_wheels(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            vendor = tmp / "wheels"
            vendor.mkdir()
            wheel = vendor / "pyusb-1.3.1-py3-none-any.whl"
            make_wheel(wheel)
            for platform, suffix in (("linux", "linux-x86_64"), ("windows", "windows-x86_64")):
                out = tmp / ("dist-" + platform)
                proc = run_build(out, ["--vendor-dir", str(vendor), "--only", platform])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                zips = list(out.glob("*.zip"))
                self.assertEqual(len(zips), 1, "as --only %s must produce one zip" % platform)
                path = out / ("yim1-usb-rescue-v%s-%s.zip"
                              % (build_release.read_tool_version(REPO), suffix))
                self.assertTrue(path.exists())
                with zipfile.ZipFile(path) as zf:
                    self.assertIn("wheels/pyusb-1.3.1-py3-none-any.whl", zf.namelist())

    def test_win_embed_runtime_and_site_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            embed = tmp / "python-3.12.0-embed-amd64.zip"
            make_embed_zip(embed)
            vendor = tmp / "vendor"
            vendor.mkdir()
            wheel = vendor / "pyusb-1.3.1-py3-none-any.whl"
            make_wheel(wheel)
            out = tmp / "dist"
            proc = run_build(out, ["--vendor-dir", str(vendor), "--win-embed", str(embed),
                                   "--only", "windows"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            path = out / ("yim1-usb-rescue-v%s-windows-x86_64.zip"
                          % build_release.read_tool_version(REPO))
            with zipfile.ZipFile(path) as zf:
                names = zf.namelist()
                self.assertIn("runtime/python.exe", names)
                self.assertIn("runtime/python312.zip", names)
                pth = zf.read("runtime/python312._pth").decode("utf-8")
                self.assertIn("..", pth.splitlines())
                self.assertIn("Lib/site-packages", pth.splitlines())
                self.assertIn("import site", pth.splitlines())
                self.assertIn("runtime/Lib/site-packages/usb/__init__.py", names)
                self.assertIn("wheels/pyusb-1.3.1-py3-none-any.whl", names)
                bat = zf.read("start-rescue.bat").decode("ascii")
                self.assertIn("if exist \"%~dp0runtime\\python.exe\"", bat)


class SafetyTest(unittest.TestCase):
    def test_blacklist_rejects_firmware_and_private_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp)
            (repo / "m1_rescue.py").write_text("TOOL_VERSION = '1.1.0'\n", encoding="utf-8")
            for name in ("firmware.bin", "BOOT.BIN", "MAIN.decoded.bin", "HANDOFF.md"):
                (repo / name).write_bytes(b"not firmware")
            (repo / "_extract").mkdir()
            (repo / "_extract" / "notes.txt").write_text("secret", encoding="utf-8")
            (repo / "__pycache__").mkdir()
            (repo / "__pycache__" / "x.pyc").write_bytes(b"x")
            (repo / "README.md").write_text("ok", encoding="utf-8")

            collected = build_release.collect_repo_files(repo)
            names = [p.name for p in collected]
            self.assertIn("m1_rescue.py", names)
            self.assertIn("README.md", names)
            for bad in FALSE_NAMES:
                self.assertNotIn(bad, names)
            for path in collected:
                self.assertTrue(build_release.is_allowed_name(path.name))

            with self.assertRaises(build_release.BuildError):
                build_release.write_zip(repo / "out.zip", [("firmware.bin", b"x", 0o100644)])
            with self.assertRaises(build_release.BuildError):
                build_release.write_zip(repo / "out.zip", [("docs/_extract/x.md", b"x", 0o100644)])
            with self.assertRaises(build_release.BuildError):
                build_release.write_zip(repo / "out.zip", [("中文.md", b"x", 0o100644)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
