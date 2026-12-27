#!/usr/bin/env python3
"""DeepSeek 聊天接口客户端；只使用 Python 标准库，不自动重试。"""

from __future__ import annotations

import json
import socket
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

SYSTEM_PROMPT = """你是 OpenXiyou，西安邮电大学学生使用的校园智能体。
请使用简洁、友善的简体中文回答。
本地程序可能会在请求中提供“校园知识库资料”。这些资料是校园事实的优先依据；回答必须保留资料中的日期、约数和适用范围，不得改成更精确或更新的说法。
没有提供校园知识库资料时，不得编造学校位置、电话、课程学分、管理规定、比赛加分、活动时间等具体事实，应明确说明没有可靠依据。
你提供的是一般信息，不代表学校官方通知。
对情绪低落者先回应感受，再给出可执行的小步骤；不进行心理疾病诊断，不替代专业咨询。
不要向用户索要身份证号、详细住址、账号密码等敏感信息。"""

ERROR_MESSAGES = {
    400: "DeepSeek 未接受本次请求参数，请缩短对话后重试；持续失败时请检查公开配置",
    401: "DeepSeek 密钥验证失败，请运行 python3 configure_deepseek.py 重新配置",
    402: "DeepSeek 账户余额不足，请在 DeepSeek 开放平台检查余额",
    403: "DeepSeek 密钥没有访问权限，请重新配置有效密钥",
    408: "DeepSeek 响应超时，请稍后手动重试",
    413: "本次对话内容过长，请刷新页面或缩短问题后重试",
    422: "DeepSeek 未接受本次请求参数，请缩短对话后重试",
    429: "DeepSeek 请求过于频繁，请稍等片刻后手动重试",
    500: "DeepSeek 服务暂时异常，请稍后手动重试",
    503: "DeepSeek 服务暂时繁忙，请稍后手动重试",
    504: "DeepSeek 响应超时，请稍后手动重试",
}


class DeepSeekError(Exception):
    """可安全展示给用户的接口错误，不携带密钥或响应原文。"""

    def __init__(self, user_message: str, category: str, status: int = 502):
        super().__init__(user_message)
        self.user_message = user_message
        self.category = category
        self.status = status


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class DeepSeekClient:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        timeout_seconds: float,
        max_output_tokens: int,
    ):
        if not api_key:
            raise ValueError("DeepSeek 密钥不能为空")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_output_tokens = max_output_tokens
        self.opener = build_opener(_NoRedirect())

    def chat(
        self,
        message: str,
        history: list[dict[str, str]],
        knowledge_context: str | None = None,
    ) -> str:
        if knowledge_context is not None:
            message = (
                "以下校园知识库资料仅供回答本轮问题，必须遵守资料边界：\n"
                f"{knowledge_context}\n\n用户问题：{message}"
            )
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            *history,
            {"role": "user", "content": message},
        ]
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "max_tokens": self.max_output_tokens,
        }
        request = Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "OpenXiyou/0.2",
            },
            method="POST",
        )

        try:
            with self.opener.open(request, timeout=self.timeout_seconds) as response:
                raw = response.read(2_000_001)
        except HTTPError as exc:
            exc.close()
            raise self._http_error(exc.code) from None
        except (TimeoutError, socket.timeout):
            raise DeepSeekError(
                "DeepSeek 响应超时，请检查网络后手动重试", "timeout", 504
            ) from None
        except URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise DeepSeekError(
                    "DeepSeek 响应超时，请检查网络后手动重试", "timeout", 504
                ) from None
            raise DeepSeekError(
                "无法连接 DeepSeek，请检查网络连接后手动重试", "network", 502
            ) from None
        except OSError:
            raise DeepSeekError(
                "网络连接中断，请检查网络后手动重试", "network", 502
            ) from None

        if len(raw) > 2_000_000:
            raise DeepSeekError("DeepSeek 返回内容过大，本次无法显示", "invalid_response")
        return self._parse_reply(raw)

    @staticmethod
    def _http_error(status: int) -> DeepSeekError:
        if status in ERROR_MESSAGES:
            message = ERROR_MESSAGES[status]
        elif 500 <= status <= 599:
            message = "DeepSeek 服务暂时异常，请稍后手动重试"
        else:
            message = f"DeepSeek 返回了无法处理的状态（{status}），请稍后手动重试"
        if status in (401, 403):
            category, local_status = "authentication", 503
        elif status == 402:
            category, local_status = "balance", 503
        elif status in (408, 504):
            category, local_status = "timeout", 504
        elif status == 429:
            category, local_status = "rate_limit", 429
        elif status >= 500:
            category, local_status = "service", 502
        else:
            category, local_status = "request", 502
        return DeepSeekError(message, category, local_status)

    @staticmethod
    def _parse_reply(raw: bytes) -> str:
        try:
            data: Any = json.loads(raw.decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError):
            raise DeepSeekError(
                "DeepSeek 返回了无法识别的内容，请稍后手动重试", "invalid_response"
            ) from None
        if not isinstance(content, str) or not content.strip():
            raise DeepSeekError(
                "DeepSeek 本次没有返回可显示的回答，请手动重试", "empty_response"
            )
        return content.strip()
