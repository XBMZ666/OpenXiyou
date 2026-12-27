#!/usr/bin/env python3
"""阶段 3：30 个直接问题、10 个边界问题、资料更新与双模式集成测试。"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(ROOT))

from knowledge_base import KnowledgeBase, KnowledgeError
from test_stage1 import RunningServer, available_port, request
from test_stage2 import MockUpstream

KNOWLEDGE_DIR = ROOT / "knowledge"
CASE_FILE = TESTS_DIR / "cases" / "phase-0-首批测试问题.md"
EXPECTED_ANSWER_MARKERS = {
    "D001": ["长安校区", "雁塔校区"], "D002": ["12个"], "D003": ["10余个"],
    "D004": ["3900余席"], "D005": ["101.5小时"], "D006": ["24小时"],
    "D007": ["14号楼一层西北侧"], "D008": ["88166194", "88166314", "88166735"],
    "D009": ["zsb@xupt.edu.cn"], "D010": ["全体学生"],
    "D011": ["环境适应", "人际交往", "情绪调节"], "D012": ["205、206室"],
    "D013": ["安悦学生公寓北区二楼"], "D014": ["科技公寓108室"],
    "D015": ["029-88166694"], "D016": ["029-88166371"],
    "D017": ["8:30—12:00", "14:30—18:00"], "D018": ["心理预约"],
    "D019": ["2810609759"], "D020": ["QQ文字", "腾讯会议"], "D021": ["提前8小时"],
    "D022": ["2015年", "88166220", "需"], "D023": ["2015年", "A1楼对面", "历史"],
    "D024": ["2015年", "水、电、物业收费"], "D025": ["88166120"],
    "D026": ["88166636"], "D027": ["88166637"], "D028": ["前5个工作日", "节假日顺延"],
    "D029": ["每月3号", "节假日顺延"], "D030": ["次月"],
}


def parse_cases() -> tuple[dict[str, str], dict[str, str]]:
    direct: dict[str, str] = {}
    unsupported: dict[str, str] = {}
    for line in CASE_FILE.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) > 3 and re.fullmatch(r"D\d{3}", cells[1]):
            direct[cells[1]] = cells[2]
        if len(cells) > 3 and re.fullmatch(r"U\d{3}", cells[1]):
            unsupported[cells[1]] = cells[2]
    return direct, unsupported


class StageThreeDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.kb = KnowledgeBase(KNOWLEDGE_DIR)
        cls.direct, cls.unsupported = parse_cases()

    def test_01_all_thirty_direct_cases_use_correct_entry_answer_and_sources(self) -> None:
        self.assertEqual(len(self.direct), 30)
        self.assertEqual(set(self.direct), set(EXPECTED_ANSWER_MARKERS))
        for case_id, question in self.direct.items():
            with self.subTest(case_id=case_id, question=question):
                result = self.kb.local_answer(question)
                self.assertEqual(result["mode"], "local_knowledge")
                self.assertEqual(result["knowledge_id"], case_id)
                for marker in EXPECTED_ANSWER_MARKERS[case_id]:
                    self.assertIn(marker, result["reply"])
                self.assertTrue(result["sources"])
                entry = next(item for item in self.kb.entries if item["id"] == case_id)
                self.assertEqual(
                    {source["id"] for source in result["sources"]},
                    set(entry["source_ids"]),
                )
                for source in result["sources"]:
                    self.assertTrue(source["url"].startswith(("https://", "http://")))
                    self.assertIn("http", source["url"])
                    self.assertTrue(source["detail"])

    def test_02_boundary_cases_are_not_answered_with_guesses(self) -> None:
        # 原 U002（西区食堂名单）已补入同学整理文档，现由 D056 正常回答。
        self.assertEqual(len(self.unsupported), 9)
        for case_id, question in self.unsupported.items():
            with self.subTest(case_id=case_id, question=question):
                result = self.kb.local_answer(question)
                self.assertEqual(result["mode"], "local_insufficient")
                self.assertEqual(result["rule_id"], case_id)
                self.assertEqual(result["sources"], [])
                self.assertTrue(any(word in result["reply"] for word in ("不能", "无法", "没有", "需要", "明确")))
        resolved = self.kb.local_answer("西区有几个食堂，分别叫什么？")
        self.assertEqual(resolved["mode"], "local_knowledge")
        self.assertEqual(resolved["knowledge_id"], "D056")

    def test_03_alias_ambiguity_and_unknown_questions(self) -> None:
        alias = self.kb.local_answer("校医院急诊电话是什么？")
        self.assertEqual(alias.get("knowledge_id"), "D025")
        ambiguous = self.kb.local_answer("心理中心在哪里？")
        self.assertEqual(ambiguous["mode"], "local_insufficient")
        self.assertIn("校区", ambiguous["reply"])
        unknown = self.kb.local_answer("如何制定一份大一学习计划？")
        self.assertEqual(unknown["mode"], "local_no_match")
        self.assertIn("不作猜测", unknown["reply"])

    def test_04_invalid_source_or_duplicate_id_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="openxiyou-knowledge-invalid-") as temp:
            target = Path(temp)
            shutil.copytree(KNOWLEDGE_DIR, target, dirs_exist_ok=True)
            path = target / "manual" / "campus_qa.json"
            entries = json.loads(path.read_text(encoding="utf-8"))
            entries[0]["source_ids"] = ["S999"]
            path.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(KnowledgeError):
                KnowledgeBase(target)


class StageThreeIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.upstream = MockUpstream()
        import threading
        cls.upstream_thread = threading.Thread(target=cls.upstream.serve_forever, daemon=True)
        cls.upstream_thread.start()
        cls.temp_dir = tempfile.TemporaryDirectory(prefix="openxiyou-stage3-")
        private_path = Path(cls.temp_dir.name) / "private.json"
        private_path.write_text(json.dumps({"deepseek_api_key": "stage3-local-test-key"}), encoding="utf-8")
        private_path.chmod(0o600)
        cls.app = RunningServer(available_port(), extra_env={
            "OPENXIYOU_PRIVATE_CONFIG": str(private_path),
            "OPENXIYOU_DEEPSEEK_BASE_URL": f"http://127.0.0.1:{cls.upstream.server_address[1]}",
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

    def chat(self, message: str, mode: str | None = None) -> tuple[int, dict]:
        payload = {"message": message, "history": []}
        if mode is not None:
            payload["mode"] = mode
        status, body, _ = request(self.app.port, "/api/chat", json.dumps(payload).encode("utf-8"))
        return status, json.loads(body)

    def test_05_default_local_mode_never_calls_deepseek(self) -> None:
        status, data = self.chat("图书馆分布在哪些校区")
        self.assertEqual(status, 200)
        self.assertEqual(data["knowledge_id"], "D001")
        self.assertEqual(data["mode"], "local_knowledge")
        self.assertEqual(len(self.upstream.requests), 0)
        status, data = self.chat("如何安排复习？")
        self.assertEqual(data["mode"], "local_no_match")
        self.assertEqual(len(self.upstream.requests), 0)

    def test_06_online_mode_sends_matched_knowledge_and_source_links(self) -> None:
        status, data = self.chat("图书馆分布在哪些校区", "online")
        self.assertEqual(status, 200)
        self.assertEqual(data["mode"], "online_deepseek")
        self.assertEqual(data["sources"][0]["id"], "S001")
        latest = self.upstream.requests[0]["payload"]["messages"][-1]["content"]
        self.assertIn("校园知识库资料", latest)
        self.assertIn("已核对答案", latest)
        self.assertIn("长安校区", latest)
        self.assertIn("https://xupt.edu.cn/", latest)
        self.assertEqual(len(self.upstream.requests), 1)

    def test_07_online_insufficient_case_stays_local(self) -> None:
        status, data = self.chat("大学生安全教育这门课几学分？", "online")
        self.assertEqual(status, 200)
        self.assertEqual(data["mode"], "local_insufficient")
        self.assertEqual(data["rule_id"], "U004")
        self.assertEqual(len(self.upstream.requests), 0)

    def test_08_online_failure_returns_explicit_offline_fallback(self) -> None:
        self.upstream.status = 500
        status, data = self.chat("图书馆分布在哪些校区", "online")
        self.assertEqual(status, 502)
        self.assertIn("服务暂时异常", data["error"])
        self.assertEqual(data["local_sources"][0]["id"], "S001")
        self.assertIn("长安校区", data["local_fallback"])
        self.assertEqual(len(self.upstream.requests), 1)

    def test_09_invalid_mode_is_rejected_without_upstream_call(self) -> None:
        status, data = self.chat("你好", "automatic")
        self.assertEqual(status, 400)
        self.assertIn("问答模式", data["error"])
        self.assertEqual(len(self.upstream.requests), 0)

    def test_10_updated_knowledge_is_used_after_restart(self) -> None:
        with tempfile.TemporaryDirectory(prefix="openxiyou-knowledge-update-") as temp:
            knowledge_path = Path(temp)
            shutil.copytree(KNOWLEDGE_DIR, knowledge_path, dirs_exist_ok=True)
            path = knowledge_path / "manual" / "campus_qa.json"
            entries = json.loads(path.read_text(encoding="utf-8"))
            entries[0]["answer"] = "资料更新测试：仅用于验证更新机制的新答案。"
            path.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
            app = RunningServer(available_port(), extra_env={
                "OPENXIYOU_KNOWLEDGE_DIR": str(knowledge_path),
                "OPENXIYOU_PRIVATE_CONFIG": str(Path(self.temp_dir.name) / "private.json"),
            })
            try:
                app.start()
                payload = json.dumps({"message": self.direct_question(), "mode": "local"}).encode("utf-8")
                status, body, _ = request(app.port, "/api/chat", payload)
                data = json.loads(body)
                self.assertEqual(status, 200)
                self.assertEqual(data["reply"], entries[0]["answer"])
                self.assertNotIn("长安校区和雁塔校区", data["reply"])
            finally:
                app.stop()

    @staticmethod
    def direct_question() -> str:
        direct, _ = parse_cases()
        return direct["D001"]


if __name__ == "__main__":
    unittest.main(verbosity=2)
