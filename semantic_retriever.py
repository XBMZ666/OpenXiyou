#!/usr/bin/env python3
"""可选的本地语义检索：只选择已有知识条目，不生成校园事实。"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
import re

SOURCE_TOPIC = {
    "S001": "图书馆",
    "S002": "心理服务",
    "S003": "心理服务",
    "S004": "后勤服务",
    "S005": "门诊服务",
    "S006": "招生就业",
}
TOPIC_KEYWORDS = {
    "图书馆": ("图书", "借书", "阅读", "自习", "阅览", "开馆", "主题空间", "座位", "网上咨询"),
    "心理服务": ("心理", "情绪", "心事", "烦恼", "焦虑", "抑郁", "恋爱", "人际", "i西邮"),
    "后勤服务": ("后勤", "报修", "服务大厅", "物业", "水电", "宿舍", "灯具"),
    "门诊服务": ("门诊", "校医院", "医务室", "医保", "报销", "转诊", "急诊", "急症", "看病", "就医", "医疗", "身体"),
    "招生就业": ("招生", "就业", "录取", "报考", "招聘"),
}


@dataclass(frozen=True)
class SemanticMatch:
    entry: dict
    score: float
    margin: float


class SemanticRetriever:
    """按需加载本地模型；低分和前两名接近时均拒绝匹配。"""

    def __init__(
        self,
        entries: list[dict],
        model_path: Path,
        min_score: float = 0.56,
        min_margin: float = 0.005,
    ):
        self.entries = entries
        self.model_path = model_path
        self.min_score = min_score
        self.min_margin = min_margin
        self._model = None
        self._vectors = None
        self._candidate_entries: list[dict] = []
        self._lock = threading.Lock()
        self._error = ""
        self._load_seconds = 0.0
        self._last_query_seconds = 0.0

    @property
    def status(self) -> dict:
        if self._model is not None:
            state = "ready"
        elif self._error:
            state = "unavailable"
        else:
            state = "not_loaded"
        return {
            "state": state,
            "model": "BAAI/bge-small-zh-v1.5",
            "runtime": "fastembed/onnxruntime-cpu",
            "local_files_only": True,
            "load_seconds": round(self._load_seconds, 3),
            "last_query_seconds": round(self._last_query_seconds, 3),
            "error": self._error,
        }

    @staticmethod
    def _normalized(vectors):
        import numpy as np

        lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.maximum(lengths, 1e-12)

    def _load(self) -> None:
        if self._model is not None:
            return
        if self._error:
            raise SemanticUnavailable(self._error)
        with self._lock:
            if self._model is not None:
                return
            started = time.perf_counter()
            try:
                if not self.model_path.is_dir():
                    raise FileNotFoundError("本地模型缓存目录不存在")
                from fastembed import TextEmbedding

                model = TextEmbedding(
                    model_name="BAAI/bge-small-zh-v1.5",
                    cache_dir=str(self.model_path),
                    threads=2,
                    local_files_only=True,
                )
                candidate_entries = []
                texts = []
                for entry in self.entries:
                    if entry.get("status") == "历史资料":
                        continue
                    for text in [entry["question"], *entry["aliases"]]:
                        candidate_entries.append(entry)
                        texts.append(f"{text}。答案要点：{entry['answer']}")
                import numpy as np

                vectors = np.asarray(list(model.embed(texts, batch_size=16)))
                self._model = model
                self._vectors = self._normalized(vectors)
                self._candidate_entries = candidate_entries
                self._error = ""
                self._load_seconds = time.perf_counter() - started
            except Exception as exc:
                self._error = f"{type(exc).__name__}：本地语义模型加载失败"
                raise SemanticUnavailable(self._error) from exc

    def _eligible_entry_ids(self, message: str) -> set[str]:
        """限制在问题涉及的校园主题内，避免校名等偶然相似造成跨主题误答。"""
        topics = {
            topic
            for topic, keywords in TOPIC_KEYWORDS.items()
            if any(keyword.lower() in message.lower() for keyword in keywords)
        }
        if not topics:
            return set()
        return {
            entry["id"]
            for entry in self.entries
            if entry.get("status") != "历史资料"
            and any(SOURCE_TOPIC.get(source_id) in topics for source_id in entry["source_ids"])
            and self._campus_allowed(entry, message)
            and self._intent_allowed(entry, message)
            and self._detail_allowed(entry, message)
        }

    @staticmethod
    def _campus_allowed(entry: dict, message: str) -> bool:
        if any(SOURCE_TOPIC.get(source_id) == "招生就业" for source_id in entry["source_ids"]):
            return True
        campus = entry.get("campus", "不限")
        if campus in ("不限", "多校区") or "、" in campus:
            return True
        if "西区" in campus:
            return "西区" in message
        if "东区" in campus:
            return "东区" in message
        if "雁塔" in campus:
            return "雁塔" in message
        if "长安" in campus:
            return "长安" in message
        return True

    @staticmethod
    def _intent_allowed(entry: dict, message: str) -> bool:
        groups = {
            "地点": ("哪里", "哪儿", "地点", "地址", "在哪", "位置", "去哪", "何处"),
            "电话": ("电话", "热线", "号码", "联系方式"),
            "邮箱": ("邮箱", "邮件"),
        }
        query_intents = {
            intent for intent, words in groups.items() if any(word in message for word in words)
        }
        if not query_intents:
            return True
        candidate_intents = {
            intent for intent, words in groups.items() if any(word in entry["question"] for word in words)
        }
        return not candidate_intents or bool(query_intents.intersection(candidate_intents))

    @staticmethod
    def _detail_allowed(entry: dict, message: str) -> bool:
        answer = entry["answer"]
        if any(word in message for word in ("今天", "明天", "昨天")):
            return False
        specific_days = re.findall(r"(?:周|星期)[一二三四五六日天]", message)
        if specific_days and not all(day in answer for day in specific_days):
            return False
        if any(word in message for word in ("几点", "下班", "开门", "关门")):
            if not re.search(r"\d{1,2}[:：]\d{2}", answer):
                return False
        for detail in ("打印", "复印", "核酸", "无线网", "wifi", "空调", "饮水机", "自习室", "充电"):
            if detail.lower() in message.lower() and detail.lower() not in answer.lower():
                return False
        return True

    def rank(self, message: str) -> list[tuple[dict, float]]:
        """返回按知识条目去重后的排序，供检索与验收共同使用。"""
        eligible_ids = self._eligible_entry_ids(message)
        if not eligible_ids:
            return []
        self._load()
        started = time.perf_counter()
        import numpy as np

        query_vector = self._normalized(np.asarray(list(self._model.embed([message]))))[0]
        candidate_scores = self._vectors @ query_vector
        best_by_entry: dict[str, tuple[float, dict]] = {}
        for entry, score in zip(self._candidate_entries, candidate_scores, strict=True):
            if entry["id"] not in eligible_ids:
                continue
            current = best_by_entry.get(entry["id"])
            if current is None or float(score) > current[0]:
                best_by_entry[entry["id"]] = (float(score), entry)
        ranked = sorted(best_by_entry.values(), key=lambda item: item[0], reverse=True)
        self._last_query_seconds = time.perf_counter() - started
        return [(entry, score) for score, entry in ranked]

    def search(self, message: str) -> SemanticMatch | None:
        ranked = self.rank(message)
        if not ranked:
            return None
        best_entry, best_score = ranked[0]
        second_score = ranked[1][1] if len(ranked) > 1 else 0.0
        margin = best_score - second_score
        if best_score < self.min_score or margin < self.min_margin:
            return None
        return SemanticMatch(best_entry, best_score, margin)


class SemanticUnavailable(RuntimeError):
    """本地模型不可用时，由知识库退回基础检索。"""
