#!/usr/bin/env python3
"""OpenXiyou 本地校园知识库：数据校验、确定性检索与来源整理。"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from semantic_retriever import SemanticRetriever, SemanticUnavailable


class KnowledgeError(ValueError):
    """知识数据缺失或格式不正确。"""


@dataclass(frozen=True)
class SearchResult:
    entry: dict
    score: float


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    return "".join(char for char in text if char.isalnum())


def bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return {text} if text else set()
    return {text[index:index + 2] for index in range(len(text) - 1)}


def similarity(query: str, candidate: str) -> float:
    """对中文短问题使用字面相似度；完全包含时提高权重。"""
    if not query or not candidate:
        return 0.0
    if query == candidate:
        return 1.0
    ratio = SequenceMatcher(None, query, candidate).ratio()
    query_parts = bigrams(query)
    candidate_parts = bigrams(candidate)
    overlap = len(query_parts & candidate_parts)
    coverage = overlap / len(query_parts) if query_parts else 0.0
    score = max(ratio, 0.70 * coverage + 0.30 * ratio)
    if candidate in query or query in candidate:
        shorter = min(len(query), len(candidate))
        longer = max(len(query), len(candidate))
        score = max(score, 0.82 + 0.16 * shorter / longer)
    return min(score, 1.0)


class KnowledgeBase:
    def __init__(self, root: Path, semantic_retriever: SemanticRetriever | None = None):
        self.root = root
        self.semantic_retriever = semantic_retriever
        self.semantic_warning = ""
        self.entries = self._load_json(root / "manual" / "campus_qa.json")
        self.unsupported = self._load_json(root / "manual" / "unsupported_topics.json")
        sources = self._load_json(root / "sources" / "sources.json")
        self.sources = {source["id"]: source for source in sources}
        self._validate()
        self._prepared = [
            (entry, [normalize(text) for text in [entry["question"], *entry["aliases"]]])
            for entry in self.entries
        ]

    @staticmethod
    def _load_json(path: Path) -> list[dict]:
        try:
            with path.open("r", encoding="utf-8") as file:
                data = json.load(file)
        except FileNotFoundError as exc:
            raise KnowledgeError(f"缺少知识文件：{path}") from exc
        except json.JSONDecodeError as exc:
            raise KnowledgeError(f"知识文件不是有效 JSON：{path}，第 {exc.lineno} 行") from exc
        if not isinstance(data, list):
            raise KnowledgeError(f"知识文件必须是条目列表：{path}")
        return data

    def _validate(self) -> None:
        if len(self.sources) == 0:
            raise KnowledgeError("知识来源不能为空")
        ids = [entry.get("id") for entry in self.entries]
        if len(ids) != len(set(ids)):
            raise KnowledgeError("知识条目编号不能重复")
        for entry in self.entries:
            for field in ("id", "question", "answer", "status", "campus", "grade"):
                if not isinstance(entry.get(field), str) or not entry[field].strip():
                    raise KnowledgeError(f"知识条目缺少有效字段 {field}：{entry.get('id', '未知编号')}")
            if not isinstance(entry.get("aliases"), list) or not all(
                isinstance(alias, str) and alias.strip() for alias in entry["aliases"]
            ):
                raise KnowledgeError(f"相似问法必须是非空文字列表：{entry['id']}")
            if not isinstance(entry.get("source_ids"), list) or not entry["source_ids"]:
                raise KnowledgeError(f"知识条目必须至少引用一个来源：{entry['id']}")
            for source_id in entry["source_ids"]:
                if source_id not in self.sources:
                    raise KnowledgeError(f"知识条目引用了不存在的来源 {source_id}：{entry['id']}")
        rule_ids = [rule.get("id") for rule in self.unsupported]
        if len(rule_ids) != len(set(rule_ids)):
            raise KnowledgeError("资料不足规则编号不能重复")
        for rule in self.unsupported:
            if not isinstance(rule.get("reply"), str) or not rule["reply"].strip():
                raise KnowledgeError(f"资料不足规则缺少回答：{rule.get('id', '未知编号')}")
            if not isinstance(rule.get("keywords"), list) or len(rule["keywords"]) < 1:
                raise KnowledgeError(f"资料不足规则缺少关键词：{rule['id']}")

    def source_details(self, entry: dict) -> list[dict]:
        return [
            {
                "id": source_id,
                "name": self.sources[source_id]["name"],
                "url": self.sources[source_id]["url"],
                "detail": f"{self.sources[source_id]['date']}；{self.sources[source_id]['status']}",
                "scope": self.sources[source_id]["scope"],
            }
            for source_id in entry["source_ids"]
        ]

    def unsupported_reply(self, message: str) -> dict | None:
        normalized = normalize(message)
        if normalized in {"心理中心在哪里", "心理咨询在哪里", "心理中心在哪"}:
            return {
                "reply": "请先说明所在校区和区域。现有资料分别记录了长安校区西区、长安校区东区和雁塔校区的咨询地点，不能用同一个地点回答所有校区。",
                "rule_id": "A001",
            }
        for rule in self.unsupported:
            keywords = [normalize(keyword) for keyword in rule["keywords"]]
            if all(keyword and keyword in normalized for keyword in keywords):
                return {"reply": rule["reply"], "rule_id": rule["id"]}
        return None

    def search(self, message: str) -> SearchResult | None:
        query = normalize(message)
        if not query:
            return None
        best: SearchResult | None = None
        for entry, candidates in self._prepared:
            score = max(similarity(query, candidate) for candidate in candidates if candidate)
            result = SearchResult(entry, score)
            if best is None or result.score > best.score:
                best = result
        if best is None or best.score < 0.50:
            return None
        return best

    def local_answer(self, message: str) -> dict:
        unsupported = self.unsupported_reply(message)
        if unsupported is not None:
            return {
                "reply": unsupported["reply"],
                "sources": [],
                "mode": "local_insufficient",
                "rule_id": unsupported["rule_id"],
                "save_to_history": True,
            }
        result = self.search(message)
        if result is not None and not SemanticRetriever._detail_allowed(result.entry, message):
            result = None
        if result is not None:
            return {
                "reply": result.entry["answer"],
                "sources": self.source_details(result.entry),
                "mode": "local_knowledge",
                "knowledge_id": result.entry["id"],
                "save_to_history": True,
            }
        if self.semantic_retriever is not None:
            try:
                semantic_match = self.semantic_retriever.search(message)
            except SemanticUnavailable as exc:
                self.semantic_warning = str(exc)
            else:
                if semantic_match is not None:
                    return {
                        "reply": semantic_match.entry["answer"],
                        "sources": self.source_details(semantic_match.entry),
                        "mode": "local_semantic",
                        "knowledge_id": semantic_match.entry["id"],
                        "semantic_score": round(semantic_match.score, 4),
                        "semantic_margin": round(semantic_match.margin, 4),
                        "save_to_history": True,
                    }
        response = {
            "reply": "目前校园知识库没有找到足够可靠的对应资料，因此离线模式不作猜测。你可以换一种更具体的问法；开启“联网增强”后可询问一般问题，但模型补充的内容仍不能视为学校官方依据。",
            "sources": [],
            "mode": "local_no_match",
            "save_to_history": True,
        }
        if self.semantic_warning:
            response["warning"] = "本地语义模型当前不可用，本次仅使用基础文字检索。"
        return response

    def semantic_status(self) -> dict:
        if self.semantic_retriever is None:
            return {"state": "disabled", "local_files_only": True, "error": ""}
        return self.semantic_retriever.status

    def context_for(self, entry: dict) -> str:
        sources = self.source_details(entry)
        source_text = "\n".join(
            f"- {source['id']}《{source['name']}》：{source['detail']}；适用范围：{source['scope']}；链接：{source['url']}"
            for source in sources
        )
        return (
            f"知识条目编号：{entry['id']}\n"
            f"标准问题：{entry['question']}\n"
            f"已核对答案：{entry['answer']}\n"
            f"适用校区：{entry['campus']}\n"
            f"适用年级或对象：{entry['grade']}\n"
            f"资料来源：\n{source_text}"
        )
