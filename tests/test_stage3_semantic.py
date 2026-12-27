from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from knowledge_base import KnowledgeBase
from semantic_retriever import SOURCE_TOPIC, SemanticRetriever, SemanticUnavailable

ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE = ROOT / "knowledge"
MODELS = ROOT / "models"
MODEL_READY = (MODELS / ".download-complete").exists() and importlib.util.find_spec("fastembed") is not None


class SemanticFallbackTests(unittest.TestCase):
    def test_missing_model_keeps_basic_offline_answer_available(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = KnowledgeBase(KNOWLEDGE)
            base.semantic_retriever = SemanticRetriever(base.entries, Path(directory) / "missing")
            result = base.local_answer("哪里适合安静自习？")
            self.assertEqual(result["mode"], "local_no_match")
            self.assertIn("语义模型当前不可用", result["warning"])

    def test_exact_and_insufficient_rules_do_not_call_semantic_model(self) -> None:
        class ForbiddenSemantic:
            def search(self, message):
                raise AssertionError("明确规则命中时不应加载语义模型")

        base = KnowledgeBase(KNOWLEDGE, ForbiddenSemantic())
        exact = base.local_answer("图书馆在哪些校区")
        self.assertEqual(exact["knowledge_id"], "D001")
        insufficient = base.local_answer("图书馆共有几层楼？")
        self.assertEqual(insufficient["mode"], "local_insufficient")

    def test_semantic_failure_is_not_retried_repeatedly(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            entries = KnowledgeBase(KNOWLEDGE).entries
            retriever = SemanticRetriever(entries, Path(directory) / "missing")
            with self.assertRaises(SemanticUnavailable):
                retriever.search("图书馆")
            started = retriever.status["load_seconds"]
            with self.assertRaises(SemanticUnavailable):
                retriever.search("图书馆座位")
            self.assertEqual(retriever.status["load_seconds"], started)

    def test_new_source_without_semantic_topic_falls_back_safely(self) -> None:
        entry = {
            "id": "D999", "question": "新问题", "aliases": [], "answer": "新答案",
            "source_ids": ["S999"], "campus": "不限", "grade": "不限", "status": "已核对",
        }
        retriever = SemanticRetriever([entry], ROOT / "missing-model")
        self.assertEqual(retriever.rank("图书馆"), [])


@unittest.skipUnless(MODEL_READY, "仅在虚拟环境和完整本地模型就绪后运行真实模型测试")
class RealSemanticModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base = KnowledgeBase(KNOWLEDGE)
        cls.retriever = SemanticRetriever(cls.base.entries, MODELS, min_score=0.56, min_margin=0.005)
        cls.base.semantic_retriever = cls.retriever

    def test_01_model_loads_from_local_files_with_512_dimensions(self) -> None:
        ranked = self.retriever.rank("图书馆在哪些校区？")
        self.assertEqual(ranked[0][0]["id"], "D001")
        self.assertEqual(self.retriever.status["state"], "ready")
        self.assertTrue(self.retriever.status["local_files_only"])
        self.assertEqual(self.retriever._vectors.shape[1], 512)

    def test_02_natural_rewordings_find_existing_knowledge(self) -> None:
        cases = {
            "遇到情绪问题，学校能找人聊聊吗？": "D011",
            "在雁塔读书，想找人面对面聊聊心事要去哪儿？": "D014",
            "我想去图书馆看书，那里大概能坐多少人？": "D004",
            "学校里能借书阅读的地方一共有多少处？": "D002",
            "看病转诊以后，费用下个月能报吗？": "D030",
        }
        for query, expected in cases.items():
            with self.subTest(query=query):
                result = self.base.local_answer(query)
                self.assertEqual(result["mode"], "local_semantic")
                self.assertEqual(result["knowledge_id"], expected)
                self.assertTrue(result["sources"])

    def test_03_unrelated_questions_are_rejected(self) -> None:
        for query in ("西安邮电大学是985吗？", "今天天气怎么样？", "怎么做番茄炒蛋？", "Python如何打印文字？"):
            with self.subTest(query=query):
                result = self.base.local_answer(query)
                self.assertEqual(result["mode"], "local_no_match")

    def test_04_ambiguous_or_historical_queries_do_not_force_an_answer(self) -> None:
        for query in ("电话是多少？", "心理中心在哪里", "宿舍灯具坏了应该联系谁？"):
            with self.subTest(query=query):
                result = self.base.local_answer(query)
                self.assertNotIn(result["mode"], ("local_knowledge", "local_semantic"))

    def test_05_all_standard_questions_and_aliases_rank_correctly(self) -> None:
        checked = 0
        for entry in self.base.entries:
            if entry["status"] == "历史资料":
                continue
            if not any(source_id in SOURCE_TOPIC for source_id in entry["source_ids"]):
                continue
            for query in [entry["question"], *entry["aliases"]]:
                with self.subTest(expected=entry["id"], query=query):
                    ranked = self.retriever.rank(query)
                    self.assertTrue(ranked)
                    best, score = ranked[0]
                    margin = score - (ranked[1][1] if len(ranked) > 1 else 0)
                    self.assertEqual(best["id"], entry["id"])
                    self.assertGreaterEqual(score, 0.56)
                    self.assertGreaterEqual(margin, 0.005)
                    checked += 1
        self.assertEqual(checked, 82)

    def test_06_same_topic_uncovered_details_stay_unanswered(self) -> None:
        queries = (
            "图书馆今天几点关门",
            "图书馆周三开放吗",
            "招生就业处几点下班",
            "心理中心周日开门吗",
            "图书馆有打印机吗",
            "校医院能做核酸检测吗",
        )
        for query in queries:
            with self.subTest(query=query):
                result = self.base.local_answer(query)
                self.assertNotIn(result["mode"], ("local_knowledge", "local_semantic"))

    def test_07_additional_natural_questions_keep_correct_facts(self) -> None:
        cases = {
            "招生就业部门在什么地方办公": "D007",
            "学校医务室遇到急症拨什么号码": "D025",
            "怎么在i西邮上约心理咨询": "D018",
            "图书馆一个星期开放多少小时": "D005",
            "在雁塔，门诊费用几号报销": "D029",
            "心理中心周一咨询时间": "D017",
        }
        for query, expected in cases.items():
            with self.subTest(query=query):
                result = self.base.local_answer(query)
                self.assertIn(result["mode"], ("local_knowledge", "local_semantic"))
                self.assertEqual(result["knowledge_id"], expected)


if __name__ == "__main__":
    unittest.main()
