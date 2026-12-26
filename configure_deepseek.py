#!/usr/bin/env python3
"""在本机安全写入 DeepSeek 密钥；输入不会显示在终端中。"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import stat
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_PRIVATE_PATH = ROOT_DIR / "config" / "private.json"


def save_api_key(api_key: str, path: Path = DEFAULT_PRIVATE_PATH) -> None:
    key = api_key.strip()
    if not key:
        raise ValueError("密钥不能为空")
    if any(character.isspace() for character in key):
        raise ValueError("密钥中不能包含空格或换行")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump({"deepseek_api_key": key}, file, ensure_ascii=False, indent=2)
            file.write("\n")
    except Exception:
        try:
            os.close(descriptor)
        except OSError:
            pass
        raise
    os.chmod(path, 0o600)


def check_configuration(path: Path = DEFAULT_PRIVATE_PATH) -> tuple[bool, str]:
    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return False, f"尚未配置：缺少 {path}"
    except (json.JSONDecodeError, OSError) as exc:
        return False, f"配置文件无法读取：{exc}"
    key = data.get("deepseek_api_key") if isinstance(data, dict) else None
    if not isinstance(key, str) or not key.strip():
        return False, "配置文件中没有有效的 DeepSeek 密钥"
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        return False, f"密钥已保存，但文件权限过宽（{mode:03o}），请重新运行配置脚本"
    return True, f"密钥已配置，文件权限为 {mode:03o}；未显示密钥内容"


def main() -> int:
    parser = argparse.ArgumentParser(description="配置或检查 OpenXiyou 的 DeepSeek 密钥")
    parser.add_argument("--check", action="store_true", help="只检查是否已配置，不修改文件")
    args = parser.parse_args()
    if args.check:
        configured, message = check_configuration()
        print(message)
        return 0 if configured else 1

    print("DeepSeek 密钥只会写入本机 config/private.json，不会显示在终端中。")
    print("该文件已被 Git 排除。请勿把密钥发送到聊天、网页或公开代码中。")
    try:
        key = getpass.getpass("请粘贴 DeepSeek API Key，然后按 Enter：")
        save_api_key(key)
    except (ValueError, OSError) as exc:
        print(f"配置失败：{exc}")
        return 1
    configured, message = check_configuration()
    print(message)
    return 0 if configured else 1


if __name__ == "__main__":
    raise SystemExit(main())
