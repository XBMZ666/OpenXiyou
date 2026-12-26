#!/usr/bin/env python3
"""真实 DeepSeek 验收：明确运行后才调用两次接口，不自动重试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from deepseek_client import DeepSeekClient, DeepSeekError
from server import PRIVATE_PATH, SETTINGS_PATH, load_private_key


def main() -> int:
    settings = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    api_key = load_private_key(PRIVATE_PATH)
    if not api_key:
        print("尚未配置密钥。请先运行：python3 configure_deepseek.py")
        return 1
    client = DeepSeekClient(
        api_key=api_key,
        base_url=settings["deepseek_base_url"],
        model=settings["deepseek_model"],
        timeout_seconds=float(settings["deepseek_timeout_seconds"]),
        max_output_tokens=100,
    )
    first_prompt = "请记住数字 527，只回答：已记住。"
    try:
        first_reply = client.chat(first_prompt, [])
        print("真实接口第 1 轮：连接成功，已收到回答。")
        second_reply = client.chat(
            "我刚才让你记住的数字是什么？只回答数字。",
            [
                {"role": "user", "content": first_prompt},
                {"role": "assistant", "content": first_reply},
            ],
        )
    except DeepSeekError as exc:
        print(f"真实接口验收失败：{exc.user_message}")
        return 1
    if "527" not in second_reply:
        print("真实接口第 2 轮已收到回答，但未正确引用上一轮数字，多轮验收未通过。")
        return 1
    print("真实接口第 2 轮：多轮上下文验证通过。")
    print("真实联网验收通过；本脚本共发送 2 次请求，没有自动重试。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
