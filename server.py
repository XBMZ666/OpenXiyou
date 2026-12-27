#!/usr/bin/env python3
"""OpenXiyou 阶段4：本地知识、确定性规则工具与可选 DeepSeek 增强。"""

from __future__ import annotations

import argparse
import errno
import json
import os
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from deepseek_client import DeepSeekClient, DeepSeekError
from gpa_calculator import RuleInputError
from knowledge_base import KnowledgeBase
from rule_router import RuleRouter
from safety import basic_safety_reply
from semantic_retriever import SemanticRetriever

ROOT_DIR = Path(__file__).resolve().parent
WEB_DIR = ROOT_DIR / "web"
SETTINGS_PATH = ROOT_DIR / "config" / "settings.json"
PRIVATE_PATH = ROOT_DIR / "config" / "private.json"
KNOWLEDGE_DIR = ROOT_DIR / "knowledge"
HOST = "127.0.0.1"


def load_settings() -> dict:
    defaults = {
        "port": 8000,
        "max_message_length": 2000,
        "max_request_bytes": 80000,
        "deepseek_base_url": "https://api.deepseek.com",
        "deepseek_model": "deepseek-flash",
        "deepseek_timeout_seconds": 45,
        "max_output_tokens": 1200,
        "max_history_messages": 8,
        "max_history_chars": 8000,
    }
    try:
        with SETTINGS_PATH.open("r", encoding="utf-8") as file:
            loaded = json.load(file)
    except FileNotFoundError as exc:
        raise ValueError(f"缺少公开配置文件：{SETTINGS_PATH}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"公开配置不是有效的 JSON：第 {exc.lineno} 行") from exc

    if not isinstance(loaded, dict):
        raise ValueError("公开配置必须是 JSON 对象")
    settings = {**defaults, **loaded}
    integer_keys = (
        "port",
        "max_message_length",
        "max_request_bytes",
        "max_output_tokens",
        "max_history_messages",
        "max_history_chars",
    )
    for key in integer_keys:
        value = settings.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"配置项 {key} 必须是整数")
    timeout = settings.get("deepseek_timeout_seconds")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise ValueError("配置项 deepseek_timeout_seconds 必须是数字")
    for key in ("deepseek_base_url", "deepseek_model"):
        if not isinstance(settings.get(key), str) or not settings[key].strip():
            raise ValueError(f"配置项 {key} 必须是非空文字")
    if not 0 <= settings["port"] <= 65535:
        raise ValueError("端口必须在 0 到 65535 之间")
    if settings["max_message_length"] < 1:
        raise ValueError("max_message_length 必须大于 0")
    if settings["max_request_bytes"] < 256:
        raise ValueError("max_request_bytes 不能小于 256")
    if not 0 < float(timeout) <= 120:
        raise ValueError("deepseek_timeout_seconds 必须在 0 到 120 秒之间")
    if not 1 <= settings["max_output_tokens"] <= 8192:
        raise ValueError("max_output_tokens 必须在 1 到 8192 之间")
    if not 0 <= settings["max_history_messages"] <= 20:
        raise ValueError("max_history_messages 必须在 0 到 20 之间")
    if settings["max_history_chars"] < 1:
        raise ValueError("max_history_chars 必须大于 0")
    return settings


