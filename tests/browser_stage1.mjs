import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const evidenceDir = path.join(root, "docs", "phase-1");
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function availablePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const port = server.address().port;
      server.close((error) => error ? reject(error) : resolve(port));
    });
  });
}

async function waitFor(check, label, timeout = 10000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    try {
      const result = await check();
      if (result) return result;
    } catch {}
    await delay(80);
  }
  throw new Error(`等待超时：${label}`);
}

async function stopProcess(process, signal = "SIGINT") {
  if (!process || process.exitCode !== null || process.signalCode !== null) return;
  const exited = once(process, "exit");
  process.kill(signal);
  await Promise.race([
    exited,
    delay(5000).then(() => { throw new Error("进程停止超时"); }),
  ]);
}

class CdpClient {
  constructor(url) {
    this.ws = new WebSocket(url);
    this.nextId = 1;
    this.pending = new Map();
    this.exceptions = [];
  }

  async open() {
    await new Promise((resolve, reject) => {
      this.ws.addEventListener("open", resolve, { once: true });
      this.ws.addEventListener("error", reject, { once: true });
    });
    this.ws.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      if (message.id) {
        const item = this.pending.get(message.id);
        if (!item) return;
        this.pending.delete(message.id);
        if (message.error) item.reject(new Error(JSON.stringify(message.error)));
        else item.resolve(message.result);
      }
      if (message.method === "Runtime.exceptionThrown") {
        this.exceptions.push(message.params.exceptionDetails.text);
      }
    });
  }

  call(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluate(expression) {
    const result = await this.call("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
    return result.result.value;
  }

  close() { this.ws.close(); }
}

let server;
let chrome;
let profile;
let client;

try {
  const appPort = await availablePort();
  const debugPort = await availablePort();
  server = spawn(path.join(root, "start.sh"), [], {
    cwd: root,
    env: {
      ...process.env,
      OPENXIYOU_PORT: String(appPort),
      OPENXIYOU_NO_BROWSER: "1",
      OPENXIYOU_CHAT_MODE: "fixed_test",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  await waitFor(async () => {
    const response = await fetch(`http://127.0.0.1:${appPort}/api/health`);
    return response.ok;
  }, "本地服务启动");

  profile = mkdtempSync(path.join(tmpdir(), "openxiyou-chrome-"));
  chrome = spawn("google-chrome", [
    "--headless=new",
    "--no-sandbox",
    "--disable-gpu",
    "--disable-dev-shm-usage",
    `--remote-debugging-port=${debugPort}`,
    `--user-data-dir=${profile}`,
    "about:blank",
  ], { stdio: "ignore" });

  const page = await waitFor(async () => {
    const response = await fetch(`http://127.0.0.1:${debugPort}/json/list`);
    const pages = await response.json();
    return pages.find((item) => item.type === "page");
  }, "Chrome 调试页面");
  client = new CdpClient(page.webSocketDebuggerUrl);
  await client.open();
  await client.call("Page.enable");
  await client.call("Runtime.enable");
  await client.call("Emulation.setDeviceMetricsOverride", {
    width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false,
  });
  await client.call("Page.navigate", { url: `http://127.0.0.1:${appPort}` });
  await waitFor(() => client.evaluate(
    "document.readyState === 'complete' && document.getElementById('connection-status').classList.contains('online')"
  ), "页面加载和本地连接");
  const title = await client.evaluate("document.title");
  if (!title.includes("OpenXiyou")) throw new Error("页面标题不正确");
  console.log("通过：Chrome 打开网页并连接本地程序");

  await client.evaluate(`
    document.getElementById('message-input').value = '   ';
    document.getElementById('send-button').click();
  `);
  const emptyResult = await client.evaluate(`({
    errorVisible: !document.getElementById('error-banner').hidden,
    errorText: document.getElementById('error-banner').textContent,
    userMessages: document.querySelectorAll('.user-message').length
  })`);
  if (!emptyResult.errorVisible || !emptyResult.errorText.includes("请输入") || emptyResult.userMessages !== 0) {
    throw new Error(`空白输入检查失败：${JSON.stringify(emptyResult)}`);
  }
  console.log("通过：空白输入显示提示且不发送消息");

  await client.evaluate(`
    (() => {
      const testInput = document.getElementById('message-input');
      testInput.value = '浏览器快速双击测试';
      testInput.dispatchEvent(new Event('input', { bubbles: true }));
      document.getElementById('send-button').click();
      document.getElementById('send-button').click();
    })();
  `);
  await waitFor(() => client.evaluate(
    "document.getElementById('chat-form').dataset.pending === 'false' && document.querySelectorAll('.assistant-message').length === 2"
  ), "双击后的回答返回");
  const doubleClick = await client.evaluate(`({
    userMessages: document.querySelectorAll('.user-message').length,
    assistantMessages: document.querySelectorAll('.assistant-message').length,
    answer: document.querySelectorAll('.assistant-message')[1].textContent
  })`);
  if (doubleClick.userMessages !== 1 || doubleClick.assistantMessages !== 2 || !doubleClick.answer.includes("浏览器快速双击测试")) {
    throw new Error(`双击检查失败：${JSON.stringify(doubleClick)}`);
  }
  console.log("通过：快速双击只产生一次提问和一次回答");

  await client.evaluate(`
    (() => {
      const testInput = document.getElementById('message-input');
      testInput.value = '<img src=x onerror=window.__unsafe=true>';
      document.getElementById('chat-form').requestSubmit();
    })();
  `);
  await waitFor(() => client.evaluate("document.querySelectorAll('.user-message').length === 2"), "特殊文字回答返回");
  const safeText = await client.evaluate("!window.__unsafe && !document.querySelector('.user-message img')");
  if (!safeText) throw new Error("用户文字未按纯文本显示");
  console.log("通过：用户输入按纯文本显示，不执行其中的 HTML");

  const desktopShot = await client.call("Page.captureScreenshot", { format: "png" });
  writeFileSync(path.join(evidenceDir, "openxiyou-desktop.png"), Buffer.from(desktopShot.data, "base64"));

  await client.call("Emulation.setDeviceMetricsOverride", {
    width: 390, height: 844, deviceScaleFactor: 1, mobile: true,
  });
  const mobile = await client.evaluate(`({
    viewport: window.innerWidth,
    content: document.documentElement.scrollWidth,
    buttonVisible: document.getElementById('send-button').getBoundingClientRect().width > 0
  })`);
  if (mobile.content > mobile.viewport || !mobile.buttonVisible) {
    throw new Error(`手机布局检查失败：${JSON.stringify(mobile)}`);
  }
  const mobileShot = await client.call("Page.captureScreenshot", { format: "png" });
  writeFileSync(path.join(evidenceDir, "openxiyou-mobile.png"), Buffer.from(mobileShot.data, "base64"));
  console.log("通过：390 像素手机宽度无横向溢出，发送按钮可见");
  console.log("通过：已保存桌面和手机截图");

  if (client.exceptions.length > 0) throw new Error(`浏览器脚本异常：${client.exceptions.join("；")}`);
  console.log("浏览器验收全部通过，未发现页面脚本异常");
} finally {
  if (client) client.close();
  if (chrome) await stopProcess(chrome, "SIGTERM");
  if (server) await stopProcess(server, "SIGINT");
  if (profile) rmSync(profile, { recursive: true, force: true });
}
