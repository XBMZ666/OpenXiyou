#!/usr/bin/env python3
"""将明确的规则问题路由到本地计算工具，不交给大模型猜算。"""

from __future__ import annotations

import re
from pathlib import Path

from gpa_calculator import GpaCalculator, RuleInputError
from second_classroom import SecondClassroomEvaluator


class RuleRouter:
    def __init__(self, knowledge_root: Path):
        self.gpa = GpaCalculator(knowledge_root)
        self.second_classroom = SecondClassroomEvaluator(knowledge_root)

    @staticmethod
    def _base(reply: str, mode: str, rule_id: str, sources: list | None = None) -> dict:
        return {
            "reply": reply,
            "sources": sources or [],
            "mode": mode,
            "rule_id": rule_id,
            "save_to_history": True,
        }

    def answer(self, message: str) -> dict | None:
        if "第二课堂" in message:
            result = self.second_classroom.evaluate({}, [], [])
            return self._base(result["reply"], "local_insufficient", result["rule_id"])
        if "绩点" not in message and "gpa" not in message.lower():
            return None
        try:
            return self._answer_gpa(message)
        except RuleInputError as exc:
            return self._base(
                f"这次不能安全计算：{exc}。请核对输入后重试；工具不会猜测课程是否计入或自行改变公式。",
                "local_rule_input_error",
                self.gpa.rule["id"],
                self.gpa.sources,
            )

    def _answer_gpa(self, message: str) -> dict:
        pairs = self._course_pairs(message)
        if pairs:
            result = self.gpa.calculate(pairs)
            response = self._base(
                self.gpa.format_result(result), "local_rule", result["rule_id"], result["sources"],
            )
            response["calculation"] = result
            return response

        scores = re.findall(r"(?<![\d.])(100(?:\.0+)?|\d{1,2}(?:\.\d+)?)\s*分", message)
        asks_average = "平均" in message or "多门" in message or "总绩点" in message
        if asks_average:
            return self._base(
                "计算平均学分绩点还缺少完整的课程成绩和学分。请按“高数85分4学分；英语76分3学分，求平均学分绩点”的格式输入。"
                "每门课都要有成绩和学分；若某门课不计入，请单独说明，不能用0学分代替。",
                "local_rule_input_error",
                self.gpa.rule["id"],
                self.gpa.sources,
            )
        if len(scores) == 1:
            point = self.gpa.course_point(scores[0])
            reply = (
                f"若这门课按百分制成绩计入绩点，{point['percent_score']}分对应的课程绩点是"
                f"（{point['percent_score']}÷10）-5={point['course_point']}。"
                if point["passing"] else
                f"{point['percent_score']}分为不及格，按2026版规则课程绩点为0.00。"
            )
            reply += "这里计算的是单门课程绩点，不是多门课的平均学分绩点；课程是否计入仍须以培养方案和教务审核为准。"
            if "美育" in message:
                reply += "美育课程的考核和鉴定需依据本科专业培养方案，因此不能只因看到85分就断言该课一定计入。"
            response = self._base(reply, "local_rule", self.gpa.rule["id"], self.gpa.sources)
            response["calculation"] = point
            return response

        notes = "\n".join(f"- {note}" for note in self.gpa.rule["calculation_notes"])
        reply = (
            f"当前使用《{self.gpa.rule['name']}》，适用范围为{self.gpa.rule['applicable_to']}，"
            f"施行期为{self.gpa.rule['effective_from']}至{self.gpa.rule['effective_until']}。\n"
            f"核心公式：课程绩点=(百分制成绩÷10)-5（及格及以上，保留2位小数）；"
            "课程学分绩点=课程绩点×课程学分；平均学分绩点=课程学分绩点总和÷课程学分总和。\n"
            f"计算边界：\n{notes}"
        )
        return self._base(reply, "local_rule", self.gpa.rule["id"], self.gpa.sources)

    @staticmethod
    def _course_pairs(message: str) -> list[dict]:
        pattern = re.compile(
            r"(?:^|[，,；;：:\n])\s*"
            r"(?P<name>[\u4e00-\u9fffA-Za-z0-9+（）()_-]{1,30}?)\s*"
            r"(?P<score>100(?:\.0+)?|\d{1,2}(?:\.\d+)?)\s*分\s*"
            r"(?P<credits>\d{1,2}(?:\.\d+)?)\s*学分"
        )
        return [
            {
                "name": match.group("name"),
                "score": match.group("score"),
                "credits": match.group("credits"),
            }
            for match in pattern.finditer(message)
        ]