def load_private_key(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return ""
    except json.JSONDecodeError as exc:
        raise ValueError(f"私密配置不是有效的 JSON：第 {exc.lineno} 行") from exc
    except OSError as exc:
        raise ValueError(f"无法读取私密配置：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("私密配置必须是 JSON 对象")
    key = data.get("deepseek_api_key", "")
    if not isinstance(key, str):
        raise ValueError("deepseek_api_key 必须是文字")
    return key.strip()


def validate_history(data: dict, settings: dict) -> list[dict[str, str]]:
    history = data.get("history", [])
    if not isinstance(history, list):
        raise RequestError(400, "对话记录格式不正确，请刷新页面后重试")
    cleaned = []
    total_chars = 0
    for item in history:
        if not isinstance(item, dict) or item.get("role") not in ("user", "assistant"):
            raise RequestError(400, "对话记录包含无法识别的角色，请刷新页面后重试")
        content = item.get("content")
        if not isinstance(content, str) or not content.strip():
            raise RequestError(400, "对话记录包含空白内容，请刷新页面后重试")
        content = content.strip()
        if len(content) > settings["max_message_length"]:
            raise RequestError(400, "对话记录中有内容过长，请刷新页面后重试")
        total_chars += len(content)
        cleaned.append({"role": item["role"], "content": content})
    if total_chars > settings["max_history_chars"]:
        raise RequestError(400, "本次携带的对话记录过长，请刷新页面后重试")
    limit = settings["max_history_messages"]
    return cleaned[-limit:] if limit > 0 else []


class OpenXiyouServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class OpenXiyouHandler(BaseHTTPRequestHandler):
    server_version = "OpenXiyou/0.5"
    settings: dict = {}
    chat_mode = "dual"
    knowledge_base: KnowledgeBase
    rule_router: RuleRouter
    deepseek_client: DeepSeekClient | None = None
    deepseek_verified = False

    def log_message(self, format: str, *args) -> None:
        """只写本地请求路径，不写请求正文、回答或密钥。"""
        super().log_message(format, *args)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/health":
            self.send_json(200, {
                "status": "ok",
                "stage": 4,
                "mode": self.chat_mode,
                "default_mode": "local",
                "knowledge_count": len(self.knowledge_base.entries),
                "semantic": self.knowledge_base.semantic_status(),
                "rules": {
                    "gpa": self.rule_router.gpa.rule["status"],
                    "gpa_rule_id": self.rule_router.gpa.rule["id"],
                    "second_classroom": self.rule_router.second_classroom.rule["status"],
                },
                "deepseek_configured": self.chat_mode == "fixed_test" or self.deepseek_client is not None,
                "deepseek_connected": self.deepseek_verified,
                "model": self.settings["deepseek_model"],
            })
            return
        if path in ("/", "/index.html"):
            self.serve_static("index.html", "text/html; charset=utf-8")
            return
        if path == "/styles.css":
            self.serve_static("styles.css", "text/css; charset=utf-8")
            return
        if path == "/app.js":
            self.serve_static("app.js", "text/javascript; charset=utf-8")
            return
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        self.send_json(404, {"error": "没有找到这个页面"})

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path not in ("/api/chat", "/api/rules/gpa"):
            self.send_json(404, {"error": "没有找到这个接口"})
            return
        try:
            data = self.read_json_body()
        except RequestError as exc:
            self.send_json(exc.status, {"error": exc.message})
            return

        if path == "/api/rules/gpa":
            try:
                result = self.rule_router.gpa.calculate(data.get("courses"))
            except RuleInputError as exc:
                self.send_json(400, {"error": str(exc), "rule_id": self.rule_router.gpa.rule["id"]})
                return
            self.send_json(200, result)
            return

        try:
            message = data.get("message")
            if not isinstance(message, str):
                raise RequestError(400, "问题必须是文字")
            message = message.strip()
            if not message:
                raise RequestError(400, "请输入问题后再发送")
            if len(message) > self.settings["max_message_length"]:
                raise RequestError(
                    400,
                    f"问题最多 {self.settings['max_message_length']} 个字符，请缩短后再试",
                )
            history = validate_history(data, self.settings)
        except RequestError as exc:
            self.send_json(exc.status, {"error": exc.message})
            return

        requested_mode = data.get("mode", "local")
        if requested_mode not in ("local", "online"):
            self.send_json(400, {"error": "问答模式只支持 local（校园资料问答）或 online（联网增强）"})
            return

        safety_reply = basic_safety_reply(message)
        if safety_reply is not None:
            self.send_json(200, {
                "reply": safety_reply,
                "sources": [{"name": "OpenXiyou 基础安全规则", "detail": "本地处理，未调用 DeepSeek"}],
                "save_to_history": False,
                "mode": "local_safety",
            })
            return

        if self.chat_mode == "fixed_test":
            reply = (
                f"阶段 1 回归测试回答：我已收到“{message}”。"
                "网页与本地 Python 程序连接正常。此模式只用于自动化测试，不作为校园事实依据。"
            )
            self.send_json(200, {
                "reply": reply,
                "sources": [{"name": "本地回归测试程序", "detail": "固定测试回答"}],
                "save_to_history": True,
                "mode": "fixed_test",
            })
            return

        rule_result = self.rule_router.answer(message)
        if rule_result is not None:
            self.send_json(200, rule_result)
            return

        local_result = self.knowledge_base.local_answer(message)
        if requested_mode == "local" or local_result["mode"] == "local_insufficient":
            self.send_json(200, local_result)
            return

        if self.deepseek_client is None:
            fallback = local_result
            fallback["warning"] = "联网增强尚未配置密钥，本次已保留离线结果；未调用 DeepSeek"
            self.send_json(200, fallback)
            return

        knowledge_context = None
        sources = []
        if local_result["mode"] in ("local_knowledge", "local_semantic"):
            entry = next(
                item for item in self.knowledge_base.entries
                if item["id"] == local_result["knowledge_id"]
            )
            knowledge_context = self.knowledge_base.context_for(entry)
            sources = self.knowledge_base.source_details(entry)

        try:
            reply = self.deepseek_client.chat(message, history, knowledge_context)
        except DeepSeekError as exc:
            self.send_json(exc.status, {
                "error": exc.user_message,
                "local_fallback": local_result["reply"],
                "local_sources": local_result["sources"],
            })
            return

        type(self).deepseek_verified = True
        if not sources:
            sources = [{
                "name": "DeepSeek 通用模型补充",
                "detail": f"{self.settings['deepseek_model']}；未检索到对应校园资料，不能作为学校官方依据",
            }]
        self.send_json(200, {
            "reply": reply,
            "sources": sources,
            "save_to_history": True,
            "mode": "online_deepseek",
        })

    def read_json_body(self) -> dict:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise RequestError(400, "请求缺少内容长度")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise RequestError(400, "请求内容长度无效") from exc
        if length <= 0:
            raise RequestError(400, "请求内容不能为空")
        if length > self.settings["max_request_bytes"]:
            raise RequestError(413, "发送内容过大，请缩短后再试")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RequestError(400, "请求内容不是有效的 JSON 文字数据") from exc
        if not isinstance(data, dict):
            raise RequestError(400, "请求内容必须是 JSON 对象")
        return data

    def serve_static(self, filename: str, content_type: str) -> None:
        path = WEB_DIR / filename
        try:
            content = path.read_bytes()
        except FileNotFoundError:
            self.send_json(500, {"error": f"网页文件缺失：{filename}"})
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_security_headers()
        self.end_headers()
        self.wfile.write(content)

    def send_json(self, status: int, data: dict) -> None:
        content = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_security_headers()
        self.end_headers()
        self.wfile.write(content)

    def send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self'; connect-src 'self'; frame-ancestors 'none'",
        )


class RequestError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="启动 OpenXiyou 阶段4校园问答与规则工具服务")
    parser.add_argument("--port", type=int, help="覆盖配置文件中的端口；测试时可用 0 自动选择")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        settings = load_settings()
        raw_port = os.environ.get("OPENXIYOU_PORT")
        port = args.port if args.port is not None else int(raw_port) if raw_port else settings["port"]
        if not 0 <= port <= 65535:
            raise ValueError("端口必须在 0 到 65535 之间")
        chat_mode = os.environ.get("OPENXIYOU_CHAT_MODE", "dual")
        if chat_mode not in ("dual", "fixed_test"):
            raise ValueError("OPENXIYOU_CHAT_MODE 只支持 dual 或 fixed_test")
        knowledge_path = Path(os.environ.get("OPENXIYOU_KNOWLEDGE_DIR", str(KNOWLEDGE_DIR)))
        knowledge_base = KnowledgeBase(knowledge_path)
        rule_router = RuleRouter(knowledge_path)
        semantic_enabled = os.environ.get("OPENXIYOU_SEMANTIC", "1") == "1" and chat_mode != "fixed_test"
        if semantic_enabled:
            model_path = Path(os.environ.get("OPENXIYOU_SEMANTIC_MODEL_DIR", str(ROOT_DIR / "models")))
            min_score = float(os.environ.get("OPENXIYOU_SEMANTIC_MIN_SCORE", "0.56"))
            min_margin = float(os.environ.get("OPENXIYOU_SEMANTIC_MIN_MARGIN", "0.005"))
            if not 0 <= min_score <= 1 or not 0 <= min_margin < 1:
                raise ValueError("语义检索分数门槛必须在 0 到 1 之间，前两名差距必须大于等于 0 且小于 1")
            knowledge_base.semantic_retriever = SemanticRetriever(
                knowledge_base.entries,
                model_path,
                min_score=min_score,
                min_margin=min_margin,
            )
        base_url = os.environ.get("OPENXIYOU_DEEPSEEK_BASE_URL", settings["deepseek_base_url"])
        raw_timeout = os.environ.get("OPENXIYOU_DEEPSEEK_TIMEOUT_SECONDS")
        timeout = float(raw_timeout) if raw_timeout else float(settings["deepseek_timeout_seconds"])
        if not 0 < timeout <= 120:
            raise ValueError("DeepSeek 超时时间必须在 0 到 120 秒之间")
        private_path = Path(os.environ.get("OPENXIYOU_PRIVATE_CONFIG", str(PRIVATE_PATH)))
        api_key = load_private_key(private_path) if chat_mode == "dual" else ""
    except ValueError as exc:
        print(f"启动失败：{exc}", file=sys.stderr, flush=True)
        return 1

    client = None
    if chat_mode == "dual" and api_key:
        client = DeepSeekClient(
            api_key=api_key,
            base_url=base_url,
            model=settings["deepseek_model"],
            timeout_seconds=timeout,
            max_output_tokens=settings["max_output_tokens"],
        )

    OpenXiyouHandler.settings = settings
    OpenXiyouHandler.chat_mode = chat_mode
    OpenXiyouHandler.knowledge_base = knowledge_base
    OpenXiyouHandler.rule_router = rule_router
    OpenXiyouHandler.deepseek_client = client
    OpenXiyouHandler.deepseek_verified = False
    try:
        server = OpenXiyouServer((HOST, port), OpenXiyouHandler)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            print(f"启动失败：端口 {port} 已被占用，请关闭占用该端口的程序后重试", file=sys.stderr, flush=True)
        else:
            print(f"启动失败：无法监听本地端口 {port}：{exc}", file=sys.stderr, flush=True)
        return 1

    actual_port = server.server_address[1]
    url = f"http://{HOST}:{actual_port}"
    print("OpenXiyou 阶段4已启动", flush=True)
    print(f"OPENXIYOU_URL={url}", flush=True)
    print(f"本地知识库已加载 {len(knowledge_base.entries)} 条校园问答；默认不联网。", flush=True)
    print("绩点规则已启用；第二课堂正式规则不足，当前只做资料不足提示。", flush=True)
    if semantic_enabled:
        print("本地语义检索已配置：首次文字检索未命中时按需加载，只读取本地模型。", flush=True)
    else:
        print("本地语义检索已停用，仅使用基础文字检索。", flush=True)
    if chat_mode == "fixed_test":
        print("当前为本地回归测试模式，不会调用 DeepSeek。", flush=True)
    elif client is None:
        print("离线校园问答可用；联网增强需运行 python3 configure_deepseek.py 后重新启动。", flush=True)
    else:
        print(f"联网增强已就绪，模型为 {settings['deepseek_model']}；仅选择联网增强时调用。", flush=True)
    print("停止方法：在启动窗口按 Ctrl+C。", flush=True)

    if not args.no_browser and os.environ.get("OPENXIYOU_NO_BROWSER") != "1":
        try:
            opened = webbrowser.open(url, new=2)
            if not opened:
                print("未能自动打开浏览器，请手动复制上面的网址。", flush=True)
        except webbrowser.Error as exc:
            print(f"未能自动打开浏览器：{exc}；请手动复制上面的网址。", flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止 OpenXiyou……", flush=True)
    finally:
        server.server_close()
        print("OpenXiyou 已停止，端口已释放。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
