#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the yim1-usb-rescue release zips (offline, no USB, no network).

Usage:
    python3 -I tools/build_release.py [--out DIR] [--repo PATH]
        [--vendor-dir DIR] [--win-embed PATH] [--skip-tests]
        [--only {windows,linux,macos}]

Behaviour:
 1. Unless --skip-tests is given, run the offline unit tests of the repo.
    A failing test run aborts the build and produces no zip.
 2. Read TOOL_VERSION from repo/m1_rescue.py with ast (never import it).
 3. For each selected platform write a flat zip (no outer folder) whose file
    names are 100% ASCII, plus SHA256SUMS.txt and release_notes_draft.md.
 4. Print a JSON summary of the produced zips.

The script refuses to package firmware or proprietary images (*.bin, *_extract*,
HANDOFF.md, *__pycache__*, *.pyc) and refuses any non-ASCII archive name.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import zipfile

EXPECT_VERSION_FALLBACK = "1.1.0"

PLATFORMS = ("windows", "linux", "macos")

SKIP_DIRS = {"dist", "build", ".git", "__pycache__", ".venv", "venv", "release_out"}

LAUNCHER_MODE = 0o100755
FILE_MODE = 0o100644

PLATFORM_DOC = {
    "windows": "windows-zadig.md",
    "linux": "linux-udev.md",
    "macos": "macos-notes.md",
}

ZIP_SUFFIX = {
    "windows": "windows-x86_64",
    "linux": "linux-x86_64",
    "macos": "macos",
}

START_HEADER_ZH = """\
小蚁 M1 USB 救砖工具 (yim1-usb-rescue) — 请先读我
====================================================
Windows：双击 start-rescue.bat
Linux：  在终端里运行 bash start-rescue.sh
macOS：  双击 start-rescue.command（或 bash start-rescue.sh）
启动后会自动打开救砖网页；没有弹出就把黑窗口里 http://127.0.0.1 开头的短网址复制到浏览器。
黑色终端窗口是发动机：最小化即可，千万不要关。
刷写阶段不要拔线、不要拆电池、不要关电脑；末包后相机自己关机、USB 断开（约 4 分钟）= 成功。
官方固件不在包里：大小必须 11,704,832 字节，SHA-256 92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4。
====================================================

"""

START_HEADER_EN = """\
Xiaoyi M1 USB Rescue (yim1-usb-rescue) - START HERE
==================================================
Windows: double-click start-rescue.bat
Linux:   run `bash start-rescue.sh` in a terminal
macOS:   double-click start-rescue.command (or `bash start-rescue.sh`)
The launcher opens the rescue page in your browser automatically.
If it does not open, copy the http://127.0.0.1 short URL from the console into any browser.
The black console window is the rescue engine: minimize it, never close it.
Do not unplug, remove the battery or power off during the write. The camera powering
itself off with USB detaching (~4 minutes) means success.
Official firmware is not bundled: exactly 11,704,832 bytes with SHA-256
92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4.
==================================================

"""

START_BAT = r"""@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0runtime\python.exe" goto runtime
if exist "%~dp0.venv\Scripts\python.exe" goto check_venv
goto bootstrap

:runtime
echo [INFO] Using bundled Python runtime in this package.
"%~dp0runtime\python.exe" "%~dp0m1_rescue.py" %*
goto finish

:check_venv
echo [1/3] Found existing local environment (.venv). Checking USB library...
"%~dp0.venv\Scripts\python.exe" -c "import usb" >nul 2>nul
if errorlevel 1 goto install
goto run

:bootstrap
echo [1/3] Setting up local Python environment for this tool...
py -3 -m venv .venv
if exist ".venv\Scripts\python.exe" goto install
python -m venv .venv
if exist ".venv\Scripts\python.exe" goto install
echo.
echo [NEED PYTHON] Python 3.10+ was NOT found on this computer.
echo Opening the Chinese step-by-step setup guide in your browser...
echo In that guide, download Python from python.org and CHECK the box:
echo   "Add python.exe to PATH"  (bottom of the very first installer screen!)
if exist "%~dp0help\windows-setup.html" start "" "%~dp0help\windows-setup.html"
echo After installing Python, close this window and double-click start-rescue.bat again.
pause
exit /b 1

:install
echo [2/3] Installing USB libraries (pyusb and libusb-package)...
echo First run needs Internet (about 1-3 minutes). Do NOT close this window while downloading.
if exist "wheels\pyusb-*.whl" goto install_offline
".venv\Scripts\python.exe" -m pip install --timeout 60 pyusb libusb-package
if errorlevel 1 goto pip_failed
goto run

:install_offline
echo Installing from bundled offline wheels (no Internet needed)...
".venv\Scripts\python.exe" -m pip install --no-index --find-links wheels --timeout 60 pyusb libusb-package
if errorlevel 1 goto pip_failed
goto run

:run
echo [3/3] Starting the rescue tool... Keep this black window open!
".venv\Scripts\python.exe" "%~dp0m1_rescue.py" %*
goto finish

:pip_failed
echo.
echo [DOWNLOAD FAILED] Could not install pyusb / libusb-package from PyPI.
echo This is usually an Internet timeout or PyPI access issue, NOT your camera.
echo Your camera flash was NOT touched.
echo A Chinese retry guide with mirror commands is opening in your browser...
if exist "%~dp0help\windows-setup.html" start "" "%~dp0help\windows-setup.html"
echo Or simply double-click start-rescue.bat again after checking Internet (it will resume setup).
pause
exit /b 1

:finish
echo.
echo You can close this window now. If the rescue page is still open, this console is its engine.
pause
exit /b 0
"""

