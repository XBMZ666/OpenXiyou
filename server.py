#!/usr/bin/env python3
"""OpenXiyou 阶段 1：只提供网页和固定测试回答，不连接 DeepSeek。"""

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

ROOT_DIR = Path(__file__).resolve().parent
WEB_DIR = ROOT_DIR / "web"
SETTINGS_PATH = ROOT_DIR / "config" / "settings.json"
HOST = "127.0.0.1"


def load_settings() -> dict:
    defaults = {
        "port": 8000,
        "max_message_length": 2000,
        "max_request_bytes": 20000,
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
    for key in ("port", "max_message_length", "max_request_bytes"):
        value = settings.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"配置项 {key} 必须是整数")
    if not 0 <= settings["port"] <= 65535:
        raise ValueError("端口必须在 0 到 65535 之间")
    if settings["max_message_length"] < 1:
        raise ValueError("max_message_length 必须大于 0")
    if settings["max_request_bytes"] < 256:
        raise ValueError("max_request_bytes 不能小于 256")
    return settings


class OpenXiyouServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class OpenXiyouHandler(BaseHTTPRequestHandler):
    server_version = "OpenXiyou/0.1"
    settings: dict = {}

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/health":
            self.send_json(200, {
                "status": "ok",
                "stage": 1,
                "mode": "fixed_test_reply",
                "deepseek_connected": False,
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
        if path != "/api/chat":
            self.send_json(404, {"error": "没有找到这个接口"})
            return
        try:
            data = self.read_json_body()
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
        except RequestError as exc:
            self.send_json(exc.status, {"error": exc.message})
            return

        reply = (
            f"阶段 1 测试回答：我已收到“{message}”。"
            "网页与本地 Python 程序连接正常。当前尚未接入 DeepSeek 和校园资料库，"
            "因此这条回答只用于验证使用流程，不作为校园事实依据。"
        )
        self.send_json(200, {
            "reply": reply,
            "sources": [{
                "name": "阶段 1 本地测试程序",
                "detail": "固定测试回答，尚未检索校园资料",
            }],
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
    parser = argparse.ArgumentParser(description="启动 OpenXiyou 阶段 1 本地测试服务")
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
    except ValueError as exc:
        print(f"启动失败：{exc}", file=sys.stderr, flush=True)
        return 1

    OpenXiyouHandler.settings = settings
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
    print("OpenXiyou 阶段 1 测试版已启动", flush=True)
    print(f"OPENXIYOU_URL={url}", flush=True)
    print("当前只返回固定测试回答，尚未接入 DeepSeek。", flush=True)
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
