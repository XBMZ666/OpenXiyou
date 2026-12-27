#!/usr/bin/env python3
"""OpenXiyou 阶段4：基于学校版本化规则的可复算绩点工具。"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent


class RuleInputError(ValueError):
    """规则数据或用户输入无法安全计算。"""


def decimal_value(value: object, label: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise RuleInputError(f"{label}必须是数字")
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise RuleInputError(f"{label}必须是有效数字") from exc
    if not result.is_finite():
        raise RuleInputError(f"{label}不能是无穷大或非数字")
    return result


def plain_decimal(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return "0" if text == "-0" else text


class GpaCalculator:
    def __init__(self, knowledge_root: Path | None = None):
        self.knowledge_root = knowledge_root or ROOT_DIR / "knowledge"
        self.rule_path = self.knowledge_root / "rules" / "gpa.json"
        try:
            self.rule = json.loads(self.rule_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise RuleInputError(f"缺少绩点规则文件：{self.rule_path}") from exc
        except json.JSONDecodeError as exc:
            raise RuleInputError(f"绩点规则不是有效JSON：第{exc.lineno}行") from exc
        self._validate_rule()
        self.sources = self._load_sources()

    def _validate_rule(self) -> None:
        required = (
            "id", "status", "name", "applicable_to", "effective_from",
            "effective_until", "source_ids", "pass_score", "five_grade_scores",
            "course_point_decimals", "average_decimals", "rounding", "calculation_notes",
        )
        for field in required:
            if field not in self.rule:
                raise RuleInputError(f"绩点规则缺少字段：{field}")
        if self.rule["status"] != "active":
            raise RuleInputError("当前绩点规则未启用，不能计算")
        if self.rule["rounding"] != "ROUND_HALF_UP":
            raise RuleInputError("当前计算器只支持明确的四舍五入规则")
        if not self.rule["source_ids"]:
            raise RuleInputError("绩点规则必须记录正式来源")
        expected = {"优秀", "良好", "中等", "及格", "不及格"}
        if set(self.rule["five_grade_scores"]) != expected:
            raise RuleInputError("五等级制换算必须完整覆盖五个等级")
        decimal_value(self.rule["pass_score"], "及格分数")
        for grade, score in self.rule["five_grade_scores"].items():
            decimal_value(score, f"{grade}换算分")

    def _load_sources(self) -> list[dict]:
        path = self.knowledge_root / "sources" / "sources.json"
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise RuleInputError(f"缺少来源文件：{path}") from exc
        except json.JSONDecodeError as exc:
            raise RuleInputError(f"来源文件不是有效JSON：第{exc.lineno}行") from exc
        by_id = {item.get("id"): item for item in records}
        details = []
        for source_id in self.rule["source_ids"]:
            source = by_id.get(source_id)
            if source is None:
                raise RuleInputError(f"绩点规则引用了不存在的来源：{source_id}")
            details.append({
                "id": source_id,
                "name": source["name"],
                "url": source["url"],
                "detail": f"{source['date']}；{source['status']}",
                "scope": source["scope"],
            })
        return details

    def percent_score(self, score: object) -> tuple[Decimal, str]:
        if isinstance(score, str) and score.strip() in self.rule["five_grade_scores"]:
            grade = score.strip()
            return decimal_value(self.rule["five_grade_scores"][grade], f"{grade}换算分"), grade
        if isinstance(score, str) and score.strip() in {"合格", "不合格"}:
            raise RuleInputError("二等级制没有百分制分数，本工具不自行折算；请由教务处确认其计算口径")
        value = decimal_value(score, "课程成绩")
        if not Decimal("0") <= value <= Decimal("100"):
            raise RuleInputError("百分制成绩必须在0到100之间")
        return value, "百分制"

    def course_point(self, score: object) -> dict:
        percent, score_type = self.percent_score(score)
        passing = percent >= decimal_value(self.rule["pass_score"], "及格分数")
        if passing:
            point = (percent / Decimal("10")) - Decimal("5")
            point = point.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        else:
            point = Decimal("0.00")
        return {
            "input_score": str(score),
            "percent_score": plain_decimal(percent),
            "score_type": score_type,
            "passing": passing,
            "course_point": format(point, ".2f"),
        }

    def calculate(self, courses: object) -> dict:
        if not isinstance(courses, list) or not courses:
            raise RuleInputError("请至少提供一门课程的成绩和学分")
        if len(courses) > 100:
            raise RuleInputError("单次最多计算100门课程，请分批核对")
        details = []
        total_credits = Decimal("0")
        total_weighted = Decimal("0")
        excluded = []
        for index, raw in enumerate(courses, start=1):
            if not isinstance(raw, dict):
                raise RuleInputError(f"第{index}门课程格式不正确")
            name = raw.get("name", f"课程{index}")
            if not isinstance(name, str) or not name.strip():
                raise RuleInputError(f"第{index}门课程名称不能为空")
            name = name.strip()
            if len(name) > 60:
                raise RuleInputError(f"第{index}门课程名称过长")
            credits = decimal_value(raw.get("credits"), f"第{index}门课程学分")
            if credits <= 0:
                raise RuleInputError(f"第{index}门课程学分必须大于0")
            included = raw.get("counts_toward_gpa", True)
            if not isinstance(included, bool):
                raise RuleInputError(f"第{index}门课程的counts_toward_gpa必须是true或false")
            if "score" not in raw:
                raise RuleInputError(f"第{index}门课程缺少成绩")
            if not included:
                details.append({
                    "name": name,
                    "credits": plain_decimal(credits),
                    "input_score": str(raw["score"]),
                    "included": False,
                    "reason": "用户明确标记为不计入，未进入分子和分母",
                })
                excluded.append(name)
                continue
            point_data = self.course_point(raw["score"])
            point = Decimal(point_data["course_point"])
            weighted = point * credits
            total_credits += credits
            total_weighted += weighted
            details.append({
                "name": name,
                "credits": plain_decimal(credits),
                **point_data,
                "included": True,
                "weighted_point": format(weighted, ".4f"),
            })
        if total_credits <= 0:
            raise RuleInputError("没有可纳入计算的课程；不计入课程不能用于求平均学分绩点")
        average = (total_weighted / total_credits).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return {
            "status": "calculated",
            "rule_id": self.rule["id"],
            "rule_name": self.rule["name"],
            "applicable_to": self.rule["applicable_to"],
            "effective_period": f"{self.rule['effective_from']}至{self.rule['effective_until']}",
            "courses": details,
            "excluded_courses": excluded,
            "total_credits": plain_decimal(total_credits),
            "total_weighted_point": format(total_weighted, ".4f"),
            "average_gpa": format(average, ".2f"),
            "formula": "平均学分绩点=课程学分绩点总和÷纳入计算的课程学分总和",
            "sources": self.sources,
        }

    def format_result(self, result: dict) -> str:
        lines = ["按2026版学校规则逐项计算："]
        for course in result["courses"]:
            if not course["included"]:
                lines.append(f"- {course['name']}：{course['reason']}。")
                continue
            lines.append(
                f"- {course['name']}：换算分{course['percent_score']}，"
                f"课程绩点{course['course_point']}，学分{course['credits']}，"
                f"课程学分绩点{course['weighted_point']}。"
            )
        lines.append(
            f"合计：{result['total_weighted_point']} ÷ {result['total_credits']} = "
            f"{result['average_gpa']}，平均学分绩点保留2位小数。"
        )
        lines.append("不及格课程按0绩点保留在分母中；明确不计入的课程已排除。最终结果以教务系统审核为准。")
        return "\n".join(lines)