START_SH = r"""#!/usr/bin/env bash
set -u
cd "$(dirname "$0")" || exit 1

PY=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    PY="$candidate"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.8+ was not found. Please install Python 3 from your package manager (python3) and run this again."
  exit 1
fi

if [ -d wheels ] && ls wheels/pyusb*.whl >/dev/null 2>&1; then
  echo "Using bundled offline wheels (no Internet, no pip, no venv needed)..."
  "$PY" - <<'PYEOF'
import glob, os, platform, zipfile
dest = os.path.abspath(".offline_deps")
os.makedirs(dest, exist_ok=True)
mach = platform.machine().lower()
chosen = []
for w in sorted(glob.glob("wheels/*.whl")):
    base = os.path.basename(w).lower()
    if not (base.startswith("pyusb-") or base.startswith("libusb_package-") or base.startswith("packaging-") or base.startswith("importlib_resources-") or base.startswith("zipp-")):
        continue
    if "macosx" in base:
        is_arm = mach in ("arm64", "aarch64")
        if "universal2" in base or ("arm64" in base and is_arm) or ("x86_64" in base and not is_arm and "arm64" not in base):
            chosen.append(w)
        continue
    chosen.append(w)
for w in chosen:
    with zipfile.ZipFile(w) as zf:
        for info in zf.infolist():
            name = info.filename
            if name.endswith("/"):
                continue
            parts = name.split("/")
            if len(parts) > 1 and parts[0].endswith(".data"):
                continue
            if name.startswith("/") or ".." in parts:
                continue
            target = os.path.join(dest, *parts)
            parent = os.path.dirname(target)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(target, "wb") as out:
                out.write(zf.read(name))
print("Offline wheels unpacked:", len(chosen))
PYEOF
  PYTHONPATH="$PWD/.offline_deps" "$PY" m1_rescue.py "$@"
  rc=$?
  exit $rc
fi

if [ ! -x .venv/bin/python ]; then
  "$PY" -m venv .venv || {
    echo "Could not create a local virtual environment (.venv). Install the python3-venv package and try again."
    exit 1
  }
  rm -f .venv/.deps-installed
fi

P=".venv/bin/python"
if [ ! -f .venv/.deps-installed ]; then
  if [ -d wheels ] && ls wheels/pyusb*.whl >/dev/null 2>&1; then
    pkgs="pyusb"
    if ls wheels/libusb_package*.whl >/dev/null 2>&1; then
      pkgs="pyusb libusb-package"
    fi
    echo "Installing dependencies from the bundled offline wheels..."
    "$P" -m pip install --no-index --find-links wheels $pkgs || "$P" -m pip install pyusb
  else
    echo "Installing dependencies (pyusb)..."
    "$P" -m pip install pyusb
  fi
  if [ $? -eq 0 ]; then
    touch .venv/.deps-installed
  else
    echo "Could not install the Python dependencies; the tool will still try to start."
  fi
fi

"$P" m1_rescue.py "$@"
rc=$?
exit $rc
"""

START_COMMAND = r"""#!/bin/bash
cd "$(dirname "$0")" || exit 1
bash "$(dirname "$0")/start-rescue.sh" "$@"
read -r -p "Press Enter to close this window..."
"""


class BuildError(Exception):
    pass


