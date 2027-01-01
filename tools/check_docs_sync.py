#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Documentation sync / consistency checks for yim1-usb-rescue.

Usage:
    python3 -I tools/check_docs_sync.py [--repo PATH]

Exit code 0 = all checks passed, non-zero = at least one check failed (each
problem is printed with its file and line).

Checks:
 1. Read the module-level literals of m1_rescue.py with ast (never import or run it).
 2. Both READMEs: identical first line with the language switcher links.
 3. Both READMEs contain the exact size, SHA-256, official download URL, every
    sub-command name, the flags, the version string and the full exit code table.
 4. The set of `python m1_rescue.py ...` command lines is identical in both READMEs.
 5. No personal absolute paths or private-tool markers anywhere in the repo text.
 6. Local relative markdown links in both READMEs and docs/*.md resolve.
 7. docs/protocol.zh-CN.md exists and is at least 50,000 bytes.

This script only reads files. It never touches USB, pyusb or the network.
"""

from __future__ import annotations

import argparse
import ast
import pathlib
import re
import sys

LINK_LINE = "[English](README.md) | [简体中文](README.zh-CN.md)"

REQUIRED_CONSTANTS = [
    "TOOL_VERSION",
    "EXPECT_SIZE",
    "EXPECT_SHA256",
    "EXIT_OK",
    "EXIT_FAIL",
    "EXIT_USAGE",
    "EXIT_NO_DEVICE",
    "EXIT_PROTOCOL",
    "EXIT_OPEN",
]

SUBCOMMANDS = ["doctor", "selftest", "probe", "rehearse", "flash", "bundle", "wizard", "serve", "ai"]

OFFICIAL_URL = "https://www.xiaoyi.com/weidan_download.html"

# Generic patterns that must never appear in any text file of the repo: personal
# home / user-profile absolute paths and private tool workspace directories.
# Written as regexes without any real username so this file itself is scanned
# cleanly and never embeds personal name fragments.
FORBIDDEN_MARKERS = [
    re.compile(r"/home/(?!\.{3}|<)[A-Za-z0-9._-]+/"),
    re.compile(r"[A-Za-z]:\\Users\\(?!\.{3}|<)[^\\/\s\"'<>]+"),
    re.compile(r"/Users/(?!Shared\b|\.{3}|<)[A-Za-z0-9._-]+/"),
    re.compile(r"\.[a-z0-9-]+/global-workspace/"),
]

TEXT_SUFFIXES = {
    ".md", ".py", ".txt", ".bat", ".sh", ".command", ".yml", ".yaml",
    ".toml", ".cfg", ".ini", ".json", ".rules", ".in", ".rst",
}

SKIP_DIRS = {"dist", "build", ".git", "__pycache__", ".venv", "venv"}

EXIT_KEYWORDS_EN = {
    0: "success",
    1: "general failure",
    2: "usage",
    3: "not found",
    4: "protocol",
    5: "cannot open",
}

EXIT_KEYWORDS_ZH = {
    0: "成功",
    1: "一般失败",
    2: "参数",
    3: "未找到",
    4: "通信",
    5: "打不开",
}

COMMAND_RE = re.compile(r"(?:python3|python)\s+(?:-I\s+)?m1_rescue\.py(.*)$")
FENCE_RE = re.compile(r"^(?:```|~~~)")


class Problems:
    def __init__(self) -> None:
        self.items = []

    def add(self, where: str, message: str) -> None:
        self.items.append("%s: %s" % (where, message))

    def __bool__(self) -> bool:
        return bool(self.items)


def load_constants(repo: pathlib.Path):
    """Return (values, problems) for the required module-level literals."""
    path = repo / "m1_rescue.py"
    problems = Problems()
    if not path.exists():
        problems.add("m1_rescue.py", "file not found; cannot read constants")
        return {}, problems

    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        problems.add("m1_rescue.py", "cannot parse: %s" % exc)
        return {}, problems

    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in REQUIRED_CONSTANTS:
                    try:
                        values[target.id] = ast.literal_eval(node.value)
                    except (ValueError, SyntaxError):
                        problems.add("m1_rescue.py:%d" % node.lineno,
                                     "%s is not a literal" % target.id)
    missing = [name for name in REQUIRED_CONSTANTS if name not in values]
    if missing:
        problems.add("m1_rescue.py", "missing module-level literals: %s" % ", ".join(missing))
    return values, problems


def extract_commands(text: str):
    """Collect normalized command signatures from fenced blocks / indented lines."""
    commands = []
    in_fence = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if FENCE_RE.match(line.strip()):
            in_fence = not in_fence
            continue
        candidate = None
        if in_fence:
            candidate = line.strip()
        elif line.startswith("    ") or line.startswith("\t"):
            candidate = line.strip()
        if not candidate:
            continue
        match = COMMAND_RE.match(candidate)
        if not match:
            continue
        rest = match.group(1)
        # drop a trailing comment only when it is clearly separated
        if "  #" in rest:
            rest = rest.split("  #", 1)[0]
        tokens = rest.split()
        if not tokens:
            continue
        head = tokens[0]
        flags = sorted({tok.split("=", 1)[0] for tok in tokens[1:] if tok.startswith("-")})
        commands.append(tuple([head] + flags))
    return commands


def check_readmes(repo: pathlib.Path, values, problems: Problems) -> None:
    size_text = "11,704,832"
    sha = values.get("EXPECT_SHA256", "")
    version = values.get("TOOL_VERSION", "")

    readmes = {"README.md": "en", "README.zh-CN.md": "zh"}
    texts = {}
    for name, lang in readmes.items():
        path = repo / name
        if not path.exists():
            problems.add(name, "file not found")
            continue
        text = path.read_text(encoding="utf-8")
        texts[name] = text
        first = text.splitlines()[0] if text.splitlines() else ""
        if first.strip() != LINK_LINE:
            problems.add("%s:1" % name, "first line must be exactly %r, got %r" % (LINK_LINE, first))

        required = [size_text, sha, OFFICIAL_URL, "--firmware", "--confirm-write", "--lang"]
        for sub in SUBCOMMANDS:
            required.append(sub)
        for token in required:
            if not token:
                continue
            if token not in text:
                problems.add(name, "missing required token %r" % token)
        if version:
            if ("v" + version) not in text and version not in text:
                problems.add(name, "missing version string %r / 'v%s'" % (version, version))

        keywords = EXIT_KEYWORDS_ZH if lang == "zh" else EXIT_KEYWORDS_EN
        for code, keyword in keywords.items():
            hit = False
            for line in text.splitlines():
                if ("`%d`" % code) not in line and ("| %d " % code) not in line:
                    continue
                haystack = line if lang == "zh" else line.lower()
                needle = keyword if lang == "zh" else keyword
                if needle in haystack:
                    hit = True
                    break
            if not hit:
                problems.add(name, "exit code %d row with keyword %r not found" % (code, keyword))

    if len(texts) == 2:
        left = extract_commands(texts["README.md"])
        right = extract_commands(texts["README.zh-CN.md"])
        only_left = sorted(set(left) - set(right))
        only_right = sorted(set(right) - set(left))
        if only_left:
            problems.add("README.md", "command patterns not present in README.zh-CN.md: %s" % only_left)
        if only_right:
            problems.add("README.zh-CN.md", "command patterns not present in README.md: %s" % only_right)
        if not left and not right:
            problems.add("README.md", "no 'python m1_rescue.py ...' commands found in code blocks")


def iter_text_files(repo: pathlib.Path):
    for path in sorted(repo.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        yield path


def check_forbidden_markers(repo: pathlib.Path, problems: Problems) -> None:
    for path in iter_text_files(repo):
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for pattern in FORBIDDEN_MARKERS:
                if pattern.search(line):
                    rel = path.relative_to(repo).as_posix()
                    problems.add("%s:%d" % (rel, lineno),
                                 "forbidden marker pattern matched: %s" % pattern.pattern)


LINK_RE = re.compile(r"\]\(([^)]+)\)")


def check_local_links(repo: pathlib.Path, problems: Problems) -> None:
    targets = [repo / "README.md", repo / "README.zh-CN.md"]
    docs_dir = repo / "docs"
    if docs_dir.is_dir():
        targets.extend(sorted(docs_dir.rglob("*.md")))
    for path in targets:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            for raw in LINK_RE.findall(line):
                target = raw.strip()
                if target.startswith("<") and target.endswith(">"):
                    target = target[1:-1].strip()
                low = target.lower()
                if (not target or low.startswith("http://") or low.startswith("https://")
                        or low.startswith("mailto:") or target.startswith("#")):
                    continue
                target = target.split("#", 1)[0]
                if not target:
                    continue
                resolved = (path.parent / target)
                if not resolved.exists():
                    rel = path.relative_to(repo).as_posix()
                    problems.add("%s:%d" % (rel, lineno),
                                 "relative link target does not exist: %s" % raw)


def check_protocol_archive(repo: pathlib.Path, problems: Problems) -> None:
    path = repo / "docs" / "protocol.zh-CN.md"
    if not path.exists():
        problems.add("docs/protocol.zh-CN.md", "file not found")
        return
    size = path.stat().st_size
    if size < 50000:
        problems.add("docs/protocol.zh-CN.md", "only %d bytes, expected >= 50000" % size)


def run_checks(repo: pathlib.Path) -> Problems:
    problems = Problems()
    values, const_problems = load_constants(repo)
    problems.items.extend(const_problems.items)
    check_readmes(repo, values, problems)
    check_forbidden_markers(repo, problems)
    check_local_links(repo, problems)
    check_protocol_archive(repo, problems)
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Check README/docs consistency (offline).")
    parser.add_argument("--repo", default=None,
                        help="repository root (default: parent of this script's directory)")
    args = parser.parse_args(argv)

    if args.repo:
        repo = pathlib.Path(args.repo).resolve()
    else:
        repo = pathlib.Path(__file__).resolve().parent.parent

    if not repo.is_dir():
        print("ERROR: repo path does not exist: %s" % repo)
        return 2

    problems = run_checks(repo)
    if problems:
        print("FAIL (%d problem(s)):" % len(problems.items))
        for item in problems.items:
            print("  - %s" % item)
        return 1

    print("OK: docs sync checks passed for %s" % repo)
    return 0


if __name__ == "__main__":
    sys.exit(main())
