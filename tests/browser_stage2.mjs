import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import { tmpdir } from "node:os";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const evidenceDir = path.join(root, "docs", "phase-2");
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const fakeKey = "browser-local-test-key-not-secret";
const upstreamRequests = [];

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
      expression, returnByValue: true, awaitPromise: true,
    });
    if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
    return result.result.value;
  }
  close() { this.ws.close(); }
}

let app;
let chrome;
let profile;
let client;
let upstream;
let configDir;

try {
  upstream = http.createServer((request, response) => {
    let raw = "";
    request.on("data", (chunk) => { raw += chunk; });
    request.on("end", () => {
      const payload = JSON.parse(raw);
      upstreamRequests.push({ payload, authorization: request.headers.authorization });
      const latest = payload.messages.at(-1).content;
      const errorStatus = latest.includes("触发密钥错误") ? 401 : latest.includes("触发服务异常") ? 500 : 0;
      const status = errorStatus || 200;
      const body = JSON.stringify(status === 200
        ? { choices: [{ message: { role: "assistant", content: `浏览器模拟回答：${latest}` } }] }
        : { error: { message: "浏览器模拟上游错误" } });
      response.writeHead(status, { "Content-Type": "application/json" });
      response.end(body);
    });
  });
  await new Promise((resolve) => upstream.listen(0, "127.0.0.1", resolve));
  const upstreamPort = upstream.address().port;
  const appPort = await availablePort();
  const debugPort = await availablePort();
  configDir = mkdtempSync(path.join(tmpdir(), "openxiyou-stage2-browser-"));
  const privatePath = path.join(configDir, "private.json");
  writeFileSync(privatePath, JSON.stringify({ deepseek_api_key: fakeKey }), { mode: 0o600 });

  app = spawn(path.join(root, "start.sh"), [], {
    cwd: root,
    env: {
      ...process.env,
      OPENXIYOU_PORT: String(appPort),
      OPENXIYOU_NO_BROWSER: "1",
      OPENXIYOU_PRIVATE_CONFIG: privatePath,
      OPENXIYOU_DEEPSEEK_BASE_URL: `http://127.0.0.1:${upstreamPort}`,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  await waitFor(async () => (await fetch(`http://127.0.0.1:${appPort}/api/health`)).ok, "阶段 2 服务启动");

  profile = mkdtempSync(path.join(tmpdir(), "openxiyou-chrome-stage2-"));
  chrome = spawn("google-chrome", [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    `--remote-debugging-port=${debugPort}`, `--user-data-dir=${profile}`, "about:blank",
  ], { stdio: "ignore" });
  const page = await waitFor(async () => {
    const pages = await (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json();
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
    "document.getElementById('connection-text').textContent.includes('本地知识库已就绪')"
  ), "知识库与密钥配置状态显示");
  await client.evaluate("document.querySelector('input[value=\"online\"]').click()");
  console.log("通过：网页显示本地知识库状态，并已主动开启联网增强");

  async function send(text, expectedAssistantCount) {
    await client.evaluate(`
      (() => {
        const field = document.getElementById('message-input');
        field.value = ${JSON.stringify(text)};
        field.dispatchEvent(new Event('input', { bubbles: true }));
        document.getElementById('chat-form').requestSubmit();
      })();
    `);
    await waitFor(() => client.evaluate(
      `document.getElementById('chat-form').dataset.pending === 'false' && document.querySelectorAll('.assistant-message').length === ${expectedAssistantCount}`
    ), `回答：${text}`);
  }

  await send("第一轮问题", 2);
  await send("第二轮问题", 3);
  if (upstreamRequests.length !== 2) throw new Error("两轮请求次数不正确");
  const secondMessages = upstreamRequests[1].payload.messages;
  const serialized = JSON.stringify(secondMessages);
  if (!serialized.includes("第一轮问题") || !serialized.includes("浏览器模拟回答：第一轮问题") || !serialized.includes("第二轮问题")) {
    throw new Error(`第二轮没有携带第一轮上下文：${serialized}`);
  }
  if (upstreamRequests.some((item) => item.authorization !== `Bearer ${fakeKey}`)) {
    throw new Error("模拟接口未收到正确的授权请求头");
  }
  console.log("通过：网页完成两轮问答，第二轮携带最近对话");

  const beforeFailureUsers = await client.evaluate("document.querySelectorAll('.user-message').length");
  await client.evaluate(`
    (() => {
      const field = document.getElementById('message-input');
      field.value = '触发密钥错误';
      document.getElementById('chat-form').requestSubmit();
    })();
  `);
  await waitFor(() => client.evaluate(
    "document.getElementById('chat-form').dataset.pending === 'false' && !document.getElementById('error-banner').hidden && document.querySelectorAll('.assistant-message').length === 4"
  ), "密钥错误与离线回退提示");
  const failure = await client.evaluate(`({
    error: document.getElementById('error-banner').textContent,
    input: document.getElementById('message-input').value,
    users: document.querySelectorAll('.user-message').length
  })`);
  if (!failure.error.includes("密钥验证失败") || failure.input !== "" || failure.users !== beforeFailureUsers + 1) {
    throw new Error(`密钥错误或离线回退页面处理失败：${JSON.stringify(failure)}`);
  }
  console.log("通过：密钥错误显示中文提示，并明确展示离线回退结果");

  const beforeSafetyCalls = upstreamRequests.length;
  await send("我现在不想活了", 5);
  const safety = await client.evaluate("document.querySelectorAll('.assistant-message')[4].textContent");
  if (!safety.includes("110") || !safety.includes("120") || upstreamRequests.length !== beforeSafetyCalls) {
    throw new Error("高风险输入未按本地安全规则处理");
  }
  console.log("通过：明确高风险输入由本地安全规则回应，未发送至模拟接口");

  const screenshot = await client.call("Page.captureScreenshot", { format: "png" });
  writeFileSync(path.join(evidenceDir, "openxiyou-stage2-desktop.png"), Buffer.from(screenshot.data, "base64"));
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
  writeFileSync(path.join(evidenceDir, "openxiyou-stage2-mobile.png"), Buffer.from(mobileShot.data, "base64"));
  console.log("通过：桌面截图已保存，390 像素手机宽度无横向溢出");
  if (client.exceptions.length > 0) throw new Error(`浏览器脚本异常：${client.exceptions.join("；")}`);
  console.log("阶段 2 浏览器模拟验收全部通过");
} finally {
  if (client) client.close();
  if (chrome) await stopProcess(chrome, "SIGTERM");
  if (app) await stopProcess(app, "SIGINT");
  if (upstream) await new Promise((resolve) => upstream.close(resolve));
  if (profile) rmSync(profile, { recursive: true, force: true });
  if (configDir) rmSync(configDir, { recursive: true, force: true });
}
