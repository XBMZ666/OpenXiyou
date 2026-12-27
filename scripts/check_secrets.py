#!/usr/bin/env python3
"""在提交前检查密钥；只报告文件路径，不显示匹配内容或密钥。"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRIVATE_FILES = {"config/private.json", "config/private.local.json"}
SENSITIVE_NAMES = {".env", ".env.local", ".env.production"}
DEEPSEEK_KEY = re.compile(rb"sk-[A-Za-z0-9]{20,}")
TEXT_SUFFIXES = {".py", ".js", ".mjs", ".html", ".css", ".json", ".sh", ".md", ".txt"}
EXCLUDED_DIRS = {".git", ".workbuddy", ".venv", "models", ".cache"}


def inspect_content(relative_path: str, content: bytes, staged: bool) -> list[str]:
    problems = []
    if relative_path in PRIVATE_FILES or relative_path in SENSITIVE_NAMES:
        problems.append("私密文件不能提交" if staged else "本机私密文件应被 Git 排除")
        return problems
    if relative_path.endswith(".pem") or relative_path.endswith(".key"):
        problems.append("密钥或证书文件不能提交")
    if DEEPSEEK_KEY.search(content):
        problems.append("发现疑似 DeepSeek 密钥")
    if relative_path.endswith(".json"):
        try:
            data = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict) and data.get("deepseek_api_key"):
            problems.append("发现非空 DeepSeek 密钥字段")
    return problems


def working_tree_files() -> list[Path]:
    files = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or EXCLUDED_DIRS.intersection(path.parts):
            continue
        relative = path.relative_to(ROOT).as_posix()
        if relative in PRIVATE_FILES:
            continue
        if path.suffix in TEXT_SUFFIXES or path.name == ".gitignore":
            files.append(path)
    return files


def staged_files() -> list[str]:
    result = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
        capture_output=True,
        check=True,
    )
    return [item.decode("utf-8") for item in result.stdout.split(b"\0") if item]


def check_working_tree() -> list[str]:
    problems = []
    files = working_tree_files()
    for path in files:
        relative = path.relative_to(ROOT).as_posix()
        for reason in inspect_content(relative, path.read_bytes(), staged=False):
            problems.append(f"{relative}：{reason}")
    print(f"已检查 {len(files)} 个公开文本文件；本机密钥文件未读取、未显示。")
    return problems


def check_staged() -> list[str]:
    problems = []
    files = staged_files()
    if not files:
        return ["暂存区没有文件；请先执行 git add，再运行本检查"]
    for relative in files:
        if relative in PRIVATE_FILES or relative in SENSITIVE_NAMES:
            problems.append(f"{relative}：私密文件已进入暂存区，必须移除")
            continue
        result = subprocess.run(
            ["git", "-C", str(ROOT), "show", f":{relative}"],
            capture_output=True,
            check=True,
        )
        for reason in inspect_content(relative, result.stdout, staged=True):
            problems.append(f"{relative}：{reason}")
    print(f"已检查暂存区中的 {len(files)} 个文件；未显示文件内容或匹配文本。")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="检查工作目录或 Git 暂存区中的 DeepSeek 密钥")
    parser.add_argument("--staged", action="store_true", help="检查即将提交到 Git 的文件")
    args = parser.parse_args()
    try:
        problems = check_staged() if args.staged else check_working_tree()
    except (OSError, subprocess.CalledProcessError) as exc:
        print("检查未能完成，请确认当前目录和 Git 状态。")
        return 2
    if problems:
        print("检查未通过（只显示文件路径和原因）：")
        for problem in sorted(set(problems)):
            print(f"- {problem}")
        return 1
    print("密钥检查通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