def is_allowed_name(name: str) -> bool:
    """Hard blacklist: firmware binaries and private analysis artifacts."""
    if not name:
        return False
    try:
        name.encode("ascii")
    except UnicodeEncodeError:
        return False
    low = name.lower()
    if low.endswith(".bin"):
        return False
    if low.endswith(".pyc"):
        return False
    for bad in ("_extract", "handoff.md", "__pycache__", "ai排障提示词.md", ".decoded"):
        if bad in low:
            return False
    return True


def read_tool_version(repo: pathlib.Path) -> str:
    path = repo / "m1_rescue.py"
    if not path.exists():
        raise BuildError("repo does not contain m1_rescue.py: %s" % repo)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "TOOL_VERSION":
                    try:
                        return str(ast.literal_eval(node.value))
                    except (ValueError, SyntaxError):
                        raise BuildError("TOOL_VERSION is not a literal")
    raise BuildError("TOOL_VERSION not found in m1_rescue.py")


def read_string_constant(repo: pathlib.Path, name: str) -> str:
    """Read a top-level string literal constant from m1_rescue.py via AST (never import)."""
    path = repo / "m1_rescue.py"
    if not path.exists():
        raise BuildError("repo does not contain m1_rescue.py: %s" % repo)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    try:
                        val = ast.literal_eval(node.value)
                    except (ValueError, SyntaxError):
                        raise BuildError("%s is not a literal" % name)
                    if not isinstance(val, str):
                        raise BuildError("%s is not a string literal" % name)
                    return val
    raise BuildError("%s not found in m1_rescue.py" % name)


