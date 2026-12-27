#!/usr/bin/env python3
"""阶段4：绩点公式、第二课堂规则边界、接口与旧双模式集成测试。"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from gpa_calculator import GpaCalculator, RuleInputError
from rule_router import RuleRouter
from second_classroom import SecondClassroomEvaluator
from test_stage1 import RunningServer, available_port, request
from test_stage2 import MockUpstream

KNOWLEDGE_DIR = ROOT / "knowledge"


class GpaUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.calculator = GpaCalculator(KNOWLEDGE_DIR)

    def test_01_rule_has_current_official_source_and_scope(self) -> None:
        self.assertEqual(self.calculator.rule["id"], "XUPT-GPA-2026")
        self.assertEqual(self.calculator.rule["effective_from"], "2026-09-01")
        self.assertEqual(self.calculator.rule["source_ids"], ["S008"])
        self.assertIn("第26、28、72、73条", self.calculator.sources[0]["scope"])
        self.assertTrue(self.calculator.sources[0]["url"].startswith("https://jyc.xupt.edu.cn/"))

    def test_02_percent_score_boundaries(self) -> None:
        expected = {"0": "0.00", "59": "0.00", "60": "1.00", "85": "3.50", "100": "5.00"}
        for score, point in expected.items():
            with self.subTest(score=score):
                self.assertEqual(self.calculator.course_point(score)["course_point"], point)

    def test_03_five_grade_conversion(self) -> None:
        expected = {"优秀": "4.50", "良好": "3.50", "中等": "2.50", "及格": "1.50", "不及格": "0.00"}
        for grade, point in expected.items():
            with self.subTest(grade=grade):
                result = self.calculator.course_point(grade)
                self.assertEqual(result["course_point"], point)
                self.assertEqual(result["score_type"], grade)

    def test_04_two_level_score_is_not_invented(self) -> None:
        for grade in ("合格", "不合格"):
            with self.subTest(grade=grade), self.assertRaisesRegex(RuleInputError, "不自行折算"):
                self.calculator.course_point(grade)

    def test_05_average_is_reproducible_and_shows_every_step(self) -> None:
        courses = [
            {"name": "高数", "score": 85, "credits": 4},
            {"name": "英语", "score": 76, "credits": 3},
        ]
        first = self.calculator.calculate(courses)
        second = self.calculator.calculate(courses)
        self.assertEqual(first, second)
        self.assertEqual(first["total_weighted_point"], "21.8000")
        self.assertEqual(first["total_credits"], "7")
        self.assertEqual(first["average_gpa"], "3.11")
        self.assertEqual(first["courses"][0]["weighted_point"], "14.0000")
        self.assertEqual(first["courses"][1]["weighted_point"], "7.8000")

    def test_06_failed_course_keeps_credit_in_denominator(self) -> None:
        result = self.calculator.calculate([
            {"name": "不及格课", "score": 59, "credits": 2},
            {"name": "满分课", "score": 100, "credits": 2},
        ])
        self.assertEqual(result["total_credits"], "4")
        self.assertEqual(result["total_weighted_point"], "10.0000")
        self.assertEqual(result["average_gpa"], "2.50")

    def test_07_explicitly_excluded_course_leaves_numerator_and_denominator(self) -> None:
        result = self.calculator.calculate([
            {"name": "计入课", "score": 80, "credits": 2},
            {"name": "二等级不计入课", "score": "合格", "credits": 1, "counts_toward_gpa": False},
        ])
        self.assertEqual(result["average_gpa"], "3.00")
        self.assertEqual(result["total_credits"], "2")
        self.assertEqual(result["excluded_courses"], ["二等级不计入课"])
        self.assertFalse(result["courses"][1]["included"])

    def test_08_invalid_inputs_are_rejected(self) -> None:
        cases = [
            [],
            [{"name": "零学分", "score": 80, "credits": 0}],
            [{"name": "超分", "score": 101, "credits": 2}],
            [{"name": "负分", "score": -1, "credits": 2}],
            [{"name": "非数字", "score": "NaN", "credits": 2}],
            [{"name": "布尔学分", "score": 80, "credits": True}],
            [{"name": "缺成绩", "credits": 2}],
        ]
        for courses in cases:
            with self.subTest(courses=courses), self.assertRaises(RuleInputError):
                self.calculator.calculate(courses)

    def test_09_only_excluded_courses_cannot_produce_fake_zero_gpa(self) -> None:
        with self.assertRaisesRegex(RuleInputError, "没有可纳入计算"):
            self.calculator.calculate([
                {"name": "不计入", "score": "合格", "credits": 1, "counts_toward_gpa": False},
            ])


class RuleRouterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.router = RuleRouter(KNOWLEDGE_DIR)

    def test_10_single_aesthetic_course_is_conditional_not_overclaimed(self) -> None:
        result = self.router.answer("我的美育课成绩是85分，绩点怎么算？")
        self.assertEqual(result["mode"], "local_rule")
        self.assertIn("3.50", result["reply"])
        self.assertIn("不能只因看到85分就断言", result["reply"])
        self.assertEqual(result["sources"][0]["id"], "S008")

    def test_11_natural_language_multi_course_calculation(self) -> None:
        result = self.router.answer("计算平均学分绩点：高数85分4学分；英语76分3学分")
        self.assertEqual(result["mode"], "local_rule")
        self.assertEqual(result["calculation"]["average_gpa"], "3.11")
        self.assertIn("21.8000 ÷ 7 = 3.11", result["reply"])

    def test_12_incomplete_average_request_asks_for_missing_credits(self) -> None:
        result = self.router.answer("我有两门课，分别是85分和90分，平均绩点多少？")
        self.assertEqual(result["mode"], "local_rule_input_error")
        self.assertIn("还缺少完整的课程成绩和学分", result["reply"])

    def test_13_production_second_classroom_never_uses_old_rules(self) -> None:
        result = self.router.answer("第二课堂还差多少学分，参加什么活动最快？")
        self.assertEqual(result["mode"], "local_insufficient")
        self.assertEqual(result["rule_id"], "C003")
        self.assertIn("不能判断", result["reply"])
        self.assertEqual(result["sources"], [])


class SecondClassroomFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="openxiyou-second-classroom-test-")
        root = Path(self.temp.name)
        rules = root / "rules"
        rules.mkdir()
        self.rule = {
            "id": "TEST-ONLY-SECOND-CLASSROOM",
            "status": "active",
            "applicable_colleges": ["计算机学院"],
            "applicable_grades": ["2026"],
            "required_profile_fields": ["college", "grade", "campus", "available_hours_per_week"],
            "required_total_credits": "4",
            "categories": [
                {"id": "volunteer", "name": "志愿服务", "required_credits": "2"},
                {"id": "tech", "name": "科技活动", "required_credits": "2"},
            ],
            "source_ids": ["TEST-SOURCE"],
        }
        (rules / "second_classroom.json").write_text(json.dumps(self.rule, ensure_ascii=False), encoding="utf-8")
        self.evaluator = SecondClassroomEvaluator(root)
        self.profile = {
            "college": "计算机学院", "grade": "2026", "campus": "长安", "available_hours_per_week": 5,
        }

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_14_missing_profile_and_wrong_scope_are_rejected(self) -> None:
        with self.assertRaisesRegex(RuleInputError, "college"):
            self.evaluator.evaluate({}, [], [])
        wrong = dict(self.profile, college="其他学院")
        result = self.evaluator.evaluate(wrong, [], [])
        self.assertEqual(result["status"], "not_applicable")

    def test_15_deficits_and_recommendations_use_only_verified_matching_data(self) -> None:
        records = [
            {"name": "已审核志愿", "category": "volunteer", "credits": 1, "verified": True},
            {"name": "待审核志愿", "category": "volunteer", "credits": 1, "verified": False},
            {"name": "已审核科技", "category": "tech", "credits": 2, "verified": True},
        ]
        activities = [
            {"name": "匹配合规活动", "category": "volunteer", "campus": "长安", "duration_hours": 2, "verified": True, "organizer": "测试主办方"},
            {"name": "未审核活动", "category": "volunteer", "campus": "长安", "duration_hours": 2, "verified": False},
            {"name": "校区不符", "category": "volunteer", "campus": "雁塔", "duration_hours": 2, "verified": True},
            {"name": "时间不符", "category": "volunteer", "campus": "长安", "duration_hours": 10, "verified": True},
            {"name": "类别不缺", "category": "tech", "campus": "长安", "duration_hours": 2, "verified": True},
        ]
        result = self.evaluator.evaluate(self.profile, records, activities)
        self.assertEqual(result["earned_total"], "3")
        self.assertEqual(result["total_missing"], "1")
        self.assertEqual(result["categories"][0]["missing"], "1")
        self.assertEqual(result["ignored_unverified_records"], ["待审核志愿"])
        self.assertEqual([item["name"] for item in result["recommendations"]], ["匹配合规活动"])
        self.assertIn("不承诺", result["completion_note"])

    def test_16_complete_fixture_does_not_claim_graduation_or_recommend_more(self) -> None:
        records = [
            {"name": "志愿", "category": "volunteer", "credits": 2, "verified": True},
            {"name": "科技", "category": "tech", "credits": 2, "verified": True},
        ]
        activity = {"name": "额外活动", "category": "tech", "campus": "长安", "duration_hours": 1, "verified": True}
        result = self.evaluator.evaluate(self.profile, records, [activity])
        self.assertTrue(result["numerical_complete"])
        self.assertIn("不等于学校已完成毕业资格审核", result["completion_note"])
        self.assertEqual(result["recommendations"], [])


class StageFourIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.upstream = MockUpstream()
        cls.upstream_thread = threading.Thread(target=cls.upstream.serve_forever, daemon=True)
        cls.upstream_thread.start()
        cls.temp_dir = tempfile.TemporaryDirectory(prefix="openxiyou-stage4-")
        private_path = Path(cls.temp_dir.name) / "private.json"
        private_path.write_text(json.dumps({"deepseek_api_key": "stage4-local-test-key"}), encoding="utf-8")
        private_path.chmod(0o600)
        cls.app = RunningServer(available_port(), extra_env={
            "OPENXIYOU_PRIVATE_CONFIG": str(private_path),
            "OPENXIYOU_DEEPSEEK_BASE_URL": f"http://127.0.0.1:{cls.upstream.server_address[1]}",
            "OPENXIYOU_SEMANTIC": "0",
        })
        cls.app.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.app.stop()
        cls.upstream.shutdown()
        cls.upstream.server_close()
        cls.upstream_thread.join(timeout=3)
        cls.temp_dir.cleanup()

    def setUp(self) -> None:
        self.upstream.reset()

    def post(self, path: str, payload: dict) -> tuple[int, dict]:
        status, body, _ = request(self.app.port, path, json.dumps(payload).encode("utf-8"))
        return status, json.loads(body)

    def test_17_gpa_api_and_health_expose_versioned_rules(self) -> None:
        status, health = self.post("/api/rules/gpa", {"courses": [{"name": "高数", "score": 85, "credits": 4}]})
        self.assertEqual(status, 200)
        self.assertEqual(health["average_gpa"], "3.50")
        self.assertEqual(health["rule_id"], "XUPT-GPA-2026")
        status, body, _ = request(self.app.port, "/api/health")
        data = json.loads(body)
        self.assertEqual(data["stage"], 4)
        self.assertEqual(data["rules"]["gpa"], "active")
        self.assertEqual(data["rules"]["second_classroom"], "insufficient_official_rules")

    def test_18_invalid_gpa_api_input_gets_clear_400(self) -> None:
        status, data = self.post("/api/rules/gpa", {"courses": [{"name": "错误", "score": 101, "credits": 2}]})
        self.assertEqual(status, 400)
        self.assertIn("0到100", data["error"])

    def test_19_online_rule_requests_stay_deterministic_and_never_call_deepseek(self) -> None:
        for message in (
            "高数85分4学分；英语76分3学分，求平均学分绩点",
            "第二课堂还差多少学分？",
            "我的美育课成绩是85分，绩点怎么算？",
        ):
            with self.subTest(message=message):
                status, data = self.post("/api/chat", {"message": message, "history": [], "mode": "online"})
                self.assertEqual(status, 200)
                self.assertNotEqual(data["mode"], "online_deepseek")
                self.assertEqual(len(self.upstream.requests), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
