import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import { tmpdir } from "node:os";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const evidenceDir = path.join(root, "docs", "phase-4");
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const requests = [];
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
async function waitFor(check, label) {
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    try { const result = await check(); if (result) return result; } catch {}
    await delay(80);
  }
  throw new Error(`等待超时：${label}`);
}
async function stop(process, signal) {
  if (!process || process.exitCode !== null || process.signalCode !== null) return;
  const exited = once(process, "exit");
  process.kill(signal);
  await Promise.race([exited, delay(5000).then(() => { throw new Error("进程停止超时"); })]);
}
class Cdp {
  constructor(url) { this.ws = new WebSocket(url); this.id = 0; this.pending = new Map(); this.errors = []; }
  async open() {
    await new Promise((resolve, reject) => {
      this.ws.addEventListener("open", resolve, { once: true });
      this.ws.addEventListener("error", reject, { once: true });
    });
    this.ws.addEventListener("message", (event) => {
      const data = JSON.parse(event.data);
      if (data.id) {
        const item = this.pending.get(data.id);
        if (!item) return;
        this.pending.delete(data.id);
        data.error ? item.reject(new Error(JSON.stringify(data.error))) : item.resolve(data.result);
      }
      if (data.method === "Runtime.exceptionThrown") this.errors.push(data.params.exceptionDetails.text);
    });
  }
  call(method, params = {}) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async eval(expression) {
    const result = await this.call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
    return result.result.value;
  }
  close() { this.ws.close(); }
}
let app, chrome, client, upstream, profile, configDir;
try {
  upstream = http.createServer((request, response) => {
    let raw = "";
    request.on("data", (chunk) => { raw += chunk; });
    request.on("end", () => {
      const payload = JSON.parse(raw);
      requests.push(payload);
      response.writeHead(200, { "Content-Type": "application/json" });
      response.end(JSON.stringify({ choices: [{ message: { role: "assistant", content: "联网模拟回答：已根据S005资料回答，校门诊部急诊电话为88166120。" } }] }));
    });
  });
  await new Promise((resolve) => upstream.listen(0, "127.0.0.1", resolve));
  const appPort = await availablePort();
  const debugPort = await availablePort();
  configDir = mkdtempSync(path.join(tmpdir(), "openxiyou-stage4-browser-"));
  const privatePath = path.join(configDir, "private.json");
  writeFileSync(privatePath, JSON.stringify({ deepseek_api_key: "browser-stage4-not-secret" }), { mode: 0o600 });
  app = spawn(path.join(root, "start.sh"), [], {
    cwd: root,
    env: { ...process.env, OPENXIYOU_PORT: String(appPort), OPENXIYOU_NO_BROWSER: "1", OPENXIYOU_SEMANTIC: "0", OPENXIYOU_PRIVATE_CONFIG: privatePath, OPENXIYOU_DEEPSEEK_BASE_URL: `http://127.0.0.1:${upstream.address().port}` },
    stdio: ["ignore", "pipe", "pipe"],
  });
  await waitFor(async () => {
    const response = await fetch(`http://127.0.0.1:${appPort}/api/health`);
    const data = await response.json();
    return response.ok && data.stage === 4 && data.rules.gpa === "active";
  }, "阶段4服务");
  profile = mkdtempSync(path.join(tmpdir(), "openxiyou-chrome-stage4-"));
  chrome = spawn("google-chrome", ["--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", `--remote-debugging-port=${debugPort}`, `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
  const page = await waitFor(async () => (await (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json()).find((item) => item.type === "page"), "Chrome页面");
  client = new Cdp(page.webSocketDebuggerUrl);
  await client.open();
  await client.call("Page.enable");
  await client.call("Runtime.enable");
  await client.call("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1100, deviceScaleFactor: 1, mobile: false });
  await client.call("Page.navigate", { url: `http://127.0.0.1:${appPort}` });
  await waitFor(() => client.eval("/本地知识库已就绪 · \\d+ 条/.test(document.getElementById('connection-text').textContent)"), "知识库状态");

  async function send(text, count) {
    await client.eval(`(() => { const field=document.getElementById('message-input'); field.value=${JSON.stringify(text)}; field.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('chat-form').requestSubmit(); })()`);
    await waitFor(() => client.eval(`document.getElementById('chat-form').dataset.pending==='false' && document.querySelectorAll('.assistant-message').length===${count}`), `回答${text}`);
  }
  await send("高数85分4学分；英语76分3学分，求平均学分绩点", 2);
  const calculation = await client.eval(`({text:document.querySelectorAll('.assistant-message')[1].textContent,href:document.querySelectorAll('.assistant-message')[1].querySelector('a')?.href})`);
  if (!calculation.text.includes("21.8000 ÷ 7 = 3.11") || !calculation.text.includes("S008") || !calculation.href?.startsWith("https://jyc.xupt.edu.cn/") || requests.length !== 0) {
    throw new Error(`绩点网页计算或来源不正确：${JSON.stringify(calculation)}`);
  }
  console.log("通过：网页显示可复算绩点步骤、3.11结果和S008官方链接，DeepSeek请求为0");

  await client.eval("document.querySelector('input[value=\"online\"]').click()");
  await send("我的美育课成绩是85分，绩点怎么算？", 3);
  const single = await client.eval("document.querySelectorAll('.assistant-message')[2].textContent");
  if (!single.includes("3.50") || !single.includes("不能只因看到85分就断言") || requests.length !== 0) throw new Error("单门课程边界或零联网检查失败");
  await send("第二课堂还差多少学分，参加什么活动最快？", 4);
  const second = await client.eval("document.querySelectorAll('.assistant-message')[3].textContent");
  if (!second.includes("不能判断") || !second.includes("现行") || requests.length !== 0) throw new Error("第二课堂资料不足保护失败");
  console.log("通过：联网模式下规则问题仍本地处理，美育课程不过度承诺，第二课堂不套用旧规则");

  await send("校医院急诊电话是什么？", 5);
  if (requests.length !== 1) throw new Error("普通联网问答未按预期调用一次模拟模型");
  console.log("通过：普通联网增强仍可调用模拟模型，规则路由未破坏旧流程");

  const shot = await client.call("Page.captureScreenshot", { format: "png" });
  writeFileSync(path.join(evidenceDir, "openxiyou-stage4-desktop.png"), Buffer.from(shot.data, "base64"));
  await client.call("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  const mobile = await client.eval(`({viewport:innerWidth,content:document.documentElement.scrollWidth,button:document.getElementById('send-button').getBoundingClientRect().width})`);
  if (mobile.content > mobile.viewport || mobile.button <= 0) throw new Error(`手机布局失败：${JSON.stringify(mobile)}`);
  const mobileShot = await client.call("Page.captureScreenshot", { format: "png" });
  writeFileSync(path.join(evidenceDir, "openxiyou-stage4-mobile.png"), Buffer.from(mobileShot.data, "base64"));
  if (client.errors.length) throw new Error(client.errors.join("；"));
  console.log("通过：桌面和手机截图已保存，390像素宽度无横向溢出，无脚本异常");
  console.log("阶段4 Chrome 页面验收全部通过");
} finally {
  if (client) client.close();
  if (chrome) await stop(chrome, "SIGTERM");
  if (app) await stop(app, "SIGINT");
  if (upstream) await new Promise((resolve) => upstream.close(resolve));
  if (profile) rmSync(profile, { recursive: true, force: true });
  if (configDir) rmSync(configDir, { recursive: true, force: true });
}
