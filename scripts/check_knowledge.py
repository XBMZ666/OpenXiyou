#!/usr/bin/env python3
"""检查知识库文件是否可被程序读取，并可选试问一句看会命中哪条问答。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from knowledge_base import KnowledgeBase, KnowledgeError


def main() -> int:
    knowledge_path = Path(os.environ.get("OPENXIYOU_KNOWLEDGE_DIR", str(ROOT / "knowledge")))
    try:
        kb = KnowledgeBase(knowledge_path)
    except KnowledgeError as exc:
        print(f"知识库检查未通过：{exc}")
        return 1

    print(f"格式检查通过：{len(kb.entries)} 条问答，{len(kb.sources)} 条来源。")

    if len(sys.argv) > 1:
        question = " ".join(sys.argv[1:]).strip()
        result = kb.local_answer(question)
        mode = result["mode"]
        print(f"试问：{question}")
        if mode == "local_insufficient":
            print(f"结果：被“资料不足”规则 {result['rule_id']} 拦下。")
        elif mode == "local_knowledge":
            print(f"结果：命中 {result['knowledge_id']}。")
        else:
            print(f"结果：没有命中任何条目（{mode}）。")
        print(f"回复：{result['reply']}")
        for source in result["sources"]:
            print(f"来源：{source['id']}《{source['name']}》")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