def collect_repo_files(repo: pathlib.Path):
    """All packageable files of the repo, filtered by the hard blacklist."""
    found = []
    for path in sorted(repo.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not is_allowed_name(path.name):
            continue
        found.append(path)
    return found


def zip_time():
    return (1980, 1, 1, 0, 0, 0)


def write_zip(path: pathlib.Path, entries) -> None:
    """entries: list of (arcname, bytes, mode)."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for arcname, data, mode in entries:
            if not is_allowed_name(arcname):
                raise BuildError("refusing to package %r (blacklist or non-ASCII)" % arcname)
            info = zipfile.ZipInfo(arcname, date_time=zip_time())
            info.create_system = 3
            info.external_attr = mode << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)


def read_bytes(path: pathlib.Path) -> bytes:
    return path.read_bytes()


PURE_PY_WHEEL_PREFIXES = ("pyusb-", "packaging-", "importlib_resources-", "zipp-")


def wheel_names(vendor_dir, platform: str):
    if vendor_dir is None:
        return []
    vendor = pathlib.Path(vendor_dir)
    if not vendor.is_dir():
        return []
    matched = []
    for path in sorted(vendor.glob("*.whl")):
        low = path.name.lower()
        if low.startswith(PURE_PY_WHEEL_PREFIXES):
            matched.append(path)
            continue
        if not low.startswith("libusb_package") and not low.startswith("libusb-package"):
            continue
        if platform == "windows" and "win_amd64" in low:
            matched.append(path)
        elif platform == "linux" and "x86_64" in low and "aarch64" not in low and ("manylinux" in low or "linux_x86_64" in low):
            matched.append(path)
        elif platform == "macos" and "macosx" in low:
            matched.append(path)
    return matched


def wheel_files_for_site_packages(path: pathlib.Path):
    """Return [(relative_path, bytes)] for a pure platlib wheel."""
    out = []
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            if name.endswith("/"):
                continue
            parts = name.split("/")
            if len(parts) > 1 and parts[0].endswith(".data"):
                # data/scripts headers are not needed for pure Python wheels
                continue
            out.append((name, zf.read(name)))
    return out


def rewrite_pth(content: bytes) -> bytes:
    keep = []
    for line in content.decode("utf-8", "replace").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            if "import site" in stripped:
                keep.append("import site")
            continue
        keep.append(stripped)
    for extra in (".", "..", "Lib/site-packages"):
        if extra not in keep:
            keep.append(extra)
    if "import site" not in keep:
        keep.append("import site")
    return ("\n".join(keep) + "\n").encode("utf-8")


def win_embed_entries(embed_path: pathlib.Path, wheels):
    entries = []
    pth_name = None
    pth_written = False
    with zipfile.ZipFile(embed_path) as zf:
        for info in zf.infolist():
            name = info.filename
            if name.endswith("/"):
                continue
            if name.startswith("/") or ".." in pathlib.PurePosixPath(name).parts:
                raise BuildError("unsafe path inside embed zip: %r" % name)
            data = zf.read(name)
            arc = "runtime/" + name
            if re.match(r"python\d+\.zip$", name):
                entries.append((arc, data, FILE_MODE))
            elif name.endswith("._pth"):
                pth_name = arc
                entries.append((arc, rewrite_pth(data), FILE_MODE))
                pth_written = True
            else:
                entries.append((arc, data, FILE_MODE))
    for wheel in wheels:
        for rel, data in wheel_files_for_site_packages(wheel):
            entries.append(("runtime/Lib/site-packages/" + rel, data, FILE_MODE))
    if not pth_written and pth_name is None:
        entries.append(("runtime/python312._pth", rewrite_pth(b"python312.zip\n.\n# import site\n"), FILE_MODE))
    return entries


SECTION_KEYWORDS_ZH = ("老规矩①", "老规矩②", "30 秒上手", "老规矩③", "退出码")
SECTION_KEYWORDS_EN = ("Own-AI", "1. Can it be rescued", "2. 30-Second Quickstart", "CLI Reference")


def markdown_to_text(md: str) -> str:
    text = md
    text = re.sub(r"<details[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</details>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<summary>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</summary>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"^`{3,}[A-Za-z0-9_-]*$", "", text, flags=re.MULTILINE)
    text = text.replace("**", "")
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", text)
    text = re.sub(r"^#+\s*", "", text, flags=re.MULTILINE)
    return text


def extract_sections(md: str, keywords) -> str:
    lines = md.splitlines()
    sections = []
    current = None
    for line in lines:
        if line.startswith("## "):
            if current is not None:
                sections.append(current)
            current = [line]
        elif current is not None:
            current.append(line)
    if current is not None:
        sections.append(current)
    chosen = []
    for section in sections:
        head = section[0]
        if any(keyword in head for keyword in keywords):
            chosen.append("\n".join(section))
    return "\n\n".join(chosen)


def start_here_text(repo: pathlib.Path, name: str, header: str, keywords) -> str:
    path = repo / name
    if not path.exists():
        raise BuildError("missing %s in repo" % name)
    md = path.read_text(encoding="utf-8")
    body = extract_sections(md, keywords)
    if not body.strip():
        body = md
    return header + markdown_to_text(body).strip() + "\n"


def release_notes(version: str, zips) -> str:
    rows = []
    for item in zips:
        label = {"windows": "Windows x86_64 ⚠️ untested on hardware",
                 "linux": "Linux x86_64 ✅ verified on hardware",
                 "macos": "macOS ⚠️ untested on hardware"}[item["platform"]]
        if item.get("embedded_python") and item.get("offline_wheels"):
            bundled = "Python runtime + offline wheels / 内嵌运行时与离线依赖"
        elif item.get("offline_wheels"):
            bundled = "Offline wheels only (system python3) / 内置离线依赖（用系统 python3）"
        else:
            bundled = "Source only (pip on first run) / 纯源码（首跑需联网 pip）"
        rows.append("| %s | `%s` | %s | %d | `%s` |" % (
            label, item["name"], bundled, item["size"], item["sha256"]))
    table = "\n".join(rows)
    return """[中文](#中文说明) | [English](#english)

# yim1-usb-rescue v%s

## 中文说明

小蚁 M1 USB 救砖工具 v%s。通过机身自带 BOOT USB 通道（`296b:0001`，XACTI DSC (for BOOT)）
把官方 3.2-cn 固件写回 **MAIN** 分区。**只写 MAIN**；写 BOOT（`0x66`）与 IPL（`0x64`）永久硬禁。

| 平台 | 压缩包 | 内嵌内容 / Bundled | 大小（字节） | SHA-256 |
|---|---|---|---|---|
%s

下载后**右键全部解压**，按系统运行启动器：Windows `start-rescue.bat`、
Linux `bash start-rescue.sh`、macOS `start-rescue.command`。浏览器会自动打开救砖网页
（没弹出就复制黑窗口里 `http://127.0.0.1:18633` 开头的短网址）；黑色窗口是发动机，最小化即可。

固件不在包里：官方 3.2-cn，大小必须 **11,704,832** 字节，SHA-256
`92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4`
（3.2-f3 与任何改版包一律拒绝，无 `--force`）。下载页：<https://www.xiaoyi.com/weidan_download.html>。

> ⚠️ Windows 用 Zadig 时只给 `296b:0001` / `XACTI DSC (for BOOT)` 绑 **WinUSB**，
> 千万别选鼠标、键盘或其他设备替换驱动；设备管理器里黄色感叹号（Code 28）是正常的。

末包发出后相机自己关机、USB 断开（约 240 秒 / 约 4 分钟量级）= 成功，不要重刷。
屏幕红/绿/蓝循环是屏幕延长排线断裂的硬件问题，不是固件问题。

致谢：感谢群友 **ر番茄君ر** 的救砖完整文档与极简参考脚本成果（[原作出处](https://github.com/XiaoyiM1-reverse/yim1-m1-repro/blob/main/rescue/YI_M1_救砖完整文档.md)）为本项目的参考来源之一。

## English

Xiaoyi M1 USB rescue tool v%s. It writes the official 3.2-cn firmware back to
**MAIN** through the camera's built-in BOOT USB channel (`296b:0001`,
`XACTI DSC (for BOOT)`). MAIN only: writing BOOT (`0x66`) or IPL (`0x64`) is
permanently blocked.

| Platform | Archive | Bundled | Size (bytes) | SHA-256 |
|---|---|---|---|---|
%s

Windows Release zips with `runtime/` include official Python 3.12 embedded + offline wheels
(no Python install, no Internet). Linux/macOS Release zips with `wheels/` unpack offline
dependencies locally without pip/Internet (system `python3` required).

Extract the whole archive, then start the launcher for your OS
(`start-rescue.bat` / `bash start-rescue.sh` / `start-rescue.command`). The rescue
page opens in your browser automatically; if not, paste the `http://127.0.0.1:18633`
short URL from the console. The console window is the engine: minimize it, never close it.

Firmware is not bundled. Official 3.2-cn only: exactly **11,704,832** bytes, SHA-256
`92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4`.
Download page: <https://www.xiaoyi.com/weidan_download.html>.

> ⚠️ On Windows, bind WinUSB with Zadig to `296b:0001` / `XACTI DSC (for BOOT)` only.
> Never replace the driver of a mouse, keyboard or any other device. A yellow mark
> (Code 28) in Device Manager is normal.

After the final packet the camera powers itself off and USB detaches (order of 240 s /
4 minutes) - that is success, do not re-flash. A red/green/blue screen loop is a broken
screen flex cable (hardware), not firmware.

Acknowledgments: thanks to group member **ر番茄君ر** for the rescue walkthrough document and minimal reference scripts ([original source](https://github.com/XiaoyiM1-reverse/yim1-m1-repro/blob/main/rescue/YI_M1_救砖完整文档.md)), one of the reference sources of this project.
""" % (version, version, table, version, table)


def run_tests(repo: pathlib.Path) -> None:
    cmd = [sys.executable, "-I", "-m", "unittest", "discover", "-s", str(repo / "tests"),
           "-p", "test_*.py"]
    print("Running offline tests: %s" % " ".join(cmd))
    proc = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True, timeout=600)
    tail = (proc.stderr or "") + (proc.stdout or "")
    if proc.returncode != 0:
        print("Tests FAILED (exit %d). No zip was produced." % proc.returncode)
        for line in tail.strip().splitlines()[-40:]:
            print("  " + line)
        raise BuildError("offline tests failed")
    for line in tail.strip().splitlines()[-3:]:
        print("  " + line)


def build_platform(repo: pathlib.Path, platform: str, version: str, vendor_dir, win_embed):
    entries = []
    m1 = repo / "m1_rescue.py"
    entries.append(("m1_rescue.py", read_bytes(m1), FILE_MODE))
    for name in ("README.md", "README.zh-CN.md"):
        entries.append((name, read_bytes(repo / name), FILE_MODE))

    entries.append(("START-HERE.txt",
                    ("\ufeff" + start_here_text(repo, "README.zh-CN.md", START_HEADER_ZH,
                                                SECTION_KEYWORDS_ZH)).encode("utf-8"),
                    FILE_MODE))
    entries.append(("START-HERE.en.txt",
                    start_here_text(repo, "README.md", START_HEADER_EN,
                                    SECTION_KEYWORDS_EN).encode("utf-8"),
                    FILE_MODE))

    doc_cli = repo / "docs" / "cli.md"
    if not doc_cli.exists():
        raise BuildError("missing docs/cli.md")
    entries.append(("docs/cli.md", read_bytes(doc_cli), FILE_MODE))
    # Include all small text docs referenced by README relative links so offline zip READMEs never 404.
    doc_ai = repo / "docs" / "ai-troubleshooting.md"
    if not doc_ai.exists():
        raise BuildError("missing docs/ai-troubleshooting.md")
    entries.append(("docs/ai-troubleshooting.md", read_bytes(doc_ai), FILE_MODE))
    lic = repo / "LICENSE"
    if lic.exists():
        entries.append(("LICENSE", read_bytes(lic), FILE_MODE))
    for plat_key in ("windows", "linux", "macos"):
        pname = PLATFORM_DOC[plat_key]
        ppath = repo / "docs" / "platforms" / pname
        if not ppath.exists():
            raise BuildError("missing %s" % ppath)
        entries.append(("docs/platforms/" + pname, read_bytes(ppath), FILE_MODE))

    if platform == "windows":
        entries.append(("start-rescue.bat", START_BAT.encode("ascii"), LAUNCHER_MODE))
        guide_html = read_string_constant(repo, "SETUP_GUIDE_ZH_HTML").encode("utf-8")
        entries.append(("help/windows-setup.html", guide_html, FILE_MODE))
    if platform in ("linux", "macos"):
        entries.append(("start-rescue.sh", START_SH.encode("ascii"), LAUNCHER_MODE))
    if platform == "macos":
        entries.append(("start-rescue.command", START_COMMAND.encode("ascii"), LAUNCHER_MODE))
    if platform == "linux":
        rules = repo / "packaging" / "linux" / "99-xacti-296b.rules"
        if not rules.exists():
            raise BuildError("missing packaging/linux/99-xacti-296b.rules")
        entries.append(("99-xacti-296b.rules", read_bytes(rules), FILE_MODE))

    wheels = wheel_names(vendor_dir, platform)
    for wheel in wheels:
        entries.append(("wheels/" + wheel.name, read_bytes(wheel), FILE_MODE))
    if not wheels:
        print("WARNING: No offline wheels bundled for %s; launcher will pip install "
              "on first run unless --vendor-dir supplied." % platform)

    if platform == "windows" and win_embed is not None:
        entries.extend(win_embed_entries(pathlib.Path(win_embed), wheels))

    name = "yim1-usb-rescue-v%s-%s.zip" % (version, ZIP_SUFFIX[platform])
    return name, entries


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build offline release zips.")
    parser.add_argument("--out", default=None, help="output directory (default: <repo>/dist)")
    parser.add_argument("--repo", default=None, help="repository root (default: script parent)")
    parser.add_argument("--vendor-dir", default=None, help="directory with pyusb*.whl / libusb_package*.whl")
    parser.add_argument("--win-embed", default=None, help="official Windows embeddable zip (optional)")
    parser.add_argument("--skip-tests", action="store_true", help="do not run the offline unit tests")
    parser.add_argument("--only", choices=PLATFORMS, default=None, help="build only one platform")
    args = parser.parse_args(argv)

    repo = pathlib.Path(args.repo).resolve() if args.repo else pathlib.Path(__file__).resolve().parent.parent
    out = pathlib.Path(args.out).resolve() if args.out else repo / "dist"
    if not repo.is_dir():
        print("ERROR: repo path does not exist: %s" % repo)
        return 2

    try:
        if not args.skip_tests:
            run_tests(repo)
        version = read_tool_version(repo)
        print("Building yim1-usb-rescue v%s from %s" % (version, repo))
        platforms = [args.only] if args.only else list(PLATFORMS)
        out.mkdir(parents=True, exist_ok=True)
        results = []
        for platform in platforms:
            name, entries = build_platform(repo, platform, version, args.vendor_dir, args.win_embed)
            path = out / name
            write_zip(path, entries)
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            results.append({
                "platform": platform,
                "name": name,
                "path": str(path),
                "size": len(data),
                "sha256": digest,
                "offline_wheels": any(arc.startswith("wheels/") for arc, _, _ in entries),
                "embedded_python": any(arc == "runtime/python.exe" for arc, _, _ in entries),
            })
            print("Built %s (%d bytes, sha256 %s)" % (name, len(data), digest))
    except BuildError as exc:
        print("BUILD FAILED: %s" % exc)
        return 1
    except subprocess.TimeoutExpired:
        print("BUILD FAILED: offline tests timed out")
        return 1

    sums = "".join("%s  %s\n" % (item["sha256"], item["name"]) for item in results)
    (out / "SHA256SUMS.txt").write_text(sums, encoding="utf-8")
    (out / "release_notes_draft.md").write_text(release_notes(version, results), encoding="utf-8")

    summary = {"version": version, "out": str(out), "zips": results}
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
