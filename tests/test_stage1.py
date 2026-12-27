#!/usr/bin/env python3
"""OpenXiyou 阶段 1 的 Python 标准库集成测试。"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def available_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def request(port: int, path: str, data: bytes | None = None) -> tuple[int, bytes, dict]:
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers)
    try:
        with urlopen(req, timeout=3) as response:
            return response.status, response.read(), dict(response.headers)
    except HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


class RunningServer:
    def __init__(self, port: int, use_start_script: bool = False, extra_env: dict | None = None):
        self.port = port
        self.use_start_script = use_start_script
        self.extra_env = extra_env or {}
        self.process: subprocess.Popen[str] | None = None
        self.output = ""

    def start(self) -> None:
        env = os.environ.copy()
        env.update(self.extra_env)
        env["OPENXIYOU_PORT"] = str(self.port)
        env["OPENXIYOU_NO_BROWSER"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        if self.use_start_script:
            command = [str(ROOT / "start.sh")]
        else:
            command = [sys.executable, str(ROOT / "server.py"), "--no-browser", "--port", str(self.port)]
        self.process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.output = self.process.communicate(timeout=2)[0]
                raise RuntimeError(f"服务提前退出：{self.output}")
            try:
                status, body, _ = request(self.port, "/api/health")
                if status == 200 and json.loads(body)["status"] == "ok":
                    return
            except (OSError, ValueError):
                pass
            time.sleep(0.05)
        self.stop()
        raise RuntimeError("等待服务启动超时")

    def stop(self) -> str:
        if self.process is None:
            return ""
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
        try:
            self.output = self.process.communicate(timeout=5)[0]
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.output = self.process.communicate(timeout=2)[0]
            raise RuntimeError("服务未能在 5 秒内正常停止")
        return self.output


class StageOneTests(unittest.TestCase):
    server: RunningServer

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = RunningServer(available_port(), extra_env={"OPENXIYOU_CHAT_MODE": "fixed_test"})
        cls.server.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.stop()

    def test_01_health_and_static_files(self) -> None:
        status, body, headers = request(self.server.port, "/api/health")
        self.assertEqual(status, 200)
        health = json.loads(body)
        self.assertEqual(health["stage"], 3)
        self.assertEqual(health["mode"], "fixed_test")
        self.assertFalse(health["deepseek_connected"])
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        for path, marker in [
            ("/", "OpenXiyou"),
            ("/styles.css", "--primary"),
            ("/app.js", "setPending"),
        ]:
            with self.subTest(path=path):
                file_status, file_body, file_headers = request(self.server.port, path)
                self.assertEqual(file_status, 200)
                self.assertIn(marker, file_body.decode("utf-8"))
                self.assertIn("frame-ancestors 'none'", file_headers.get("Content-Security-Policy", ""))

    def test_02_fixed_chat_reply(self) -> None:
        payload = json.dumps({"message": "心理中心在哪里？"}).encode("utf-8")
        status, body, _ = request(self.server.port, "/api/chat", payload)
        data = json.loads(body)
        self.assertEqual(status, 200)
        self.assertIn("心理中心在哪里？", data["reply"])
        self.assertIn("回归测试回答", data["reply"])
        self.assertEqual(data["sources"][0]["name"], "本地回归测试程序")

    def test_03_empty_and_whitespace_messages_are_rejected(self) -> None:
        for message in ("", "   \n\t"):
            with self.subTest(message=repr(message)):
                payload = json.dumps({"message": message}).encode("utf-8")
                status, body, _ = request(self.server.port, "/api/chat", payload)
                self.assertEqual(status, 400)
                self.assertIn("请输入问题", json.loads(body)["error"])

    def test_04_invalid_json_and_overlong_message(self) -> None:
        status, body, _ = request(self.server.port, "/api/chat", b"not-json")
        self.assertEqual(status, 400)
        self.assertIn("JSON", json.loads(body)["error"])

        payload = json.dumps({"message": "长" * 2001}).encode("utf-8")
        status, body, _ = request(self.server.port, "/api/chat", payload)
        self.assertEqual(status, 400)
        self.assertIn("最多 2000", json.loads(body)["error"])

    def test_05_missing_fields_and_unknown_routes(self) -> None:
        status, body, _ = request(self.server.port, "/api/chat", b"{}")
        self.assertEqual(status, 400)
        self.assertIn("问题必须是文字", json.loads(body)["error"])
        for method, path in [("GET", "/missing"), ("POST", "/api/missing")]:
            with self.subTest(method=method, path=path):
                data = b"{}" if method == "POST" else None
                status, body, _ = request(self.server.port, path, data)
                self.assertEqual(status, 404)
                self.assertIn("没有找到", json.loads(body)["error"])

    def test_06_config_and_source_files_are_not_public(self) -> None:
        for path in ("/config/settings.json", "/config/private.example.json", "/server.py"):
            with self.subTest(path=path):
                status, _, _ = request(self.server.port, path)
                self.assertEqual(status, 404)

    def test_07_start_script_three_restarts_and_port_release(self) -> None:
        port = available_port()
        for iteration in range(1, 4):
            with self.subTest(iteration=iteration):
                running = RunningServer(
                    port,
                    use_start_script=True,
                    extra_env={"OPENXIYOU_CHAT_MODE": "fixed_test"},
                )
                try:
                    running.start()
                    status, _, _ = request(port, "/")
                    self.assertEqual(status, 200)
                    payload = json.dumps({"message": f"第 {iteration} 次启动测试"}).encode("utf-8")
                    chat_status, chat_body, _ = request(port, "/api/chat", payload)
                    self.assertEqual(chat_status, 200)
                    self.assertIn(f"第 {iteration} 次启动测试", json.loads(chat_body)["reply"])
                finally:
                    output = running.stop()
                self.assertEqual(running.process.returncode, 0, output)
                self.assertIn("OpenXiyou 已停止", output)
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                    self.assertNotEqual(sock.connect_ex(("127.0.0.1", port)), 0, "停止后端口不应继续接受连接")
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind(("127.0.0.1", port))

    def test_08_occupied_port_has_clear_error(self) -> None:
        env = os.environ.copy()
        env["OPENXIYOU_NO_BROWSER"] = "1"
        second = subprocess.run(
            [sys.executable, str(ROOT / "server.py"), "--no-browser", "--port", str(self.server.port)],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(second.returncode, 1)
        self.assertIn("已被占用", second.stdout + second.stderr)

    def test_09_no_real_key_in_public_code(self) -> None:
        import re
        pattern = re.compile(r"(?i)sk-[a-z0-9]{8,}")
        paths = [
            ROOT / "server.py",
            ROOT / "start.sh",
            *list((ROOT / "web").glob("*")),
            *[
                path for path in (ROOT / "config").glob("*.json")
                if path.name != "private.json"
            ],
        ]
        self.assertNotIn(ROOT / "config" / "private.json", paths)
        for path in paths:
            with self.subTest(path=path.name):
                self.assertIsNone(pattern.search(path.read_text(encoding="utf-8")))
        self.assertIn("config/private.json", (ROOT / ".gitignore").read_text(encoding="utf-8"))

    def test_10_start_script_invokes_browser_opener(self) -> None:
        port = available_port()
        env = os.environ.copy()
        env["OPENXIYOU_PORT"] = str(port)
        env["BROWSER"] = "echo"
        env["OPENXIYOU_CHAT_MODE"] = "fixed_test"
        env.pop("OPENXIYOU_NO_BROWSER", None)
        process = subprocess.Popen(
            [str(ROOT / "start.sh")],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                try:
                    status, _, _ = request(port, "/api/health")
                    if status == 200:
                        break
                except OSError:
                    pass
                if process.poll() is not None:
                    self.fail("启用浏览器打开功能时，启动脚本提前退出")
                time.sleep(0.05)
            else:
                self.fail("启用浏览器打开功能时，服务启动超时")
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
            output = process.communicate(timeout=5)[0]
        url = f"http://127.0.0.1:{port}"
        self.assertGreaterEqual(output.count(url), 2, output)
        self.assertIn("OpenXiyou 已停止", output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
