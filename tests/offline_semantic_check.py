#!/usr/bin/env python3
"""在禁止 Python 网络连接的情况下，首次加载模型并完成检索。"""

import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def blocked_network(*args, **kwargs):
    raise AssertionError("离线验证期间发生了网络连接尝试")


socket.create_connection = blocked_network
socket.socket.connect = blocked_network

from knowledge_base import KnowledgeBase
from semantic_retriever import SemanticRetriever

base = KnowledgeBase(ROOT / "knowledge")
retriever = SemanticRetriever(base.entries, ROOT / "models")
base.semantic_retriever = retriever
result = base.local_answer("我想去图书馆看书，那里大概能坐多少人？")
assert result["mode"] == "local_semantic", result
assert result["knowledge_id"] == "D004", result
assert retriever.status["local_files_only"] is True
print("离线首次加载验证通过：禁止网络连接后，模型仍从本地加载并命中 D004。")
print(f"加载与建向量耗时：{retriever.status['load_seconds']} 秒")
