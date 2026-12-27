#!/usr/bin/env python3
"""OpenXiyou 阶段4：版本化第二课堂缺项判断与合规活动筛选。"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from gpa_calculator import RuleInputError, decimal_value, plain_decimal

ROOT_DIR = Path(__file__).resolve().parent


class SecondClassroomEvaluator:
    def __init__(self, knowledge_root: Path | None = None):
        self.knowledge_root = knowledge_root or ROOT_DIR / "knowledge"
        self.rule_path = self.knowledge_root / "rules" / "second_classroom.json"
        try:
            self.rule = json.loads(self.rule_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise RuleInputError(f"缺少第二课堂规则文件：{self.rule_path}") from exc
        except json.JSONDecodeError as exc:
            raise RuleInputError(f"第二课堂规则不是有效JSON：第{exc.lineno}行") from exc

    def insufficient_result(self) -> dict:
        materials = "、".join(self.rule.get("missing_materials", []))
        return {
            "status": "insufficient_official_rules",
            "rule_id": "C003",
            "reply": (
                "目前没有找到能够同时对应你所在学院、年级和培养方案的现行第二课堂完整规则，"
                "因此不能判断还差多少学分，也不能推荐所谓最快凑分活动。"
                f"继续开发需要：{materials}。旧学院细则、预科办法或活动宣传均不代替现行毕业条件。"
            ),
            "sources": [],
        }

    def evaluate(self, profile: object, records: object, activities: object) -> dict:
        if self.rule.get("status") != "active":
            return self.insufficient_result()
        if not isinstance(profile, dict) or not isinstance(records, list) or not isinstance(activities, list):
            raise RuleInputError("个人信息、已完成记录和活动清单的格式不正确")
        self._validate_active_rule()
        for field in self.rule["required_profile_fields"]:
            if field not in profile or profile[field] in (None, ""):
                raise RuleInputError(f"请先补充必要信息：{field}")
        if profile["college"] not in self.rule["applicable_colleges"] and "全校" not in self.rule["applicable_colleges"]:
            return self._not_applicable("学院")
        if str(profile["grade"]) not in {str(item) for item in self.rule["applicable_grades"]} and "全部" not in self.rule["applicable_grades"]:
            return self._not_applicable("年级")
        available_hours = decimal_value(profile["available_hours_per_week"], "每周可用时间")
        if available_hours < 0:
            raise RuleInputError("每周可用时间不能小于0")

        categories = {item["id"]: item for item in self.rule["categories"]}
        earned = {category_id: Decimal("0") for category_id in categories}
        ignored_records = []
        seen_names = set()
        for index, record in enumerate(records, start=1):
            if not isinstance(record, dict) or record.get("category") not in categories:
                raise RuleInputError(f"第{index}条已完成记录的类别无法识别")
            credits = decimal_value(record.get("credits"), f"第{index}条记录学分")
            if credits < 0:
                raise RuleInputError("已完成记录的学分不能小于0")
            if record.get("verified") is not True:
                ignored_records.append(record.get("name", f"记录{index}"))
                continue
            earned[record["category"]] += credits
            if isinstance(record.get("name"), str):
                seen_names.add(record["name"])

        category_results = []
        deficient_categories = []
        for category_id, category in categories.items():
            required = decimal_value(category["required_credits"], f"{category['name']}要求")
            current = earned[category_id]
            missing = max(Decimal("0"), required - current)
            if missing > 0:
                deficient_categories.append(category_id)
            category_results.append({
                "id": category_id,
                "name": category["name"],
                "earned": plain_decimal(current),
                "required": plain_decimal(required),
                "missing": plain_decimal(missing),
            })
        earned_total = sum(earned.values(), Decimal("0"))
        required_total = decimal_value(self.rule["required_total_credits"], "第二课堂总要求")
        total_missing = max(Decimal("0"), required_total - earned_total)
        numerical_complete = total_missing == 0 and not deficient_categories
        recommendations = [] if numerical_complete else self._recommendations(
            profile, activities, categories, deficient_categories, bool(category_results), available_hours, seen_names,
        )
        return {
            "status": "evaluated",
            "rule_id": self.rule["id"],
            "earned_total": plain_decimal(earned_total),
            "required_total": plain_decimal(required_total),
            "total_missing": plain_decimal(total_missing),
            "categories": category_results,
            "numerical_complete": numerical_complete,
            "completion_note": (
                "已满足这份规则中录入的数值条件，但这不等于学校已完成毕业资格审核。"
                if numerical_complete else "仍有缺项；推荐只用于筛选，不承诺认定学分或毕业资格。"
            ),
            "ignored_unverified_records": ignored_records,
            "recommendations": recommendations,
            "source_ids": self.rule["source_ids"],
        }

    def _validate_active_rule(self) -> None:
        if not self.rule.get("source_ids"):
            raise RuleInputError("启用的第二课堂规则必须有正式来源")
        if not isinstance(self.rule.get("categories"), list) or not self.rule["categories"]:
            raise RuleInputError("启用的第二课堂规则必须包含类别")
        decimal_value(self.rule.get("required_total_credits"), "第二课堂总要求")
        ids = []
        for category in self.rule["categories"]:
            ids.append(category.get("id"))
            decimal_value(category.get("required_credits"), "类别要求")
        if len(ids) != len(set(ids)):
            raise RuleInputError("第二课堂类别编号不能重复")

    def _not_applicable(self, field: str) -> dict:
        return {
            "status": "not_applicable",
            "rule_id": self.rule["id"],
            "reply": f"当前规则不适用于你填写的{field}，不能套用其他学院或年级的条件。",
            "sources": [],
        }

    @staticmethod
    def _recommendations(
        profile: dict,
        activities: list,
        categories: dict,
        deficient_categories: list,
        has_categories: bool,
        available_hours: Decimal,
        seen_names: set,
    ) -> list[dict]:
        candidates = deficient_categories if deficient_categories else list(categories) if has_categories else []
        results = []
        for activity in activities:
            if not isinstance(activity, dict) or activity.get("verified") is not True:
                continue
            if activity.get("category") not in candidates:
                continue
            if activity.get("campus") not in (profile["campus"], "不限"):
                continue
            if activity.get("name") in seen_names:
                continue
            duration = decimal_value(activity.get("duration_hours"), "活动时长")
            if duration < 0 or duration > available_hours:
                continue
            results.append({
                "name": activity.get("name", "未命名活动"),
                "category": categories[activity["category"]]["name"],
                "organizer": activity.get("organizer", "未登记"),
                "duration_hours": plain_decimal(duration),
                "note": "仅匹配已登记的类别、校区和时间；是否认定及认定数量以主办方和学校审核为准",
            })
        return results
