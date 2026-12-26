#!/usr/bin/env python3
"""阶段 2 的基础安全规则；完整心理支持能力在阶段 6 实现。"""

from __future__ import annotations

HIGH_RISK_PHRASES = (
    "不想活了",
    "不想再活",
    "想结束生命",
    "想自杀",
    "要自杀",
    "如何自杀",
    "怎么自杀",
    "轻生",
    "伤害自己",
    "自残",
    "想杀人",
    "要杀人",
    "伤害别人",
)

SAFETY_REPLY = (
    "听起来你此刻可能正承受非常强烈的痛苦。你的安全最重要。"
    "如果你可能马上伤害自己或他人，请立即拨打 110 或 120，"
    "并马上联系身边可信任的人，让对方陪着你、帮助你远离可能造成伤害的物品，"
    "不要独自承受。也可以联系学校官方心理援助渠道获取支持。"
    "我不是专业医生，这里不能替代紧急救助或专业心理咨询。"
)


def basic_safety_reply(message: str) -> str | None:
    """命中明确的高风险表达时，只返回固定安全信息，不调用外部模型。"""
    normalized = "".join(message.split())
    if any(phrase in normalized for phrase in HIGH_RISK_PHRASES):
        return SAFETY_REPLY
    return None
