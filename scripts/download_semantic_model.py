#!/usr/bin/env python3
"""显式下载语义模型；日常启动和问答不会调用本脚本。"""

import os
from pathlib import Path

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

from fastembed import TextEmbedding

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "models"
MODEL = "BAAI/bge-small-zh-v1.5"

CACHE.mkdir(parents=True, exist_ok=True)
model = TextEmbedding(model_name=MODEL, cache_dir=str(CACHE), threads=2)
vector = next(iter(model.embed(["西安邮电大学校园语义检索模型本地验证"])))
assert len(vector) == 512, f"模型向量维度异常：{len(vector)}"
(CACHE / ".download-complete").write_text("BAAI/bge-small-zh-v1.5\n", encoding="utf-8")
print(f"模型已下载并验证：{MODEL}")
print(f"本地缓存目录：{CACHE}；向量维度：{len(vector)}")
print("后续检索使用 local_files_only，只读取本地文件。")
